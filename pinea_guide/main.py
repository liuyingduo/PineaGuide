#!/usr/bin/env python3
"""松果汪导盲小助手 (PineaGuide) — 松果CAM 主入口。

符合松果CAM 板端约定：
1. 运行期间将 PID 写入 /maixapp/modelbest/run/busy，退出时删除（避免演示中途触发 OTA）。
2. 不修改 /maixapp/modelbest/ 下的任何文件，只读调用 o5-harness-rs --headless。
3. 由系统 launcher 从应用图标启动时先脱离 launcher.service cgroup，避免 o5-harness-rs 清理 launcher_daemon 时误杀主进程；退出时释放全部句柄并拉回桌面 launcher。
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
    BTN_SETTINGS_RECORD,
    BTN_SETTINGS_SOUND,
    BTN_REC_AUTO_TOGGLE,
    BTN_REC_MANUAL_TOGGLE,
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
from recorder import RecordingManager  # noqa: E402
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
    """若由桌面 launcher_daemon / launcher.service 启动，先脱离其 cgroup 并结束 launcher_daemon，
    避免后续 o5-harness-rs 清理 launcher_daemon 时被连带终止；退出时再拉回桌面。"""
    try:
        in_launcher_cg = False
        try:
            cg = Path("/proc/self/cgroup").read_text(encoding="utf-8")
            in_launcher_cg = "launcher.service" in cg
        except OSError:
            pass
        ppid_comm = ""
        try:
            ppid_comm = Path(f"/proc/{os.getppid()}/comm").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        if not in_launcher_cg and "launcher" not in ppid_comm:
            return False
        if in_launcher_cg:
            try:
                Path("/sys/fs/cgroup/cgroup.procs").write_text(str(os.getpid()), encoding="utf-8")
            except OSError:
                pass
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
        res = subprocess.run(
            ["systemctl", "start", "launcher.service"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
        )
        if res.returncode == 0:
            return
    except Exception:
        pass
    # dbus/systemd 繁忙或超时时直接兜底拉起 launcher_daemon，保证退出绝不黑屏
    try:
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = "/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib"
        subprocess.Popen(
            ["/maixapp/apps/launcher/launcher_daemon"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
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
    recorder = RecordingManager(store)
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

    http_server, _ = start_tool_server(store, recorder)
    # 蓝牙管理器是异步初始化的。必须等它完成首次 A2DP 检查和路由文件写入后
    # 再启动 O5，否则 O5 会按外放路径生成音频配置，随后把蓝牙播报误判成插话。
    bluetooth.initialized.wait(timeout=3.0)
    bridge = HarnessBridge(store)
    bridge.start()
    auto_rec_pending = bool(store.snapshot().get("auto_record", False))

    last_touch_down = False
    last_tap_ts = 0.0
    # 主进程轮询输入/帧的节拍：20 Hz 轻轮询（仅在有新帧时才调用 disp.show），
    # 配合实景 12.5 FPS 渲染消除帧间隔抖动，同时 CPU 占用仍极低。
    loop_interval = 0.05
    applied_volume = store.snapshot()["output_volume"]
    pending_volume = None
    pending_volume_at = 0.0
    applied_bt_mac = store.snapshot().get("bt_audio_mac", "")
    pending_bt_mac = None
    pending_bt_at = 0.0
    # 只保留一个 O5 进程看门狗。外层 launcher 或手动 systemd 单元负责主进程生命周期，
    # 这里仅处理 O5 会话进程意外退出且主进程仍存活的情况。
    o5_last_restart = 0.0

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
                    elif _in_box(tx, ty, BTN_SETTINGS_RECORD):
                        if snap_now["settings_tab"] != "record":
                            store.set_settings_tab("record")
                            recorder.refresh_status(force=True)
                    elif snap_now["settings_tab"] == "sound":
                        if _in_box(tx, ty, BTN_VOL_DOWN):
                            store.adjust_volume(-VOLUME_STEP, source="touch")
                        elif _in_box(tx, ty, BTN_VOL_UP):
                            store.adjust_volume(VOLUME_STEP, source="touch")
                    elif snap_now["settings_tab"] == "record":
                        if _in_box(tx, ty, BTN_REC_AUTO_TOGGLE):
                            store.set_auto_record(not snap_now.get("auto_record", False), source="touch")
                        elif _in_box(tx, ty, BTN_REC_MANUAL_TOGGLE):
                            if recorder.is_recording:
                                recorder.stop_recording(detach_mux=False)
                            else:
                                recorder.start_recording(source="touch")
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

            # 2. 若启用了“启动自动录屏”，等 O5 会话连上就绪后立即自动开录：
            #    避免在冷启动阶段与摄像头首帧/O5 建连抢 CPU 和磁盘 I/O，同时跳过开头的等待画面。
            snap = store.snapshot()
            if auto_rec_pending and snap.get("connection") == "ready":
                auto_rec_pending = False
                if snap.get("auto_record") and not recorder.is_recording:
                    recorder.start_recording(source="auto")
            recorder.refresh_status()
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

            # 蓝牙耳机 A2DP 路由就绪/断开时重启 O5：O5 只在启动时打开一次播放设备，
            # 且需要按蓝牙/外放切换 echoCancel；监控 bt_audio_mac 可避免 A2DP 尚未就绪就提前重启。
            bt_now = snap.get("bt_audio_mac", "")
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

            # O5 进程意外退出（TLS BadRecordMac、驱动异常、OOM 等）或音频 helper
            # 死亡时自动拉起。冷却 10 秒，避免崩溃循环。
            if (loop_t0 - o5_last_restart) > 10.0:
                if bridge.needs_restart():
                    o5_last_restart = loop_t0
                    try:
                        store.set_connection("connecting", "语音引擎异常退出，正在重启...")
                        ui.publish(store.snapshot())
                        bridge.restart()
                    except Exception as exc:
                        print(f"[pinea] o5 auto-restart failed: {exc}", file=sys.stderr, flush=True)
                    snap = store.snapshot()

            ui.publish(snap)
            raw_frame = ui.poll_frame()
            if raw_frame is not None:
                maix_img = image.from_bytes(SCREEN_W, SCREEN_H, image.Format.FMT_RGB888, raw_frame)
                disp.show(maix_img)

            dt = time.monotonic() - loop_t0
            if dt < loop_interval:
                time.sleep(loop_interval - dt)
    finally:
        # 退出前若正在录屏，先通知各子进程排空最后缓冲并拉起脱离主进程的后台 MP4 合成，
        # 这样按退出后秒回桌面，后台仍自动把刚才的屏幕+摄像头+双轨声音保存成 MP4。
        try:
            if recorder.is_recording:
                recorder.stop_recording(detach_mux=True)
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
            time.sleep(0.5)
            _restore_launcher()

    return 0


if __name__ == "__main__":
    sys.exit(main())
