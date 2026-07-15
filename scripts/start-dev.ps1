$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    try { & py -3.11 --version *> $null; $Python = @("py", "-3.11") } catch {}
}
if (-not $Python) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw "需要 Python 3.10 或 3.11"
    }
    $Python = @("python")
}
if (-not (Test-Path .venv)) {
    if ($Python.Count -eq 2) { & $Python[0] $Python[1] -m venv .venv }
    else { & $Python[0] -m venv .venv }
}
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
& .\scripts\check-ffmpeg.ps1
& .\.venv\Scripts\alembic.exe upgrade head

$Api = Start-Process -PassThru -NoNewWindow .\.venv\Scripts\python.exe -ArgumentList @(
    "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8765", "--reload"
)
try {
    Set-Location desktop
    if (-not (Test-Path node_modules)) { npm install --no-audit --no-fund }
    if (Get-Command cargo -ErrorAction SilentlyContinue) { npm run tauri dev }
    else {
        Write-Warning "未找到 Rust/Cargo；仅启动浏览器版 Vite。安装 Rust 后可运行 Tauri。"
        npm run dev
    }
}
finally {
    Stop-Process -Id $Api.Id -ErrorAction SilentlyContinue
}
