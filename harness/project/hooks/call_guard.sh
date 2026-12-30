#!/bin/sh
# A call of git, gh or glab inside a command of an AI: `call_guard.sh <wrapper> <arguments>`.
# call_guard.py decides, then the program itself runs: the next one of that name on PATH.
WRAPPER="$1"
shift
NAME="${WRAPPER##*/}"

REAL=""
set -f
IFS=:
for DIR in $PATH; do
  case "$DIR" in */.claude/hooks/wrappers) continue ;; esac
  if [ -f "${DIR:-.}/$NAME" ] && [ -x "${DIR:-.}/$NAME" ]; then
    REAL="${DIR:-.}/$NAME"
    break
  fi
done
unset IFS
set +f
if [ -z "$REAL" ]; then
  echo "$NAME: command not found" >&2
  exit 127
fi

# Scripts call git often, and only a push or another core.hooksPath needs a decision.
case "$NAME $*" in
  git\ *push* | git\ *[Hh][Oo][Oo][Kk][Ss][Pp][Aa][Tt][Hh]*) ;;
  git\ * | "gh auth git-credential"*) exec "$REAL" "$@" ;;
esac
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "$NAME: Python 3.9+ не найден, вызов нельзя проверить." >&2
  exit 126
fi
"$PY" -I -X utf8 "${WRAPPER%/*}/../call_guard.py" "$NAME" "$@" </dev/null || exit 126
exec "$REAL" "$@"
