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

from config import BUSY_FILE, SCREEN_H, SCREEN_W  # noqa: E402
from o5_bridge import HarnessBridge  # noqa: E402
from state import StateStore  # noqa: E402
from tool_server import start_tool_server  # noqa: E402
from ui_renderer import (  # noqa: E402
    BTN_EXIT,
    BTN_MODE,
    BTN_PIP,
    BTN_PIP_BOX,
    BTN_SOS,
    BTN_SOS_DISMISS,
    CartoonRenderer,
)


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
    renderer = CartoonRenderer()
    http_server, _ = start_tool_server(store)
    bridge = HarnessBridge(store)

    # 先画出第一帧“唤醒中”的可爱画面，让用户秒见反馈，再拉起 Harness
    first_frame = renderer.render(store.snapshot())
    disp.show(image.from_bytes(SCREEN_W, SCREEN_H, image.Format.FMT_RGB888, first_frame.tobytes()))

    bridge.start()

    last_touch_down = False
    last_tap_ts = 0.0
    frame_interval = 0.10  # 10 FPS 流畅动画，低 CPU/低功耗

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
                else:
                    if _in_box(tx, ty, BTN_EXIT):
                        running = False
                        break
                    elif _in_box(tx, ty, BTN_MODE):
                        store.switch_mode(source="touch")
                    elif _in_box(tx, ty, BTN_PIP) or _in_box(tx, ty, BTN_PIP_BOX):
                        store.toggle_pip()
                    elif _in_box(tx, ty, BTN_SOS):
                        store.trigger_sos("用户手动点开紧急联系卡", "屏幕已展示紧急联系信息", source="touch")
            last_touch_down = bool(pressed)

            # 2. 渲染并显示卡通帧
            pil_img = renderer.render(store.snapshot())
            maix_img = image.from_bytes(SCREEN_W, SCREEN_H, image.Format.FMT_RGB888, pil_img.tobytes())
            disp.show(maix_img)

            dt = time.monotonic() - loop_t0
            if dt < frame_interval:
                time.sleep(frame_interval - dt)
    finally:
        bridge.stop()
        try:
            http_server.shutdown()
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
