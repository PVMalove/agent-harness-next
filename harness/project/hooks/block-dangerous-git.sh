#!/bin/bash
# PreToolUse(Bash): blocks git commands that erase work beyond recovery, first adapted from the
# mattpocock/skills "git-guardrails-claude-code" skill. git_rules.py holds the table of the rules
# (after the catalogue of cc-safety-net) and finds the git calls with the parser of all the hooks.
# Deliberately does NOT block `git push` outright: .harness/instructions/git-workflow.md requires
# pushing issue branches, and block-direct-master.sh covers a push to base/integration. Only an
# unconditional overwrite is blocked: `--force-with-lease` refuses to erase commits that the agent
# has not seen. `--no-verify` of the commands that create or send commits is blocked too, and so is
# another `core.hooksPath` for them: both skip the Git hooks of the project and of git_hook.py.
# Only exit 0 of git_rules.py with the word `allow` lets the command run, so a missing interpreter,
# any nonzero status or a partial copy of the helper blocks (fail closed).
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" block-dangerous-git
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно проверить опасные Git-команды: Python 3.9+ не найден." >&2
  exit 2
fi

VERDICT="$("$PY" "$SCRIPT_DIR/git_rules.py")"
CODE=$?
if [ "$CODE" -eq 0 ] && [ "$VERDICT" = "allow" ]; then
  exit 0
fi
if [ "$CODE" -ne 2 ]; then
  echo "git_rules.py не дал решения (код $CODE) — команда заблокирована." >&2
fi
exit 2
