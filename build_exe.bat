@echo off
cd /d %~dp0
echo [1/2] Installing packages...
python -m pip install --upgrade pyinstaller -r requirements.txt
if errorlevel 1 goto err
echo [2/2] Building exe...
python -m PyInstaller --noconfirm --onefile --noconsole --name GeosangHunt --add-data "prices_seed.csv;." --add-data "seed_version.txt;." --add-data "defaults.json;." --add-data "icon.ico;." --icon icon.ico --collect-all winrt geosang_hunt.py
if errorlevel 1 goto err
if not exist dist\prices.csv copy /y prices_seed.csv dist\prices.csv >nul
echo.
echo DONE: dist\GeosangHunt.exe
explorer dist
pause
exit /b 0
:err
echo.
echo FAILED. Check that Python is installed (python.org, check "Add to PATH").
pause
