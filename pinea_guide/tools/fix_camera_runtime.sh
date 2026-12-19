#!/bin/bash
# 松果CAM 摄像头"只能 320x240 / 或直接 vi init failed"修复
#
# 现象与根因（2026-12-19 实测）：
#  1) 运行时库链接错位
#     /maixapp/maixcam_lib.version 记录的是 1.2.5，但
#     /usr/lib/libmaixcam_lib.so 指向了旧库 libmaixcam_lib_bak.so(2026-11-21)。
#     旧库在新内核/固件下只有 320x240 能开，其它分辨率（甚至 160x120）
#     都在 maix::middleware::maixcam2::VI::add_channel 里 SIGSEGV。
#     换成 libmaixcam_lib.so.1.2.5 后 512x384 / 640x480 立刻恢复正常。
#  2) 坑：libmaixcam_lib_bak.so 与 .1.2.5 的 SONAME 相同，只要 _bak 还在
#     /usr/lib 里，执行 ldconfig（装包、开机都会触发）就会把符号链接改回 _bak。
#     因此必须把 _bak 移出 ld 搜索路径。
#
# 用法：bash tools/fix_camera_runtime.sh
set -e

LIBDIR=/usr/lib
TARGET=libmaixcam_lib.so.1.2.5
BACKUP_DIR=/root/maix_lib_backup

echo "== 当前状态 =="
cat /maixapp/maixcam_lib.version 2>/dev/null || true
readlink -f "$LIBDIR/libmaixcam_lib.so" || true

echo "== 把旧库移出 ld 路径（防止 ldconfig 改回）=="
mkdir -p "$BACKUP_DIR"
if [ -f "$LIBDIR/libmaixcam_lib_bak.so" ]; then
    mv -f "$LIBDIR/libmaixcam_lib_bak.so" "$BACKUP_DIR"/
    echo "moved libmaixcam_lib_bak.so -> $BACKUP_DIR"
else
    echo "旧库已不在 ld 路径中"
fi

echo "== 指向 1.2.5 并刷新 ld 缓存 =="
ln -sfn "$TARGET" "$LIBDIR/libmaixcam_lib.so"
ldconfig

echo "== 结果 =="
readlink "$LIBDIR/libmaixcam_lib.so"
ls -la "$LIBDIR"/libmaixcam_lib.so*

echo "== 摄像头自检（512x384）=="
python3 - <<'EOF'
from maix import camera, image
c = camera.Camera(512, 384, image.Format.FMT_RGB888)
c.set_fps(15)
img = c.read(block=True)
print("CAMERA_OK", img.width(), "x", img.height())
c.close()
EOF
