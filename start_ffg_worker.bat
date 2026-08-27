@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" ffg_worker.py
) else (
  python ffg_worker.py
)
pause
