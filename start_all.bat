@echo off
cd /d "%~dp0"
start "Telegram Bot" cmd /k "cd /d %~dp0 && python bot.py"
start "Web App" cmd /k "cd /d %~dp0 && python web_app.py"
