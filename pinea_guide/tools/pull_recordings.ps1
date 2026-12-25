# 一键把松果CAM 本机保存的所有录屏（屏幕+摄像头大画面+混音）拉取到电脑 D:\study\CAM\recordings\
# 用法：powershell -ExecutionPolicy Bypass -File d:\study\CAM\pinea_guide\tools\pull_recordings.ps1
param(
    [string]$Board = "root@192.168.0.123",
    [string]$OutDir = "d:\study\CAM\recordings"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Write-Host "[1/2] 查询板端 /root/pinea_recordings/ 录像列表..."
$dirs = ssh -o BatchMode=yes -o ConnectTimeout=8 $Board "ls -1 /root/pinea_recordings 2>/dev/null | grep '^rec_' || true"
if (-not $dirs) {
    Write-Host "板端暂无录像。"
    exit 0
}

$dirList = $dirs -split "`r?`n" | Where-Object { $_.Trim() -ne "" }
Write-Host ("[2/2] 发现 {0} 条录像，开始同步到 {1} ..." -f $dirList.Count, $OutDir)

foreach ($recId in $dirList) {
    $localSub = Join-Path $OutDir $recId
    New-Item -ItemType Directory -Force -Path $localSub | Out-Null
    foreach ($fn in @("screen_with_audio.mp4", "camera_with_audio.mp4", "audio_mix.wav", "meta.json")) {
        $localFile = Join-Path $localSub $fn
        if (Test-Path $localFile) {
            continue
        }
        $exists = ssh -o BatchMode=yes $Board "test -s /root/pinea_recordings/$recId/$fn && echo YES || echo NO"
        if ($exists.Trim() -eq "YES") {
            Write-Host "  下载 $recId/$fn ..."
            scp -q -o BatchMode=yes "${Board}:/root/pinea_recordings/${recId}/${fn}" $localFile
        }
    }
}

Write-Host "同步完成！录像保存在：$OutDir"
