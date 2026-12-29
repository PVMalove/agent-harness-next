#!/bin/bash
# PreToolUse(Write|Edit, apply_patch of the second runtime): task artifacts belong in docs/tasks/,
# while one-shot PR metadata belongs only in .harness/.sandboxes/pr_body/ (.harness/instructions/artifacts.md
# and git-workflow.md §1).
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" block-scratch-outside-docs-tasks
INPUT=$(cat)
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно проверить путь Write/Edit: Python 3.9+ не найден." >&2
  exit 2
fi

FILE_PATH="$(printf '%s' "$INPUT" | "$PY" -I -X utf8 -c '
import json
import os
import re
import sys
from pathlib import Path

try:
    payload = json.load(sys.stdin)
    if isinstance(payload, dict) and payload.get("tool_name") == "apply_patch":
        raise SystemExit(7)
    value = payload["tool_input"]["file_path"]
except (json.JSONDecodeError, KeyError, TypeError):
    raise SystemExit(1)
if not isinstance(value, str):
    raise SystemExit(1)

project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or (
    payload.get("cwd") if isinstance(payload.get("cwd"), str) else ""
)
if project_dir:
    try:
        proj = Path(project_dir).resolve()
        p = Path(value)
        resolved = (p if p.is_absolute() else proj / p).resolve()
        if not resolved.is_relative_to(proj):
            sys.stdout.write(str(resolved))
            # The runtime memory directory, <config>/projects/<slug>/memory/, sits outside
            # every project by design.
            config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            config = config.expanduser().resolve()
            if resolved.is_relative_to(config):
                parts = resolved.relative_to(config).parts
                if len(parts) > 3 and parts[0] == "projects" and parts[2] == "memory":
                    raise SystemExit(3)
            # A worker in a linked worktree writes its role report to the coordinator inbox of
            # the main checkout: <main>/.harness/.sandboxes/scratch/inbox/<name>.json.
            # In the main checkout .git is a directory: read_text raises OSError, and the path is blocked.
            try:
                admin = proj / (proj / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip()
                common = admin / (admin / "commondir").read_text(encoding="utf-8").strip()
                inbox = (common.resolve().parent / ".harness/.sandboxes/scratch/inbox").resolve()
            except OSError:
                inbox = None
            if resolved.parent == inbox and resolved.suffix == ".json":
                raise SystemExit(3)
            # The runtime session scratchpad is the temporary directory the runtime itself assigns
            # to a session: <temp>/claude-<uid>/<project>/<session_id>/scratchpad/ or the short form
            # <temp>/claude-<uid>/s/<number>/scratchpad/. The number is not the session_id, so the
            # short form is recognized by its shape alone.
            session = payload.get("session_id")
            outside = resolved.parts
            for index in range(1, len(outside) - 4):
                if (re.fullmatch(r"claude(-[^/]+)?", outside[index]) and outside[index + 1] == "s"
                        and re.fullmatch(r"[0-9]{6,}", outside[index + 2])
                        and outside[index + 3] == "scratchpad"):
                    raise SystemExit(8)
            if isinstance(session, str) and session:
                for index in range(1, len(outside) - 1):
                    if (outside[index] == session and outside[index + 1] == "scratchpad"
                            and any(part.startswith("claude") for part in outside[:index])):
                        raise SystemExit(8)
            raise SystemExit(2)
        # A linked worktree of the project (its .git is a file) is checked like its own checkout:
        # <worktree>/docs/tasks and <worktree>/.harness/.sandboxes/pr_body are its artifact folders.
        root = proj
        for ancestor in resolved.parents:
            if ancestor == proj or not ancestor.is_relative_to(proj):
                break
            if (ancestor / ".git").is_file():
                root = ancestor
                break
        value = resolved.relative_to(root).as_posix()
        parts = resolved.relative_to(root).parts
        if parts[:4] == (".harness", ".sandboxes", "scratch", "sessions"):
            session = payload.get("session_id")
            if (isinstance(session, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", session)
                    and len(parts) >= 7 and parts[4] == session and parts[5] == "scratchpad"):
                sys.stdout.write(value)
                raise SystemExit(5)
            raise SystemExit(6)
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(4)

sys.stdout.write(value.replace("\\", "/"))
')"
# Exit codes: 0 — project-relative path on stdout; 2 — path outside the project (on stdout);
# 3 — runtime memory or, from a linked worktree, a JSON report in the main checkout inbox; 5 — bound project session scratchpad; 6 — wrong session;
# 4 — path cannot be resolved; 1 — no file_path in the payload; 7 — apply_patch payload of the
# second runtime: apply_patch_payload.py reruns this script as Write for every path of the patch;
# 8 — the runtime scratchpad of this session outside the project (absolute path on stdout).
case $? in
  0) ;;
  8)
    if printf '%s' "${FILE_PATH##*/}" | grep -qiE 'pr-body|pr-comment|issue-comment'; then
      echo "[pr-body-location] git-workflow.md §1: тело PR/комментария пишется только в .harness/.sandboxes/pr_body/ того checkout, где ты работаешь, не во временный каталог сессии: $FILE_PATH" >&2
      exit 2
    fi
    exit 0
    ;;
  7)
    if [ ! -f "$(dirname "$0")/apply_patch_payload.py" ]; then
      echo "[apply-patch-unparseable] block-scratch-outside-docs-tasks: адаптер apply_patch_payload.py не установлен, пути патча нельзя проверить — переустанови hooks." >&2
      exit 2
    fi
    printf '%s' "$INPUT" | "$PY" "$(dirname "$0")/apply_patch_payload.py" fanout -- "${BASH:-bash}" "$0"
    exit $?
    ;;
  2)
    echo "[scratch-location] artifacts.md: путь Write/Edit вне проекта ${CLAUDE_PROJECT_DIR} — артефакты задач пишем в docs/tasks/ внутри проекта (или его worktree), временные файлы — во временный каталог сессии runtime (<temp>/claude-*/<project>/<session_id>/scratchpad/ или <temp>/claude-*/s/<номер>/scratchpad/): $FILE_PATH" >&2
    exit 2
    ;;
  3) exit 0 ;;
  5) BOUND_SESSION_SCRATCHPAD=1 ;;
  6)
    echo "[scratch-location] artifacts.md: проектный scratchpad должен принадлежать текущему session_id runtime; для обычных черновиков используй docs/tasks/." >&2
    exit 2
    ;;
  4)
    echo "Невозможно проверить путь Write/Edit: путь не удаётся разрешить относительно проекта." >&2
    exit 2
    ;;
  *)
    echo "Невозможно проверить путь Write/Edit: hook payload не содержит tool_input.file_path." >&2
    exit 2
    ;;
