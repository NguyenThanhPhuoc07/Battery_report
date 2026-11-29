@echo off
rem Dong goi battery_tray.py thanh PinReport.exe (Task Manager se hien ten "Pin Report")
set PY=python
cd /d "%~dp0"

echo === Buoc 1/3: tat PinReport dang chay (neu co) ===
taskkill /f /im PinReport.exe >nul 2>&1
timeout /t 2 /nobreak >nul

echo === Buoc 2/3: cai PyInstaller ===
"%PY%" -m pip install --upgrade pyinstaller
if errorlevel 1 goto loi

echo === Buoc 3/3: dong goi ===
"%PY%" -m PyInstaller --noconfirm --clean --onedir --noconsole --name PinReport --version-file version_info.txt --exclude-module unittest --exclude-module pydoc --exclude-module doctest battery_tray.py
if errorlevel 1 goto loi

echo.
echo XONG. Dang mo PinReport...
start "" "dist\PinReport\PinReport.exe"
pause
exit /b 0

:loi
echo.
echo CO LOI - hay chup man hinh nay gui lai cho Claude.
pause
exit /b 1
