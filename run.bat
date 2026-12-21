@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=E:\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" main.py
pause
