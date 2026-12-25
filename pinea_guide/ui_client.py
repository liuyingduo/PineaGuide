"""主进程使用的 UI 渲染子进程客户端（不导入 PIL / Pillow）。"""
import json
import os
import subprocess
import sys
import time
from typing import Optional

from config import (
    APP_DIR,
    RENDER_FRAME_PATH,
    RENDER_LOG_PATH,
    RENDER_STATE_PATH,
    SCREEN_H,
    SCREEN_W,
)


class RendererClient:
    """管理单线程 Pillow 渲染子进程，并通过 /dev/shm 原子文件交换状态与帧。"""

    MAX_CRASH_RESTARTS = 3

    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self._log_fp = None
        self._last_frame_sig = None
        self._retry_after = 0.0
        self._last_publish = b""
        self._crash_restarts = 0
        self._disabled = False

    def start(self) -> None:
        if self._disabled:
            return
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONFAULTHANDLER"] = "1"
        self._log_fp = open(RENDER_LOG_PATH, "ab", buffering=0)
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-X", "faulthandler", str(APP_DIR / "ui_worker.py")],
            cwd=str(APP_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self._log_fp,
            stderr=subprocess.STDOUT,
        )
        self._last_frame_sig = None
        self._retry_after = 0.0

    def _close_log(self) -> None:
        if self._log_fp is not None:
            try:
                self._log_fp.close()
            except OSError:
                pass
            self._log_fp = None

    def publish(self, snapshot: dict) -> None:
        # state_age 是"距上次状态更新的秒数"，每帧都在变。它不参与绘制，
        # 若把它算进比较，渲染进程会一直以为状态在变、无法进入低功耗静止节拍。
        stable = {k: v for k, v in snapshot.items() if k != "state_age"}
        sig = json.dumps(stable, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
        if sig == self._last_publish:
            return
        self._last_publish = sig
        data = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        tmp = RENDER_STATE_PATH.with_name(RENDER_STATE_PATH.name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, RENDER_STATE_PATH)

    def poll_frame(self) -> Optional[bytes]:
        """有新帧则返回 RGB888 bytes；子进程异常退出时自动拉起并返回 None。"""
        if self.proc is None:
            if time.monotonic() >= self._retry_after:
                try:
                    self.start()
                except OSError as exc:
                    print(f"[ui-client] renderer restart failed: {exc}", file=sys.stderr, flush=True)
                    self._retry_after = time.monotonic() + 1.0
            return None

        rc = self.proc.poll()
        if rc is not None:
            self._crash_restarts += 1
            self.proc = None
            self._close_log()
            if self._crash_restarts >= self.MAX_CRASH_RESTARTS:
                self._disabled = True
                print(
                    f"[ui-client] UI renderer exited {self._crash_restarts} times (last={rc}); disabled",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                print(
                    f"[ui-client] UI renderer exited (code={rc}); retry {self._crash_restarts}/"
                    f"{self.MAX_CRASH_RESTARTS}",
                    file=sys.stderr,
                    flush=True,
                )
                self._retry_after = time.monotonic() + 2.0
            return None

        try:
            st = RENDER_FRAME_PATH.stat()
            sig = (st.st_ino, st.st_mtime_ns, st.st_size)
            if sig == self._last_frame_sig:
                return None
            raw = RENDER_FRAME_PATH.read_bytes()
            if len(raw) != SCREEN_W * SCREEN_H * 3:
                return None
            self._last_frame_sig = sig
            return raw
        except OSError:
            return None

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1)
                except Exception:
                    pass
        self._close_log()
        for path in (
            RENDER_FRAME_PATH,
            RENDER_STATE_PATH,
            RENDER_FRAME_PATH.with_name(RENDER_FRAME_PATH.name + ".tmp"),
            RENDER_STATE_PATH.with_name(RENDER_STATE_PATH.name + ".tmp"),
        ):
            try:
                path.unlink()
            except OSError:
                pass
