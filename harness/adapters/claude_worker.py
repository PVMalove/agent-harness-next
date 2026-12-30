#!/usr/bin/env python3
"""Runtime adapter: start a headless Claude Code worker for an approved dispatch.

Claude Code cannot start a subagent in an existing checkout: the Agent tool has no working-directory
parameter, a subagent starts in the main checkout, and `EnterWorktree` refuses it there. The
`external` transport can: `coordinator.py dispatch send --adapter <this file>` runs the adapter in
`send.worker_worktree` as
`claude_worker.py dispatch [--extra-prompt-file F] [--dry-run] --repo <main repo> --brief <brief>`.
Under runtime supervision (a brief with an `execution` section) the adapter lives exactly as long as
its worker, in the same process group. Without `execution` a detached adapter manages the stream,
and the launcher returns only after the probe verdict, reporting a refused path itself.
The adapter verifies the result of a probe-only turn before sending the task to the same session;
the brief's `allowed_tools` must include plain `Bash` for that turn.
It forwards the task's native events and returns the worker's exit status. The worker's self-report,
heartbeat and `report submit`
prove its actual checkout. In a container (`HARNESS_EXECUTOR=docker`, ADR 0025) no coordinator
command can run: the prompt asks only for the staged report, and the host records the self-report
and heartbeat from the stream and submits the report. It runs on the brief's model and effort, with
exactly the brief's `allowed_tools` and `dontAsk`, so nothing outside the brief can prompt or run
unattended.
A read-only role (no file-writing tool, not `developer`) also gets `Edit(//<report_staging_path>)`,
so it can write its report and nothing else.

The installed copy is `.harness/adapters/claude_worker.py`, outside the hashed runtime package, so
installing it never changes the pinned runtime of an open batch.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from harness.adapters import modern_web_guidance, skill_session, worker_common, worker_write_probe
elif __name__ == "__main__":
    sys.dont_write_bytecode = True
    # `python -I` leaves the script directory out of sys.path; the sibling modules live there.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import modern_web_guidance  # type: ignore[import-not-found]
    import skill_session  # type: ignore[import-not-found]
    import worker_common  # type: ignore[import-not-found]
    import worker_write_probe  # type: ignore[import-not-found]
else:
    from harness.adapters import modern_web_guidance, skill_session, worker_common, worker_write_probe

SETTINGS = ".claude/settings.local.json"
STARTUP_CHECK_SECONDS = 3
WRITE_PROBE_TIMEOUT_SECONDS = 45
STDERR_TAIL_LINES = 40
# Tools that already let a role write files; a role with none of them is read-only.
WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
# Headless `claude -p` stops background tasks 10 minutes after the last turn and exits 0, so a
# check left in the background loses the report (#1283). The worker session cannot start one.
WORKER_ENVIRONMENT = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}
# Without background tasks a check runs in the foreground, where the Bash tool stops it at its
# 600 s default ceiling (#1427). The worker gets the QA command deadline of the execution policy
# as `BASH_MAX_TIMEOUT_MS` instead. The adapter is stdlib-only and installed outside the hashed
# orchestration package, so it repeats the default of harness/orchestration/core/constants.py;
# a parity test keeps both equal.
DEFAULT_FOREGROUND_TIMEOUT_SECONDS = 3_600


def foreground_timeout_seconds(repo: Path) -> int:
    """`execution_policy.qa_command_timeout_seconds` of the project, or its default."""
    try:
        config = json.loads(
            (repo / ".harness/orchestration.json").read_text(encoding="utf-8")
        )
        value = config["execution_policy"]["qa_command_timeout_seconds"]
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_FOREGROUND_TIMEOUT_SECONDS
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return DEFAULT_FOREGROUND_TIMEOUT_SECONDS


def worker_environment(worktree: Path, timeout_seconds: int) -> dict[str, str]:
    """Bind the worker's hooks to its own checkout, not to the coordinator's.

    A coordinator started from a Claude Code session exports its own CLAUDE_PROJECT_DIR, the main
    checkout. Inherited by the worker, it sends every hook and the test-author preflight there,
    which answers project_dir_mismatch, and the developer never reaches the test author (#1331).
    """
    return {
        **os.environ,
        **WORKER_ENVIRONMENT,
        "BASH_MAX_TIMEOUT_MS": str(timeout_seconds * 1000),
        "CLAUDE_PROJECT_DIR": str(worktree),
    }


# The notice Claude Code prints on stderr when it stops them.
BACKGROUND_STOP_NOTICE = "Background tasks still running"
# The line the adapter adds for that stop. The coordinator reads it from the execution stderr and
# repeats the literal in harness/orchestration/workflow/execution_reaction.py; a parity test keeps
# both equal.
BACKGROUND_TASKS_STOPPED = (
    "claude worker: Claude Code stopped background tasks after the last turn"
)


Liveness = worker_common.Liveness
Brief = worker_common.Brief


class WorkerJob(TypedDict):
    command: list[str]
    probe: str
    prompt: str
    # The Bash foreground ceiling of the worker session, in seconds.
    timeout_seconds: NotRequired[int]
    # The `state.json` of the role's skill session, restored when the worker exits.
    skill_session: NotRequired[str]


# Re-exported from worker_common (shared across Claude, Codex, and Gemini adapters).
DEVELOPER_SKILL_RELATIVE = worker_common.DEVELOPER_SKILL_RELATIVE
DEVELOPER_SKILL_INSTRUCTION = worker_common.DEVELOPER_SKILL_INSTRUCTION
CONTRACT_ROLES_RELATIVE = worker_common.CONTRACT_ROLES_RELATIVE
CONTRACT_RULES_RELATIVE = worker_common.CONTRACT_RULES_RELATIVE
CONTRACT_INSTRUCTION = worker_common.CONTRACT_INSTRUCTION

HOST_START = worker_common.HOST_START
CONTAINER_START = worker_common.CONTAINER_START

WORK = """\
Context Package {package}: start from its summary in the brief. Read only the indicated
start_line-end_line ranges needed for the task.
Run every command, checks and tests included, in the foreground and wait for its result; this
session cannot run background tasks, and your final reply ends it. The Bash tool accepts a
timeout of up to {timeout_ms} ms per command; pass that timeout to a command that can run longer
than two minutes, such as a full test or verification run.
{context_hint}Work within the brief; escalate a blocker for anything the brief and the package leave out.
Before your final reply, write the completion report JSON to the exact report staging path using
the common and role-specific report contract, with report_language: ru.
Use exact English enums: outcome = completed | blocked | failed; checks_run[].result = pass | fail | not_run.
Set blockers and risks (also in every review axis) to {{"status": "none", "details": ""}} when absent,
or {{"status": "present", "details": "<Russian description>"}} when present. A none status requires empty
details; present requires a non-empty description. Put other explanations in output. Strings, translated
statuses, passed and not-run are invalid; no aliases or old report formats are accepted.
"""

HOST_END = worker_common.HOST_END
HOST_CONTEXT = worker_common.HOST_CONTEXT
CONTAINER_END = worker_common.CONTAINER_END

PROMPT = HOST_START + WORK + HOST_END
CONTAINER_PROMPT = CONTAINER_START + WORK + CONTAINER_END


def build_prompt(
    brief: Brief,
    brief_path: Path,
    repo: Path,
    worktree: Path,
    sha: str,
    timeout_seconds: int = DEFAULT_FOREGROUND_TIMEOUT_SECONDS,
    mwg_cli: modern_web_guidance.InstalledCli | None = None,
) -> str:
    cli = " ".join(
        shlex.quote(part)
        for part in (
            sys.executable,
            str(repo / ".harness" / "orchestration" / "coordinator.py"),
            "--repo",
            str(repo),
        )
    )
    container = in_container()
    template = CONTAINER_PROMPT if container else PROMPT
    prompt = template.format(
        role=brief["role"],
        dispatch_id=brief["dispatch_id"],
        brief=brief_path,
        staging=brief["report_staging_path"],
        cli=cli,
        worktree=worktree,
        sha=sha,
        heartbeat=brief["liveness"]["heartbeat_every_seconds"],
        package=brief["context_package_id"],
        timeout_ms=timeout_seconds * 1000,
        context_hint=""
        if container
        else HOST_CONTEXT.format(cli=cli, dispatch_id=brief["dispatch_id"]),
    )
    prompt += worker_common.contract_instruction(repo, brief["role"]) + "\n"
    if brief["role"] == "developer":
        prompt += (
            DEVELOPER_SKILL_INSTRUCTION.format(
                path=(repo / DEVELOPER_SKILL_RELATIVE).resolve()
            )
            + "\n"
        )
    mwg_line = modern_web_guidance.prompt_instruction(repo, brief, mwg_cli)
    if mwg_line:
        prompt += mwg_line + "\n"
    unslop_line = worker_common.unslop_fix_instruction(brief)
    if unslop_line:
        prompt += unslop_line + "\n"
    if container and (brief.get("context_package_summary") or {}).get("review_focus"):
        read_context = shlex.join(
            [
                "python3",
                str(Path(__file__).resolve()),
                "context",
                "--repo",
                str(repo),
                "--brief",
                str(brief_path),
                "--section",
            ]
        )
        prompt += (
            "\nFor more of the pinned review Context Package, run "
            f"{read_context} <section>. Request only the section you need "
            "(for example related_tests, starting_files, symbol_graph or precedent_cards).\n"
        )
    if brief["role"] == "developer" and any(
        tool in brief["allowed_tools"] for tool in ("Agent", "Agent(test-author)")
    ):
        prompt += (
            "\nOptional test-author: before the first test, run "
            f"{shlex.quote(str(worktree / '.claude/hooks/test-author-preflight.sh'))} "
            f"--worktree {shlex.quote(str(worktree))} --brief {shlex.quote(str(brief_path))}. "
            "The author inherits your approved resolved_runtime, resolved_model and resolved_effort. "
            "Call Agent without model or effort overrides. Only exactly {\"status\":\"ok\"} enables "
            "the named test-author Agent; any refusal keeps ordinary TDD with its reason. "
            "Give the author the requirement, agreed seam, one scenario and a test path within "
            "the brief's allowed paths, never a proposed algorithm. "
            f"Runner log root for its Red evidence: {repo / '.harness/.sandboxes/runs'}. "
            "Wait for the author and verify its behavioral assertion before writing production code.\n"
        )
    return prompt


def check_directories(brief: Brief) -> list[Path]:
    """Directories this adapter grants beside the checkout and report: probed and created.

    The runner root is the `--add-dir` of a developer with the test author; a cache is a write
    requirement of the brief's runtime-access plan. Codex grants and probes its own set
    (`codex_worker.shared_artifact_dirs`), created without following a symlink.
    """
    directories: list[Path] = []
    if uses_test_author(brief):
        directories.append(runner_root(brief))
    plan = brief.get("runtime_access") or {}
    requirements = plan.get("filesystem")
    if isinstance(requirements, list):
        for entry in requirements:
            if (
                isinstance(entry, dict)
                and entry.get("resource") == "cache"
                and entry.get("access") == "write"
                and isinstance(path := entry.get("path"), str)
            ):
                directories.append(Path(path))
    return directories


def native_write_probe(brief: Brief, worktree: Path, directories: list[Path]) -> str:
    """Put the check in the session's actual Bash tool instead of the adapter process."""
    writer = (
        brief.get("access", "write" if brief["role"] == "developer" else "read-only")
        == "write"
    )
    targets = worker_write_probe.write_targets(
        worktree, Path(brief["report_staging_path"]).parent, directories, writer=writer
    )
    return shlex.join(
        [
            sys.executable,
            str(Path(__file__).with_name("worker_write_probe.py").resolve()),
            *targets,
        ]
    )


def uses_test_author(brief: Brief) -> bool:
    return brief["role"] == "developer" and any(
        tool in brief["allowed_tools"] for tool in ("Agent", "Agent(test-author)")
    )


def runner_root(brief: Brief) -> Path:
    """Linked workers keep runner evidence in the main checkout's shared sandbox."""
    return Path(brief["report_staging_path"]).parents[2] / "runs"


def in_container() -> bool:
    """The container executor sets ``HARNESS_EXECUTOR=docker`` (ADR 0025)."""
    return (
        os.environ.get(skill_session.EXECUTOR_ENV) == skill_session.CONTAINER_EXECUTOR
    )


def supervised(brief: Brief) -> bool:
    """The runtime launches only briefs with an `execution` section."""
    return bool(brief.get("execution"))


def report_write_rule(staging: PurePath) -> str:
    """`Edit(//<absolute path>)` for exactly the report file; a Windows drive becomes `/c/...`."""
    posix = staging.as_posix()
    if staging.drive:
        posix = "/" + staging.drive.rstrip(":").lower() + posix[len(staging.drive) :]
    return f"Edit(/{posix})"


def worker_tools(brief: Brief) -> list[str]:
    """The brief's tools; a read-only role also gets write access to its report file only."""
    tools = list(brief["allowed_tools"])
    if brief["role"] == "developer" or any(
        tool.split("(", 1)[0] in WRITE_TOOLS for tool in tools
    ):
        return tools
    return [*tools, report_write_rule(Path(brief["report_staging_path"]))]


def resolve_claude(binary: str) -> str:
    """A bare `--claude-bin` name is looked up in PATH, then in `~/.local/bin`."""
    if os.sep in binary or (os.altsep and os.altsep in binary):
        return binary
    return (
        shutil.which(binary)
        or shutil.which(binary, path=str(Path.home() / ".local" / "bin"))
        or binary
    )


def session_settings(repo: Path, worktree: Path) -> dict[str, object]:
    """The project hooks for a worktree that does not bring them itself: Claude Code would work
    there without a single check."""
    if worker_common.brings_hooks(worktree, SETTINGS, "claude"):
        return {}
    guard = worker_common.project_guard(repo, worktree)
    settings = worker_common.hook_settings(guard, "claude", worktree)
    # `permissions` stay out: the brief alone decides what the role may run.
    return {key: settings[key] for key in ("attribution", "env", "hooks")}


def worker_command(
    brief: Brief, binary: str = "claude", settings: dict[str, object] | None = None
) -> list[str]:
    """Run both turns over one native connection without session persistence."""
    command = [
        binary,
        "-p",
        "--model",
        brief["resolved_model"],
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        ",".join(worker_tools(brief)),
        "--add-dir",
        str(Path(brief["report_staging_path"]).parent),
        "--no-session-persistence",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    effort = brief.get("resolved_effort")
    if uses_test_author(brief):
        command += ["--add-dir", str(runner_root(brief))]
    if effort:
        command += ["--effort", effort]
    if settings:
        command += ["--settings", json.dumps(settings)]
    return command


log_path = worker_common.log_path


def send_user_turn(process: subprocess.Popen[str], content: str) -> None:
    assert process.stdin is not None
    data = {
        "type": "user",
        "message": {"role": "user", "content": content},
        "parent_tool_use_id": None,
        "session_id": "",
    }
    process.stdin.write(json.dumps(data) + "\n")
    process.stdin.flush()


def message_blocks(event: dict[str, object]) -> list[dict[str, object]]:
    message = event.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, dict)]


