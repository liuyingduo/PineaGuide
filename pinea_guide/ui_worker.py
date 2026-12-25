#!/usr/bin/env python3
"""松果汪导盲 — 单线程 Pillow 渲染子进程。

主进程同时运行 O5 日志线程、HTTP 工具服务线程和 Maix 原生线程；在板端
CPython 3.13 + Pillow 12/13 上长时间压测发现，后台 Python 线程与 Pillow 原生绘制
并发会随机触发堆破坏（SIGSEGV / TypeError）。因此把 Pillow 隔离到这个只做渲染的
单线程子进程：

    主进程 --(原子写 JSON 状态文件)--> ui_worker.py --(原子写 RGB 帧)--> 主进程显示
"""
import faulthandler
import gc
import io
import json
import os
import signal
import struct
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config import (  # noqa: E402
    IDLE_RENDER_INTERVAL,
    PIP_RENDER_INTERVAL,
    PIP_SHM_PATH,
    REC_ACTIVE_SHM,
    RENDER_FRAME_PATH,
    RENDER_INTERVAL,
    RENDER_STATE_PATH,
)

# 渲染子进程绑到 CPU1：O5 的实时音频/AEC 线程独占 CPU0，摄像头喂流也在 CPU1，
# 二者互不抢占（AX630C 只有 2 个核）。
try:
    os.sched_setaffinity(0, {1})
except OSError:
    pass


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
    os.replace(tmp, path)


class ScreenFrameRecorder:
    """在单线程渲染子进程内以极低开销旁路记录 640x480 原生屏幕帧（JPEG 打包 + 单调时钟索引）。"""

    def __init__(self) -> None:
        self._dir: str = ""
        self._mjpg = None
        self._idx = None
        self._offset: int = 0
        self._last_check: float = 0.0
        self._last_flush: float = 0.0
        self._buf = io.BytesIO()

    def close(self) -> None:
        for fp in (self._mjpg, self._idx):
            if fp is not None:
                try:
                    fp.flush()
                    fp.close()
                except OSError:
                    pass
        self._mjpg = None
        self._idx = None
        self._dir = ""
        self._offset = 0

    def _sync_state(self, now: float) -> None:
        if now - self._last_check < 0.25:
            return
        self._last_check = now
        try:
            raw_dir = REC_ACTIVE_SHM.read_text(encoding="utf-8").splitlines()[0].strip()
        except (OSError, IndexError):
            raw_dir = ""

        if raw_dir == self._dir:
            return
        self.close()
        if not raw_dir:
            return
        try:
            base = Path(raw_dir)
            base.mkdir(parents=True, exist_ok=True)
            mjpg_path = base / "screen.mjpg"
            idx_path = base / "screen.idx"
            self._mjpg = open(mjpg_path, "ab")
            self._idx = open(idx_path, "ab")
            self._offset = mjpg_path.stat().st_size
            self._dir = raw_dir
            self._last_flush = now
        except OSError:
            self.close()

    def maybe_record(self, pil_img, now: float) -> None:
        self._sync_state(now)
        if self._mjpg is None or self._idx is None:
            return
        try:
            pts_ns = time.monotonic_ns()
            self._buf.seek(0)
            self._buf.truncate(0)
            pil_img.save(self._buf, format="JPEG", quality=82)
            jpg = self._buf.getvalue()
            n = len(jpg)
            self._mjpg.write(jpg)
            self._idx.write(struct.pack("<QII", pts_ns, self._offset, n))
            self._offset += n
            if now - self._last_flush >= 2.0:
                self._mjpg.flush()
                self._idx.flush()
                self._last_flush = now
        except OSError:
            self.close()


def main() -> int:
    faulthandler.enable()
    running = True

    # UI 动画让位于实时音频：把渲染进程压到最低优先级。主界面只是辅助显示，
    # 不能和 O5 的实时音频抢 CPU，否则 AEC 参考采集会滞后
    # （hwref age_avg 单调上升）导致回声消除失效、出现自我打断。
    try:
        os.nice(19)
    except OSError:
        pass

    def _stop(*_args):
        nonlocal running
        running = False

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, _stop)

    # 子进程没有其他 Python 线程；关闭自动循环 GC 作为额外保险，只在帧间手动回收。
    gc.disable()
    from ui_renderer import CartoonRenderer  # noqa: E402

    renderer = CartoonRenderer()
    screen_rec = ScreenFrameRecorder()
    snapshot = None
    state_sig = None
    pip_sig = None
    last_pip_ts = 0.0
    last_change_ts = 0.0
    next_gc_ts = time.monotonic() + 30.0

    try:
        while running:
            # 父进程退出后及时退出，避免再次留下孤立的渲染进程、占用屏幕。
            if os.getppid() == 1:
                break
            t0 = time.monotonic()
            state_changed = False
            try:
                st = RENDER_STATE_PATH.stat()
                new_sig = (st.st_ino, st.st_mtime_ns, st.st_size)
                if new_sig != state_sig:
                    data = json.loads(RENDER_STATE_PATH.read_bytes().decode("utf-8"))
                    if isinstance(data, dict):
                        snapshot = data
                        state_sig = new_sig
                        state_changed = True
            except (OSError, ValueError, UnicodeDecodeError):
                pass

            if snapshot is not None:
                pil_img = renderer.render(snapshot)
                _atomic_write(RENDER_FRAME_PATH, pil_img.tobytes())
                screen_rec.maybe_record(pil_img, time.monotonic())

            now = time.monotonic()
            if state_changed:
                last_change_ts = now
            # 检查实景小窗是否有新帧：开着实景窗且相机在持续出帧时保持流畅刷新，
            # 不能被静止节拍压成 2.2 FPS。
            pip_live = False
            if (
                snapshot is not None
                and snapshot.get("show_pip", True)
                and not snapshot.get("settings_open")
                and not snapshot.get("sos_active")
            ):
                try:
                    pst = PIP_SHM_PATH.stat()
                    new_pip = (pst.st_ino, pst.st_mtime_ns, pst.st_size)
                    if new_pip != pip_sig:
                        pip_sig = new_pip
                        last_pip_ts = now
                    pip_live = (now - last_pip_ts) < 1.5
                except OSError:
                    pip_live = False
            if now >= next_gc_ts:
                gc.collect()
                next_gc_ts = now + 30.0
            dt = time.monotonic() - t0
            if pip_live:
                interval = PIP_RENDER_INTERVAL
            elif (now - last_change_ts) > 1.5:
                interval = IDLE_RENDER_INTERVAL
            else:
                interval = RENDER_INTERVAL
            if dt < interval:
                time.sleep(interval - dt)
    finally:
        screen_rec.close()
        try:
            if RENDER_FRAME_PATH.exists():
                RENDER_FRAME_PATH.unlink()
            tmp = RENDER_FRAME_PATH.with_name(RENDER_FRAME_PATH.name + ".tmp")
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
