#!/bin/bash
# Start Mary's local scripts and keep the Mac awake while they run (plugged in).
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r local/requirements.txt
exec caffeinate -is .venv/bin/python local/run_local.py "$@"
