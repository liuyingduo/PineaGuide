#!/usr/bin/env python3
"""松果汪自定义摄像头喂流进程（供 O5 Harness 拉起）。

1. 与官方 feeder_camera.py 保持 100% 协议兼容：
   向 stdout 推送 [u32 LE len][RGB888 w*h*3] 给 o5-harness-rs。
2. 同时以 ~12.5 FPS 生成 152x114 迷你 RGB888 缩略图，原子写入 /dev/shm/pinea_guide_pip.rgb，
   供卡通 UI 在屏幕左下角绘制圆角实时画中画（零摄像头冲突、零磁盘写入）。
3. 显式捕获 SIGTERM/SIGINT，保证 O5 重启时一定会执行 cam.close() 释放 AX630C IVPS Grp 0，
   避免主进程持有 Display 时发生内核 VI/IVPS 句柄泄漏（0x800d0115 vi init failed）。
"""
import io
import os
import select
import signal
import struct
import sys
import time
from pathlib import Path

# 必须在 import maix 前接管 fd 1，避免 libmaix native 日志污染二进制帧流
PIPE = os.dup(1)
os.dup2(os.open("/dev/null", os.O_WRONLY), 1)

from maix import camera, image  # noqa: E402
from maix._maix.camera import AeMode  # noqa: E402

running = True


def _request_stop(*_args):
    global running
    running = False


for _sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(_sig, _request_stop)

args = sys.argv[1:]
W, H = 512, 384
if len(args) >= 2 and args[0].isdigit():
    W, H = int(args[0]), int(args[1])
    args = args[2:]

FPS = 15
if "--fps" in args:
    FPS = int(args[args.index("--fps") + 1])
# 6~10 FPS 给 O5 上行已经足够，再高只会和实时音频抢 CPU（每帧 512x384x3 = 576KB 拷贝）。
FPS = max(5, min(FPS, 10))
HMIRROR = "--hmirror" in args
VFLIP = "--vflip" in args

PIP_W, PIP_H = 152, 114
PIP_PATH = "/dev/shm/pinea_guide_pip.rgb"
PIP_TMP = "/dev/shm/pinea_guide_pip.tmp"
INIT_ERROR_PATH = "/dev/shm/pinea_guide_feeder_error.log"
REC_ACTIVE_SHM = "/dev/shm/pinea_guide_rec_active"
# 实景画中画单独保持 ~12.5 FPS（每帧仅 51KB），与 O5 喂流解耦，既丝滑又省 CPU。
PIP_INTERVAL = 0.14


class CameraFrameRecorder:
    """在单线程摄像头喂流子进程内同步记录 512x384 独立摄像头大画面（JPEG 打包 + 单调时钟索引）。"""

    def __init__(self, width: int, height: int) -> None:
        self._w = width
        self._h = height
        self._dir = ""
        self._mjpg = None
        self._idx = None
        self._offset = 0
        self._last_check = 0.0
        self._last_flush = 0.0
        self._buf = io.BytesIO()
        self._pil_image = None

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
        raw_dir = ""
        try:
            lines = Path(REC_ACTIVE_SHM).read_text(encoding="utf-8").splitlines()
            if lines:
                cam_enabled = True
                for ln in lines[1:]:
                    if ln.strip() == "cam=0":
                        cam_enabled = False
                if cam_enabled:
                    raw_dir = lines[0].strip()
        except OSError:
            raw_dir = ""

        if raw_dir == self._dir:
            return
        self.close()
        if not raw_dir:
            return
        try:
            base = Path(raw_dir)
            base.mkdir(parents=True, exist_ok=True)
            mjpg_path = base / "camera.mjpg"
            idx_path = base / "camera.idx"
            self._mjpg = open(mjpg_path, "ab")
            self._idx = open(idx_path, "ab")
            self._offset = mjpg_path.stat().st_size
            self._dir = raw_dir
            self._last_flush = now
        except OSError:
            self.close()

    def maybe_record(self, rgb_bytes: bytes, now: float) -> None:
        self._sync_state(now)
        if self._mjpg is None or self._idx is None:
            return
        try:
            if self._pil_image is None:
                from PIL import Image as _PilImage
                self._pil_image = _PilImage
            pts_ns = time.monotonic_ns()
            pil_im = self._pil_image.frombytes("RGB", (self._w, self._h), rgb_bytes)
            self._buf.seek(0)
            self._buf.truncate(0)
            pil_im.save(self._buf, format="JPEG", quality=78)
            jpg = self._buf.getvalue()
            n = len(jpg)
            self._mjpg.write(jpg)
            self._idx.write(struct.pack("<QII", pts_ns, self._offset, n))
            self._offset += n
            if now - self._last_flush >= 2.0:
                self._mjpg.flush()
                self._idx.flush()
                self._last_flush = now
        except Exception:
            self.close()

