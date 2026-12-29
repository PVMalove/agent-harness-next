"""block-pr-merge at its process seam: a command that starts a PR merge is blocked in every hook
profile, and merge text that is only data passes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.orchestration.hook_policy import parse_hook_response

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"
HOOK_FILES = (
    "block-pr-merge.sh",
    "pr_commands.py",
    "shell_parser.py",
    "hook-envelope.sh",
    "hook_response.py",
)
BASH = shutil.which("bash")
PROFILES = ("minimal", "standard", "strict")
# Split, so that a shell search of this file does not trip the hook it tests.
MERGE = "gh pr " + "merge 1"
GLAB_MERGE = "glab mr " + "merge 1"
GLAB_ACCEPT = "glab mr " + "accept 1"

pytestmark = pytest.mark.skipif(BASH is None, reason="the hook is a bash script")

ALLOWED = [
    "cat > body.md <<'EOF'\nnever run " + MERGE + "\nEOF\npytest -q",
    "python3 - <<'EOF'\nprint('" + MERGE + "')\nEOF",
    "git commit -m 'docs: " + MERGE + " is forbidden'",
    "echo '" + GLAB_MERGE + "'; X=$(date); echo $X",
    "gh pr view 1",
]
BLOCKED = [
    "gh pr -R o/r merge 5",
    "echo 'gh pr merge 5' | sh",
    "G=gh; $G pr merge 5",
    MERGE,
    GLAB_MERGE,
    "cd /repo && " + GLAB_ACCEPT,
    "FOO=1 /usr/bin/" + MERGE,
    'echo "$(' + MERGE + ')"',
    "bash -c '" + GLAB_MERGE + "'",
    "bash <<'EOF'\n" + MERGE + "\nEOF",
    "cat > body.md <<'EOF'\ntext\nEOF\n" + MERGE,
]


PULL = "repos/o/r/pulls/5/" + "merge"
MUTATION = "mutation{" + "mergePullRequest(input:{pullRequestId:1}){clientMutationId}}"
API_BLOCKED = [
    f"gh api -X PUT {PULL}",
    f"gh api {PULL} --method=PUT -f merge_method=squash",
    f"gh api -XPUT /{PULL}",
    f'N=5; gh api -X PUT "repos/$O/$R/pulls/$N/{"merge"}"',
    f"for n in 1 2; do gh api -X PUT repos/o/r/pulls/$n/{'merge'}; done",
    f"bash -c 'gh api -X PUT {PULL}'",
    f"bash <<'EOF'\ngh api -X PUT {PULL}\nEOF",
    f"gh api \\\n  -X PUT \\\n  {PULL}",
    "gh api repos/o/r/merges -f base=master -f head=feature/x",
    f"gh api graphql -f query='{MUTATION}'",
    f"glab api -X PUT projects/7/merge_requests/3/{'merge'}",
    f"GITLAB_HOST=git.example.com glab api projects/7/merge_requests/3/{'merge'} -X PUT",
    f"curl -sX PUT https://api.github.com/{PULL}",
    'curl --json \'{"base":"master"}\' https://api.github.com/repos/o/r/merges',
    'curl -sSd \'{"base":"master"}\' https://api.github.com/repos/o/r/merges',
    "gh api graphql -f query='mutation {\n  mergePullRequest(input: {}) { clientMutationId }\n}'",
    'gh api -X PUT "repos/o/r/pulls/$(gh pr view --json number -q .number)/merge"',
    "gh api -X PUT repos/o/r/pulls/$(gh pr view --json number -q .number)/merge",
]
API_ALLOWED = [
    # A GET of the same address answers whether the PR is merged.
    f"gh api {PULL}",
    f"gh api -X GET {PULL} --silent",
    "gh api repos/o/r/pulls/5",
    "gh api repos/o/r/pulls/5 --jq .merged",
    "gh api repos/o/r/pulls/5/comments -f body=x",
    "gh api graphql -f query='query{viewer{login}}'",
    "gh api graphql -f query='query {\n  viewer { login }\n}'",
    # `-f` of curl is `--fail`, not a field: a plain GET.
    f'curl -fsSL -H "Authorization: Bearer $T" https://api.github.com/{PULL}',
    "glab api projects/7/merge_requests -X POST -f source_branch=feature/issue-1-x",
    f"grep -rn 'gh api -X PUT {PULL}' docs",
    f"cat > note.md <<'EOF'\nNever run gh api -X PUT {PULL}\nEOF",
    "gh issue comment 5 --body 'the mergePullRequest mutation is forbidden'",
]


@pytest.fixture(scope="module")
def hooks(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """block-pr-merge.sh installed in one project per hook profile."""
    installed: dict[str, Path] = {}
    for profile in PROFILES:
        project = tmp_path_factory.mktemp(profile) / "project"
        target = project / ".claude" / "hooks"
        target.mkdir(parents=True)
        for name in HOOK_FILES:
            shutil.copy2(HOOKS / name, target / name)
        (project / ".harness").mkdir()
        (project / ".harness" / "project.json").write_text(
            json.dumps({"hook_policy": {"profile": profile}}), encoding="utf-8"
        )
        installed[profile] = target / "block-pr-merge.sh"
    return installed


def _verdict(hook: Path, command: str) -> tuple[int, str, str, str]:
    """(exit code, decision, reason_code, profile) of the hook for a Bash command."""
    project = hook.parents[2]
    done = subprocess.run(
        [str(BASH), str(hook)],
        input=json.dumps({"tool_input": {"command": command}}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        cwd=project,
        check=False,
        timeout=60,
    )
    verdict = parse_hook_response(done.stderr)
    return (
        done.returncode,
        str(verdict["decision"]),
        str(verdict["reason_code"]),
        str(verdict["profile"]),
    )


@pytest.mark.parametrize("command", ALLOWED)
def test_merge_text_as_data_is_allowed(hooks: dict[str, Path], command: str) -> None:
    assert _verdict(hooks["standard"], command)[:3] == (0, "allow", "ok")


@pytest.mark.parametrize("command", BLOCKED)
def test_a_real_merge_is_blocked(hooks: dict[str, Path], command: str) -> None:
    assert _verdict(hooks["standard"], command)[:3] == (2, "block", "pr-merge")


@pytest.mark.parametrize("profile", PROFILES)
def test_no_profile_allows_a_merge(hooks: dict[str, Path], profile: str) -> None:
    assert _verdict(hooks[profile], MERGE) == (2, "block", "pr-merge", profile)


@pytest.mark.parametrize("command", API_BLOCKED)
def test_a_merge_through_the_api_is_blocked(
    hooks: dict[str, Path], command: str
) -> None:
    assert _verdict(hooks["standard"], command)[:3] == (2, "block", "pr-merge")


@pytest.mark.parametrize("command", API_ALLOWED)
def test_other_api_calls_are_allowed(hooks: dict[str, Path], command: str) -> None:
    assert _verdict(hooks["standard"], command)[:3] == (0, "allow", "ok")
