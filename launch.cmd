@echo off
setlocal
cd /d "%~dp0"

echo === ScholarAgent launcher ===

where uv >nul 2>&1
if errorlevel 1 (
    echo uv not found, installing it now...
    powershell -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

echo Installing/updating dependencies...
uv sync --locked --no-dev --extra local-embedding
if errorlevel 1 (
    echo.
    echo Dependency install failed. See errors above.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        echo No .env found - copying .env.example as a starting point.
        copy /y ".env.example" ".env" >nul
        echo Edit .env with your DeepSeek, OpenAI, or Agnes API key.
    )
)

if exist "data\ollama-runtime\ollama.exe" (
    powershell -NoProfile -Command "if (-not (Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue)) { $env:OLLAMA_HOST = '127.0.0.1:11434'; $env:OLLAMA_MODELS = Join-Path (Get-Location) 'data\ollama-models'; Start-Process -FilePath (Join-Path (Get-Location) 'data\ollama-runtime\ollama.exe') -ArgumentList 'serve' -WindowStyle Hidden }"
)

echo Starting the app at http://localhost:8521 ...
uv run --locked --no-dev --extra local-embedding python -m server

pause
