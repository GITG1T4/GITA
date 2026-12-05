@echo off
cd /d "%~dp0"
set PY_CMD=python
if exist "venv\Scripts\python.exe" set PY_CMD=venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY_CMD=.venv\Scripts\python.exe
title Login KPRO Manual - VPN
%PY_CMD% kpro_local_login.py --mode manual
echo.
pause