cam = None


def _report_fatal(exc: BaseException) -> None:
    message = f"{type(exc).__name__}: {exc}"
    try:
        with open(INIT_ERROR_PATH, "w", encoding="utf-8") as f:
            f.write(message + "\n")
    except OSError:
        pass
    print(f"[guide_camera_feeder] fatal: {message}", file=sys.stderr, flush=True)


def _open_camera():
    last_exc = None
    # O5 重建会话后 AX630C VI 句柄可能需要几秒才释放，给驱动一个完整的重试窗口。
    for attempt in range(5):
        candidate = None
        try:
            candidate = camera.Camera(W, H, image.Format.FMT_RGB888)
            # 硬件采集保持 8 FPS。O5 蓝牙模式默认只消费 5 FPS，继续以更高帧率采集会让 o5-camera
            # 长时间占用约 30% CPU，导致麦克风环形缓冲欠载和“听不到说话”。
            candidate.set_fps(max(FPS, 8))
            candidate.exp_mode(AeMode.Auto)  # set_fps 后必须恢复自动曝光，否则白屏
            if HMIRROR:
                candidate.hmirror(1)
            if VFLIP:
                candidate.vflip(1)
            try:
                os.remove(INIT_ERROR_PATH)
            except OSError:
                pass
            return candidate
        except Exception as exc:
            last_exc = exc
            if candidate is not None:
                try:
                    candidate.close()
                except Exception:
                    pass
            if attempt < 4:
                time.sleep(0.6)
    assert last_exc is not None
    _report_fatal(last_exc)
    raise last_exc


cam = _open_camera()

# 必须在 camera.Camera() 之后再次安装信号处理，防止 libmaix C++ 初始化覆盖 SIGTERM。
for _sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(_sig, _request_stop)

out = os.fdopen(PIPE, "wb", buffering=0)
cam_rec = CameraFrameRecorder(W, H)
o5_interval = 1.0 / float(FPS)
n = 0
t0 = time.time()
last_send = 0.0
last_pip = 0.0

try:
    while running:
        # 父进程退出后立刻优雅收尾，确保释放摄像头
        if os.getppid() == 1:
            break
        img = cam.read(block=False)
        if img is None:
            time.sleep(0.008)
            continue

        now = time.monotonic()
        did_work = False

        # 1. 给 O5 推 512x384 帧（按目标 FPS 节流；先 select 防止父进程停读导致阻塞写死）
        if now - last_send >= o5_interval:
            _, wready, _ = select.select([], [PIPE], [], 0.05)
            if wready and running:
                last_send = now
                data = img.to_bytes()
                out.write(struct.pack("<I", len(data)))
                out.write(data)
                out.flush()
                cam_rec.maybe_record(data, now)
                n += 1
                did_work = True

        # 2. 给屏幕实景小窗写 152x114 缩略图（独立 12.5 FPS，流畅不卡顿）
        if now - last_pip >= PIP_INTERVAL:
            last_pip = now
            did_work = True
            try:
                thumb = img.resize(PIP_W, PIP_H)
                with open(PIP_TMP, "wb") as f:
                    f.write(thumb.to_bytes())
                os.replace(PIP_TMP, PIP_PATH)
                del thumb
            except Exception:
                pass

        del img
        if not did_work:
            time.sleep(0.015)
except (BrokenPipeError, KeyboardInterrupt):
    pass
except Exception as exc:
    # Harness 只记录子进程退出码，保留真实异常便于区分 VI 初始化失败和管道关闭。
    _report_fatal(exc)
    raise
finally:
    cam_rec.close()
    dt = time.time() - t0
    print(
        f"[guide_camera_feeder] {n} frames in {dt:.1f}s ({n / dt if dt > 0 else 0:.1f}fps)",
        file=sys.stderr,
        flush=True,
    )
    try:
        if cam is not None:
            cam.close()
    except Exception:
        pass
    try:
        for p in (PIP_PATH, PIP_TMP):
            if os.path.exists(p):
                os.remove(p)
    except OSError:
        pass