esac

BASE_NAME="${FILE_PATH##*/}"
if printf '%s' "$BASE_NAME" | grep -qiE 'pr-body|pr-comment|issue-comment'; then
  if printf '%s' "$FILE_PATH" | grep -qiE '^\.harness/\.sandboxes/pr_body/[^/]+$'; then
    exit 0
  fi
  echo "[pr-body-location] git-workflow.md §1: тело PR/комментария пишется только в .harness/.sandboxes/pr_body/ (например, .harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md), не в docs/tasks/; удали его после успешного gh/glab: $FILE_PATH" >&2
  exit 2
fi

if [ "${BOUND_SESSION_SCRATCHPAD:-}" = "1" ]; then
  exit 0
fi

if ! printf '%s' "$FILE_PATH" | grep -qiE '(^|/)\.harness/\.sandboxes/(scratch|pr_body)(/|$)' && printf '%s' "$FILE_PATH" | grep -qiE '(^|/)\.harness/\.sandboxes/(cache|logs|runs|reports|worktrees)(/|$)'; then
  exit 0
fi

if printf '%s' "$FILE_PATH" | grep -qiE '(^|/)\.harness/\.sandboxes/pr_body/'; then
  echo "[pr-body-location] git-workflow.md §1: .harness/.sandboxes/pr_body/ разрешён только для тела PR/issue-комментария — имя файла должно содержать pr-body, pr-comment или issue-comment (например, .harness/.sandboxes/pr_body/issue-comment-<issue>-<slug>.md); любой другой файл в этой директории отклоняется. Для прочих черновиков используй docs/tasks/: $FILE_PATH" >&2
  exit 2
fi

if ! printf '%s' "$FILE_PATH" | grep -qiE '(^|/)(\.scratch|\.claude|\.agents)/(tmp|scratch|temp)(/|$)' && printf '%s' "$FILE_PATH" | grep -qiE '(AppData.(Local|Roaming).Temp|/tmp/|/scratchpad/)'; then
  echo "[scratch-location] artifacts.md: спецификации и скретчпады пишем в docs/tasks/, не в системный temp: $FILE_PATH" >&2
  exit 2
fi

exit 0
