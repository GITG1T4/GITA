@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" ffg_local_login.py
) else (
  python ffg_local_login.py
)
pause
