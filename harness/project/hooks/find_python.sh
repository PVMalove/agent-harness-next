# Sourced by the scripts beside it: sets PY to the Python to run, or to "" when there is none.
PY="$(command -v python3 || command -v python)"
case "$PY" in
  */WindowsApps/*)
    # Windows keeps here a Python from Microsoft Store, or a stub under the name of a missing one
    # that only exits with a code: a run tells them apart. Then the next Python of PATH is taken.
    "$PY" -c "" </dev/null >/dev/null 2>&1 || PY="$(
      PATH="$(printf '%s' "$PATH" | sed 's|[^:]*/WindowsApps|/-|g')"
      command -v python3 || command -v python
    )"
    ;;
esac
