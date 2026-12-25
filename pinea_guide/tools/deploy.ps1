# 一键部署「松果汪导盲 (pinea_guide)」到松果CAM 并刷新桌面应用列表
# 用法：powershell -ExecutionPolicy Bypass -File d:\study\CAM\pinea_guide\tools\deploy.ps1
param([string]$Board = "root@192.168.0.123")

$ErrorActionPreference = "Stop"
$AppRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$RemoteDir = "/maixapp/apps/pinea_guide"

Write-Host "[1/3] 打包并上传到 $Board`:$RemoteDir ..."
ssh -o BatchMode=yes -o ConnectTimeout=10 $Board "mkdir -p $RemoteDir/assets"

$pyFiles = @("app.yaml","main.py","config.py","state.py","tool_server.py","o5_bridge.py","guide_camera_feeder.py","ui_renderer.py","ui_worker.py","ui_client.py","bluetooth_manager.py","recorder.py","README.md")
foreach ($f in $pyFiles) {
    $src = Join-Path $AppRoot $f
    if (Test-Path $src) {
        # 统一转为 UTF-8 LF，避免 Linux shebang/解释器受 CRLF 影响
        $txt = [IO.File]::ReadAllText($src, [Text.UTF8Encoding]::new($false)) -replace "`r`n", "`n"
        $tmp = Join-Path $env:TEMP ("pg_" + $f)
        [IO.File]::WriteAllText($tmp, $txt, [Text.UTF8Encoding]::new($false))
        scp -q -o BatchMode=yes $tmp "${Board}:${RemoteDir}/${f}"
        Remove-Item $tmp -Force
    }
}

scp -q -o BatchMode=yes (Join-Path $AppRoot "icon.png") "${Board}:${RemoteDir}/icon.png"
scp -q -o BatchMode=yes (Join-Path $AppRoot "assets\*.png") "${Board}:${RemoteDir}/assets/"
scp -q -o BatchMode=yes (Join-Path $PSScriptRoot "bt_pcm_route.c") "${Board}:/tmp/pinea_bt_pcm_route.c"
scp -q -o BatchMode=yes (Join-Path $PSScriptRoot "bluez-alsa-override.conf") "${Board}:/tmp/pinea-bluez-alsa-override.conf"
scp -q -o BatchMode=yes (Join-Path $PSScriptRoot "aicwf-debug-off.service") "${Board}:/tmp/pinea-aicwf-debug-off.service"
scp -q -o BatchMode=yes (Join-Path $PSScriptRoot "pinea-guide.service") "${Board}:/tmp/pinea-guide.service"
scp -q -o BatchMode=yes (Join-Path $PSScriptRoot "fix_ax_drivers.sh") "${Board}:/tmp/pinea-fix_ax_drivers.sh"
scp -q -o BatchMode=yes (Join-Path $PSScriptRoot "axdrv-retry.service") "${Board}:/tmp/pinea-axdrv-retry.service"

Write-Host "[2/3] 设置权限并做语法检查..."
ssh -o BatchMode=yes $Board "set -e; chmod +x $RemoteDir/main.py $RemoteDir/guide_camera_feeder.py /tmp/pinea-fix_ax_drivers.sh; python3 -m py_compile $RemoteDir/*.py; gcc -O2 -shared -fPIC -o /tmp/libbtpcm.so /tmp/pinea_bt_pcm_route.c -ldl -lpthread; install -m 755 /tmp/libbtpcm.so /usr/local/lib/libbtpcm.so; rm -f /usr/local/bin/aplay; install -d -m 755 /etc/systemd/system/bluez-alsa.service.d; install -m 644 /tmp/pinea-bluez-alsa-override.conf /etc/systemd/system/bluez-alsa.service.d/override.conf; install -m 644 /tmp/pinea-aicwf-debug-off.service /etc/systemd/system/aicwf-debug-off.service; install -m 644 /tmp/pinea-guide.service /etc/systemd/system/pinea-guide.service; install -m 755 /tmp/pinea-fix_ax_drivers.sh /usr/local/sbin/axdrv_retry.sh; install -m 644 /tmp/pinea-axdrv-retry.service /etc/systemd/system/axdrv-retry.service; systemctl daemon-reload; systemctl disable --now pinea-guide.service 2>/dev/null || true; systemctl enable launcher.service axdrv-retry.service; systemctl enable --now aicwf-debug-off.service; systemctl restart bluez-alsa.service; systemctl start launcher.service; echo PY_COMPILE_OK"

Write-Host "[3/3] 刷新松果CAM 首页应用列表..."
ssh -o BatchMode=yes $Board "python3 /maixapp/apps/gen_app_info.py && grep -A4 'pinea_guide' /maixapp/apps/app.info | head -10"

Write-Host "部署完成！请在松果CAM 首页找到【松果汪导盲】图标点击启动。"
