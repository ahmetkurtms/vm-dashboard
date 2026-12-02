@echo off
rem Starts the VM Dashboard at http://127.0.0.1:8000
rem First run sets up the Python environment and builds the UI.
setlocal
cd /d "%~dp0"

if not exist backend\.venv (
  echo Setting up Python environment...
  python -m venv backend\.venv || goto :error
  backend\.venv\Scripts\python -m pip install -q -r backend\requirements.txt || goto :error
)

if not exist frontend\dist\index.html (
  echo Building the UI...
  pushd frontend
  call npm install || goto :error
  call npm run build || goto :error
  popd
)

cd backend
.venv\Scripts\python -m app %*
goto :eof

:error
echo Setup failed. See the messages above.
exit /b 1
