#!/bin/bash
# Starts the VM Dashboard at http://127.0.0.1:8000 (macOS and Linux).
# On a Mac, double-click this file in Finder. From a terminal: ./start.command [--demo] [--port 8080]
# First run sets up the Python environment and builds the UI.

cd "$(dirname "$0")" || exit 1

fail() {
  echo
  echo "Setup failed: $1"
  [ -t 0 ] && read -r -p "Press Enter to close this window..." _
  exit 1
}

# Finder starts this without the usual shell setup on some Macs: make Homebrew's tools findable
# (python, node, kubectl and kubelogin are often installed there).
for dir in /opt/homebrew/bin /usr/local/bin; do
  case ":$PATH:" in *":$dir:"*) ;; *) [ -d "$dir" ] && PATH="$dir:$PATH" ;; esac
done
export PATH

# Python 3.10 or newer (the python3 that comes with macOS is often 3.9).
PY=""
for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY="$c"
    break
  fi
done

VENV_PY="backend/.venv/bin/python"
if [ -d backend/.venv/Scripts ]; then
  fail "backend/.venv was made on Windows. Use start.bat there; on a Mac, delete the backend/.venv folder and run this again."
fi
if [ ! -x "$VENV_PY" ]; then
  [ -d backend/.venv ] && fail "backend/.venv looks broken (no bin/python). Delete the backend/.venv folder and run this again."
  [ -n "$PY" ] || fail "Python 3.10 or newer is needed. Install it with 'brew install python' or from https://www.python.org/downloads/"
  echo "Setting up Python environment..."
  "$PY" -m venv backend/.venv || fail "could not create backend/.venv"
fi
# Install the packages on the first run, and again if an earlier install did not finish.
if ! "$VENV_PY" -c "import fastapi, uvicorn, kubernetes, apscheduler, yaml" >/dev/null 2>&1; then
  echo "Installing Python packages..."
  "$VENV_PY" -m pip install -q -r backend/requirements.txt || fail "pip install failed"
fi

if [ ! -f frontend/dist/index.html ]; then
  command -v npm >/dev/null 2>&1 || fail "Node.js is needed to build the UI once. Install it with 'brew install node' or from https://nodejs.org"
  echo "Building the UI..."
  (cd frontend && npm install && npm run build) || fail "the UI build failed"
fi

cd backend || exit 1
exec .venv/bin/python -m app "$@"
