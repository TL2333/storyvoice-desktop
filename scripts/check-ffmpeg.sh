#!/usr/bin/env bash
set -euo pipefail

command -v ffmpeg >/dev/null || { echo "ERROR: ffmpeg 未安装或不在 PATH"; exit 1; }
command -v ffprobe >/dev/null || { echo "ERROR: ffprobe 未安装或不在 PATH"; exit 1; }
ffmpeg -version | sed -n '1p'
ffprobe -version | sed -n '1p'
echo "FFmpeg/ffprobe 检查通过"

