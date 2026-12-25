#!/bin/bash
# 松果CAM 多媒体驱动开机补加载（摄像头 ISP 修复）
#
# 背景：/etc/rc.local 会调用 /soc/scripts/auto_load_all_drv.sh 加载 AX 系列驱动。
# 该脚本偶发在加载 ax_vpp.ko 时失败：
#     insmod: ERROR: could not insert module /soc/ko/ax_vpp.ko: Invalid module format
# 随后 ax_gdc / ax_proton / ax_mipi_switch / ax_avs 因缺少符号级联失败，
# 结果 /dev/ax_proton、ISP(VIN) 都没有初始化，摄像头表现为：
#     open ax_isp fail: No such file or directory
#     RuntimeError: vi init failed
# 或者直接 SIGSEGV。此时相机完全不可用。
#
# 本脚本在开机后按依赖顺序补加载（已加载的跳过，失败自动重试），
# 由 axdrv-retry.service 在 rc-local 之后、pinea-guide 之前执行，独立于桌面 launcher。
#
# 安装：
#   install -m 755 tools/fix_ax_drivers.sh /usr/local/sbin/axdrv_retry.sh
#   install -m 644 tools/axdrv-retry.service /etc/systemd/system/
#   systemctl daemon-reload && systemctl enable axdrv-retry.service
LOG=/var/log/axdrv_retry.log
MODS="ax_vpp ax_gdc ax_proton ax_mipi_switch ax_avs"

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
loaded() { grep -q "^$1 " /proc/modules; }

log "=== axdrv_retry start ==="
# axdrv-retry.service 已通过 After=rc-local.service 排在 rc.local 后面。
# 再留出短暂时间，避免 rc.local 刚退出但模块引用尚未完成注册时抢占。
sleep 2

for mod in $MODS; do
    if loaded "$mod"; then
        log "$mod already loaded"
        continue
    fi
    ok=0
    for attempt in 1 2 3 4 5 6; do
        insmod "/soc/ko/$mod.ko" >> "$LOG" 2>&1
        if loaded "$mod"; then
            log "$mod insmod OK (attempt $attempt)"
            ok=1
            break
        fi
        log "$mod insmod failed (attempt $attempt)"
        sleep 1
    done
    [ "$ok" -ne 1 ] && log "!!! $mod STILL FAILED"
done

sleep 1
log "loaded: $(grep -oE '^(ax_vpp|ax_gdc|ax_proton|ax_mipi_switch|ax_avs) ' /proc/modules | tr -d ' ' | tr '\n' ' ')"
log "=== axdrv_retry end ==="
