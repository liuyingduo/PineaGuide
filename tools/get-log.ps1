# 拉取松果CAM 报错日志，保存到 d:\study\CAM\logs\<时间>.log
# 用法：  powershell -ExecutionPolicy Bypass -File d:\study\CAM\tools\get-log.ps1
param([string]$Board = "root@192.168.0.123")

$ErrorActionPreference = "Continue"
$dir = Join-Path $PSScriptRoot "..\logs"
New-Item -ItemType Directory -Force $dir | Out-Null
$out = Join-Path (Resolve-Path $dir) ("pineacam-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")

$remote = @'
echo "===== 采集时间 ====="; date
echo "===== 设备 ====="; hostname; uname -a; cat /boot/ver
echo "===== ModelBest 版本 ====="; python3 /maixapp/modelbest/boot.py status 2>&1 | grep -v device_token
echo "===== 内存/磁盘 ====="; free -m; df -h / | tail -1
echo "===== /maixapp/tmp ====="; ls -la --time-style=full-iso /maixapp/tmp/
echo "===== last_run.log 中的 Traceback/Error ====="
grep -n -B2 -A12 -E "Traceback|Error|error|exit with code" /maixapp/tmp/last_run.log
echo "===== last_run.log 全文 ====="; cat /maixapp/tmp/last_run.log
echo "===== dmesg 最后 50 行 ====="; dmesg | tail -50
'@

# 通过 stdin 传脚本（避免 PowerShell 5.1 传参吞引号），统一 LF 换行
$tmp = [IO.Path]::GetTempFileName()
[IO.File]::WriteAllText($tmp, ($remote -replace "`r", ""), (New-Object Text.UTF8Encoding $false))
cmd /c "ssh -o BatchMode=yes -o ConnectTimeout=8 $Board bash -s < `"$tmp`" 2>&1" | Out-File -Encoding utf8 $out
Remove-Item $tmp
Write-Host "已保存: $out"
Select-String -Path $out -Pattern "Traceback|Error:" | Select-Object -First 10 | ForEach-Object { Write-Host $_.Line }
