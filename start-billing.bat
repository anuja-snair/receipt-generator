@echo off
cd /d "%~dp0"
python -c "import flask" 1>NUL 2>NUL
if errorlevel 1 python -m pip install -r requirements.txt
python app.py
pause
