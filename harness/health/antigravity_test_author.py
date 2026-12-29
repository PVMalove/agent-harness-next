"""Antigravity CLI proposes one test-file edit; the harness applies and runs it in isolation."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from difflib import unified_diff
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from harness.health import (
    isolated_runner,
    isolated_runner_mutant,
    isolated_runner_test_diff,
)

LIMIT = 128 * 1024
TEST_FILE = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+")
EFFORT_LEVELS = frozenset({"none", "low", "medium", "high", "xhigh", "max"})
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        key: {"type": "string"} for key in ("path", "before", "after", "test_id")
    },
    "required": ["path", "before", "after", "test_id"],
    "additionalProperties": False,
}
READONLY_SETTINGS = {
    "allowNonWorkspaceAccess": False,
    "enableTerminalSandbox": True,
    "permissions": {
        "deny": [
            "run_command(*)",
            "write_file(*)",
            "edit_file(*)",
            "search_web(*)",
        ]
    },
}


class AntigravityRefused(Exception):
    """A fixed refusal reason safe to return to the developer."""


def _env() -> dict[str, str]:
    """Use ANTIGRAVITY_CLI_HOME as HOME when running against an isolated CLI profile."""
    env = dict(os.environ)
    configured = env.get("ANTIGRAVITY_CLI_HOME", "").strip()
    if configured:
        env["HOME"] = str(Path(configured).expanduser())
    return env


def preflight(repo: Path, brief: Mapping[str, object] | None) -> None:
    if shutil.which("agy") is None:
        raise AntigravityRefused("runtime_unavailable")
    root = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if root.returncode or Path(root.stdout.strip()).resolve() != repo:
        raise AntigravityRefused("checkout_mismatch")
    if brief is not None:
        worktree = brief.get("worktree")
        tools = brief.get("allowed_tools")
        if not isinstance(worktree, str) or Path(worktree).resolve() != repo:
            raise AntigravityRefused("checkout_mismatch")
        approval = brief.get("coordinator_approval")
        if not isinstance(approval, dict) or not all(
            isinstance(approval.get(field), str) and approval[field].strip()
            for field in ("approved_by", "approved_at")
        ):
            raise AntigravityRefused("test_author_config_invalid")
        if (
            brief.get("access") != "write"
            or not isinstance(tools, list)
            or not ("Agent(test-author)" in tools or "Agent" in tools)
        ):
            raise AntigravityRefused("agent_tool_unavailable")
    problem = isolated_runner.probe(repo, readonly_tests=True)
    if problem is not None:
        raise AntigravityRefused("isolation_unavailable")


def _command(
    binary: str,
    selection: Mapping[str, object],
    schema: Path,
    settings: Path,
) -> list[str]:
    command = [
        binary,
        "--input-format",
        "text",
        "--output-format",
        "json",
        "--json-schema",
        str(schema),
        "--mode",
        "plan",
        "--sandbox",
        "--disable-slash-commands",
        "--no-server",
        "--settings",
        str(settings),
        "--print-timeout",
        "240s",
    ]
    model = str(selection.get("model") or "").strip()
    if model:
        command.extend(["--model", model])
    effort = str(selection.get("effort") or "").strip()
    if effort in EFFORT_LEVELS:
        command.extend(["--effort", effort])
    # Keep -p "" last: in agy 1.6+, --print/-p takes a string value and swallows following flags.
    command.extend(["-p", ""])
    return command


def _decode_json_text(text: str) -> object:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    if len(cleaned.encode("utf-8")) > LIMIT:
        raise AntigravityRefused("test_proposal_invalid")
    try:
        return json.loads(cleaned)
    except (ValueError, RecursionError):
        raise AntigravityRefused("test_proposal_invalid") from None


def _extract_proposal(raw: bytes) -> object:
    if len(raw) > LIMIT:
        raise AntigravityRefused("test_proposal_invalid")
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        raise AntigravityRefused("test_proposal_invalid") from None
    if isinstance(parsed, dict):
        for key in ("structured_output", "response", "result"):
            value = parsed.get(key)
            if isinstance(value, dict):
                return value
            if isinstance(value, str):
                return _decode_json_text(value)
    return parsed


def _patch(
    repo: Path, response: object, brief: Mapping[str, object] | None
) -> tuple[str, str]:
    if not isinstance(response, dict) or set(response) != {
        "path",
        "before",
        "after",
        "test_id",
    }:
        raise AntigravityRefused("test_proposal_invalid")
    name, before, after, test_id = (
        response[key] for key in ("path", "before", "after", "test_id")
    )
    if not all(isinstance(value, str) for value in (name, before, after, test_id)):
        raise AntigravityRefused("test_proposal_invalid")
    if len(before.encode("utf-8")) > LIMIT or len(after.encode("utf-8")) > LIMIT:
        raise AntigravityRefused("test_proposal_invalid")
    if not TEST_FILE.fullmatch(name) or {".", ".."}.intersection(name.split("/")):
        raise AntigravityRefused("write_outside_test_paths")
    if not isolated_runner.valid_test_id(test_id) or not test_id.startswith(
        name + "::"
    ):
        raise AntigravityRefused("test_id_invalid")
    path = repo / name
    settings = isolated_runner.load_settings(repo)
    zones = isolated_runner.write_zones(repo, settings.test_paths)
    if not any(zone in path.parents for zone in zones) or path.resolve() != path:
        raise AntigravityRefused("write_outside_test_paths")
    if brief is not None:
        from harness.orchestration.contract import paths_inside, string_list

        paths = brief.get("write_paths")
        allowed = brief.get("allowed_paths")
        if not string_list(paths) or not paths_inside([name], paths):
            raise AntigravityRefused("write_outside_test_paths")
        if allowed is not None and (
            not string_list(allowed) or not paths_inside([name], allowed)
        ):
            raise AntigravityRefused("write_outside_test_paths")
    if (
        not after.endswith("\n")
        or (before and not before.endswith("\n"))
        or before == after
    ):
        raise AntigravityRefused("test_proposal_invalid")
    exists = path.exists()
    actual = (
        path.read_bytes()
        if exists and path.is_file() and path.stat().st_size <= LIMIT
        else None
    )
    if (exists and actual != before.encode("utf-8")) or (not exists and before):
        raise AntigravityRefused("test_proposal_stale")
    if isolated_runner_test_diff.proposal_weakens(repo, name, before, after):
        raise AntigravityRefused("test_weakened")
    patch = "".join(
        unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{name}" if exists else "/dev/null",
            tofile=f"b/{name}",
            n=len(before.splitlines()),
        )
    )
    return patch, test_id


def run(
    repo: Path,
    binary: str,
    selection: Mapping[str, object],
    prompt: str,
    *,
    brief: Mapping[str, object] | None,
    mutant_ref: str | None = None,
) -> int:
    if mutant_ref is not None:
        refusal = isolated_runner_mutant.mutant_refusal(repo, mutant_ref)
        if refusal is not None:
            print(isolated_runner.render(refusal))
            return refusal.status
    # Keep the scratch outside a project-local TMPDIR; Windows has no /tmp.
    scratch_root = None if os.name == "nt" else "/tmp"
    with tempfile.TemporaryDirectory(
        prefix="harness-antigravity-author-", dir=scratch_root
    ) as directory:
        scratch = Path(directory)
        schema = scratch / "schema.json"
        settings = scratch / "readonly-settings.json"
        schema.write_text(json.dumps(RESPONSE_SCHEMA), encoding="utf-8")
        settings.write_text(json.dumps(READONLY_SETTINGS), encoding="utf-8")
        result = subprocess.run(
            _command(binary, selection, schema, settings),
            input=(
                isolated_runner_mutant.author_task(mutant_ref) +
                "Return ONLY a single JSON object with keys path, before, after, test_id: "
                "the repository-relative test path, its complete original text "
                "(empty for a new file), the complete updated text, and one pytest node ID. "
                "Use a final newline in the updated text.\n\n" + prompt
            ).encode("utf-8"),
            cwd=scratch,
            env=_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=240,
            check=False,
        )
        if result.returncode:
            raise AntigravityRefused("author_unavailable")
        answer = _extract_proposal(result.stdout)
    patch, test_id = _patch(repo, answer, brief)
    applied = subprocess.run(
        ["git", "apply", "--no-index", "-"],
        input=patch.encode("utf-8"),
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
    )
    if applied.returncode:
        raise AntigravityRefused("test_proposal_stale")
    outcome = isolated_runner_mutant.run_proposed_test(repo, test_id, mutant_ref)
    print(isolated_runner.render(outcome))
    return 3 if outcome.result == "refused" else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "run"))
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--brief", type=Path)
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--prompt-file", type=Path)
    parser.add_argument("--mutant-ref")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    brief: Mapping[str, object] | None = None
    try:
        if args.brief is not None:
            raw = json.loads(args.brief.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise AntigravityRefused("test_author_config_invalid")
            brief = raw
        preflight(repo, brief)
        if args.action == "preflight":
            print('{"status":"ok"}')
            return 0
        binary = shutil.which("agy")
        if binary is None:
            raise AntigravityRefused("runtime_unavailable")
        if args.prompt_file is None:
            raise AntigravityRefused("prompt_missing")
        prompt = args.prompt_file.read_text(encoding="utf-8")
        return run(
            repo,
            binary,
            {"runtime": "antigravity", "model": args.model, "effort": args.effort},
            prompt,
            brief=brief,
            mutant_ref=args.mutant_ref,
        )
    except AntigravityRefused as exc:
        print(
            json.dumps(
                {"status": "disabled", "reason": str(exc)}, separators=(",", ":")
            )
        )
        return 3 if args.action == "run" else 0
    except isolated_runner.Refused as exc:
        print(
            json.dumps(
                {"status": "disabled", "reason": exc.reason}, separators=(",", ":")
            )
        )
        return 3 if args.action == "run" else 0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        print('{"status":"disabled","reason":"author_unavailable"}')
        return 3 if args.action == "run" else 0


if __name__ == "__main__":
    raise SystemExit(main())