def probe_output(content: object) -> list[str]:
    if isinstance(content, str):
        return content.splitlines()
    if isinstance(content, list):
        return [
            line
            for block in content
            if isinstance(block, dict) and isinstance(text := block.get("text"), str)
            for line in text.splitlines()
        ]
    return []


def forward_native_output(
    process: subprocess.Popen[str], output: queue.Queue[str | None]
) -> None:
    assert process.stdout is not None
    try:
        for line in process.stdout:
            output.put(line)
    finally:
        output.put(None)


def forward_native_errors(
    process: subprocess.Popen[str], tail: collections.deque[str]
) -> None:
    """Pass the CLI's stderr through unchanged and keep its tail for a startup refusal."""
    assert process.stderr is not None
    for line in process.stderr:
        tail.append(line)
        sys.stderr.write(line)
        sys.stderr.flush()


def denied_bash(event: dict[str, object]) -> bool:
    denials = event.get("permission_denials")
    return isinstance(denials, list) and any(
        isinstance(item, dict) and item.get("tool_name") == "Bash" for item in denials
    )


def await_probe(output: queue.Queue[str | None], command: str) -> str | None:
    """Return the initialization event only after a successful native Bash result."""
    deadline = time.monotonic() + WRITE_PROBE_TIMEOUT_SECONDS
    tool_use_id: str | None = None
    initialized = ""
    verified = False
    while True:
        try:
            line = output.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise ValueError(f"native Bash write probe timed out: {command}") from None
        if line is None:
            return None
        event = json.loads(line)
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type == "system" and event.get("subtype") == "init":
            initialized = line
        if event_type == "assistant" and event.get("parent_tool_use_id") is None:
            for block in message_blocks(event):
                if block.get("type") != "tool_use":
                    continue
                tool = block.get("input")
                if (
                    block.get("name") != "Bash"
                    or not isinstance(identifier := block.get("id"), str)
                    or not isinstance(tool, dict)
                    or tool.get("command") != command
                    or tool.get("dangerouslyDisableSandbox") is True
                    or tool.get("run_in_background") is True
                ):
                    name = block.get("name")
                    raise ValueError(
                        f"expected the native Bash write probe, the session called "
                        f"{name if isinstance(name, str) else 'an unnamed tool'}: {command}"
                    )
                tool_use_id = identifier
        if event_type == "user" and tool_use_id is not None:
            for block in message_blocks(event):
                if (
                    block.get("type") != "tool_result"
                    or block.get("tool_use_id") != tool_use_id
                ):
                    continue
                result = probe_output(block.get("content"))
                if (
                    block.get("is_error") is True
                    or worker_write_probe.SUCCESS not in result
                ):
                    refused = next(
                        (
                            line
                            for line in result
                            if line.startswith("write probe refused: ")
                        ),
                        None,
                    )
                    # A sandbox, hook or permission refusal never reaches the probe script:
                    # its own text is the cause.
                    detail = refused or (
                        f"{worker_write_probe.safe_detail(chr(10).join(result)) or 'no output'}"
                        f" ({command})"
                    )
                    raise ValueError(f"native Bash write probe failed: {detail[:1200]}")
                verified = True
        if event_type == "result":
            if not verified or event.get("is_error") is True:
                text = event.get("result")
                cause = (
                    worker_write_probe.safe_detail(text)
                    if isinstance(text, str)
                    else ""
                )
                if denied_bash(event):
                    cause = (
                        "Claude Code denied the Bash tool; the role's tool_policy must allow "
                        f"plain Bash under --permission-mode dontAsk. {cause}"
                    ).strip()
                subtype = event.get("subtype")
                raise ValueError(
                    "Claude Code did not prove native Bash write access"
                    f" ({subtype if isinstance(subtype, str) else 'no subtype'}):"
                    f" {cause or 'no result text'} ({command})"
                )
            if not initialized:
                raise ValueError(
                    "Claude Code did not emit a native initialization event"
                )
            return initialized


