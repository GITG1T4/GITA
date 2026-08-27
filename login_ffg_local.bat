@echo off
cd /d "%~dp0"
set "FFG_PYTHON=python"
set "FFG_PYTHONW=pythonw"
if exist "venv\Scripts\python.exe" set "FFG_PYTHON=venv\Scripts\python.exe"
if exist "venv\Scripts\pythonw.exe" set "FFG_PYTHONW=venv\Scripts\pythonw.exe"
if exist ".venv\Scripts\python.exe" set "FFG_PYTHON=.venv\Scripts\python.exe"
if exist ".venv\Scripts\pythonw.exe" set "FFG_PYTHONW=.venv\Scripts\pythonw.exe"

"%FFG_PYTHON%" ffg_local_login.py
if errorlevel 1 exit /b 1

start "FFG Worker" /b "%FFG_PYTHONW%" ffg_worker.py
exit
