"""松果汪设置页的蓝牙耳机管理（后台线程，操作 BlueZ 5.64 的 bluetoothctl）。

只做配对/连接/断开，不阻塞主界面。配对采用 NoInputNoOutput 代理，适合常见的
无密码（Just Works）蓝牙耳机；配对成功后 trust + connect，并把结果同步到 StateStore。
"""
from __future__ import annotations

import glob
import os
import queue
import re
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path

from config import APP_DIR

BT_LOG_PATH = APP_DIR / "bluetooth.log"
# 空闲时核对一次真实连接状态的间隔（耳机自己断开后界面要及时跟着变）
POLL_INTERVAL = 5.0
ASOUND_CONF = Path("/etc/asound.conf")
BT_SINK_PATH = Path("/dev/shm/pinea_guide_bt_sink")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
DEVICE_RE = re.compile(r"^Device\s+([0-9A-Fa-f:]{17})\s*(.*)$")
# A2DP PCM 是真正可播放的连接标志。BlueZ Connected 只代表 ACL 链路存在。
A2DP_PCM_RE = re.compile(r"DEV=([0-9A-Fa-f:]{17}),PROFILE=a2dp(?:[,\s]|$)", re.I)


def _clean(text: str) -> str:
    text = ANSI_RE.sub("", text or "").replace("\r", "\n").replace("\x00", "")
    return text


def _log(msg: str) -> None:
    try:
        with BT_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except OSError:
        pass


