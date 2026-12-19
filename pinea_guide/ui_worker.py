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
import json
import os
import signal
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config import (  # noqa: E402
    IDLE_RENDER_INTERVAL,
    RENDER_FRAME_PATH,
    RENDER_INTERVAL,
    RENDER_STATE_PATH,
)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
    os.replace(tmp, path)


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
    snapshot = None
    state_sig = None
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

            now = time.monotonic()
            if state_changed:
                last_change_ts = now
            if now >= next_gc_ts:
                gc.collect()
                next_gc_ts = now + 30.0
            dt = time.monotonic() - t0
            # 有状态变化时快速刷新（响应灵敏）；静止时只按慢节拍维持动画，
            # 这样待机时几乎不占 CPU，把算力留给 O5 的实时音频线程。
            idle = (now - last_change_ts) > 1.5
            interval = IDLE_RENDER_INTERVAL if idle else RENDER_INTERVAL
            if dt < interval:
                time.sleep(interval - dt)
    finally:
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
