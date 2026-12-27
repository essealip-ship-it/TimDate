@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
set "TD_PYTHON=.venv\Scripts\python.exe"
"%TD_PYTHON%" -c "import telegram, dotenv, cryptography, tzdata" >nul 2>nul
if errorlevel 1 (
  "%TD_PYTHON%" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
if /i "%~1"=="run" goto bot
if /i "%~1"=="brand" goto brand
if /i "%~1"=="check" goto check
"%TD_PYTHON%" -m timdate demo --open --port 0
if errorlevel 1 goto failed
exit /b 0

:bot
if not exist ".env" if not defined TELEGRAM_BOT_TOKEN (
  "%TD_PYTHON%" -m timdate init
  if errorlevel 1 goto failed
)
"%TD_PYTHON%" -m timdate run
if errorlevel 1 goto failed
exit /b 0

:brand
"%TD_PYTHON%" -m timdate brand
if errorlevel 1 goto failed
exit /b 0

:check
"%TD_PYTHON%" -m timdate check
if errorlevel 1 goto failed
exit /b 0

:failed
echo TimDate could not start. Check the message above.
pause
exit /b 1
