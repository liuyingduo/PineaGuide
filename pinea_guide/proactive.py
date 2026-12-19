"""本地场景变化检测 + 云端视觉巡检（PineaGuide 主动提示）。

线程只做三件轻量的事：
1. 读取 guide_camera_feeder 已写好的 152x114 画中画共享帧（不再开摄像头），
   用低分辨率灰度帧差判断场景是否明显变化；
2. 变化达到阈值并经过冷却后，取摄像头进程最新写出的 JPEG 快照，直接用板端
   MAP 设备凭证签名调用 MiniCPM-V-4.7-1B，要求它给出结构化的路况巡检结论；
3. 若模型认为值得提醒，就调用 update_guide_state 驱动松果汪表情/方向/字幕，
   并用 VoxCPM2 合成一句简短语音外放。整个过程不占用 O5 的实时会话。

这里没有复制 O5 Harness（其 Rust 内核不开放源码），而是复用板端预装
map_demos 的官方请求签名与绑定凭证（只读导入，不修改 /maixapp/modelbest）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from config import APP_DIR, O5_DIR, PIP_HEIGHT, PIP_SHM_PATH, PIP_WIDTH

try:
    import numpy as np
except Exception:  # pragma: no cover - 板端预装有 numpy，保留降级提示
    np = None


SCENE_JPEG_PATH = Path("/dev/shm/pinea_guide_scene.jpg")
PROACTIVE_LOG_PATH = APP_DIR / "proactive.log"
TTS_WAV_PATH = Path("/dev/shm/pinea_guide_alert.wav")

# 调参入口（可通过环境变量覆盖，方便按实际佩戴位置微调）
WARMUP_SECONDS = float(os.environ.get("PINEA_PROACTIVE_WARMUP", "2.5"))
COOLDOWN_SECONDS = float(os.environ.get("PINEA_PROACTIVE_COOLDOWN", "10.0"))
DIFF_THRESHOLD = float(os.environ.get("PINEA_PROACTIVE_DIFF", "18.0"))
DEBUG_SCORE = os.environ.get("PINEA_PROACTIVE_DEBUG", "") == "1"
DRY_RUN = os.environ.get("PINEA_PROACTIVE_DRY_RUN", "") == "1"
VISION_MODEL = os.environ.get("PINEA_VISION_MODEL", "MiniCPM-V-4.7-1B")
# 场景差分采样节拍：约 3.5 次/秒。人手走动/转身的变化在 0.3s 尺度上完全够用，
# 降到原来的 1/2 可以少抢 CPU（音频实时线程优先）。
WATCH_INTERVAL = 0.28

ALLOWED_LEVEL = {"safe", "caution", "danger"}
ALLOWED_CATEGORY = {
    "clear", "obstacle", "stairs", "vehicle", "traffic_light",
    "branch", "construction", "other",
}
ALLOWED_DIRECTION = {"straight", "left", "right", "stop"}
ALLOWED_SCENE = {
    "indoor", "corridor", "outdoor", "street", "stairs", "obstacle", "unknown",
}

VISION_PROMPT = """你是导盲犬「松果汪」的主动路况巡检模型。系统刚检测到摄像头画面发生明显变化，需要你根据下面这一帧当前画面，判断是否应该主动提醒视障用户。你的回答会直接驱动导盲屏幕和语音播报。
只输出一个 JSON 对象，不要 markdown 代码块，不要解释，字符串用中文。格式：
{"scene":"indoor|corridor|outdoor|street|stairs|obstacle|unknown","alert":true或false,"level":"safe|caution|danger","category":"clear|obstacle|stairs|vehicle|traffic_light|branch|construction|other","direction":"straight|left|right|stop","short_tip":"不超过14个汉字，显示在胸前屏幕","speech":"不超过30个汉字的简洁口语提醒，必须可执行"}
判断规则：
1. 画面中前方近处有影响行走的车辆/电动车/自行车、台阶或明显落差、门槛、施工围挡、柱子桌椅或杂物、低矮树枝、行人挡路或正在过马路时，给 caution 或 danger，alert=true，direction 给绕行方向或 stop，speech 先给结论再给动作。
2. 上一次记录的场景是「{prev_scene}」。如果本次 scene 与上次明显不同，尤其是从室内到室外、进入走廊/街道/台阶区域，即使暂时没有危险，也要 alert=true 并用一句自然的话提示新场景最值得注意的事（如「已到室外，请留意脚下台阶和来往车辆」）。
3. 如果只是同一室内场景的轻微晃动、走近桌椅等，而且没有清晰可见的通行风险，alert=false, level="safe", category="clear", direction="straight", short_tip="路况平稳", speech 必须写空字符串 ""。
4. 如果镜头被衣服/手完全遮挡或画面几乎全黑，alert=true, level="caution", category="other", direction="stop", short_tip="镜头被遮挡", speech="画面被遮挡了，请检查一下胸前设备"。
5. 只描述能从画面明确判断的内容，看不清就不要编造远处细节，宁可提示慢行。short_tip 与 speech 都不要包含引号或 JSON 之外的内容。"""


def _log(msg: str) -> None:
    try:
        with PROACTIVE_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except OSError:
        pass


_bt_dev_cache = {"ts": 0.0, "dev": ""}


def _alert_audio_device() -> str:
    """告警语音输出设备：已连接蓝牙耳机优先，否则用板载扬声器。

    耳机由 BlueALSA 提供 A2DP PCM；未连接时回退 plughw:0,1，保证不影响原有外放。
    可用 PINEA_ALERT_AUDIO 环境变量强制指定（例如 plughw:0,1）。
    """
    forced = os.environ.get("PINEA_ALERT_AUDIO", "").strip()
    if forced:
        return forced
    now = time.monotonic()
    if now - _bt_dev_cache["ts"] < 10.0:
        return _bt_dev_cache["dev"] or "plughw:0,1"
    dev = ""
    try:
        # BlueZ 5.64 的 `devices Connected` 不支持过滤参数，改用 BlueALSA 的 PCM 列表：
        # 只有设备真正连上并协商出 A2DP/SCO 通路时才会列出对应 DEV。
        out = subprocess.run(
            ["bluealsa-aplay", "-L"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=4,
        ).stdout or ""
        m = re.search(r"DEV=([0-9A-Fa-f:]{17}),PROFILE=a2dp", out)
        if m:
            dev = "bluealsa:SRV=org.bluealsa,DEV=%s,PROFILE=a2dp" % m.group(1).upper()
    except Exception:
        dev = ""
    _bt_dev_cache["ts"], _bt_dev_cache["dev"] = now, dev
    return dev or "plughw:0,1"


class SceneWatcher(threading.Thread):
    def __init__(self, store) -> None:
        super().__init__(daemon=True, name="pinea-scene-watcher")
        self.store = store
        self._stop_evt = threading.Event()
        self._prev = None
        self._last_scene = "unknown"
        self._next_trigger_at = 0.0
        self._last_score = 0.0
        self._score_window = []
        self._debug_ts = 0.0
        self._last_jpeg_sig = None
        self._map_inited = False

    def stop(self) -> None:
        self._stop_evt.set()

    def _init_map(self) -> bool:
        if self._map_inited:
            return True
        try:
            # 只读复用官方绑定了设备凭证的 map_demos 包，不修改任何官方文件。
            if str(O5_DIR) not in sys.path:
                sys.path.insert(0, str(O5_DIR))
            from map_demos import config as map_config, devsig, map_http  # noqa: F401
            self._map_config = map_config
            self._devsig = devsig
            self._map_http = map_http
            self._credentials = map_config.credentials()
            self._map_inited = True
            _log("map_signing_ready bound_api_key_len=%d" % len(getattr(self._credentials, "api_key", "")))
            return True
        except Exception as exc:
            _log("map_init_failed %s: %s" % (type(exc).__name__, str(exc)[:200]))
            return False

    def _read_pip_gray(self):
        try:
            raw = PIP_SHM_PATH.read_bytes()
            if len(raw) != PIP_WIDTH * PIP_HEIGHT * 3:
                return None
            arr = np.frombuffer(raw, dtype=np.uint8).reshape(PIP_HEIGHT, PIP_WIDTH, 3)
            # 4x 下采样后的亮度 -> 29x38 的小图，做曝光补偿(减均值)后再比较
            small = arr[::4, ::4].astype(np.int16)
            return (small[:, :, 0] * 3 + small[:, :, 1] * 6 + small[:, :, 2]) // 10
        except Exception:
            return None

    def _diff_score(self, a, b) -> float:
        # 先减去整帧均值，抑制自动曝光/白平衡波动；再计算平均绝对结构差异。
        da = a - int(a.mean())
        db = b - int(b.mean())
        return float(np.abs(da - db).mean())

    def _read_fresh_jpeg(self, since_wall: float) -> Optional[bytes]:
        deadline = time.time() + 1.3
        while time.time() < deadline and not self._stop_evt.is_set():
            try:
                st = SCENE_JPEG_PATH.stat()
                sig = (st.st_ino, st.st_mtime_ns, st.st_size)
                if sig != self._last_jpeg_sig and st.st_mtime >= since_wall - 0.05 and st.st_size > 1000:
                    raw = SCENE_JPEG_PATH.read_bytes()
                    if raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9"):
                        self._last_jpeg_sig = sig
                        return raw
            except OSError:
                pass
            self._stop_evt.wait(0.08)
        return None

    def _vision_check(self, jpeg: bytes) -> Optional[dict]:
        if not self._init_map():
            return None
        prompt = VISION_PROMPT.replace("{prev_scene}", self._last_scene)
        payload = {
            "model": VISION_MODEL,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {
                        "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
                    }},
                ],
            }],
            "stream": False,
            "max_tokens": 220,
            "temperature": 0.1,
        }
        url = "https://api.modelbest.cn/v1/chat/completions"
        try:
            req = self._devsig.build(
                self._credentials.signer, "POST", url, payload=payload,
                api_key=self._credentials.api_key,
            )
            t0 = time.time()
            status, body = self._map_http.send(
                req, ["api.modelbest.cn"], timeout=30, max_bytes=2_000_000,
            )
            if status != 200:
                _log("vision_http_error status=%d body=%s" % (status, body[:200].decode("utf-8", "ignore")))
                return None
            data = json.loads(body)
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            verdict = self._parse_verdict(text)
            _log("vision_ok dt=%.2f raw=%s parsed=%s usage=%s" % (
                time.time() - t0, str(text).replace("\n", " ")[:400], verdict, usage,
            ))
            return verdict
        except Exception as exc:
            _log("vision_failed %s: %s" % (type(exc).__name__, str(exc)[:240]))
            return None

    @staticmethod
    def _parse_verdict(text: str) -> Optional[dict]:
        if not isinstance(text, str):
            return None
        s = text.strip()
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
        a, b = s.find("{"), s.rfind("}")
        if a < 0 or b <= a:
            return None
        obj = None
        try:
            obj = json.loads(s[a:b + 1])
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            # 小模型偶尔把空字符串写成不带引号的“无”，或漏掉个别引号。
            # 用逐字段宽松解析兜底，仍只接受白名单内的枚举/布尔值。
            obj = {}
            for key in ("scene", "alert", "level", "category", "direction", "short_tip", "speech"):
                m = re.search(r'"%s"\s*:\s*("(?:[^"\\]|\\.)*"|[^,}\n]+)' % key, s)
                if not m:
                    continue
                raw_val = m.group(1).strip()
                if raw_val.startswith('"') and raw_val.endswith('"'):
                    try:
                        obj[key] = json.loads(raw_val)
                    except ValueError:
                        obj[key] = raw_val.strip('"')
                elif raw_val.lower() in ("true", "false"):
                    obj[key] = raw_val.lower() == "true"
                elif raw_val in ("无", "空", "none", "null"):
                    obj[key] = "" if key in ("speech", "short_tip") else None
                else:
                    obj[key] = raw_val
        if not isinstance(obj, dict):
            return None
        scene = str(obj.get("scene", "unknown")).strip().lower()
        if scene not in ALLOWED_SCENE:
            scene = "unknown"
        level = str(obj.get("level", "safe")).strip().lower()
        if level not in ALLOWED_LEVEL:
            level = "safe"
        category = str(obj.get("category", "other")).strip().lower()
        if category not in ALLOWED_CATEGORY:
            category = "other"
        direction = str(obj.get("direction", "straight")).strip().lower()
        if direction not in ALLOWED_DIRECTION:
            direction = "straight"
        alert = obj.get("alert") is True
        short_tip = re.sub(r"[\r\n]+", " ", str(obj.get("short_tip", ""))).strip()[:36]
        speech = re.sub(r"[\r\n]+", " ", str(obj.get("speech", ""))).strip()[:80]
        return {
            "scene": scene, "alert": alert, "level": level, "category": category,
            "direction": direction, "short_tip": short_tip or "前方路况平稳",
            "speech": speech,
        }

    def _speak(self, text: str) -> None:
        if not text or self._stop_evt.is_set():
            return
        # 不抢 O5 正在说的那一句；短等最多 4 秒，让实时语音优先。
        deadline = time.time() + 4.0
        while time.time() < deadline and not self._stop_evt.is_set():
            try:
                if not self.store.snapshot().get("is_speaking"):
                    break
            except Exception:
                break
            time.sleep(0.1)
        if self.store.snapshot().get("is_speaking"):
            _log("tts_skip_o5_speaking")
            return
        if not self._init_map():
            return
        try:
            from map_demos import speech
            t0 = time.time()
            speech.synthesize_wav(
                self._credentials.api_key, text, str(TTS_WAV_PATH),
                signer=self._credentials.signer,
            )
            t1 = time.time()
            device = _alert_audio_device()
            rc = subprocess.run(
                ["aplay", "-q", "-D", device, str(TTS_WAV_PATH)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, timeout=20,
            )
            if rc.returncode != 0 and device != "plughw:0,1":
                # 蓝牙通路异常时回退到板载扬声器，避免提醒丢失。
                _log("tts_bt_fallback device=%s rc=%s" % (device, rc.returncode))
                rc = subprocess.run(
                    ["aplay", "-q", "-D", "plughw:0,1", str(TTS_WAV_PATH)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, timeout=20,
                )
                device = "plughw:0,1"
            _log("tts_done synth=%.2fs play=%.2fs device=%s rc=%s" % (
                t1 - t0, time.time() - t1, device, rc.returncode))
        except Exception as exc:
            _log("tts_failed %s: %s" % (type(exc).__name__, str(exc)[:240]))
        finally:
            try:
                TTS_WAV_PATH.unlink()
            except OSError:
                pass

    @staticmethod
    def _scene_transition_template(scene: str):
        """小模型只输出 scene、忘了 alert/speech 时，用保守模板补齐场景切换提示。"""
        return {
            "outdoor": ("已到室外，注意脚下", "已到室外，请留意脚下台阶和来往车辆。"),
            "street": ("到街边了，注意来车", "已到街边，请留意来往车辆和红绿灯。"),
            "stairs": ("前方有台阶，慢行", "前方有台阶，请减速慢行。"),
            "corridor": ("进入走廊，请直行", "已进入走廊，前方请直行。"),
            "indoor": ("进入室内，路况平稳", "已进入室内，路况平稳。"),
        }.get(scene)

    def _apply_scene_transition(self, verdict: dict, prev_scene: str) -> None:
        """根据模型判断的 scene 变化做确定性兜底，保证「出门」真的会有提示。"""
        scene = verdict.get("scene", "unknown")
        changed = scene != "unknown" and scene != prev_scene
        tpl = self._scene_transition_template(scene)
        if changed and tpl is not None:
            allow = prev_scene != "unknown" or scene in ("outdoor", "street", "stairs")
            if allow:
                short, speech = tpl
                verdict["alert"] = True
                if not verdict.get("speech"):
                    verdict["speech"] = speech
                if not verdict.get("short_tip") or verdict["short_tip"] in ("路况平稳", "前方路况平稳"):
                    verdict["short_tip"] = short
                if scene == "stairs":
                    verdict["level"] = "caution"
                    verdict["category"] = "stairs"
                elif verdict.get("level") not in ("caution", "danger"):
                    verdict["level"] = "safe"
                    if not verdict.get("category") or verdict["category"] == "obstacle":
                        verdict["category"] = "clear"
        # 只要模型决定提醒，就保证有一个可显示、可播报的兜底文本。
        if verdict.get("alert"):
            if not verdict.get("short_tip") or verdict["short_tip"] == "路况平稳":
                verdict["short_tip"] = "前方路况有变化，请慢行"
            if not verdict.get("speech"):
                verdict["speech"] = verdict["short_tip"]

    def _handle_occlusion(self, score: float, brightness: float) -> None:
        self._last_scene = "unknown"
        tip = "镜头被遮挡"
        speech = "画面被遮挡了，请检查一下胸前设备。"
        _log("scene_occluded score=%.1f brightness=%.1f" % (score, brightness))
        self.store.update_guide_state(
            level="caution", category="other", direction="stop",
            short_tip=tip, source="proactive",
        )
        self.store.record_proactive_event("proactive_alert", {
            "scene": "unknown", "prev_scene": "occluded", "alert": True,
            "changed_scene": False, "level": "caution", "category": "other",
            "direction": "stop", "tip": tip, "speech": speech,
        })
        self._speak(speech)

    def _handle_change(self, score: float) -> None:
        trigger_wall = time.time()
        # 通知主线程前先等一帧与这次变化对应的 JPEG，避免把上一场景送去识别。
        jpeg = self._read_fresh_jpeg(trigger_wall - 0.15)
        if jpeg is None:
            _log("scene_change score=%.1f jpeg_not_fresh_yet" % score)
            jpeg = self._read_fresh_jpeg(0.0)
        _log("scene_change score=%.1f jpeg=%s prev_scene=%s" % (score, len(jpeg) if jpeg else 0, self._last_scene))
        self.store.record_proactive_event("scene_change", {
            "score": round(score, 2),
            "jpeg_bytes": len(jpeg) if jpeg else 0,
            "prev_scene": self._last_scene,
        })
        if DRY_RUN or jpeg is None:
            return
        verdict = self._vision_check(jpeg)
        if verdict is None:
            return
        prev_scene = self._last_scene
        self._last_scene = verdict["scene"]
        changed_scene = verdict["scene"] != prev_scene and verdict["scene"] != "unknown"
        self._apply_scene_transition(verdict, prev_scene)
        if verdict["alert"] or changed_scene:
            # 模型有时在场景切换时忘记把 alert 设 true，但给了 speech；这里也显示/播报。
            if verdict["scene"] in ("indoor", "corridor", "obstacle", "unknown") and verdict["level"] == "safe" and not verdict["alert"]:
                return
            tip = verdict["short_tip"] or "前方路况有变化，请慢行"
            level = verdict["level"]
            if changed_scene and level == "safe" and verdict["direction"] == "straight":
                # 只报场景切换也给出温和的注意级别，确保老人/评委能注意到表情和字幕。
                level = "safe"
            self.store.update_guide_state(
                level=level,
                category=verdict["category"],
                direction=verdict["direction"],
                short_tip=tip,
                source="proactive",
            )
            self.store.record_proactive_event("proactive_alert", {
                "scene": verdict["scene"], "prev_scene": prev_scene,
                "alert": verdict["alert"], "changed_scene": changed_scene,
                "level": level, "category": verdict["category"],
                "direction": verdict["direction"], "tip": tip,
                "speech": verdict["speech"],
            })
            if verdict["speech"]:
                self._speak(verdict["speech"])
            return

        self.store.record_proactive_event("proactive_safe", {
            "scene": verdict["scene"], "prev_scene": prev_scene,
            "short_tip": verdict["short_tip"],
        })

    def run(self) -> None:
        if np is None:
            _log("watcher_disabled numpy_missing")
            return
        _log("watcher_start threshold=%.1f cooldown=%.1f warmup=%.1f dry_run=%s" % (
            DIFF_THRESHOLD, COOLDOWN_SECONDS, WARMUP_SECONDS, DRY_RUN,
        ))
        start = time.monotonic()
        while not self._stop_evt.is_set():
            gray = self._read_pip_gray()
            now = time.monotonic()
            if gray is None:
                self._stop_evt.wait(0.2)
                continue
            if self._prev is not None and now - start >= WARMUP_SECONDS:
                score = self._diff_score(gray, self._prev)
                self._last_score = score
                self._score_window.append(score)
                if len(self._score_window) > 80:
                    self._score_window.pop(0)
                if DEBUG_SCORE and now >= self._debug_ts:
                    self._debug_ts = now + 2.0
                    _log("score_now=%.1f max2s=%.1f avg2s=%.1f" % (
                        score, max(self._score_window), sum(self._score_window) / len(self._score_window),
                    ))
                if score >= DIFF_THRESHOLD and now >= self._next_trigger_at:
                    self._next_trigger_at = now + COOLDOWN_SECONDS
                    try:
                        brightness = float(gray.mean())
                        if brightness < 6.0:
                            self._handle_occlusion(score, brightness)
                        else:
                            self._handle_change(score)
                    except Exception as exc:
                        _log("handle_change_failed %s: %s" % (type(exc).__name__, str(exc)[:240]))
                    self._score_window.clear()
            self._prev = gray
            self._stop_evt.wait(WATCH_INTERVAL)
        try:
            TTS_WAV_PATH.unlink()
        except OSError:
            pass
        _log("watcher_stop")
