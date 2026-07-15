$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw "未安装 Rust/Cargo" }
if (-not (Test-Path .venv)) { py -3.11 -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -r requirements-packaging.txt
& .\.venv\Scripts\alembic.exe upgrade head

& .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --name novel-voice-backend `
    --collect-all ebooklib --collect-all uvicorn --hidden-import backend.main `
    --add-data "alembic;alembic" --add-data "ai_services;ai_services" `
    --add-data "alembic.ini;." backend\sidecar.py
$Target = ((rustc -vV | Select-String '^host:').Line -split ': ')[1]
$BinaryDir = Join-Path $Root "desktop\src-tauri\binaries"
New-Item -ItemType Directory -Force $BinaryDir | Out-Null
Copy-Item "dist\novel-voice-backend.exe" (Join-Path $BinaryDir "novel-voice-backend-$Target.exe") -Force

Set-Location desktop
npm install --no-audit --no-fund
npm run tauri build
$NsisDir = Join-Path $Root "desktop\src-tauri\target\release\bundle\nsis"
$Installer = Get-ChildItem $NsisDir -Filter "*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $Installer) { throw "Tauri 未生成 NSIS 安装包" }
Copy-Item $Installer.FullName (Join-Path $NsisDir "NovelVoiceStudio-Setup.exe") -Force
Write-Host "安装包：$NsisDir\NovelVoiceStudio-Setup.exe" -ForegroundColor Green
