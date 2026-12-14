#!/usr/bin/env bash
# Single entry point: audit -> streaming pipeline -> detect -> export -> serve.
#   bash run.sh            full run + serve console on :8000
#   bash run.sh --help     show options
#   bash run.sh --no-serve full run without serving (tests/CI)
set -euo pipefail
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1 && python3 --version >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "error: Python 3 not found on PATH" >&2
  exit 1
fi

exec "$PY" run.py "$@"
