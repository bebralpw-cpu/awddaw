$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not (Test-Path -LiteralPath ".venv")) {
    python -m venv .venv
}

& .\.venv\Scripts\python -m pip install -r requirements.txt
& .\.venv\Scripts\python -m pip install -r requirements-dev.txt

& .\.venv\Scripts\python -m PyInstaller `
    --noconfirm `
    --clean `
    --noconsole `
    --onefile `
    --noupx `
    --name chess-assistant-screen `
    --paths $root `
    --hidden-import chess.engine `
    --hidden-import chess.pgn `
    --hidden-import chess_assistant `
    --hidden-import screen_assistant `
    --collect-all mss `
    --collect-all PIL `
    --collect-all cv2 `
    --collect-all tksvg `
    --collect-all chess `
    --collect-all pytesseract `
    $root\chess_assistant_gui.py

Write-Host "EXE создан: $root\dist\chess-assistant-screen.exe"
