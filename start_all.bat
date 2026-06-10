@echo off
cd /d "%~dp0"
set PY_CMD=python
if exist "venv\Scripts\python.exe" set PY_CMD=venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY_CMD=.venv\Scripts\python.exe
start "Telegram Bot" cmd /k "cd /d %~dp0 && %PY_CMD% bot.py"
start "Web App" cmd /k "cd /d %~dp0 && %PY_CMD% web_app.py"
start "OTP Relay" cmd /k "cd /d %~dp0 && %PY_CMD% otp_relay.py"
