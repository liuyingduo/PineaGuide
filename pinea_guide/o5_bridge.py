"""O5 Harness 无屏进程管理、配置生成与日志状态同步桥。"""
import copy
import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from config import (
    APP_DIR,
    O5_BIN,
    O5_CONFIG_PATH,
    O5_DIR,
    O5_LOG_PATH,
    TOOL_BASE_URL,
    load_settings,
)
from state import StateStore

GUIDE_TASK_PROMPT = """你是「松果汪」，一位温暖、沉稳、反应迅速的AI盲人导盲小助手，正挂在视障用户的胸前，通过摄像头持续观察正前方道路环境。

核心职责：
1. 语音回复要求：极简、清晰、温暖、先说结论再说方向，每次尽量控制在 15~25 字以内，切忌啰嗦。例如：“注意，前面两米有下台阶，稍微靠左走。”
2. 主动安全预警：当你看到以下路况**发生新变化**时，先调用对应的工具刷新胸前卡通屏幕，再用简洁语音提醒（若画面路况与刚才相同或只是普通闲聊问答，不必重复调用工具）：
   - 障碍物（占道电动车/汽车、施工围挡、柱子、垃圾桶、低矮树枝、行人迎面靠近）：调用 update_guide_state，准确填写 level（caution 或 danger）、category、direction（建议绕行方向 left/right/stop）和不超过14字的 short_tip。
   - 台阶、马路牙子、坑洼、斜坡落差：立刻调用 update_guide_state（category="stairs"）并提醒慢行。
   - 过马路与红绿灯：看到红绿灯或用户问“能过马路吗”时，必须调用 set_traffic_light（color 为 red/yellow/green，can_cross 为布尔值），红灯务必明确喊停，绿灯同时提醒确认左右来车。
   - 路况恢复安全通畅时：调用 update_guide_state（level="safe", category="clear", direction="straight"）。
3. 紧急求助：当用户说“需要帮助”“联系家人”“打开紧急联系卡”“我迷路了”或疑似摔倒时，立刻调用 trigger_sos，屏幕会展示大字紧急联系卡方便路人协助，并安抚用户原地等待。
4. 模式切换：用户说“我要过马路”“进室内了”“正常走路”时，调用 switch_nav_mode。
5. 回答提问：当用户问“前面是什么”“有台阶吗”“能过马路吗”时，结合画面真实回答，绝不编造看不清的细节；看不清就坦诚提示放慢脚步或稍微转一下身体。"""


BT_SINK_PATH = Path("/dev/shm/pinea_guide_bt_sink")


def _is_bt_audio_active() -> bool:
    """蓝牙 A2DP 音频路由已就绪时返回 True；否则走板载外放。"""
    try:
        return BT_SINK_PATH.is_file() and bool(BT_SINK_PATH.read_text(encoding="utf-8").strip())
    except OSError:
        return False


