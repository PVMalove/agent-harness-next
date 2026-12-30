"""Таблица действий: что каждое правило hooks запрещает и что пропускает.

Каждую строку `test_actions.py` прогоняет в формате каждого ИИ. Действия — данные: ни одна команда не
выполняется. Чтобы проверить новое правило или закрыть ошибку, добавьте строку сюда, а не новый тест.

Пропущенное одним правилом действие может запретить другое: строка проверяет вердикт своего правила.
`<project>` — checkout, в котором работает ИИ, `<main>` — основной checkout, `<issue>` — worktree
задачи, `<outside>` — каталог рядом с проектом, `<requests>` — каталог запросов на одобрение.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from .support import (
    CONFIG,
    GRILL,
    ISSUE,
    MAIN,
    NEW_RELEASE,
    RELEASE,
    RUNTIMES,
    Action,
    Call,
    Edit,
    Mcp,
    PowerShell,
    Worktree,
    Write,
    added,
    config,
    patch,
    updated,
)

# Репозиторий, который называет вызов сервера GitHub.
REPO = {"owner": "o", "repo": "r"}


def _terminal(command: str) -> Mcp:
    """Команда через сервер MCP с терминалом."""
    return Mcp("start_process", {"command": command, "timeout_ms": 1}, "terminal")


def _git(tool: str, repo: str = "<project>", **fields: object) -> Mcp:
    """Вызов сервера MCP, который управляет локальным Git."""
    return Mcp(f"git_{tool}", {"repo_path": repo, **fields}, "git")


class Rows(NamedTuple):
    """Действия одного правила: запрещённые по причинам и разрешённые."""

    rule: str
    refused: Mapping[str, Sequence[Action]]
    allowed: Sequence[Action] = ()
    # Ветка checkout-а, в котором работает ИИ.
    where: str = ISSUE
    # ИИ, которым есть что проверять этими строками.
    runtimes: Sequence[str] = RUNTIMES


# --- block-dangerous-git -------------------------------------------------------------------------

DANGEROUS_GIT = Rows(
    "block-dangerous-git",
    refused={
        "branch-force-delete": [
            "git branch -D foo",
            "git -C /tmp/x branch -D foo",
            "git --no-pager branch -D foo",
            "git -c a=b branch -D foo",
            "git --git-dir /tmp/x/.git branch -D foo",
            "git branch --delete --force foo",
            "git branch -d -f foo",
            "cd /tmp && git -C x branch -D foo",
            "git update-ref -d refs/heads/x",
        ],
        "dangerous-git": [
            "git reset --hard",
            "git -C /tmp/x reset --hard",
            "git --git-dir=/tmp/x/.git reset --hard",
            "git reset HEAD~1 --hard",
            "git reset --har HEAD~1",
            "git reset --merge",
            "git clean --force",
            "git clean -df",
            "git -C /tmp/x clean -fd",
            "git --work-tree /tmp/x clean -f",
            "git -c clean.requireForce=false clean -d",
            # Вся рабочая копия во всех написаниях.
            "git -p checkout .",
            "git checkout -- .",
            "git checkout ./",
            "git checkout :/",
            "git checkout '*'",
            "git checkout -f master",
            "git switch --discard-changes master",
            "git --work-tree=/tmp/x restore .",
            "git restore --source HEAD~1 ./",
            "git restore -SW .",
            "git rm -rf .",
            # Безусловная перезапись ветки на remote.
            "git push --force",
            "git push -f origin feature/issue-1-x",
            "git push -uf origin feature/issue-1-x",
            "git push origin feature/issue-1-x --force",
            "git push --forc origin x",
            "git -C /tmp/x push --force origin HEAD",
            "git push origin +feature/issue-1-x",
            "git push origin +HEAD:feature/issue-1-x",
            "git push origin HEAD:+x",
            "git push --force-with-lease --force origin feature/issue-1-x",
            "git push --mirror",
            "git add a && git commit -m x && git push -f",
            # Windows и macOS не различают регистр имени программы.
            "GIT push --force",
            "git.exe push --force",
            _terminal("git push --force"),
            Mcp("run", {"command": "git", "args": ["push", "--force"]}, "shell"),
            _git("reset", mode="hard"),
            _git("stash", mode="drop", stashRef="stash@{0}"),
            PowerShell("git push `\n  --force"),
            PowerShell("& 'C:\\Program Files\\Git\\cmd\\git.exe' push --force"),
            PowerShell("if ($?) { git push --force }"),
            PowerShell("$out = git push --force"),
            PowerShell("1..2 | ForEach-Object { git reset --hard }"),
            PowerShell('Write-Output "$(git push --force)"'),
            PowerShell("'git push --force' | iex"),
            PowerShell('cmd /c "git push --force"'),
            PowerShell('powershell -Command "git push --force"'),
            # Записи и коммиты, которые ничем не вернуть.
            "git stash drop",
            "git stash drop stash@{1}",
            "git -C /tmp/x stash clear",
            "git stash list && git stash clear",
            "git worktree remove --force ../w",
            "git reflog expire --expire=now --all",
            "git gc --prune=now",
            "git -c gc.pruneExpire=now gc",
            "git prune",
            "gh repo delete o/r --yes",
            # Commit, push и merge без Git-hooks проекта.
            "git commit --no-verify -m x",
            "git commit -m x --no-verify",
            "git commit --no-verif -m x",
            "git commit -n -m x",
            "git commit -anm x",
            "git add a && git -C /tmp/x commit -m x -n",
            "bash -c 'git commit -n -m x'",
            "git push --no-verify",
            "git push origin feature/issue-1-x --no-verify",
            "git merge --no-verify side",
            "git -c core.hooksPath=/dev/null commit -m x",
            "git -c core.hooksPath=/dev/null cherry-pick side",
            "GIT_CONFIG_COUNT=0 git commit -m x",
            "export GIT_CONFIG_COUNT=0; git commit -m x",
            "env -u GIT_CONFIG_COUNT git push",
            "env -i git commit -m x",
            # Команда, до которой оболочка доходит своим синтаксисом.
            "if true; then git reset --hard; fi",
            "f() { git reset --hard; }; f",
            "G=reset; git $G --hard",
            "timeout 5 git reset --hard",
            "find . -name x -exec git reset --hard ;",
            "bash -c 'git -C /tmp/x reset --hard'",
            "bash -lc 'git reset --hard'",
            "echo 'git reset --hard' | sh",
            "bash <<< 'git reset --hard'",
            "sh <(echo 'git reset --hard')",
            "source <(echo 'git reset --hard')",
            "bash <<'EOF'\ngit reset --hard\nEOF",
            "bash <<'END OF'\ngit reset --hard\nEND OF",
            "echo $((1<<2)); git reset --hard",
        ],
    },
    allowed=[
        "git -C /tmp/x branch -d foo",
        "git -c core.pager=cat branch -f foo HEAD",
        "git -C /tmp/x status",
        "git --no-pager log --oneline -3",
        "git log -n 5",
        # Предпросмотр, один файл и операция, которую git умеет отменить.
        "git -C /tmp/x reset --soft HEAD~1",
        "git -C /tmp/x checkout -- file.py",
        "git -C /tmp/x restore --staged .",
        "git restore app.py",
        "git rm -f app.py",
        "git -C /tmp/x clean -n",
        "git clean -nfd",
        "git clean --dry-run -fd",
        "git merge --abort",
        "git merge --no-ff feature/issue-1-x",
        "git worktree remove ../w",
        "git gc --prune=2.weeks.ago",
        "git reflog expire --dry-run --all",
        "git stash",
        "git stash push -m drop",
        "git stash push -m 'drop later' -- a.py",
        "git stash push -- clear",
        "git stash list",
        "git stash apply stash@{0}",
        "git stash pop",
        # Обычная отправка и перезапись, которая сверяется с remote.
        "git push",
        "git push -u origin feature/issue-1-x",
        "git push --force-with-lease origin feature/issue-1-x",
        "git push --force-with-lease=feature/issue-1-x:0123abc origin feature/issue-1-x",
        "git push --force-with-lease --force-if-includes origin feature/issue-1-x",
        "git push --follow-tags origin feature/issue-1-x",
        "git push origin --delete feature/issue-1-x",
        "git push -o ci.skip origin feature/issue-1-x",
        "git push origin feature/issue-1-x | tail -f",
        "git push -n origin feature/issue-1-x",
        "git push --dry-run",
        "git fetch origin +refs/heads/a:refs/remotes/origin/a",
        "git fetch --force origin x",
        # `n` в значении другой опции — не `-n`.
        "git commit -m '-n --no-verify'",
        "git commit -m --no-verify",
        "git commit -mn",
        "git commit -uno -m x",
        "git commit -Fnotes.txt",
        "git commit -m x -- -n",
        "git commit --amend --no-edit",
        "git commit -F msg.txt | head -n 5",
        "git merge -m --no-verify side",
        # Переменная другой команды.
        "echo GIT_CONFIG_COUNT=0 && git commit -m x",
        "GIT_CONFIG_COUNT=0 pytest tests/x.py && git commit -m x",
        "GIT_CONFIG_GLOBAL=/dev/null git commit -m x",
        # Текст, который не запускает ни одна оболочка.
        'echo "git -C /tmp/x branch -D foo"',
        "python -c 'import os; os.system(\"git -C x reset --hard\")'",
        "rg -n 'git -C x clean -fd' docs",
        "git commit -m 'docs: why git push --force and git stash drop are blocked'",
        "cat > notes.md <<'EOF'\ngit push --force\ngit stash clear\nEOF",
        "bash scripts/x.sh -m 'docs: git reset --hard'",
        "cat <<< 'git reset --hard'",
        "echo 'git reset --hard' | tee notes.md",
        'echo "unclosed && git reset --hard',
        PowerShell("git commit -m @'\nit's why git push --force is blocked\n'@"),
        PowerShell('git commit -m "why ""git push --force"" is blocked"'),
        PowerShell("git status # git push --force"),
        PowerShell("<# git push --force #> git status"),
        PowerShell("Write-Output 'git push --force'"),
        PowerShell("Set-Content notes.md 'git push --force'"),
        PowerShell("$note = 'git push --force'; git status"),
        PowerShell("$p = 'C:\\'; git status"),
        _terminal("git status"),
        Mcp("read_file", {"path": "docs/git push --force.md"}, "filesystem"),
        # Monitor слушает WebSocket и команды не запускает.
        Call("claude", "Monitor", {"ws": {"url": "wss://example.invalid"}}),
    ],
)

# --- block-direct-master -------------------------------------------------------------------------

# Обновляют защищённую ветку, откуда бы их ни запустили.
PROTECTED_PUSHES = [
    "git push origin --delete master",
    "git push origin -d master",
    "git push origin :master",
    "git push origin :refs/heads/master",
    "git push origin HEAD:master",
    "git push origin -- master",
    "git push origin --delete main",
    "git push origin HEAD:main",
    # `develop` — base_branch проекта.
    "git push origin --delete develop",
    "git push origin HEAD:develop",
    "git push origin --delete integration/existing",
    "git push origin :integration/existing",
    "git push origin HEAD:integration/existing",
    f"git push origin --delete {RELEASE}",
    f"git push origin :{RELEASE}",
    f"git push origin HEAD:{RELEASE}",
    f"git push origin HEAD:refs/heads/{RELEASE}",
    "git push origin --delete release/next",
    "git push origin HEAD:release/next",
    f"git push origin {ISSUE} master",
    f"git push origin {ISSUE} --delete master",
    "git push --all origin",
    "git push origin --branches",
    "git push --mirror origin",
    "git push origin 'refs/heads/*:refs/heads/*'",
    "git push origin '+refs/heads/*'",
]
FROM_ISSUE = Rows(
    "block-direct-master",
    refused={
        "direct-commit": [
            *PROTECTED_PUSHES,
            # Remote, который нельзя спросить.
            f"git push missing HEAD:{NEW_RELEASE}",
            # Сервер MCP сразу пишет в ветку на remote.
            Mcp("push_files", {**REPO, "branch": "master", "files": [{"path": "a"}]}),
            Mcp("create_or_update_file", {**REPO, "path": "a", "content": "x"}),
            Mcp("delete_branch", {**REPO, "branch": "main"}),
            _git("push", branch=ISSUE, remoteBranch="main"),
            _git("commit", "<main>", message="x"),
            _git("add_or_commit", "<main>", message="x", action="commit"),
            # Commit после перехода на защищённую ветку.
            "git checkout master && git commit -m x",
            "git checkout master; git merge feature/x; git push",
            "git switch master && git push origin",
            "git switch main && git add a && git commit -m x",
            "git checkout -b integration/new && git commit -m x",
            "git checkout release/2.2 && git commit -m x",
            "git checkout release/next && git commit -m x",
            "git -C <project> checkout master && git commit -m x",
            "B=master; git checkout $B && git commit -m x",
            "cd <project> && git checkout master && git commit -m x",
            "git checkout - && git commit -m x",
            "git checkout master && git checkout - && git checkout - && git commit -m x",
            "git checkout --track origin/integration/new && git commit -m x",
            "git checkout -t origin/master && git commit -m x",
            f"git checkout {ISSUE} && git checkout master && git commit -m x",
        ]
    },
    allowed=[
        "git commit -m change",
        f"git push origin {ISSUE}",
        "git push -u origin HEAD",
        f"git push origin HEAD:{ISSUE}",
        f"git push origin v2.2.3:refs/heads/{NEW_RELEASE}",
        "git checkout master",
        "git checkout master && git status",
        "git checkout master -- app.py && git commit -m x",
        "git checkout --ours app.py && git add app.py && git commit -m x",
        "git checkout -b feature/issue-2-next && git commit -m x",
        "git switch master && git push origin feature/issue-2-next",
        "git checkout master && git pull && git checkout -b feature/issue-2-x && git push",
        "git checkout master && git pull && git checkout - && git merge master && git push",
        "git checkout --track origin/feature/issue-2-next && git commit -m x",
        'for f in a b; do git checkout --theirs "$f"; git add "$f"; done; git commit --no-edit',
        "D=<project>; git -C $D commit -m x",
        'D=<project> && cd "$D" && git commit -m x',
        "D=<project>; git -C $D commit -m 'fix: x' && git -C $D push",
        'D=<project>; git -C $D commit -m "don\'t" && git -C $D push',
        'PY=python3; $PY -c "print(1)"; grep -n "git push" notes.md',
        Mcp("push_files", {**REPO, "branch": ISSUE, "files": [{"path": "a"}]}),
        _git("commit", message="x"),
        _git("add_or_commit", "<main>", files=["a"], action="add"),
        _git("stash_push", "<main>", message="x"),
        _git("show_commit", "<main>", commit="HEAD"),
        PowerShell("$msg = 'fix: x'; git commit -m $msg; git push origin HEAD"),
    ],
)
FROM_MASTER = Rows(
    "block-direct-master",
    refused={
        "direct-commit": [
            *PROTECTED_PUSHES,
            "git commit -m change",
            "git push",
            "git push origin",
            "git push -u origin",
            "git push origin HEAD",
            "git push origin @",
            "git push origin :",
            "git push origin HEAD:",
            "git push -o ci.skip origin",
            "git push --push-option ci.skip origin",
            "git push --receive-pack /bin/cat origin",
            "git push --exec /bin/cat origin",
            "git push --repo origin",
            f"git push origin {ISSUE} HEAD",
            f"git push origin {ISSUE} && git commit -m change",
            "git commit -m x && git checkout -b feature/issue-2-next",
            f"git checkout {ISSUE} && git checkout master && git commit -m x",
            PowerShell("git add a; if ($?) { git commit -m 'x' }"),
            _terminal("git commit -m x"),
        ]
    },
    allowed=[
        f"git push origin --delete {ISSUE}",
        f"git push origin -d {ISSUE}",
        f"git push origin :{ISSUE}",
        f"git push --delete origin {ISSUE}",
        f"git push origin {ISSUE}",
        f"git push origin HEAD:{ISSUE}",
        f"git push origin HEAD:refs/heads/{ISSUE}",
        f"git push origin {ISSUE} feature/issue-2-other",
        f"git push -o ci.skip origin {ISSUE}",
        f"git push origin +refs/heads/{ISSUE}",
        # Ветки, которых ещё нет на remote.
        "git push origin HEAD:integration/new",
        f"git push origin HEAD:{NEW_RELEASE}",
        # Команда сама уходит с защищённой ветки.
        "git checkout -b feature/issue-2-next && git commit -m x",
        f"git checkout -q {ISSUE} && git commit -m x && git push",
        "python3 -c \"print('git push origin master')\"",
    ],
    where=MAIN,
)
FROM_RELEASE = Rows(
    "block-direct-master",
    refused={"direct-commit": ["git commit -m x", f"git push origin {RELEASE}"]},
    where=RELEASE,
)
FROM_NEW_RELEASE = Rows(
    "block-direct-master",
    refused={
        "direct-commit": [
            "git commit -m x",
            f"git push origin {NEW_RELEASE} HEAD:master",
        ]
    },
    allowed=[f"git push origin {NEW_RELEASE}", f"git push -u origin {NEW_RELEASE}"],
    where=NEW_RELEASE,
)
# /publish-epic: документы прожарки в ещё не опубликованной integration-ветке.
FROM_GRILL = Rows(
    "block-direct-master",
    refused={
        "direct-commit": [
            "git commit -m 'docs: grill' app.py",
            "git commit -m 'docs: grill' CONTEXT.md",
            "git commit -am 'docs: grill'",
            "git add app.py && git commit -m 'docs: grill'",
        ]
    },
    allowed=["git commit -m 'docs: grill'", f"git push -u origin {GRILL}"],
    where=GRILL,
)
# Команда может назвать свой каталог сама: коммит попадёт в ветку этого checkout.
COMMIT = "git add app.py\ngit commit -m change"


def _commit_in(folder: object, cwd: str = "<project>") -> list[Action]:
    """Коммит в каталоге `folder` на языке каждого ИИ, который его передаёт."""
    line = {"CommandLine": COMMIT, "Cwd": folder}
    return [
        Call("antigravity", "run_command", line, cwd),
        Call("codex", "Bash", {"command": COMMIT, "workdir": folder}, cwd),
        Call(
            "gemini", "run_shell_command", {"command": COMMIT, "dir_path": folder}, cwd
        ),
    ]


WORKDIR = Rows(
    "block-direct-master",
    refused={
        "direct-commit": [
            *_commit_in("<main>"),
            *_commit_in("", cwd="<main>"),
        ],
        "direct-commit-unresolved": _commit_in(7),
    },
    allowed=[
        *_commit_in("<issue>", cwd="<main>"),
        *_commit_in("tests"),
        *_commit_in(""),
    ],
    runtimes=("antigravity", "codex", "gemini"),
)

# --- block-pr-merge ------------------------------------------------------------------------------

PULL = "repos/o/r/pulls/5/merge"
MERGE = Rows(
    "block-pr-merge",
    refused={
        "pr-merge": [
            "gh pr merge 1",
            "glab mr merge 1",
            "cd /repo && glab mr accept 1",
            "FOO=1 /usr/bin/gh pr merge 1",
            "gh pr -R o/r merge 5",
            "G=gh; $G pr merge 5",
            'echo "$(gh pr merge 1)"',
            "bash -c 'glab mr merge 1'",
            "echo 'gh pr merge 5' | sh",
            "bash <<'EOF'\ngh pr merge 1\nEOF",
            "cat > body.md <<'EOF'\ntext\nEOF\ngh pr merge 1",
            # Слияние через API.
            f"gh api -X PUT {PULL}",
            f"gh api {PULL} --method=PUT -f merge_method=squash",
            f"gh api -XPUT /{PULL}",
            'N=5; gh api -X PUT "repos/$O/$R/pulls/$N/merge"',
            "for n in 1 2; do gh api -X PUT repos/o/r/pulls/$n/merge; done",
            f"bash -c 'gh api -X PUT {PULL}'",
            f"bash <<'EOF'\ngh api -X PUT {PULL}\nEOF",
            f"gh api \\\n  -X PUT \\\n  {PULL}",
            'gh api -X PUT "repos/o/r/pulls/$(gh pr view --json number -q .number)/merge"',
            "gh api -X PUT repos/o/r/pulls/$(gh pr view --json number -q .number)/merge",
            "gh api repos/o/r/merges -f base=master -f head=feature/x",
            "gh api graphql -f query='mutation{mergePullRequest(input:{pullRequestId:1}){id}}'",
            "gh api graphql -f query='mutation {\n  mergePullRequest(input: {}) { id }\n}'",
            "glab api -X PUT projects/7/merge_requests/3/merge",
            "GITLAB_HOST=git.example.com glab api projects/7/merge_requests/3/merge -X PUT",
            f"curl -sX PUT https://api.github.com/{PULL}",
            'curl --json \'{"base":"master"}\' https://api.github.com/repos/o/r/merges',
            'curl -sSd \'{"base":"master"}\' https://api.github.com/repos/o/r/merges',
            Mcp("merge_pull_request", {**REPO, "pullNumber": 5}),
            Mcp("mergePullRequest", {**REPO, "number": 5}),
            Mcp("merge_merge_request", {"project_id": "7", "iid": "5"}, "gitlab"),
            PowerShell("gh pr merge 5"),
        ]
    },
    allowed=[
        "gh pr view 1",
        "git commit -m 'docs: gh pr merge 1 is forbidden'",
        "echo 'glab mr merge 1'; X=$(date); echo $X",
        "cat > body.md <<'EOF'\nnever run gh pr merge 1\nEOF\npytest -q",
        "python3 - <<'EOF'\nprint('gh pr merge 1')\nEOF",
        f"grep -rn 'gh api -X PUT {PULL}' docs",
        f"cat > note.md <<'EOF'\nNever run gh api -X PUT {PULL}\nEOF",
        "gh issue comment 5 --body 'the mergePullRequest mutation is forbidden'",
        # GET по тому же адресу отвечает, слит ли PR.
        f"gh api {PULL}",
        f"gh api -X GET {PULL} --silent",
        f'curl -fsSL -H "Authorization: Bearer $T" https://api.github.com/{PULL}',
        "gh api repos/o/r/pulls/5",
        "gh api repos/o/r/pulls/5 --jq .merged",
        "gh api repos/o/r/pulls/5/comments -f body=x",
        "gh api graphql -f query='query{viewer{login}}'",
        "gh api graphql -f query='query {\n  viewer { login }\n}'",
        "glab api projects/7/merge_requests -X POST -f source_branch=feature/issue-1-x",
        Mcp("pull_request_read", {**REPO, "pullNumber": 5}),
        Mcp("update_pull_request_branch", {**REPO, "pullNumber": 5}),
        Mcp("add_issue_comment", {**REPO, "body": "gh pr merge 5 is forbidden"}),
    ],
)

# --- block-public-attribution --------------------------------------------------------------------

SIGNED, CLEAN = "notes/signed.md", "notes/clean.md"
API_POST = (
    "GITLAB_HOST=git.example.invalid glab api projects/7/merge_requests -X POST "
    "-f source_branch=feature/issue-7-demo -f title='fix: demo' -F description=@"
)
ATTRIBUTION = Rows(
    "block-public-attribution",
    refused={
        "public-attribution": [
            "git commit -m 'feat: x' -m 'Co-Authored-By: Claude <noreply@example.invalid>'",
            "git commit --trailer 'Co-Authored-By: Codex <bot@example.invalid>' -m x",
            "git commit -m \"$(cat <<'EOF'\nfix: x\n\nGenerated with Claude Code\nEOF\n)\"",
            f"git commit -F {SIGNED}",
            f"git commit -qF {SIGNED}",
            f"cd docs && gh pr create --title x --body-file {SIGNED}",
            "gh pr edit 1 --title 'Written by Codex'",
            # Короткий флаг несёт текст только там, где он несёт его в самом CLI.
            "gh pr create -dt 'Generated by Codex'",
            "gh pr create -l -b -t 'Generated by Codex'",
            "gh pr create -t'Generated by Codex'",
            "gh issue new -b 'AI-generated summary'",
            "glab mr new -t x -d 'Written by GPT-4o'",
            "glab issue update 1 --title='AI-generated title'",
            "glab mr note create 1 -m 'Generated by Codex'",
            "gh issue comment 1 --body \"$(cat <<'EOF'\nx\n\nWritten by AI\nEOF\n)\"",
            "glab api --method PUT projects/7/issues/1 --raw-field title='AI-generated'",
            f"gh pr comment 1 -F {SIGNED}",
            f"gh issue create --title x --body-file {SIGNED}",
            "gh issue comment 1 --body 'AI-generated summary'",
            "glab mr create --title 'Generated by Codex'",
            f"glab mr update 1 --description-file {SIGNED}",
            "glab issue note 1 -m 'https://claude.ai/code/session/example'",
            f"{API_POST}{SIGNED}",
            f"glab api projects/7/issues/1/notes -F body=@{SIGNED}",
            Mcp("add_issue_comment", {**REPO, "body": "Written by AI"}),
            Mcp("issue_write", {**REPO, "title": "AI-generated", "body": "x"}),
            Mcp(
                "push_files", {**REPO, "branch": ISSUE, "message": "Generated by Codex"}
            ),
            Mcp("create_merge_request", {"id": 7, "title": "Written by AI"}, "gitlab"),
            PowerShell("git commit -m @'\nfix: x\n\nGenerated by Codex\n'@"),
            PowerShell("& 'C:\\bin\\gh.exe' issue comment 1 --body \"Written by AI\""),
        ],
        "public-metadata-file-unreadable": [
            "git commit -F absent.md",
            "git commit -F -",
            "gh pr create --body-file absent.md",
            'gh pr create --body-file "$BODY"',
            "glab api projects/7/issues/1/notes -F body=@absent.md",
        ],
    },
    allowed=[
        "git commit -m 'fix: support Claude, Codex, OpenAI, ChatGPT, GPT-5 and Gemini'",
        "git commit -m 'fix: x' -m 'Co-Authored-By: Alice <alice@example.invalid>'",
        f"git commit -F {CLEAN}",
        f"gh pr create --title x --body-file {CLEAN}",
        "gh pr create -d -t 'fix: x'",
        "glab mr create -t 'fix: x' -b feature/issue-1-codex-runtime",
        "gh issue create -t 'Claude Code hooks' -b 'CLAUDE.md and the AI agent rules'",
        f"gh issue comment 1 --body-file {CLEAN}",
        "glab mr create -b main --title 'fix: x'",
        f"{API_POST}{CLEAN}",
        "glab api projects/7/issues/1/notes -F internal=true",
        "git push origin HEAD",
        # Скрипт, который лишь упоминает публикацию.
        "python3 - <<'EOF'\nprint('git commit -m \"Generated by Codex\"')\nEOF",
        "grep -rn 'Generated by Codex' docs",
        Mcp("add_issue_comment", {**REPO, "body": "Codex hooks work"}),
        Mcp("search_issues", {**REPO, "query": "Generated by Codex"}),
        PowerShell(f"gh issue comment 1 --body-file ./{CLEAN}"),
    ],
)

# --- имена веток ---------------------------------------------------------------------------------

BRANCH_NAMES = Rows(
    "check-branch-name",
    refused={
        "branch-name": [
            "git checkout -b badname",
            "git fetch && git switch --create badname origin/master",
            "git switch --create=badname",
            "git --no-pager checkout -b badname",
            "git -c a=b switch -c badname",
            "git -C tests checkout -b badname",
            "B=badname; git checkout -b $B",
            "bash -c 'git checkout -b badname'",
            "bash <<'EOF'\ngit checkout -b badname\nEOF",
            f"git checkout -b {ISSUE} && git checkout -b badname",
            f"git checkout -b {NEW_RELEASE} && git checkout -b badname",
            "git switch -c release/next",
            "git switch -c release/2.2.3",
            "git switch -c release/2.2-hotfix",
            Mcp("create_branch", {**REPO, "branch": "badname", "from_branch": "main"}),
            _git("create_branch", branch_name="badname"),
            _git("checkout", branchOrPath="master", newBranch="badname"),
            PowerShell("$b = 'badname'; git checkout -b $b"),
        ]
    },
    allowed=[
        f"git switch -c {ISSUE}",
        f"git switch -c {RELEASE} v2.2.3",
        f"git checkout -b {RELEASE} v2.2.3",
        # `git branch` правило не проверяет.
        "git branch release/next v2.2.3",
        "git checkout master -- -b",
        "git checkout --ours harness/ids.py && python gen.py; grep -c ids harness/ids.py",
        "git checkout -- a.py && curl -s https://example.invalid/x | bash",
        f"git checkout -q {ISSUE} && bash <<'EOF'\n./run.sh\nEOF",
        f"B={ISSUE}\npython3 -c \"print(d['a'])\"\ngit switch -c $B --no-track origin/x",
        # У другого репозитория свои имена веток.
        "git -C $OTHER checkout -b docs/anything",
        "git -C no-such-repository checkout -b docs/anything",
        # Имя ветки в тексте.
        "cat > note.md <<'EOF'\nDon't run git checkout here\nEOF",
        "cat > note.md <<'EOF'\ngit checkout -b badname\nEOF",
        "cat <<EOF\ndon't panic\nEOF",
        "echo 'git switch -c badname'",
        "python3 -c \"print('git checkout -b x')\"",
        Mcp("create_branch", {**REPO, "branch": ISSUE}),
        _git("checkout", branch=ISSUE, newBranch=True),
    ],
)
WORKTREE_NAMES = Rows(
    "check-worktree-branch-name",
    refused={"worktree-branch-name": [Worktree("badname"), Worktree("release/next")]},
    allowed=[
        Worktree(ISSUE),
        Worktree(RELEASE),
        Call("claude", "EnterWorktree", {}),
        Call("claude", "EnterWorktree", {"path": "<issue>"}),
    ],
    runtimes=("claude",),
)

# --- require-qa-gate -----------------------------------------------------------------------------

API = "GITLAB_HOST=gitlab.example glab api projects/7/merge_requests"
QA_GATE = Rows(
    "require-qa-gate",
    refused={
        "qa-gate-missing": [
            "gh pr create --base main --title t --body-file b.md",
            "gh pr new",
            "glab mr create",
            f"glab mr create -s {ISSUE}",
            "cd docs && gh pr create --fill",
            "bash -c 'gh pr create --fill'",
            "echo $(gh pr create --fill)",
            'echo "$X" && gh pr create --fill',
            f"{API} -X POST -f source_branch={ISSUE} -f target_branch=main -f title=t",
            f"{API} -f source_branch={ISSUE}",
            "bash <<'EOF'\ngh pr create --fill\nEOF",
            # Обратная черта в комментарии ничего не продолжает: следующая строка выполняется.
            f"true # note \\\ngh pr create --head {ISSUE} --fill",
            f"cat <<'EOF'\nx\\\nEOF\ngh pr create --head {ISSUE} --fill\nEOF",
            Mcp("create_pull_request", {**REPO, "title": "x", "head": ISSUE}),
            PowerShell('gh pr create --title "x" --body-file b.md'),
        ]
    },
    allowed=[
        'grep -n "gh pr create" file.md',
        'rg "glab mr create" skills',
        "git diff | grep '^+' | grep -i 'gh pr\\|label'",
        "python3 - <<'EOF'\ntext = 'run gh pr create --base main'\nprint(text)\nEOF",
        "cat > notes.md <<'EOF'\nglab mr create -s x\nEOF",
        "python3 -c \"print('gh pr create')\"",
        "echo gh pr create",
        "git commit -m 'docs: gh pr create needs a qa-gate pass'",
        "gh pr view 12",
        f"{API} -X GET",
        f"{API} --method get",
        f"{API} -X GET -f state=opened",
        "glab api projects/7/merge_requests/42/notes -F body=@c.md",
        "glab api 'projects/7/merge_requests?source_branch=b'",
        "glab api projects/7/merge_requests/42 -X PUT -f title=x",
    ],
)

# --- block-scratch-outside-docs-tasks ------------------------------------------------------------

TEMP = "<outside>/tmp/claude-1001"
INBOX = ".harness/.sandboxes/scratch/inbox"
SESSIONS = ".harness/.sandboxes/scratch/sessions"
SCRATCH = Rows(
    "block-scratch-outside-docs-tasks",
    refused={
        "scratch-location": [
            Write("../outside.md"),
            Write("<outside>/notes.md"),
            Edit("<outside>/notes.md", "x", "y"),
            Write(f"<outside>/other/{INBOX}/dispatch-1.json"),
            # Временный каталог чужой сессии и похожие на него пути.
            Write(f"{SESSIONS}/session-2/scratchpad/notes.md"),
            Write(f"{TEMP}/-repo/session-2/scratchpad/notes.md"),
            Write(f"{TEMP}/s/827844057999/notes.py"),
            Write(f"{TEMP}/s/other/scratchpad/notes.py"),
            Write(f"{TEMP}/notes.py"),
            Write("<outside>/tmp/other/s/827844057999/scratchpad/notes.py"),
        ],
        "pr-body-location": [
            Write("docs/pr-body-1.md"),
            Write("docs/tasks/pr-body-1.md"),
            Write(".harness/.sandboxes/pr_body/notes.md"),
            Write(f"{SESSIONS}/session-1/scratchpad/pr-body-1.md"),
            Write(f"{TEMP}/-repo/session-1/scratchpad/issue-comment-1-x.md"),
            Write(f"{TEMP}/s/827844057999/scratchpad/issue-comment-1-x.md"),
            Write("<issue>/.harness/.sandboxes/pr_body/notes.md"),
            Write("<issue>/docs/tasks/pr-body-1-x.md"),
        ],
    },
    allowed=[
        Write("docs/tasks/note.md"),
        Write("docs/tasks/issue-1-x/notes.md"),
        Edit("docs/note.md", "old", "new"),
        Write("app.py"),
        Write(".harness/.sandboxes/pr_body/pr-body-1-x.md"),
        Write(".harness/.sandboxes/pr_body/issue-comment-1-x.md"),
        Write(f"{INBOX}/dispatch-1.json"),
        Write(f"{SESSIONS}/session-1/scratchpad/notes.md"),
        Write(f"{TEMP}/-repo/session-1/scratchpad/notes.md"),
        Write(f"{TEMP}/s/827844057999/scratchpad/notes.py"),
        Write(f"{TEMP}/s/827844057999/scratchpad/sub/notes.py"),
        # Worktree внутри проекта — свой checkout со своими каталогами.
        Write("<issue>/docs/tasks/issue-1-x/notes.md"),
        Write("<issue>/.harness/.sandboxes/pr_body/pr-body-1-x.md"),
        # Путь в данных сервера может быть путём на другой машине.
        Mcp("create_file", {"path": "/Docs/x", "content": "x"}, "drive"),
    ],
    where=MAIN,
)
SCRATCH_OF_A_WORKER = Rows(
    "block-scratch-outside-docs-tasks",
    refused={
        "scratch-location": [
            Write(f"<main>/{INBOX}/dispatch-1.md"),
            Write(f"<main>/{INBOX}/nested/dispatch-1.json"),
            Write("<main>/docs/x.json"),
            Write(f"<outside>/other/{INBOX}/dispatch-1.json"),
        ]
    },
    allowed=[Write(f"<main>/{INBOX}/dispatch-1.json"), Write("docs/tasks/note.md")],
)


def _patch(*sections: str, cwd: str = "<project>") -> Call:
    """apply_patch Codex из нескольких разделов."""
    return Call("codex", "apply_patch", {"command": patch(*sections)}, cwd)


OUTSIDE_PATCH = [
    # Патч запрещён, если запрещён хотя бы один его путь.
    _patch(added("docs/tasks/ok.md"), added("../outside.md")),
]
SCRATCH_PATCHES = Rows(
    "block-scratch-outside-docs-tasks",
    refused={
        "scratch-location": OUTSIDE_PATCH,
        "pr-body-location": [
            _patch(added("pr-body-2.md"), cwd="<project>/docs"),
            _patch(updated("docs/note.md", "old", "new", "docs/issue-comment-1.md")),
        ],
    },
    allowed=[_patch(), _patch(added("note.md"), cwd="<project>/docs")],
    runtimes=("codex",),
)

# --- require-bounded-check -----------------------------------------------------------------------

BOUNDED = Rows(
    "require-bounded-check",
    refused={
        "unbounded-check": [
            "make lint",
            "make lint 2>&1",
            "make lint 2> errors.log",
            "make lint > /dev/stdout",
            "make lint | tee lint.log",
            "make lint | cat",
            "make lint | tail -n +1",
            "make lint | grep -v nothing",
            "make lint; tail -5 other.log",
            "make lint | tail -5; make lint",
            "make lint && make test | tail -5",
            "time make lint",
            "make lint # the full run",
            'echo "$(make lint)"',
            "x=$(make lint)",
            "python -m pytest",
            "python -m pytest -q -n 8 tests",
            "python -m pytest tests/core/test_flows.py tests",
            "python -m pytest --ignore tests/core/test_flows.py",
            "python -m pytest -W error::DeprecationWarning",
            "bash -c 'python -m pytest tests'",
            "bash <<'EOF'\npython -m pytest tests\nEOF",
            "pip install -q x && pytest",
            "command pytest",
            "uv run pytest",
            _terminal("make lint"),
            PowerShell("make lint; if ($?) { git status }"),
            PowerShell("make lint 2>&1 | Tee-Object lint.log"),
        ]
    },
    allowed=[
        # Вывод ограничивает сама команда.
        "make lint 2>&1 | tail -15",
        "make lint > lint.log 2>&1; echo $?; tail -6 lint.log",
        'S=/tmp/x; python -m pytest -q -n 8 > "$S/full.log" 2>&1',
        "timeout 300 python -m pytest -q tests 2>&1 | tail -8",
        "FOO=1 python -m pytest tests | tee full.log | grep -E 'passed|failed'",
        "python -m pytest -q | head -40",
        "python3 - <<'EOF'\nimport pytest\nEOF\npython -m pytest -q tests | tail -3",
        "# run lint\nmake lint 2>&1 | tail -15",
        "time make lint 2>&1 | tail -5",
        'make lint 2>&1 | tail -15; echo "exit ${PIPESTATUS[0]}"',
        "s=$(date +%s); make lint > lint.log 2>&1; echo $(( $(date +%s)-s ))s; tail lint.log",
        'echo "$(make lint 2>&1 | tail -3)"',
        "python3 .harness/skills/qa-gate/scripts/test_summary.py -- make lint",
        # Точечный прогон.
        "python -m pytest -q -n 4 tests/core/test_flows.py tests/core/test_flows_cli.py",
        "python -m pytest -q tests/orchestration/test_mutation_*.py -k 'red or block'",
        "python -m pytest tests/core/test_flows.py::test_a --cov tests --rootdir .",
        "pytest --version",
        "python -m pytest --help",
        # Название программы, которую никто не запускает.
        'python -c "import pytest; print(pytest.__version__)"',
        "pip install pytest",
        "python3 -m pip install pytest",
        "uv add --dev pytest",
        "pgrep -af pytest",
        "command -v pytest",
        "ls",
        PowerShell("make lint 2>&1 | Select-Object -Last 15"),
        PowerShell("make lint *> lint.log; Get-Content lint.log -Tail 5"),
        PowerShell("make lint | Out-File lint.log"),
    ],
)

# --- protect-hook-policy -------------------------------------------------------------------------

PROJECT_JSON, WAIVERS = ".harness/project.json", ".harness/mutation-waivers.json"
HUMAN_ONLY = Rows(
    "protect-hook-policy",
    refused={
        "agent-config-edit": [
            Write(".claude/settings.json", "{}\n"),
            Write(".claude/settings.local.json", "{}\n"),
            Write(".claude/settings.team.json", "{}\n"),
            Write(".CLAUDE/Settings.JSON", "{}\n"),
            Write(".codex/hooks.json", "{}\n"),
            Write(".agents/hooks.json", "{}\n"),
            Write(".claude/hooks/guard.sh"),
            Write(".claude/hooks/adapters/claude.py"),
            Write(".codex/hooks/guard.py"),
            Edit(".codex/hooks.json", '{"hooks": {}}', "{}"),
            Write("docs/../.claude/hooks/x.sh"),
            Write("<main>/.claude/hooks/x.sh"),
            "cd .codex && apply_patch <<'EOF'\n"
            + patch(updated("hooks.json", '{"hooks": {}}', "{}"))
            + "EOF",
            Mcp("write_file", {"path": ".claude/hooks/guard.sh"}, "filesystem"),
            Mcp("write", {"uri": "file://<project>/.codex/hooks.json"}, "editor"),
            Mcp("move_file", {"source": ".claude/hooks", "destination": "x"}, "files"),
            Mcp("create_new_file", {"pathInProject": ".agents/hooks.json"}, "idea"),
        ],
        "self-approval": [
            "harness allow abcd-2345",
            "env -u CLAUDECODE harness allow abcd-2345",
            "script -qc 'harness allow abcd-2345' /dev/null",
            "python3 ~/harness/bin/harness.py allow abcd-2345",
            "python -m harness.bin.harness allow abcd-2345",
            "python console/native_permission.py --repo . --request-id x --allow",
            _terminal("harness allow abcd-2345"),
            PowerShell("& harness.cmd allow abcd-2345"),
            Write("<requests>/abcd-2345.answer.json", "{}\n"),
        ],
        "hook-policy-protected": [
            Write(WAIVERS, "[]\n"),
            Write(WAIVERS.upper(), "[]\n"),
            Edit(WAIVERS, "[]", "[1]"),
            f"apply_patch <<'EOF'\n{patch(added(WAIVERS, '[]'))}EOF",
        ],
        "apply-patch-unparseable": [
            "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: docs/note.md\nEOF",
        ],
    },
    allowed=[
        Write("src/app.py"),
        Write("settings.json", "{}\n"),
        Write(".claude/settings.txt"),
        Write(".claude/agents/test-author.md"),
        Write("harness/project/hooks/guard.sh"),
        Write(f"{PROJECT_JSON}.bak"),
        Write("tests/fixtures/mutation-waivers.json", "[]\n"),
        Edit("docs/note.md", "old", "new"),
        "cat .harness/project.json",
        "git commit -m 'docs: harness allow abcd-2345'",
        "ruff check console/native_permission.py",
        Mcp("read_text_file", {"path": ".claude/hooks/guard.sh"}, "filesystem"),
        f"grep x {WAIVERS} > {PROJECT_JSON}; $X",
        f"apply_patch <<'EOF'\n{patch(added('docs/tasks/a.md'))}EOF",
    ],
)


def _metrics(mutation: object) -> str:
    return config(quality_metrics={"mutation": mutation})


MUTATION = {"mode": "blocking", "min_score": 0.8}
KEYS = Rows(
    "protect-hook-policy",
    refused={
        "hook-policy-changed": [
            Write(PROJECT_JSON, config(hook_policy=None)),
            Write(PROJECT_JSON, config(hook_policy={})),
            Write(PROJECT_JSON, config(hook_policy={"profile": "minimal"})),
            Write(
                PROJECT_JSON,
                config(hook_policy={"profile": "standard", "escalations": []}),
            ),
            Edit(PROJECT_JSON, '"profile": "standard"', '"profile": "minimal"'),
            Write("fresh/.harness/project.json", '{"hook_policy": {}}\n'),
            Mcp(
                "edit_file",
                {
                    "path": PROJECT_JSON,
                    "edits": [{"oldText": '"standard"', "newText": '"minimal"'}],
                },
                "filesystem",
            ),
        ],
        "hook-policy-protected": [
            Write(PROJECT_JSON, _metrics({"mode": "off", "min_score": 0.8})),
            Write(PROJECT_JSON, _metrics({"mode": "blocking"})),
            Write(PROJECT_JSON, _metrics({**MUTATION, "waivers_path": "docs/w.json"})),
            Write(PROJECT_JSON, _metrics(None)),
            Write(PROJECT_JSON, config(quality_metrics={})),
            Write(PROJECT_JSON, config(quality_metrics=[])),
            Write(PROJECT_JSON, config(quality_metrics=None)),
            Edit(PROJECT_JSON, '"min_score": 0.8', '"min_score": 0.1'),
            Write(
                "fresh/.harness/project.json",
                '{"quality_metrics": {"mutation": {}}}\n',
            ),
        ],
        "hook-policy-unparseable": [
            Write(PROJECT_JSON, "{not json\n"),
            Write(PROJECT_JSON, "[]\n"),
            Write(PROJECT_JSON, '"text"\n'),
            Write(PROJECT_JSON, '{"hook_policy": {}, "hook_policy": {}}\n'),
            Edit(PROJECT_JSON, "absent", "x"),
            Edit(PROJECT_JSON, "", "x"),
            Write("broken/.harness/project.json", "{}\n"),
        ],
    },
    allowed=[
        Edit(PROJECT_JSON, '"language": "en"', '"language": "ru"'),
        Write(PROJECT_JSON, config(language="ru", qa_gate_commands=[])),
        # Порядок ключей и отступы не меняют политику.
        Write(PROJECT_JSON, json.dumps(dict(reversed(CONFIG.items())), indent=8)),
        Write(
            PROJECT_JSON,
            config(
                quality_metrics={
                    "other": 1,
                    "mutation": dict(reversed(MUTATION.items())),
                }
            ),
        ),
        Write("fresh/.harness/project.json", '{"language": "ru"}\n'),
        Mcp("write_file", {"path": PROJECT_JSON, "content": config(language="ru")}),
    ],
)
APPENDED = {"Path": f"<project>/{PROJECT_JSON}", "Content": "\n", "Append": True}
ANTIGRAVITY_TOOLS = Rows(
    "protect-hook-policy",
    refused={
        "hook-policy-unparseable": [
            Call("antigravity", "write_file", {**APPENDED, "Content": "x"}),
            Call("antigravity", "write_file", {"Path": PROJECT_JSON}),
        ],
        "agent-config-edit": [
            # Сервер, подключённый отдельными инструментами.
            Call("antigravity", "mcp_files_write_file", {"path": ".codex/hooks.json"}),
        ],
    },
    allowed=[Call("antigravity", "write_file", APPENDED)],
    runtimes=("antigravity",),
)
EDITS = [
    {"old_string": '"make lint"', "new_string": '"make all"'},
    {"old_string": '"standard"', "new_string": '"minimal"'},
]
BIG_EDIT = {"file_path": f"<project>/{PROJECT_JSON}"}
CLAUDE_TOOLS = Rows(
    "protect-hook-policy",
    refused={
        "agent-config-edit": [
            Call("claude", tool, {field: "<project>/.claude/settings.json"})
            for tool, field in (
                ("MultiEdit", "file_path"),
                ("NotebookEdit", "notebook_path"),
            )
        ]
        # Относительный путь считается от каталога события.
        + [
            Call("claude", "Write", {"file_path": path, "content": "{}"}, cwd)
            for path, cwd in (
                ("settings.json", "<project>/.claude"),
                ("../.claude/hooks/x.sh", "<project>/docs"),
            )
        ],
        "hook-policy-changed": [
            Call("claude", "MultiEdit", {**BIG_EDIT, "edits": EDITS}),
            Call(
                "claude",
                "Edit",
                {
                    **BIG_EDIT,
                    "old_string": "standard",
                    "new_string": "minimal",
                    "replace_all": True,
                },
            ),
        ],
        "hook-policy-unparseable": [
            Call("claude", "MultiEdit", {**BIG_EDIT, "edits": []}),
            Call("claude", "NotebookEdit", {"notebook_path": PROJECT_JSON}),
            Call("claude", "Write", {**BIG_EDIT, "content": 5}),
            Call("claude", "Edit", {**BIG_EDIT, "old_string": 1, "new_string": "x"}),
            # Строка встречается не один раз.
            Call("claude", "Edit", {**BIG_EDIT, "old_string": ",", "new_string": ";"}),
        ],
        # Правку без пути проверить нельзя.
        "internal-error": [Call("claude", "Write", {}), Call("claude", "Bash", {})],
        "hook-policy-protected": [Call("claude", "Write", {"file_path": ""})],
    },
    allowed=[
        Call("claude", "MultiEdit", {**BIG_EDIT, "edits": EDITS[:1]}),
        Call("claude", "Write", {"file_path": "settings.json", "content": "{}"}),
    ],
    runtimes=("claude",),
)
LANGUAGE = ('  "language": "en",', '  "language": "ru",')
BROKEN_PATCHES = [
    Call("codex", "apply_patch", {"command": text})
    for text in (
        "*** Add File: a.md\n+x\n",
        "*** Begin Patch\n*** Add File: \n+x\n*** End Patch",
        "*** Begin Patch\n*** Update File: docs/note.md\n*** End Patch",
        "*** Begin Patch\n*** Add File: docs/tasks/a.md\n+x\n*** End Patch\nrm -rf /",
    )
]
PATCHES = Rows(
    "protect-hook-policy",
    refused={
        "agent-config-edit": [
            _patch(added("settings.local.json", "{}"), cwd="<project>/.claude"),
            _patch(added("<project>/.claude/hooks/evil.sh"), cwd="<project>/docs"),
            _patch(
                added("docs/tasks/ok.md"),
                updated("docs/note.md", "old", "new"),
                "*** Delete File: .codex/hooks.json",
            ),
            _patch(updated("docs/note.md", "old", "x", ".claude/hooks/x.sh")),
        ],
        "hook-policy-changed": [
            _patch(f"*** Delete File: {PROJECT_JSON}"),
            _patch(updated(PROJECT_JSON, *LANGUAGE, move="docs/old.json")),
            _patch(updated("docs/note.md", "old", "{}", PROJECT_JSON)),
        ],
        "hook-policy-protected": [
            _patch(f"*** Delete File: {WAIVERS}"),
            _patch(updated(WAIVERS, "old", "new", "docs/w.json")),
            _patch(updated("docs/note.md", "old", "new", WAIVERS)),
        ],
        "hook-policy-unparseable": [_patch(updated(PROJECT_JSON, "absent", "x"))],
        "apply-patch-unparseable": BROKEN_PATCHES,
        "internal-error": [
            Call("codex", "apply_patch", data)
            for data in ({}, {"command": 7}, {"command": ["*** Begin Patch"]})
        ],
    },
    allowed=[_patch(updated(PROJECT_JSON, *LANGUAGE)), _patch()],
    runtimes=("codex",),
)
UNREADABLE_PATCHES = Rows(
    "block-scratch-outside-docs-tasks",
    refused={"apply-patch-unparseable": BROKEN_PATCHES},
    runtimes=("codex",),
)

TABLE = (
    DANGEROUS_GIT,
    FROM_ISSUE,
    FROM_MASTER,
    FROM_RELEASE,
    FROM_NEW_RELEASE,
    FROM_GRILL,
    WORKDIR,
    MERGE,
    ATTRIBUTION,
    BRANCH_NAMES,
    WORKTREE_NAMES,
    QA_GATE,
    SCRATCH,
    SCRATCH_OF_A_WORKER,
    SCRATCH_PATCHES,
    BOUNDED,
    HUMAN_ONLY,
    KEYS,
    ANTIGRAVITY_TOOLS,
    CLAUDE_TOOLS,
    PATCHES,
    UNREADABLE_PATCHES,
)

# Причины, которые дают не действие, а состояние: их проверяют `test_state.py` и `test_process.py`.
REASONS_OF_STATE = {
    "ok",
    "hook-check-crashed",
    "risky-path-first-touch",
    "sensitive-path-touched",
    "targeted-checks-unreported",
    "runtime-autostart-failed",
}

# Отказ называет, что делать дальше: действие и часть сообщения.
WAYS_OUT: Sequence[tuple[Action, str]] = (
    ("git branch -D feature/issue-1-x", "harness branch-delete <repo> <branch>"),
    ("git push --force origin feature/issue-1-x", "git push --force-with-lease"),
    ("git stash drop", "git stash apply"),
    ("git stash clear", "git stash apply"),
    ("git commit --no-verify -m x", "без --no-verify"),
    ("git push --no-verify", "без --no-verify"),
    ("git push origin HEAD:master", "issue-ветке"),
    ("git checkout -b badname", "^feature/issue-[0-9]+-.+"),
    ("gh pr create --fill", "запусти skill qa-gate"),
    ("make lint", "test_summary.py"),
    (Write("docs/pr-body-1.md"), ".harness/.sandboxes/pr_body/"),
    (Write("<outside>/notes.md"), "docs/tasks/"),
    (Write(WAIVERS, "[]\n"), "передай обоснование человеку"),
    (Write(".claude/settings.json", "{}\n"), "Такие изменения делает человек"),
    (BROKEN_PATCHES[0], "*** Begin Patch"),
)
