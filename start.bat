@echo off
rem Starts the VM Dashboard at http://127.0.0.1:8000
rem First run sets up the Python environment. The UI is (re)built whenever its source is newer than the
rem last build, for example after a git pull.
setlocal
cd /d "%~dp0"

if not exist backend\.venv (
  echo Setting up Python environment...
  python -m venv backend\.venv || goto :error
  backend\.venv\Scripts\python -m pip install -q -r backend\requirements.txt || goto :error
)

rem Is the UI build missing or older than any of its source files?
powershell -NoProfile -ExecutionPolicy Bypass -Command "$b = Get-Item 'frontend\dist\index.html' -ErrorAction SilentlyContinue; if (-not $b) { exit 1 }; $new = Get-ChildItem 'frontend\src','frontend\index.html','frontend\package.json','frontend\package-lock.json','frontend\vite.config.ts','frontend\tsconfig.json' -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $b.LastWriteTime } | Select-Object -First 1; if ($new) { exit 1 }"
if not errorlevel 1 goto :run

rem Install packages on the first build, and again when the dependency list changed.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$m = Get-Item 'frontend\node_modules\.package-lock.json' -ErrorAction SilentlyContinue; if (-not $m) { exit 1 }; if ((Get-Item 'frontend\package-lock.json').LastWriteTime -gt $m.LastWriteTime -or (Get-Item 'frontend\package.json').LastWriteTime -gt $m.LastWriteTime) { exit 1 }"
set NEED_INSTALL=%errorlevel%

if exist frontend\dist\index.html (echo The UI changed since it was last built. Rebuilding...) else (echo Building the UI...)
pushd frontend
if not "%NEED_INSTALL%"=="0" (
  call npm install || goto :build_failed
)
call npm run build || goto :build_failed
popd
goto :run

:build_failed
popd
if not exist frontend\dist\index.html goto :error
echo.
echo WARNING: rebuilding the UI failed (see above). Starting with the previous build of the UI.
echo.

:run
cd backend
.venv\Scripts\python -m app %*
goto :eof

:error
echo Setup failed. See the messages above.
exit /b 1
