#!/bin/bash
# Called by qa-gate after every configured command passes in the current checkout.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно записать отметку qa-gate: Python 3.9+ не найден." >&2
  exit 2
fi
exec "$PY" "$SCRIPT_DIR/qa-gate-state.py" record
