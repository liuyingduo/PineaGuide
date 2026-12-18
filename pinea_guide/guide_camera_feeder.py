#!/usr/bin/env python3
"""松果汪自定义摄像头喂流进程（供 O5 Harness 拉起）。

1. 与官方 feeder_camera.py 保持 100% 协议兼容：
   向 stdout 推送 [u32 LE len][RGB888 w*h*3] 给 o5-harness-rs。
2. 同时以 ~7 FPS 生成 152x114 迷你 RGB888 缩略图，原子写入 /dev/shm/pinea_guide_pip.rgb，
   供卡通 UI 在屏幕左下角绘制圆角实时画中画（零摄像头冲突、零磁盘写入）。
"""
import os
import struct
import sys
import time

# 必须在 import maix 前接管 fd 1，避免 libmaix native 日志污染二进制帧流
PIPE = os.dup(1)
os.dup2(os.open("/dev/null", os.O_WRONLY), 1)

from maix import camera, image  # noqa: E402
from maix._maix.camera import AeMode  # noqa: E402

args = sys.argv[1:]
W, H = 512, 384
if len(args) >= 2 and args[0].isdigit():
    W, H = int(args[0]), int(args[1])
    args = args[2:]

FPS = 15
if "--fps" in args:
    FPS = int(args[args.index("--fps") + 1])
HMIRROR = "--hmirror" in args
VFLIP = "--vflip" in args

PIP_W, PIP_H = 152, 114
PIP_PATH = "/dev/shm/pinea_guide_pip.rgb"
PIP_TMP = "/dev/shm/pinea_guide_pip.tmp"
PIP_INTERVAL = 0.14  # ~7 FPS，极低 CPU/内存占用
SCENE_JPEG_PATH = "/dev/shm/pinea_guide_scene.jpg"
SCENE_JPEG_TMP = "/dev/shm/pinea_guide_scene.tmp"
SCENE_JPEG_INTERVAL = 0.45  # 给主动巡检的云端视觉模型使用，约 2 FPS 足够

cam = camera.Camera(W, H, image.Format.FMT_RGB888)
cam.set_fps(FPS)
cam.exp_mode(AeMode.Auto)  # set_fps 后必须恢复自动曝光，否则白屏
if HMIRROR:
    cam.hmirror(1)
if VFLIP:
    cam.vflip(1)

out = os.fdopen(PIPE, "wb", buffering=0)
n = 0
t0 = time.time()
last_pip = 0.0
last_scene_jpeg = 0.0

try:
    while True:
        img = cam.read(block=False)
        if img is None:
            time.sleep(0.005)
            continue

        data = img.to_bytes()
        out.write(struct.pack("<I", len(data)))
        out.write(data)
        out.flush()
        n += 1

        now = time.monotonic()
        if now - last_pip >= PIP_INTERVAL:
            last_pip = now
            try:
                thumb = img.resize(PIP_W, PIP_H)
                with open(PIP_TMP, "wb") as f:
                    f.write(thumb.to_bytes())
                os.replace(PIP_TMP, PIP_PATH)
            except Exception:
                pass

        if now - last_scene_jpeg >= SCENE_JPEG_INTERVAL:
            last_scene_jpeg = now
            try:
                jpeg = img.to_jpeg(72).to_bytes()
                if len(jpeg) > 1000:
                    with open(SCENE_JPEG_TMP, "wb") as f:
                        f.write(jpeg)
                    os.replace(SCENE_JPEG_TMP, SCENE_JPEG_PATH)
            except Exception:
                pass
except (BrokenPipeError, KeyboardInterrupt):
    pass
finally:
    dt = time.time() - t0
    print(
        f"[guide_camera_feeder] {n} frames in {dt:.1f}s ({n / dt if dt > 0 else 0:.1f}fps)",
        file=sys.stderr,
        flush=True,
    )
    try:
        cam.close()
    except Exception:
        pass
    try:
        if os.path.exists(PIP_PATH):
            os.remove(PIP_PATH)
    except OSError:
        pass
    try:
        for p in (SCENE_JPEG_PATH, SCENE_JPEG_TMP):
            if os.path.exists(p):
                os.remove(p)
    except OSError:
        pass
