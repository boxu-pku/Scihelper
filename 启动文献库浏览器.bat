@echo off
rem Launch the literature library browser (local server + auto open browser)
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
  start "LitBrowser" /min python app.py
) else (
  start "LitBrowser" /min py app.py
)
