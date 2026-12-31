#!/bin/bash
# Called by qa-gate after every configured command passes in the current checkout.
case "$0" in *[/\\]*) DIR="${0%[/\\]*}" ;; *) DIR=. ;; esac
. "$DIR/find_python.sh"
if [ -z "$PY" ]; then
  echo "Невозможно записать отметку qa-gate: Python 3.9+ не найден." >&2
  exit 2
fi
exec "$PY" "$DIR/qa_gate_state.py" record
