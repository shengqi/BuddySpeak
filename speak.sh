#!/usr/bin/env bash
# BuddySpeak hook entry point (called by CodeBuddy / WorkBuddy Stop / FinalStop hooks).
# stdin is the JSON payload from the IDE; forward it to speak.py untouched.
# Usage: bash speak.sh [/path/to/python]
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PY="${1:-}"
if [ -z "$PY" ]; then
  # Prefer a project-local venv, then whatever python is on PATH.
  if [ -x "$DIR/.venv/Scripts/python.exe" ]; then
    PY="$DIR/.venv/Scripts/python.exe"
  elif [ -x "$DIR/.venv/bin/python" ]; then
    PY="$DIR/.venv/bin/python"
  else
    PY="python"
  fi
fi
exec "$PY" "$DIR/speak.py"
