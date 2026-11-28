#!/usr/bin/env sh
# AI Roundtable launcher for macOS / Linux
# Usage: ./start.sh | ./start.sh --demo | ./start.sh --web --deep | ./start.sh --check --live
cd "$(dirname "$0")" || exit 1
PATH="$PATH:$HOME/.local/bin"
export PATH
exec python3 roundtable.py "$@"