write_receipt = worker_common.write_receipt


def run_worker(job: WorkerJob, receipt: Path | None = None) -> int:
    """Send task input only after the same CLI process completes the native probe."""
    receipt_written = False
    try:
        with subprocess.Popen(
            job["command"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=worker_environment(
                Path.cwd().resolve(),
                job.get("timeout_seconds", DEFAULT_FOREGROUND_TIMEOUT_SECONDS),
            ),
        ) as process:
            assert process.stdin is not None
            output: queue.Queue[str | None] = queue.Queue(maxsize=64)
            errors: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL_LINES)
            threading.Thread(
                target=forward_native_output, args=(process, output), daemon=True
            ).start()
            stderr_reader = threading.Thread(
                target=forward_native_errors, args=(process, errors), daemon=True
            )
            stderr_reader.start()
            try:
                try:
                    send_user_turn(
                        process,
                        "Run exactly this command once using your native Bash tool. "
                        "Keep sandbox permissions enabled. Then end this turn.\n"
                        + job["probe"],
                    )
                    initialized = await_probe(output, job["probe"])
                except BrokenPipeError:
                    initialized = None
                except ValueError as exc:
                    safe_err = worker_common.safe_error_detail(
                        exc, "Claude Code write probe failed"
                    )
                    write_receipt(receipt, {"ready": False, "error": safe_err})
                    receipt_written = True
                    raise
                if initialized is None:
                    code = exit_status(process.wait(timeout=2)) or 1
                    stderr_reader.join(timeout=2)
                    detail = (
                        worker_write_probe.safe_detail("".join(errors)) or "no stderr"
                    )
                    error = (
                        f"Claude Code exited with {code} before the native write probe finished: "
                        f"{detail}"
                    )
                    print(f"claude worker could not start: {error}", file=sys.stderr)
                    write_receipt(receipt, {"ready": False, "error": error})
                    receipt_written = True
                    return code
                sys.stdout.write(initialized)
                sys.stdout.flush()
                send_user_turn(process, job["prompt"])
                process.stdin.close()
                write_receipt(receipt, {"ready": True})
                receipt_written = True
                while (line := output.get()) is not None:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                code = exit_status(process.wait())
                stderr_reader.join(timeout=2)
                if any(BACKGROUND_STOP_NOTICE in line for line in errors):
                    print(BACKGROUND_TASKS_STOPPED, file=sys.stderr, flush=True)
                return code
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        if receipt is not None and not receipt_written and not receipt.exists():
            safe_err = worker_common.safe_error_detail(
                exc, "claude worker startup failed"
            )
            write_receipt(receipt, {"ready": False, "error": safe_err})
        raise


