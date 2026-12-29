@echo off
cd /d "%~dp0"
netstat -ano -p tcp | findstr /R /C:":18765 .*LISTENING" >nul
if %errorlevel%==0 (
  start "" "http://127.0.0.1:18765/"
  exit /b 0
)
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 app.py
  exit /b %errorlevel%
)
python app.py
