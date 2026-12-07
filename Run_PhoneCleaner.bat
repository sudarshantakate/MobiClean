@echo off
cd /d "%~dp0phonecleaner"
python main.py
if errorlevel 1 (
    echo.
    echo PhoneCleaner exited with an error.
    pause
)