def start(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    brief_path = Path(args.brief).resolve()
    brief = cast(Brief, json.loads(brief_path.read_text(encoding="utf-8")))
    worker_common.validate_external_brief(brief, repo)
    if "Bash" not in brief["allowed_tools"]:
        # Under dontAsk a scoped rule such as Bash(git diff:*) denies the probe command.
        raise ValueError(
            "allowed_tools must include plain Bash: the native write probe runs through the "
            "Bash tool under --permission-mode dontAsk; add Bash to the role's tool_policy"
        )
    worktree = Path.cwd().resolve()
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    timeout_seconds = foreground_timeout_seconds(repo)
    skip = skill_session.skip_reason(brief, os.environ)
    if skip is not None:
        print(f"claude worker: skill profile not applied: {skip}", file=sys.stderr, flush=True)
    flow_stage = brief.get("flow_stage")
    skill_session.require_profile_settled(
        repo,
        worktree,
        role_profile=skip is None and "skill_profile" in brief,
        expected_flow_stage=flow_stage if isinstance(flow_stage, dict) else None,
    )
    mwg_cli = modern_web_guidance.require_worker_ready(repo, worktree, brief)
    prompt = build_prompt(
        brief, brief_path, repo, worktree, sha, timeout_seconds, mwg_cli=mwg_cli
    )
    if args.extra_prompt_file:
        prompt += "\n" + Path(args.extra_prompt_file).read_text(encoding="utf-8")
    binary = resolve_claude(args.claude_bin)
    directories = check_directories(brief)
    job: WorkerJob = {
        "command": worker_command(brief, binary, session_settings(repo, worktree)),
        "probe": native_write_probe(brief, worktree, directories),
        "prompt": prompt,
        "timeout_seconds": timeout_seconds,
    }
    if args.dry_run:
        if skip is None:
            skill_session.verify_brief(repo, brief)
        print(json.dumps({"cwd": str(worktree), **job}))
        return 0
    # A fresh install has no runner or cache directory yet; the probe must find them.
    worker_write_probe.prepare_directories(directories)
    # The role's skill profile from the brief snapshot (ADR 0044 §2): switched links until exit.
    with skill_session.exit_on_sigterm(), modern_web_guidance.cli_environment(mwg_cli):
        session = (
            None if skip is not None else skill_session.apply(repo, worktree, brief)
        )
        if supervised(brief):
            try:
                code = run_worker(job)
            finally:
                restored = skill_session.release(session, "claude worker")
            return code if code or restored else 1
        if session is not None:
            # The detached worker restores the links itself when it exits.
            job = {**job, "skill_session": str(session)}
        code = 1
        try:
            code = start_detached(brief, log_path(brief), worktree, job)
        finally:
            # A refused or failed start leaves no worker behind to restore them.
            if code:
                skill_session.release(session, "claude worker")
        return code


def run_detached() -> int:
    """The detached child: the job on stdin, the probe verdict by receipt, the links back at exit."""
    job: object = {}
    code = 1
    receipt: Path | None = None
    try:
        job = json.load(sys.stdin)
        if not isinstance(job, dict):
            raise ValueError("the detached job is not a JSON object")
        receipt = Path(str(job["receipt"]))
        code = run_worker(cast(WorkerJob, job), receipt)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        safe_err = worker_common.safe_error_detail(exc, "worker startup failed")
        if receipt is not None and not receipt.exists():
            write_receipt(receipt, {"ready": False, "error": safe_err})
        print(f"claude worker could not start: {safe_err}", file=sys.stderr)
    finally:
        session = job.get("skill_session") if isinstance(job, dict) else None
        restored = skill_session.release(cast("str | None", session), "claude worker")
    return code if code or restored else 1


def start_detached(brief: Brief, log: Path, worktree: Path, job: WorkerJob) -> int:
    """Start the detached worker and return on its probe verdict."""
    return worker_common.start_detached_worker(
        adapter_script=Path(__file__),
        label="claude worker",
        brief=brief,
        log=log,
        worktree=worktree,
        job=job,
        startup_timeout=STARTUP_CHECK_SECONDS,
        readiness_timeout=WRITE_PROBE_TIMEOUT_SECONDS + STARTUP_CHECK_SECONDS,
        post_ready_timeout=STARTUP_CHECK_SECONDS,
        popen=subprocess.Popen,
    )


def exit_status(returncode: int) -> int:
    """The worker's exit code; a signal N becomes 128 + N (shell convention)."""
    return returncode if returncode >= 0 else 128 - returncode


read_context_section = worker_common.read_context_section


def main(argv: list[str]) -> int:
    if argv == ["_run"]:
        with skill_session.exit_on_sigterm():
            return run_detached()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    dispatch = sub.add_parser(
        "dispatch", help="start a worker for one approved dispatch"
    )
    dispatch.add_argument("--repo", required=True, help="main project root")
    dispatch.add_argument("--brief", required=True, help="immutable dispatch brief")
    dispatch.add_argument(
        "--claude-bin",
        default="claude",
        help="Claude Code executable; a bare name is looked up in PATH, then ~/.local/bin",
    )
    dispatch.add_argument(
        "--extra-prompt-file",
        help="text appended to the prompt (retry handoff lines)",
    )
    dispatch.add_argument(
        "--dry-run",
        action="store_true",
        help="print the command and prompt; start nothing",
    )
    dispatch.set_defaults(handler=start)
    context = sub.add_parser(
        "context", help="read one section of a container review's pinned context"
    )
    context.add_argument("--repo", required=True)
    context.add_argument("--brief", required=True)
    context.add_argument("--section", required=True)
    context.set_defaults(handler=read_context_section)
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        action = "read context" if args.command == "context" else "start"
        safe_err = worker_common.safe_error_detail(exc, f"worker could not {action}")
        print(f"claude worker could not {action}: {safe_err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