class BluetoothManager(threading.Thread):
    def __init__(self, store) -> None:
        super().__init__(daemon=True, name="pinea-bluetooth")
        self.store = store
        self._stop_evt = threading.Event()
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._devices: list[dict] = []
        self._connected_mac = ""
        self.initialized = threading.Event()

    # ---- 被主线程调用 ----
    def request_scan(self) -> None:
        self._queue.put(("scan", None))

    def request_connect(self, mac: str) -> None:
        self._queue.put(("connect", mac))

    def request_disconnect(self) -> None:
        self._queue.put(("disconnect", None))

    def stop(self) -> None:
        self._stop_evt.set()
        self._queue.put(("stop", None))

    # ---- 工具函数 ----
    @staticmethod
    def _run(args: list[str], timeout: float = 8.0):
        try:
            return subprocess.run(
                ["bluetoothctl", *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            return subprocess.CompletedProcess(
                ["bluetoothctl", *args], 124,
                _clean(exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")),
                "",
            )
        except OSError as exc:
            return subprocess.CompletedProcess(["bluetoothctl", *args], 127, "", str(exc))

    @staticmethod
    def _field(text: str, name: str) -> str:
        m = re.search(r"^\s*" + re.escape(name) + r":\s*(.*?)\s*$", text, re.M)
        return m.group(1).strip() if m else ""

    def _info(self, mac: str) -> dict:
        out = _clean(self._run(["info", mac], timeout=4).stdout)
        name = self._field(out, "Name") or self._field(out, "Alias") or mac
        alias = self._field(out, "Alias")
        if name.upper().replace(":", "-") == mac.upper().replace(":", "-") and alias:
            name = alias
        paired = self._field(out, "Paired").lower() == "yes"
        connected = self._field(out, "Connected").lower() == "yes"
        icon = self._field(out, "Icon").lower()
        cls = self._field(out, "Class")
        audio_hint = icon.startswith("audio") or "headphone" in icon or "headset" in icon
        try:
            cv = int(cls, 16)
            # Bluetooth Class of Device: Audio/Video major class 0x0400；Audio service bit 0x200000
            major = (cv >> 8) & 0x1F
            audio_hint = audio_hint or major == 4 or bool(cv & 0x200000)
        except ValueError:
            pass
        rssi = -999
        m = re.search(r"RSSI:\s*(-?\d+)", out)
        if m:
            rssi = int(m.group(1))
        return {
            "mac": mac, "name": name[:30], "paired": paired, "connected": connected,
            "audio_hint": bool(audio_hint), "rssi": rssi,
        }

    def _collect_devices(self) -> list[dict]:
        """列出已配对/已连接或带名称的候选设备，音频类优先，最多显示 4 个。"""
        dev_out = _clean(self._run(["devices"], timeout=5).stdout)
        paired_out = _clean(self._run(["paired-devices"], timeout=5).stdout)
        paired_macs = {m.group(1).upper() for m in map(DEVICE_RE.match, paired_out.splitlines()) if m}
        raw = []
        for line in dev_out.splitlines():
            m = DEVICE_RE.match(line.strip())
            if not m:
                continue
            mac, nm = m.group(1).upper(), m.group(2).strip()
            mac_like = nm.upper().replace(":", "-") == mac.replace(":", "-") or not nm
            # 未命名、未配对的随机 BLE 地址通常是信标/遥控器，不作为耳机候选。
            if mac.upper() not in paired_macs and mac_like:
                continue
            raw.append((mac, nm))
        items = []
        for mac, nm in raw[:24]:
            info = self._info(mac)
            if info["name"] == mac or not info["name"]:
                info["name"] = nm or mac
            if not (info["paired"] or info["connected"] or info["audio_hint"] or nm):
                continue
            items.append(info)
        items.sort(key=lambda d: (1 if d["connected"] else 0, 1 if d["paired"] else 0,
                                  1 if d["audio_hint"] else 0, d["rssi"]), reverse=True)
        return items[:4]

    def _publish(self, devices: list[dict], message: str, busy: str = "") -> None:
        self._devices = [dict(d) for d in devices]
        self._connected_mac = next((d["mac"] for d in devices if d["connected"]), "")
        # BlueZ 的 Connected 只代表 ACL 链路存在。只有 BlueALSA 已经列出
        # A2DP PCM 时才允许 O5 打开蓝牙播放设备，避免失败后静默回退外放。
        a2dp_info = self._connected_audio_info()
        route_mac = self._connected_mac if self._connected_mac in a2dp_info else ""
        if self._connected_mac and not route_mac:
            _log("audio_route_wait_a2dp " + self._connected_mac)
        self._apply_audio_route(route_mac)
        self.store.update_bluetooth(
            busy=busy, message=message, devices=self._devices,
            connected_mac=self._connected_mac, audio_mac=route_mac, target_mac="",
        )

    def _apply_audio_route(self, mac: str) -> None:
        """按真实连接状态生成 ALSA 蓝牙路由，供 O5 通过 LD_PRELOAD 改道使用。"""
        try:
            if mac:
                # 必须显式指定 slave.channels 2 让 plug 把 O5 的单声道上混为立体声再送给 BlueALSA：
                # 否则 BlueALSA 4.3.1 收到 1 声道打开请求后会动态把 A2DP 降级为 SBC Mono，
                # 导致 TWS 耳机左右耳交替断音且引发高频采集断裂。采样率保持自动协商（兼容 44.1k/48k）。
                body = (
                    "# 松果汪自动生成：把 O5 单声道上混到立体声并自动适配蓝牙 A2DP 采样率\n"
                    "pcm.pinea_bt {\n"
                    "    type plug\n"
                    "    slave {\n"
                    '        pcm "bluealsa:SRV=org.bluealsa,DEV=%s,PROFILE=a2dp"\n'
                    "        channels 2\n"
                    "    }\n"
                    "}\n" % mac
                )
                if not ASOUND_CONF.exists() or ASOUND_CONF.read_text(errors="ignore") != body:
                    ASOUND_CONF.write_text(body)
                    _log("audio_route_written mac=" + mac)
                BT_SINK_PATH.write_text("pinea_bt\n")
            else:
                if BT_SINK_PATH.exists():
                    BT_SINK_PATH.unlink()
                    _log("audio_route_cleared")
        except OSError as exc:
            _log("audio_route_failed %s: %s" % (type(exc).__name__, exc))

    # ---- 具体动作（都在蓝牙线程中执行）----
    def _initialize(self) -> None:
        if shutil.which("bluetoothctl") is None:
            self.store.update_bluetooth(ready=False, busy="", message="未找到蓝牙管理程序", devices=[])
            return
        out = _clean(self._run(["show"], timeout=6).stdout)
        if "Controller" not in out:
            self.store.update_bluetooth(ready=False, busy="", message="未检测到蓝牙适配器", devices=[])
            _log("init_no_controller " + out[-300:])
            return
        if "Powered: yes" not in out:
            self._run(["power", "on"], timeout=6)
            time.sleep(0.4)
        self.store.update_bluetooth(ready=True, message="蓝牙已开启，点「扫描设备」查找耳机")
        devices = self._collect_devices()
        conn = next((d for d in devices if d["connected"]), None)
        if conn:
            self._publish(devices, "已连接：" + conn["name"])
        elif devices:
            self._publish(devices, "点设备名称进行连接")

    def _scan(self) -> None:
        self.store.update_bluetooth(busy="scanning", message="正在搜索蓝牙耳机…", target_mac="")
        _log("scan_start")
        # 板载 AICWF 组合芯片的内核蓝牙驱动在 LE 后台扫描(status background scan)
        # 更新时存在 use-after-free（__hci_update_background_scan -> kfree），一旦命中
        # 就 kernel panic 整机重启。这里尽量缩短发现窗口，并在结束后显式关闭扫描。
        out = _clean(self._run(["--timeout", "4", "scan", "on"], timeout=8).stdout)
        self._run(["scan", "off"], timeout=4)
        seen = len(re.findall(r"Device\s+[0-9A-Fa-f:]{17}", out))
        devices = self._collect_devices()
        conn = next((d for d in devices if d["connected"]), None)
        if conn:
            msg = "已连接：" + conn["name"]
        elif devices:
            msg = f"发现 {len(devices)} 台候选设备，点设备名称连接"
        else:
            msg = "未发现耳机，请让耳机进入配对模式后重试"
        _log(f"scan_done seen={seen} candidates={[(d['mac'],d['name'],d['paired'],d['audio_hint']) for d in devices]}")
        self._publish(devices, msg)

    def _connect(self, mac: str) -> None:
        mac = mac.upper()
        dev = next((d for d in self._devices if d["mac"] == mac), None)
        name = dev["name"] if dev else mac
        _log(f"connect_start {mac} {name}")
        self.store.update_bluetooth(busy="connecting", target_mac=mac, message=f"正在连接 {name[:14]}…")
        self._run(["power", "on"], timeout=5)
        info = self._info(mac)
        pair_proc = None
        if not info["paired"]:
            self.store.update_bluetooth(message=f"正在配对 {name[:14]}…")
            pair_proc, pair_log, paired = self._pair_and_watch(mac)
            _log("pair_watch paired=%s output=%s" % (
                paired, _clean(pair_log.decode("utf-8", "replace"))[-1800:].replace("\n", " | ")))
            if not paired:
                if pair_proc is not None and pair_proc.poll() is None:
                    pair_proc.terminate()
                self._publish(self._collect_devices(), "配对失败，请让耳机重新进入配对模式后重试")
                _log("connect_abort_not_paired")
                return
            # 关键：小蓝牙耳机配对成功后数秒就会掉线；必须趁它还连着立刻 trust。
            # 之前等 bluetoothctl --timeout 30 整个退出才去 trust，早已错过窗口。
            self._log_pair_snapshot("just_paired", mac)
            tr = self._run(["trust", mac], timeout=5)
            _log("trust_immediate " + _clean(tr.stdout)[-240:].replace("\n", " | "))
        else:
            tr = self._run(["trust", mac], timeout=5)
            _log("trust_existing " + _clean(tr.stdout)[-240:].replace("\n", " | "))

        info = self._info(mac)
        if not info["connected"]:
            conn = self._run(["connect", mac], timeout=10)
            _log("connect_result " + _clean(conn.stdout)[-500:].replace("\n", " | "))

        # 保持配对进程的 agent 存活，同时观察 8 秒，确认绑定真的保存而不是一闪而过。
        self.store.update_bluetooth(message=f"已配对，正在确认连接…")
        stable_ticks = 0
        last = None
        for _ in range(24):
            time.sleep(0.35)
            if pair_proc is not None and pair_proc.poll() is not None:
                pair_proc = None
            info = self._info(mac)
            snap = (info["paired"], info["connected"])
            if snap != last:
                _log("postpair_state paired=%s connected=%s" % snap)
                last = snap
            if not info["paired"]:
                break
            if info["connected"]:
                stable_ticks += 1
        _log("postpair_monitor stable_ticks=%d final=%s" % (stable_ticks, last))

        if pair_proc is not None and pair_proc.poll() is None:
            pair_proc.terminate()
            try:
                pair_proc.wait(timeout=2)
            except Exception:
                pair_proc.kill()
        time.sleep(0.3)
        info = self._info(mac)
        _log("postpair_after_agent_exit paired=%s connected=%s" % (info["paired"], info["connected"]))
        _log("bond_files " + " | ".join(glob.glob("/var/lib/bluetooth/*/%s/*" % mac)))
        devices = self._collect_devices()
        if info["paired"] and info["connected"] and stable_ticks >= 4:
            self._publish(devices, "已连接：" + name[:18])
            _log("connected " + mac)
        elif info["paired"]:
            self._publish(devices, "已配对，但连接不稳，请点设备重试")
            _log("connect_unstable " + mac)
        else:
            self._publish(devices, "配对后被耳机断开，请重试")
            _log("connect_failed_not_paired_after_monitor " + mac)

    def _log_pair_snapshot(self, tag: str, mac: str) -> None:
        info = self._info(mac)
        _log("%s paired=%s connected=%s" % (tag, info["paired"], info["connected"]))

    @staticmethod
    def _drain_proc_output(proc, raw: bytes) -> bytes:
        try:
            r, _, _ = select.select([proc.stdout], [], [], 0)
            if r:
                chunk = os.read(proc.stdout.fileno(), 8192)
                if chunk:
                    raw += chunk
        except (OSError, ValueError, TypeError):
            pass
        return raw

    def _pair_and_watch(self, mac: str):
        """边配对边读 bluetoothctl 输出；一出现成功就立刻返回，不再等 30 秒超时。

        返回 (Popen|None, 原始输出 bytes, 是否配对成功)。成功时 Popen 仍存活，
        它的 NoInputNoOutput agent 需要保留到 trust/connect 完成。
        """
        args = ["bluetoothctl", "--agent", "NoInputNoOutput", "--timeout", "24", "pair", mac]
        try:
            proc = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            return None, (str(exc).encode()), False
        raw = b""
        paired = False
        started = time.monotonic()
        try:
            while time.monotonic() - started < 30.0:
                # select 不消费 Python 缓冲层，直接 os.read pipe 的原始字节。
                r, _, _ = select.select([proc.stdout], [], [], 0.2)
                if r:
                    chunk = os.read(proc.stdout.fileno(), 8192)
                    if chunk:
                        raw += chunk
                text = _clean(raw.decode("utf-8", "replace"))
                if "Pairing successful" in text or re.search(r"Paired:\s*yes", text):
                    paired = True
                    break
                if proc.poll() is not None:
                    try:
                        raw += proc.stdout.read() or b""
                    except Exception:
                        pass
                    text = _clean(raw.decode("utf-8", "replace"))
                    paired = "Pairing successful" in text or bool(re.search(r"Paired:\s*yes", text))
                    break
        finally:
            pass
        return proc, raw, paired

    def _poll_connection(self) -> None:
        """用 BlueALSA 的 PCM 列表核对"真正可用"的蓝牙音频连接。

        BlueZ 的 Connected 可能因为 SCO/A2DP 半死而残留，BlueALSA 只有设备真的
        协商出音频通路时才会列出对应 DEV，更接近用户听到的"连没连上"。
        """
        a2dp_info = self._connected_audio_info()
        conn_now = set(a2dp_info.keys())
        conn_prev = {d["mac"] for d in self._devices if d.get("connected")}
        if conn_now == conn_prev:
            # 连接状态没有变化时也要修复一次丢失的路由标记，避免 O5 重启后
            # 蓝牙仍在工作但没有重新写入 pinea_bt。
            if self._connected_mac and self._connected_mac in conn_now:
                if not BT_SINK_PATH.exists():
                    self._apply_audio_route(self._connected_mac)
                if self.store.snapshot().get("bt_audio_mac", "") != self._connected_mac:
                    self.store.update_bluetooth(audio_mac=self._connected_mac)
            return
        devices = self._collect_devices()
        for d in devices:
            d["connected"] = d["mac"] in conn_now
        conn = next((d for d in devices if d["connected"]), None)
        if conn is not None:
            self._publish(devices, "已连接：" + conn["name"])
        elif devices:
            self._publish(devices, "耳机已断开，点设备可重连")
        else:
            self._publish([], "未发现设备，点「扫描设备」重新搜索")
        _log("poll_conn prev=%s now=%s" % (sorted(conn_prev), sorted(conn_now)))

    @staticmethod
    def _connected_audio_info() -> dict:
        """返回 {MAC: channels}，channels 为 1 或 2（解析不到时为 0）。"""
        try:
            out = subprocess.run(
                ["bluealsa-aplay", "-L"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, timeout=4,
            ).stdout or ""
        except (OSError, subprocess.SubprocessError):
            return {}
        info: dict[str, int] = {}
        cur_mac = ""
        for line in out.splitlines():
            m = A2DP_PCM_RE.search(line)
            if m:
                cur_mac = m.group(1).upper()
                info.setdefault(cur_mac, 0)
                continue
            if cur_mac:
                cm = re.search(r"(\d+)\s+channel", line, re.I)
                if cm:
                    info[cur_mac] = int(cm.group(1))
                    cur_mac = ""
        return info

    def _disconnect(self) -> None:
        mac = self._connected_mac
        if not mac:
            self._publish(self._devices, "当前没有已连接的蓝牙耳机")
            return
        self.store.update_bluetooth(busy="disconnecting", message="正在断开蓝牙…", target_mac=mac)
        _log("disconnect_start " + mac)
        self._run(["disconnect", mac], timeout=15)
        devices = self._collect_devices()
        still = next((d for d in devices if d["connected"]), None)
        if still:
            self._publish(devices, "断开失败，请重试")
        else:
            self._publish(devices, "蓝牙连接已断开")

    def run(self) -> None:
        try:
            self._initialize()
        except Exception as exc:
            _log(f"init_failed {type(exc).__name__}: {exc}")
            self.store.update_bluetooth(ready=False, busy="", message="蓝牙初始化失败")
        finally:
            self.initialized.set()
        next_poll = time.monotonic() + POLL_INTERVAL
        while not self._stop_evt.is_set():
            try:
                action, arg = self._queue.get(timeout=0.5)
            except queue.Empty:
                action, arg = None, None
            # 空闲时定期核对真实连接状态：耳机自己超时断开/关机时，
            # 界面必须跟着变回"未连接"，否则会一直显示"已连接"。
            if (action is None and time.monotonic() >= next_poll):
                next_poll = time.monotonic() + POLL_INTERVAL
                try:
                    if not self.store.snapshot().get("bt_busy"):
                        self._poll_connection()
                except Exception as exc:
                    _log(f"poll_failed {type(exc).__name__}: {exc}")
                continue
            if action is None:
                continue
            if action == "stop":
                break
            try:
                if action == "scan":
                    self._scan()
                elif action == "connect" and arg:
                    self._connect(arg)
                elif action == "disconnect":
                    self._disconnect()
            except Exception as exc:
                _log(f"action_failed {action} {type(exc).__name__}: {exc}")
                try:
                    self.store.update_bluetooth(busy="", message="蓝牙操作出错，请重试")
                except Exception:
                    pass
