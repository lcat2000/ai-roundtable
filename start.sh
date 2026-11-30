#!/usr/bin/env sh
# AI Roundtable launcher for macOS / Linux
# Usage: ./start.sh | ./start.sh --demo | ./start.sh --web --deep | ./start.sh --check --live
#        ./start.sh --disable Gemini | ./start.sh --enable Gemini
cd "$(dirname "$0")" || exit 1
PATH="$PATH:$HOME/.local/bin"
export PATH
PY=python3
command -v python3 >/dev/null 2>&1 || PY=python
exec "$PY" roundtable.py "$@"
