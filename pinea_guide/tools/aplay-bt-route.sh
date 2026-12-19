#!/bin/bash
# 松果汪：把原本发往板载扬声器(plughw:0,1)的播放，自动重定向到已连接的蓝牙耳机(A2DP)。
#
# 背景：O5 Harness(o5-harness-rs) 内部硬编码
#     aplay -q -D plughw:0,1 -r -f S16_LE -c1
# 配置里没有"输出设备"选项，所以只能在 aplay 这一层做拦截。
# /usr/local/bin 在 PATH 中优先于 /usr/bin，故本脚本会覆盖系统的 aplay。
#
# 行为：
#   1. 有蓝牙 A2DP 连接 → 把 -D plughw:0,1 换成 bluealsa 的 A2DP PCM
#   2. 没有蓝牙 / 蓝牙播放失败 → 原样回退到板载扬声器
#   3. 其它 aplay 用法（其它 -D 设备、仅列设备等）完全透传
#
# 注意：声音走耳机后，板载扬声器不再出声，AEC 的硬件参考自然是静音，
# 但同时房间里也不再有回声被麦克风收进去，因此不会触发"自我打断"。
REAL_APLAY=/usr/bin/aplay
LOG=/var/log/aplay-route.log

log() { echo "$(date '+%F %T') $*" >> "$LOG" 2>/dev/null; }

bt_dev=""
mac=$(bluealsa-aplay -L 2>/dev/null \
      | grep -oE 'DEV=[0-9A-Fa-f:]{17},PROFILE=a2dp' \
      | head -n 1 | sed 's/^DEV=//; s/,.*$//')
if [ -n "$mac" ]; then
    bt_dev="bluealsa:SRV=org.bluealsa,DEV=$mac,PROFILE=a2dp"
fi

args=("$@")
out=()
used_bt=0
i=0
n=${#args[@]}
while [ "$i" -lt "$n" ]; do
    a="${args[$i]}"
    if [ "$a" = "-D" ] && [ $((i + 1)) -lt "$n" ]; then
        d="${args[$((i + 1))]}"
        case "$d" in
            plughw:0,1|plughw:CARD=Audio\,DEV=1)
                if [ -n "$bt_dev" ]; then
                    out+=("-D" "$bt_dev")
                    used_bt=1
                    i=$((i + 2))
                    continue
                fi
                ;;
        esac
    fi
    out+=("$a")
    i=$((i + 1))
done

if [ "$used_bt" -eq 1 ]; then
    log "redirect -> $bt_dev"
fi

"$REAL_APLAY" "${out[@]}"
rc=$?

if [ "$rc" -ne 0 ] && [ "$used_bt" -eq 1 ]; then
    log "bt_play_failed rc=$rc -> fallback speaker"
    fb=()
    i=0
    n=${#out[@]}
    while [ "$i" -lt "$n" ]; do
        a="${out[$i]}"
        if [ "$a" = "-D" ] && [ "${out[$((i + 1))]}" = "$bt_dev" ]; then
            fb+=("-D" "plughw:0,1")
            i=$((i + 2))
            continue
        fi
        fb+=("$a")
        i=$((i + 1))
    done
    exec "$REAL_APLAY" "${fb[@]}"
fi

exit $rc
