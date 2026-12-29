@echo off
cd /d "%~dp0"
echo ========================================================
echo  Build 1-File Package (.exe) untuk Laptop Core i3 4GB
echo ========================================================
echo.
call ".venv\Scripts\pip.exe" install pyinstaller
call ".venv\Scripts\pyinstaller.exe" --noconfirm --windowed --name "SmartScanClassifier" ^
    --add-data "core;core" ^
    --collect-data rapidocr_onnxruntime ^
    app.py

echo.
echo ========================================================
echo  SELESAI! Hasil build ada di: dist\SmartScanClassifier\
echo  Copy folder dist\SmartScanClassifier + INSTALL_NAPS2.bat
echo  ke laptop target, atau compile installer.iss via Inno Setup.
echo ========================================================
pause
