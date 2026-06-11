@echo off
cd /d "%~dp0"
set PY_CMD=python
if exist "venv\Scripts\python.exe" set PY_CMD=venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY_CMD=.venv\Scripts\python.exe
title Login KPRO Lokal - VPN
%PY_CMD% kpro_local_login.py
echo.
pause
