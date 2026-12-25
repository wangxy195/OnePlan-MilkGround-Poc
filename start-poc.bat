@echo off
rem Shared profiles support --status --preview --sync --export --db-version --db-verify --db-clone --db-restore --db-build.
setlocal
cd /d "%~dp0" || exit /b 1
if defined POC_PYTHON goto custom
if exist ".venv\Scripts\python.exe" goto local
where py >nul 2>nul
if not errorlevel 1 goto launcher
where python >nul 2>nul
if errorlevel 1 goto missing
python -I -X utf8 team_start.py %*
exit /b %errorlevel%
:launcher
py -3 -I -X utf8 team_start.py %*
exit /b %errorlevel%
:local
".venv\Scripts\python.exe" -I -X utf8 team_start.py %*
exit /b %errorlevel%
:custom
"%POC_PYTHON%" -I -X utf8 team_start.py %*
exit /b %errorlevel%
:missing
echo Install Python 3.12 or set POC_PYTHON first. 1>&2
exit /b 1
