@echo off
REM One-click start for Windows: sets up Python, builds the 1,200-case index on the first run, opens the site.
cd /d "%~dp0bailbrief-backend\BailBrief"
if not exist .venv\Scripts\python.exe (
  echo Creating the Python environment...
  py -3.12 -m venv .venv || py -m venv .venv || python -m venv .venv
)
echo Installing requirements (quick after the first time)...
.venv\Scripts\python.exe -m pip install -q -r requirements.txt
if not exist .env copy .env.example .env >nul
if not exist artifacts\bundle\manifest.json (
  echo Building the judgment index. First run only, this takes a few minutes and needs internet...
  .venv\Scripts\python.exe -m bailbrief.prepare_deploy
)
start "" http://127.0.0.1:5000
.venv\Scripts\python.exe -m flask --app bailbrief.api run
pause
