#!/usr/bin/env bash
# Build a standalone freeLLMcompress-api executable with PyInstaller.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m pip install --upgrade pyinstaller
python3 -m PyInstaller --clean --noconfirm packaging/freeLLMcompress-api.spec

echo "[OK] Built: ${ROOT}/dist/freeLLMcompress-api"
