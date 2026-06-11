@echo off
cd /d "%~dp0"
set PY_CMD=python
if exist "venv\Scripts\python.exe" set PY_CMD=venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY_CMD=.venv\Scripts\python.exe
title SA KPRO VPN Worker
%PY_CMD% kpro_worker.py
pause