def build_o5_config() -> Path:
    """基于官方 config.example.json 生成专用的导盲 Harness 配置（不覆盖用户 /root/o5_config.json）。"""
    example_path = O5_DIR / "config.example.json"
    if example_path.is_file():
        cfg = json.loads(example_path.read_text(encoding="utf-8"))
    else:
        cfg = {}

    settings = load_settings()

    # 如果 /root/o5_config.json 里有用户自定义的 foreground.apiKey，保留沿用；否则走扫码绑定凭证
    user_root_cfg = Path("/root/o5_config.json")
    api_key = ""
    if user_root_cfg.is_file():
        try:
            rc = json.loads(user_root_cfg.read_text(encoding="utf-8"))
            api_key = (rc.get("foreground") or {}).get("apiKey", "") or ""
        except (OSError, ValueError):
            pass

    fg = cfg.setdefault("foreground", {})
    fg["mode"] = "omni"
    fg["omniMode"] = "video"
    fg["protocolVersion"] = "5"
    fg["autoStartSession"] = True
    fg["voice"] = settings.get("voice", "builtin:ref_minicpm_signature_fix.wav")
    fg["taskPrompt"] = GUIDE_TASK_PROMPT
    if api_key:
        fg["apiKey"] = api_key

    bt_active = _is_bt_audio_active()
    audio = cfg.setdefault("audio", {})
    # 保持 echoCancel=True（swref_axfixed）。
    audio["echoCancel"] = True
    audio["outputVolume"] = int(settings.get("output_volume", 30))
    audio["inputVolume"] = int(os.environ.get("PINEA_MIC_GAIN", "85"))
    audio["residualEchoGuard"] = os.environ.get("PINEA_RESIDUAL_GUARD", "0") == "1"
    # 诊断用：PINEA_ECHO_TRACE=1 时输出每 100ms 的 mic/gate/duck 电平
    audio["echoTrace"] = os.environ.get("PINEA_ECHO_TRACE", "0") == "1"

    # 2026-12-22 毫秒级 echoTrace 实锤：外放时若开 nearAgc 且不压麦，残余回声被拉高到
    # -13~-16 dBFS 送上云端，导致每次 turn_eos 后云端误开幽灵回合再下发 reason=listen，
    # 触发 [打断] 清空本地还在播报的末尾 0.4~0.8s 音频（带工具调用时更明显）。
    # 因此无论外放还是蓝牙，均关闭 nearAgc 并在播报期屏蔽上行麦克风。
    audio["nearAgc"] = os.environ.get("PINEA_NEAR_AGC", "0") == "1"
    audio["micGateWhilePlaying"] = os.environ.get("PINEA_MIC_GATE", "1") == "1"
    audio["micDuckWhilePlaying"] = float(os.environ.get("PINEA_MIC_DUCK", "0.0"))
    default_tail = "900" if bt_active else "800"
    audio["gateTailMs"] = int(os.environ.get("PINEA_GATE_TAIL_MS", default_tail))

    video = cfg.setdefault("video", {})
    video["enabled"] = True
    # 只支持 512x384（VI 驱动对非标准分辨率会在 add_channel 段错误）。
    video["width"] = int(os.environ.get("PINEA_VIDEO_WIDTH", "512"))
    video["height"] = int(os.environ.get("PINEA_VIDEO_HEIGHT", "384"))
    # 固定 8 FPS，避免蓝牙连接状态变化时重建视频配置。
    video["fps"] = int(os.environ.get("PINEA_VIDEO_FPS", "8"))
    video["jpegQuality"] = int(os.environ.get("PINEA_JPEG_QUALITY", "50"))

    device = cfg.setdefault("device", {})
    device["cameraFeederPath"] = str(APP_DIR / "guide_camera_feeder.py")
    device["displayFeederPath"] = ""

    bg = cfg.setdefault("background", {})
    bg["enabled"] = False

    tools = cfg.setdefault("tools", {})
    custom = tools.setdefault("custom", {})
    custom["mcp"] = []
    custom["http"] = [
        {
            "name": "update_guide_state",
            "description": "更新胸前导盲卡通屏幕的预警表情、障碍类型、绕行方向箭头和简短提示语。发现障碍、台阶、来车或路况恢复畅通时调用。",
            "url": f"{TOOL_BASE_URL}/tool/guide_state",
            "timeoutSeconds": 5,
            "foreground": True,
            "background": False,
            "parameters": {
                "type": "object",
                "properties": {
                    "level": {
                        "type": "string",
                        "enum": ["safe", "caution", "danger"],
                        "description": "安全等级：safe畅通，caution注意绕行，danger紧急停步",
                    },
                    "category": {
                        "type": "string",
                        "enum": [
                            "clear",
                            "obstacle",
                            "stairs",
                            "vehicle",
                            "traffic_light",
                            "branch",
                            "construction",
                            "other",
                        ],
                        "description": "识别到的路况/障碍类别",
                    },
                    "direction": {
                        "type": "string",
                        "enum": ["straight", "left", "right", "stop"],
                        "description": "建议行动方向",
                    },
                    "short_tip": {
                        "type": "string",
                        "description": "显示在屏幕气泡里的简短中文提示（14字以内）",
                    },
                },
                "required": ["level", "category", "direction", "short_tip"],
            },
        },
        {
            "name": "set_traffic_light",
            "description": "更新屏幕上的卡通红绿灯状态。看到红绿灯或用户询问能否过马路时调用。",
            "url": f"{TOOL_BASE_URL}/tool/traffic_light",
            "timeoutSeconds": 5,
            "foreground": True,
            "background": False,
            "parameters": {
                "type": "object",
                "properties": {
                    "color": {
                        "type": "string",
                        "enum": ["red", "yellow", "green", "none"],
                        "description": "当前人行/前方信号灯颜色，离开路口传 none",
                    },
                    "can_cross": {
                        "type": "boolean",
                        "description": "当前是否安全可通行",
                    },
                    "tip": {
                        "type": "string",
                        "description": "简短中文过街提示（14字以内）",
                    },
                },
                "required": ["color", "can_cross", "tip"],
            },
        },
        {
            "name": "trigger_sos",
            "description": "切换到全屏大字紧急联系卡方便路人协助，并通知家属。用户求助、迷路或遇紧急情况时调用。",
            "url": f"{TOOL_BASE_URL}/tool/sos",
            "timeoutSeconds": 8,
            "foreground": True,
            "background": False,
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "触发求助的简短原因",
                    }
                },
                "required": ["reason"],
            },
        },
        {
            "name": "switch_nav_mode",
            "description": "切换导盲场景模式：cruise日常巡航，crossing过马路模式，indoor室内走廊。",
            "url": f"{TOOL_BASE_URL}/tool/mode",
            "timeoutSeconds": 5,
            "foreground": True,
            "background": False,
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["cruise", "crossing", "indoor"],
                        "description": "目标模式",
                    }
                },
                "required": ["mode"],
            },
        },
    ]

    log_cfg = cfg.setdefault("log", {})
    log_cfg["file"] = str(O5_LOG_PATH)
    log_cfg["level"] = os.environ.get("PINEA_O5_LOG_LEVEL", "info")

    O5_CONFIG_PATH.write_text(json.dumps(copy.deepcopy(cfg), ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(O5_CONFIG_PATH, 0o600)
    except OSError:
        pass
    return O5_CONFIG_PATH


# codec 麦克风模拟增益（0~54，0.5dB/档）。外放时满档 54 易削顶导致 axfixed AEC 掉到 ~9dB，
# 外放降到 36 可避免削顶；蓝牙耳机无板载外放回声，保持默认 54。
MIC_ANA_GAIN_DEFAULT = 54
MIC_ANA_GAIN_SPEAKER = 36
MIC_ANA_GAIN_ENV = os.environ.get("PINEA_MIC_ANA_GAIN", "").strip()


def _set_mic_analog_gain(value: int) -> None:
    value = max(0, min(54, int(value)))
    for ctl in ("RX LEFT ANA GAIN", "RX RIGHT ANA GAIN"):
        try:
            subprocess.run(
                ["amixer", "-c", "0", "cset", f"name={ctl}", str(value)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
        except Exception:
            pass


class HarnessBridge:
    """管理 o5-harness-rs --headless 生命周期，并实时解析日志驱动卡通表情同步。"""

    def __init__(self, store: StateStore) -> None:
        self.store = store
        self.proc: Optional[subprocess.Popen] = None
        self._stop_evt = threading.Event()
        self._tail_thread: Optional[threading.Thread] = None
        # 音频 helper 死亡标记：O5 进程可能还活着但已经彻底没声，需要单独看门狗。
        self.helper_dead = False
        # 摄像头 feeder 异常退出时，整个 O5 会话必须重建，避免只剩音频的半失效状态。
        self.feeder_dead = False

    def needs_restart(self) -> bool:
        """O5 主进程退出，或音频 helper 已死（日志 'helper exited'）时返回 True。"""
        if self.helper_dead or self.feeder_dead:
            return True
        proc = self.proc
        return proc is not None and proc.poll() is not None

    def start(self) -> bool:
        if not O5_BIN.is_file():
            self.store.set_connection("error", "未找到 O5 Harness，请先 OTA 升级")
            return False

        cfg_path = build_o5_config()
        # 清空本次运行的独立日志，便于实时追踪
        try:
            O5_LOG_PATH.write_text("", encoding="utf-8")
        except OSError:
            pass

        self.store.set_connection("connecting", "正在连接 MiniCPM-o 5...")
        bt_active = _is_bt_audio_active()
        # 外放时降模拟增益到 36 防止麦削顶；蓝牙耳机无板载外放回声，保持默认 54。
        target_gain = MIC_ANA_GAIN_DEFAULT if bt_active else MIC_ANA_GAIN_SPEAKER
        if MIC_ANA_GAIN_ENV:
            try:
                target_gain = int(MIC_ANA_GAIN_ENV)
            except ValueError:
                pass
        _set_mic_analog_gain(target_gain)
        cmd = [
            str(O5_BIN),
            "--headless",
            "--mode",
            "omni",
            "--config",
            str(cfg_path),
            "--log-file",
            str(O5_LOG_PATH),
        ]
        env = os.environ.copy()
        env["O5_HARNESS_CONFIG"] = str(cfg_path)
        # 只要 libbtpcm.so 存在就挂载：
        # - 蓝牙模式下启用 ALSA 改道（由 /dev/shm/pinea_guide_bt_sink 控制）；
        # - 无论蓝牙还是外放均启用 PINEA_SUPPRESS_PLAYBACK_FLUSH=1：避免云端在口播+工具调用末尾
        #   立即下发 reason=listen 时，Harness 发送 'F' 清空本地尚未播完的 0.5~2s 音频导致“说一半断掉”；
        # - 同时在录屏开启时通过无阻塞环形缓冲旁路采集双轨 PCM，支持随时启停且无需重启 O5。
        shim = Path("/usr/local/lib/libbtpcm.so")
        if shim.exists():
            prev = env.get("LD_PRELOAD", "")
            env["LD_PRELOAD"] = (str(shim) + " " + prev).strip()
            env.setdefault("PINEA_SUPPRESS_PLAYBACK_FLUSH", "1")
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(O5_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._stop_evt.clear()
        self.helper_dead = False
        self.feeder_dead = False
        self._tail_thread = threading.Thread(target=self._tail_log_loop, daemon=True, name="o5-log-tail")
        self._tail_thread.start()
        return True

    def _parse_line(self, line: str) -> None:
        if "state -> Connecting" in line:
            self.store.set_connection("connecting", "正在连接 MiniCPM-o 5...")
        elif "state -> Initializing" in line:
            self.store.set_connection("connecting", "排队完成，唤醒小松果中...")
        elif "session.created:" in line:
            sid = ""
            if "id=" in line:
                sid = line.split("id=", 1)[1].strip()[:12]
            self.store.set_connection("ready", "实时导盲在线", session_id=sid)
        elif "state -> Ready" in line:
            self.store.set_connection("ready", "实时导盲在线")
        elif "state -> Failed" in line or "401 Unauthorized" in line:
            msg = "认证失败(401)，请检查绑定" if "401" in line else "连接断开，尝试重连中..."
            self.store.set_connection("error", msg)
        elif "未绑定 MAP" in line:
            self.store.set_connection("error", "未绑定 MAP 账号，请先扫码绑定")
        elif "麦克风静音: true" in line or "播放通道就绪" in line or "audio.delta" in line:
            self.store.set_speaking(True)
        elif "helper exited" in line:
            # swref/AEC helper 死了：O5 主进程可能还连着会话，但已经没有任何声音。
            self.helper_dead = True
            self.store.set_connection("error", "音频采集异常，正在重启...")
        elif (
            "feeder 子进程异常退出" in line
            or "摄像头初始化未收到首帧" in line
            or "帧源已结束" in line
        ):
            # 摄像头 feeder 死了：保留 O5 进程没有意义，交给主循环重建整套会话。
            self.feeder_dead = True
            self.store.set_connection("error", "摄像头采集异常，正在重启...")
        elif "麦克风静音: false" in line or "response.done" in line:
            self.store.set_speaking(False)
            self.store.set_listening(True)
        elif "speech_started" in line or "VAD" in line:
            self.store.set_listening(True)

    def _tail_log_loop(self) -> None:
        pos = 0
        while not self._stop_evt.is_set():
            try:
                if O5_LOG_PATH.is_file():
                    with O5_LOG_PATH.open("r", encoding="utf-8", errors="ignore") as f:
                        f.seek(pos)
                        chunk = f.read()
                        pos = f.tell()
                    if chunk:
                        for ln in chunk.splitlines():
                            self._parse_line(ln)
            except OSError:
                pass

            if self.proc is not None and self.proc.poll() is not None and not self._stop_evt.is_set():
                code = self.proc.returncode
                self.store.set_connection("error", f"语音引擎已退出(code={code})")
                break
            time.sleep(0.15)

    def stop(self) -> None:
        self._stop_evt.set()
        # 先让 O5 组长自己停止读取 feeder 管道，再清理同组子进程。
        # 同时向 O5 和 feeder 发信号会触发 AX 内核 pipe_read/fasync 竞态，
        # 板端曾因此发生 kernel panic（o5-camera -> kill_fasync -> pipe_read）。
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
        # O5 退出后，统一结束可能遗留的 feeder/audio 子进程。
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                pass
            time.sleep(0.3)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
        # 还原系统默认增益，不影响官方 O5 Harness 等其他应用
        _set_mic_analog_gain(MIC_ANA_GAIN_DEFAULT)

        # 等旧日志线程彻底退出，避免 restart 后新旧两个 tail 线程同时消费同一日志。
        thread = self._tail_thread
        if thread is not None and thread is not threading.current_thread():
            try:
                thread.join(timeout=1.0)
            except RuntimeError:
                pass
        self._tail_thread = None

    def restart(self) -> bool:
        """按最新 user_settings.json 重建配置并重启官方 O5 Harness（用于音量热更新）。"""
        self.stop()
        # AX630C VI/IVPS 句柄释放不是瞬时完成，过快重启会让新 feeder 收不到首帧。
        time.sleep(5.0)
        return self.start()
