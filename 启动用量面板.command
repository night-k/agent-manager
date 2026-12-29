#!/bin/zsh
cd "$(dirname "$0")"
if lsof -nP -iTCP:18765 -sTCP:LISTEN >/dev/null 2>&1; then
  open "http://127.0.0.1:18765/"
  exit 0
fi
exec /usr/bin/python3 app.py
