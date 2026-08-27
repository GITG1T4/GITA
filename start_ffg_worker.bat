@echo off
cd /d "%~dp0"
set "FFG_PYTHONW=pythonw"
if exist "venv\Scripts\pythonw.exe" set "FFG_PYTHONW=venv\Scripts\pythonw.exe"
if exist ".venv\Scripts\pythonw.exe" set "FFG_PYTHONW=.venv\Scripts\pythonw.exe"
start "FFG Worker" /b "%FFG_PYTHONW%" ffg_worker.py
exit
