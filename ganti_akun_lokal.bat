@echo off
cd /d "%~dp0"
set "ACCOUNT_PYTHON=python"
if exist "venv\Scripts\python.exe" set "ACCOUNT_PYTHON=venv\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "ACCOUNT_PYTHON=.venv\Scripts\python.exe"
title Pengelola Akun Lokal SA Palangkaraya
"%ACCOUNT_PYTHON%" local_account_manager.py
echo.
pause
