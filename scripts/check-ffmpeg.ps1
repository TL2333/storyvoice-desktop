$ErrorActionPreference = "Stop"

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    throw "未找到 ffmpeg。请安装 FFmpeg 并加入 PATH。"
}
if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    throw "未找到 ffprobe。请安装 FFmpeg 并加入 PATH。"
}
ffmpeg -version | Select-Object -First 1
ffprobe -version | Select-Object -First 1
Write-Host "FFmpeg/ffprobe 检查通过" -ForegroundColor Green

