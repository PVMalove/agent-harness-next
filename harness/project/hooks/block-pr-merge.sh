#!/bin/bash
# PreToolUse(Bash): "Zero Auto-Merge" from .harness/instructions/git-workflow.md, enforced deterministically.
# pr_commands.py blocks a command that runs `gh pr merge`, `glab mr merge`/`accept` or a merge through
# the API (a PUT to `.../pulls/5/merge`, `.../merges`, a GraphQL merge mutation), also inside
# `bash -c`, `eval`, substitutions and a heredoc fed to a shell. A GET of the same address only tells
# whether the PR is merged and passes. Merge text in an argument, a message or a heredoc written to a
# file is data; a command the parser cannot read passes: branch rules on the server have the last word.
# Python decides every call; only its exit 0 with the word `allow` lets the command run, so a
# missing interpreter, any nonzero status or a partial copy of the helper blocks (fail closed).
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" block-pr-merge
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Zero Auto-Merge: Python 3 не найден, команду нельзя проверить." >&2
  exit 2
fi

if VERDICT="$("$PY" "$SCRIPT_DIR/pr_commands.py" merge)" && [ "$VERDICT" = "allow" ]; then
  exit 0
fi
echo "Zero Auto-Merge: 'gh pr merge', 'glab mr merge'/'accept' и слияние через API (gh api, glab api, curl) запрещены агенту — мердж в основную ветку выполняет только разработчик вручную (.harness/instructions/git-workflow.md)." >&2
exit 2
