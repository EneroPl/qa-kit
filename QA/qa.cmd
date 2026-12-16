@echo off
setlocal
cd /d "%~dp0"
if not defined QA_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "QA_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined QA_PYTHON if exist "%~dp0.python-path" set /p "QA_PYTHON="<"%~dp0.python-path"
if not defined QA_PYTHON set "QA_PYTHON=python.exe"
"%QA_PYTHON%" -B -X utf8 "%~dp0qa.py" %*
exit /b %ERRORLEVEL%
