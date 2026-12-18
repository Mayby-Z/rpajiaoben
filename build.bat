@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --onefile --windowed --name RPA脚本 --collect-all playwright main.py
xcopy /E /I /Y config dist\config
xcopy /E /I /Y webapp dist\webapp
xcopy /E /I /Y data dist\data
pause
