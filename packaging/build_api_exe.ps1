param(
    [switch]$NoInstall
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $NoInstall) {
    Write-Host "[*] Installing build dependencies (pyinstaller, windows-curses)..." -ForegroundColor Cyan
    python -m pip install --upgrade pyinstaller windows-curses
}

Write-Host "[*] Building dist/freeLLMcompress-api.exe ..." -ForegroundColor Cyan
python -m PyInstaller --clean --noconfirm packaging/freeLLMcompress-api.spec

if (Test-Path "dist/freeLLMcompress-api.exe") {
    Write-Host "[OK] Built: $Root\dist\freeLLMcompress-api.exe" -ForegroundColor Green
    Write-Host "     Double-click it or run: .\dist\freeLLMcompress-api.exe --port 8790" -ForegroundColor Gray
} else {
    throw "Build finished but dist/freeLLMcompress-api.exe was not produced."
}
