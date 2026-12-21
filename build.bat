@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=E:\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m PyInstaller --noconfirm --clean RPA脚本.spec
xcopy /E /I /Y config dist\config
xcopy /E /I /Y data dist\data
if exist dist\webapp rmdir /S /Q dist\webapp
pause
