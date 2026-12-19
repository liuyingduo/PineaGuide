#!/usr/bin/env python3
"""松果汪导盲小助手 (PineaGuide) — 松果CAM 主入口。

符合松果CAM 板端约定：
1. 运行期间将 PID 写入 /maixapp/modelbest/run/busy，退出时删除（避免演示中途触发 OTA）。
2. 不修改 /maixapp/modelbest/ 下的任何文件，只读调用 o5-harness-rs --headless。
3. 退出时彻底释放 Display、o5-harness-rs 与摄像头喂流进程，并拉回桌面 launcher。
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config import (  # noqa: E402
    BTN_EXIT,
    BTN_MODE,
    BTN_PIP,
    BTN_PIP_BOX,
    BTN_SOS,
    BTN_SOS_DISMISS,
    BTN_SETTINGS,
    BTN_SETTINGS_BACK,
    BTN_SETTINGS_BLUETOOTH,
    BTN_SETTINGS_SOUND,
    BTN_BT_DEVICE_ROWS,
    BTN_BT_DISCONNECT,
    BTN_BT_SCAN,
    BTN_VOL_DOWN,
    BTN_VOL_UP,
    BUSY_FILE,
    SCREEN_H,
    SCREEN_W,
    VOLUME_STEP,
)
from o5_bridge import HarnessBridge  # noqa: E402
from bluetooth_manager import BluetoothManager  # noqa: E402
from proactive import SceneWatcher  # noqa: E402
from state import StateStore  # noqa: E402
from tool_server import start_tool_server  # noqa: E402
from ui_client import RendererClient  # noqa: E402


def _in_box(x: int, y: int, box) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _write_busy() -> None:
    try:
        BUSY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = BUSY_FILE.with_name(f"busy.{os.getpid()}")
        tmp.write_text(str(os.getpid()), encoding="utf-8")
        os.replace(tmp, BUSY_FILE)
    except OSError:
        pass


def _release_busy() -> None:
    try:
        if BUSY_FILE.is_file() and BUSY_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            BUSY_FILE.unlink()
    except OSError:
        pass


def _escape_launcher_if_needed() -> bool:
    """若由桌面 launcher.service 启动，脱离其 cgroup 避免 o5-harness-rs 冲突；退出时再拉起桌面。"""
    try:
        cg = Path("/proc/self/cgroup").read_text(encoding="utf-8")
        if "launcher.service" not in cg:
            return False
        Path("/sys/fs/cgroup/cgroup.procs").write_text(str(os.getpid()), encoding="utf-8")
        try:
            os.setsid()
        except OSError:
            pass
        subprocess.run(
            ["pkill", "-9", "-f", "launcher_daemon"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        time.sleep(0.3)
        return True
    except Exception:
        return False


def _restore_launcher() -> None:
    try:
        subprocess.Popen(
            ["systemctl", "start", "launcher.service"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def main() -> int:
    escaped = _escape_launcher_if_needed()
    _write_busy()

    from maix import app, display, image, key, touchscreen  # noqa: E402

    running = True

    def _request_stop(*_):
        nonlocal running
        running = False

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, _request_stop)

    # 实体 Func 键退出监听
    def _on_key(_key_id, state):
        if state == key.State.KEY_PRESSED:
            _request_stop()

    key_dev = None
    try:
        key_dev = key.Key(_on_key)
    except Exception:
        key_dev = None

    disp = display.Display(width=SCREEN_W, height=SCREEN_H)
    ts = touchscreen.TouchScreen()

    store = StateStore()
    bluetooth = BluetoothManager(store)
    bluetooth.start()
    # Pillow 渲染放在独立单线程子进程，避免与日志/HTTP 线程及 Maix 原生线程并发。
    # 主进程只负责状态、工具、Harness 生命周期与显示，不再在本进程调用 Pillow 绘制。
    ui = RendererClient()
    ui.start()
    ui.publish(store.snapshot())
    first_deadline = time.monotonic() + 2.0
    while time.monotonic() < first_deadline and running and not app.need_exit():
        first_raw = ui.poll_frame()
        if first_raw is not None:
            disp.show(image.from_bytes(SCREEN_W, SCREEN_H, image.Format.FMT_RGB888, first_raw))
            break
        time.sleep(0.02)

    http_server, _ = start_tool_server(store)
    bridge = HarnessBridge(store)
    bridge.start()
    watcher = SceneWatcher(store)
    watcher.start()

    last_touch_down = False
    last_tap_ts = 0.0
    # 主进程轮询输入/状态的节拍。触摸仍够灵敏（约 12 次/秒），
    # 但比原来省 CPU，避免和 O5 的音频实时线程抢核。
    loop_interval = 0.08
    applied_volume = store.snapshot()["output_volume"]
    pending_volume = None
    pending_volume_at = 0.0
    applied_bt_mac = store.snapshot().get("bt_connected_mac", "")
    pending_bt_mac = None
    pending_bt_at = 0.0

    try:
        while running and not app.need_exit():
            loop_t0 = time.monotonic()

            # 1. 读取触摸事件（边沿触发 + 0.25s 防抖）
            try:
                tx, ty, pressed = ts.read()
            except Exception:
                tx, ty, pressed = 0, 0, False

            if pressed and not last_touch_down and (loop_t0 - last_tap_ts) > 0.25:
                last_tap_ts = loop_t0
                snap_now = store.snapshot()
                if snap_now["sos_active"]:
                    if _in_box(tx, ty, BTN_SOS_DISMISS) or ty > 350:
                        store.dismiss_sos()
                elif snap_now["settings_open"]:
                    if _in_box(tx, ty, BTN_SETTINGS_BACK):
                        store.set_settings_open(False)
                    elif _in_box(tx, ty, BTN_SETTINGS_SOUND):
                        store.set_settings_tab("sound")
                    elif _in_box(tx, ty, BTN_SETTINGS_BLUETOOTH):
                        if snap_now["settings_tab"] != "bluetooth":
                            store.set_settings_tab("bluetooth")
                    elif snap_now["settings_tab"] == "sound":
                        if _in_box(tx, ty, BTN_VOL_DOWN):
                            store.adjust_volume(-VOLUME_STEP, source="touch")
                        elif _in_box(tx, ty, BTN_VOL_UP):
                            store.adjust_volume(VOLUME_STEP, source="touch")
                    else:
                        if _in_box(tx, ty, BTN_BT_SCAN):
                            if snap_now["bt_ready"] and not snap_now["bt_busy"]:
                                bluetooth.request_scan()
                        elif _in_box(tx, ty, BTN_BT_DISCONNECT):
                            if snap_now["bt_connected_mac"] and not snap_now["bt_busy"]:
                                bluetooth.request_disconnect()
                        elif not snap_now["bt_busy"]:
                            for i, box in enumerate(BTN_BT_DEVICE_ROWS):
                                if i < len(snap_now["bt_devices"]) and _in_box(tx, ty, box):
                                    bluetooth.request_connect(snap_now["bt_devices"][i]["mac"])
                                    break
                else:
                    if _in_box(tx, ty, BTN_EXIT):
                        running = False
                        break
                    elif _in_box(tx, ty, BTN_SETTINGS):
                        store.set_settings_tab("sound")
                        store.set_settings_open(True)
                    elif _in_box(tx, ty, BTN_MODE):
                        store.switch_mode(source="touch")
                    elif _in_box(tx, ty, BTN_PIP) or _in_box(tx, ty, BTN_PIP_BOX):
                        store.toggle_pip()
                    elif _in_box(tx, ty, BTN_SOS):
                        store.trigger_sos("用户手动点开紧急联系卡", "屏幕已展示紧急联系信息", source="touch")
            last_touch_down = bool(pressed)

            # 2. 发布最新状态给 UI 子进程，有新帧就显示（子进程异常退出会自动拉起）
            snap = store.snapshot()
            desired_volume = snap["output_volume"]
            if desired_volume != applied_volume:
                if desired_volume != pending_volume:
                    pending_volume = desired_volume
                    pending_volume_at = loop_t0
            else:
                pending_volume = None

            # 连点调节时防抖：停止点按 0.8 秒后重启一次 O5，让 outputVolume 生效。
            if pending_volume is not None and (loop_t0 - pending_volume_at) >= 0.8:
                try:
                    store.set_connection("connecting", "正在应用新音量...")
                    ui.publish(store.snapshot())
                    bridge.restart()
                    applied_volume = pending_volume
                except Exception as exc:
                    print(f"[pinea] volume apply failed: {exc}", file=sys.stderr, flush=True)
                pending_volume = None
                snap = store.snapshot()

            # 蓝牙耳机连接/断开时重启 O5：O5 只在启动时打开一次播放设备，
            # 不重启的话声音不会在耳机和扬声器之间切换。
            bt_now = snap.get("bt_connected_mac", "")
            if bt_now != applied_bt_mac:
                if bt_now != pending_bt_mac:
                    pending_bt_mac = bt_now
                    pending_bt_at = loop_t0
                elif (loop_t0 - pending_bt_at) >= 1.5:
                    try:
                        store.set_connection("connecting", "正在切换音频输出...")
                        ui.publish(store.snapshot())
                        bridge.restart()
                        applied_bt_mac = pending_bt_mac
                    except Exception as exc:
                        print(f"[pinea] audio route apply failed: {exc}", file=sys.stderr, flush=True)
                    pending_bt_mac = None
                    snap = store.snapshot()
            else:
                pending_bt_mac = None

            ui.publish(snap)
            raw_frame = ui.poll_frame()
            if raw_frame is not None:
                maix_img = image.from_bytes(SCREEN_W, SCREEN_H, image.Format.FMT_RGB888, raw_frame)
                disp.show(maix_img)

            dt = time.monotonic() - loop_t0
            if dt < loop_interval:
                time.sleep(loop_interval - dt)
    finally:
        try:
            watcher.stop()
            watcher.join(timeout=2.0)
        except Exception:
            pass
        try:
            bluetooth.stop()
            bluetooth.join(timeout=1.5)
        except Exception:
            pass
        bridge.stop()
        try:
            http_server.shutdown()
        except Exception:
            pass
        try:
            ui.stop()
        except Exception:
            pass
        try:
            disp.close()
        except Exception:
            pass
        if key_dev is not None:
            try:
                del key_dev
            except Exception:
                pass
        _release_busy()
        if escaped:
            time.sleep(0.3)
            _restore_launcher()

    return 0


if __name__ == "__main__":
    sys.exit(main())
