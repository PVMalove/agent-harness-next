#!/usr/bin/env python3
"""Standalone external adapter for a Codex app-server worker.

Install through harness init/adopt/update with backend-orchestration. The coordinator invokes
``codex_worker.py dispatch --repo <main repo> --brief <immutable brief>`` in the worker checkout.
Only stdlib is required. Native permissions separate source access from lifecycle writes.
The worker receives its own thread/start identity and still submits its own self-report.
Under runtime supervision (a brief with an `execution` section) the adapter serves the turn
in its own process, keeps the app-server in its process group, never reads its own stdin,
writes `harness-event` JSON lines to stdout and returns the app-server's exit status. Without
`execution` it starts a detached worker and returns after native readiness.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import queue
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from harness.adapters import modern_web_guidance, skill_session, worker_common, worker_write_probe
    from harness.adapters.worker_common import Brief, Liveness as Liveness, WorkerExited
elif __name__ == "__main__":
    sys.dont_write_bytecode = True
    # `python -I` leaves the script directory out of sys.path; the sibling modules live there.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import modern_web_guidance  # type: ignore[import-not-found]
    import skill_session  # type: ignore[import-not-found]
    import worker_common  # type: ignore[import-not-found]
    import worker_write_probe  # type: ignore[import-not-found]
    from worker_common import Brief, Liveness as Liveness, WorkerExited
else:
    from harness.adapters import modern_web_guidance, skill_session, worker_common, worker_write_probe
    from harness.adapters.worker_common import Brief, Liveness as Liveness, WorkerExited

STARTUP_CHECK_SECONDS = 10
# serve_turn makes this many app-server requests, each bounded by STARTUP_CHECK_SECONDS, before
# it writes the readiness receipt: the launcher waits for all of them.
READINESS_REQUESTS = 6
# A worker that dies this soon after readiness is still a startup failure (as in claude_worker).
POST_READY_CHECK_SECONDS = 3
PERMISSION_PROFILE = "harness-worker"
SHARED_ARTIFACT_DIRS = (
    "runs/qa",
    "runs/tests",
    "logs",
    "cache/npm",
    "cache/ms-playwright",
)
# Items whose start is not a tool step; their content never reaches the event stream.
NON_TOOL_ITEMS = frozenset({"agentMessage", "userMessage", "reasoning"})


DEVELOPER_SKILL_RELATIVE = worker_common.DEVELOPER_SKILL_RELATIVE
DEVELOPER_SKILL_INSTRUCTION = worker_common.DEVELOPER_SKILL_INSTRUCTION
CONTRACT_ROLES_RELATIVE = worker_common.CONTRACT_ROLES_RELATIVE
CONTRACT_RULES_RELATIVE = worker_common.CONTRACT_RULES_RELATIVE
CONTRACT_INSTRUCTION = worker_common.CONTRACT_INSTRUCTION

PROMPT = worker_common.HOST_START + worker_common.WORK + worker_common.HOST_END


class Job(TypedDict):
    command: list[str]
    prompt: str
    brief: Brief
    worktree: str
    write_probe: list[str]
    # The `state.json` of the role's skill session, restored when the worker exits.
    skill_session: NotRequired[str]


def build_prompt(
    brief: Brief,
    brief_path: Path,
    repo: Path,
    worktree: Path,
    sha: str,
    *,
    mwg_cli: modern_web_guidance.InstalledCli | None = None,
) -> str:
    return worker_common.build_worker_prompt(
        brief,
        brief_path,
        repo,
        worktree,
        sha,
        container=False,
        include_foreground_rule=False,
        mwg_cli=mwg_cli,
    )


def git_commit_permissions(worktree: Path) -> dict[str, str]:
    """Allow Git commits without opening shared hooks or repository configuration."""

    def git(*arguments: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(worktree), *arguments], text=True
        ).strip()

    gitdir = Path(git("rev-parse", "--absolute-git-dir"))
    common = (worktree / git("rev-parse", "--git-common-dir")).resolve()
    if not git("symbolic-ref", "--quiet", "HEAD").startswith("refs/heads/"):
        raise ValueError("a write-role worker requires a local branch")
    # Native writable roots must be directories (file roots fail bubblewrap setup).
    # Git locks and atomically renames refs, including packed-refs in the common root.
    permissions = {
        str(path): "write"
        for path in (common, common / "objects", common / "refs", common / "logs/refs")
    }
    if gitdir != common:
        # Protect existing shared metadata and sibling worktree administration, then reopen
        # the selected worktree's own administration and the shared ref logs.
        permissions.update(
            {
                str(path): "read"
                for path in common.iterdir()
                if path.name not in {"objects", "refs", "packed-refs"}
            }
        )
        permissions[str(gitdir)] = "write"
        permissions[str(common / "logs/refs")] = "write"
    permissions.update({str(common / name): "read" for name in ("config", "hooks")})
    # The native profile permits temporary writes. Another checkout under a temporary
    # root must still be read-only, including the main checkout of a linked worker.
    for field in git("worktree", "list", "--porcelain", "-z").split("\0"):
        if field.startswith("worktree "):
            checkout = Path(field.removeprefix("worktree ")).resolve()
            if checkout != worktree:
                permissions[str(checkout)] = "read"
    return permissions


def toml_inline(value: object) -> str:
    """A JSON value as an inline TOML value: `--config` takes TOML."""
    if isinstance(value, dict):
        pairs = (f"{json.dumps(key)} = {toml_inline(item)}" for key, item in value.items())
        return "{" + ", ".join(pairs) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(toml_inline, value)) + "]"
    return json.dumps(value)


def worker_command(
    brief: Brief,
    repo: Path,
    worktree: Path,
    binary: str = "codex",
    *,
    shared_artifacts: tuple[Path, ...],
    hooks: object,
    network_access: bool = False,
) -> list[str]:
    access = brief.get("access")
    if access not in ("write", "read-only"):
        raise ValueError("access must be write or read-only")
    command = [
        binary,
        "app-server",
    ]
    filesystem = {
        ":root": "read",
        str(worktree): "write" if access == "write" else "read",
        str(repo / ".harness/orchestration/state"): "write",
        str(Path(brief["report_staging_path"]).parent): "write",
        **{str(directory): "write" for directory in shared_artifacts},
    }
    if access == "write":
        filesystem.update({":tmpdir": "write", ":slash_tmp": "write"})
        filesystem.update(
            {
                str(worktree / name): "read"
                for name in (".git", ".agents", ".codex", ".aws")
            }
        )
        filesystem.update(git_commit_permissions(worktree))
    entries = ", ".join(
        json.dumps(path) + " = " + json.dumps(mode) for path, mode in filesystem.items()
    )
    command += [
        "--config",
        'default_permissions="harness-worker"',
        "--config",
        'permissions={"harness-worker"={filesystem={'
        + entries
        + "},network={enabled="
        + str(network_access).lower()
        + "}}}",
        # The hooks of the project come with the session: Codex skips the ones of an untrusted
        # `.codex/hooks.json` without a word, and the worker could edit that file.
        "--config",
        "hooks=" + toml_inline(hooks),
    ]
    effort = brief.get("resolved_effort")
    if effort:
        command += ["--config", "model_reasoning_effort=" + json.dumps(effort)]
    return command


class AppServer:
    """One native worker connection; observations never replace ledger approval."""

    def __init__(self, command: list[str], cwd: Path) -> None:
        self.process = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True,
            encoding="utf-8",
        )
        self.messages: queue.Queue[str | None] = queue.Queue()
        self.notifications: collections.deque[dict[str, object]] = collections.deque()
        self.sequence = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        if self.process.stdout is None:
            self.messages.put(None)
            return
        for line in self.process.stdout:
            self.messages.put(line)
        self.messages.put(None)

    def send(self, message: dict[str, object]) -> None:
        if self.process.stdin is None:
            raise OSError("app-server stdin pipe is not open")
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def receive(self, timeout: float | None = None) -> dict[str, object]:
        try:
            line = self.messages.get(timeout=timeout)
        except queue.Empty as exc:
            raise ValueError("native runtime startup timed out") from exc
        if line is None:
            raise WorkerExited(self.process.wait(timeout=2))
        try:
            message = json.loads(line)
        except ValueError as exc:
            try:
                code = self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                raise ValueError(
                    "native runtime returned invalid JSON: " + line[:500]
                ) from exc
            raise WorkerExited(code, line[:500]) from exc
        if not isinstance(message, dict):
            raise ValueError("native runtime message must be an object")
        if "method" in message and "id" in message:
            self.send(
                {
                    "id": message["id"],
                    "error": {
                        "code": -32601,
                        "message": "Unattended worker grants no additional permissions",
                    },
                }
            )
        return cast(dict[str, object], message)

    def request(self, method: str, params: dict[str, object]) -> dict[str, object]:
        self.sequence += 1
        request_id = self.sequence
        self.send({"id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + STARTUP_CHECK_SECONDS
        while True:
            message = self.receive(max(0, deadline - time.monotonic()))
            if message.get("id") != request_id:
                self.notifications.append(message)
                continue
            if "error" in message:
                raise ValueError(f"{method} refused: {message['error']}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise ValueError(f"{method} returned no result object")
            return cast(dict[str, object], result)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)


def session_hooks(
    server: AppServer, params: dict[str, object]
) -> list[dict[str, object]]:
    """The hooks that came with the session, as Codex lists them."""
    data = server.request("hooks/list", params).get("data")
    return [
        hook
        for entry in (data if isinstance(data, list) else [])
        if isinstance(entry, dict)
        for hook in entry.get("hooks", [])
        if isinstance(hook, dict) and hook.get("source") == "sessionFlags"
    ]


def trusted_hooks(server: AppServer, worktree: Path) -> dict[str, dict[str, object]]:
    """The hook state that trusts exactly the hooks the adapter passed: Codex runs a hook only when
    its hash is trusted."""
    return {
        str(hook["key"]): {"trusted_hash": hook["currentHash"]}
        for hook in session_hooks(server, {"cwds": [str(worktree)]})
    }


def require_hooks(server: AppServer, thread_id: str) -> None:
    """Refuse to work without the hook that checks every action before it runs."""
    if not any(
        hook.get("eventName") == "preToolUse"
        and hook.get("trustStatus") == "trusted"
        and hook.get("enabled") is True
        for hook in session_hooks(server, {"threadId": thread_id})
    ):
        raise ValueError(
            "native thread runs without the project hooks; update Codex CLI to 0.180.0 or later"
        )


def thread_params(
    brief: Brief, worktree: Path, trusted: dict[str, dict[str, object]]
) -> dict[str, object]:
    params: dict[str, object] = {
        "model": brief["resolved_model"],
        "cwd": str(worktree),
        "approvalPolicy": "never",
        "permissions": PERMISSION_PROFILE,
        "ephemeral": True,
    }
    config: dict[str, object] = {"hooks.state": trusted} if trusted else {}
    effort = brief.get("resolved_effort")
    if effort:
        config["model_reasoning_effort"] = effort
    if config:
        params["config"] = config
    return params


def run_worker(args: argparse.Namespace) -> int:
    """The detached child of an unsupervised launch: the job on stdin, readiness by receipt."""
    with skill_session.exit_on_sigterm():
        job = json.load(sys.stdin)
        try:
            code = serve_turn(cast(Job, job), emit=None, receipt=Path(job["receipt"]))
        finally:
            restored = skill_session.release(job.get("skill_session"), "codex worker")
        return code if code or restored else 1


emit_event = worker_common.emit_event
exit_status = worker_common.exit_status
log_path = worker_common.log_path
write_receipt = worker_common.write_receipt


def serve_turn(
    job: Job,
    *,
    emit: Callable[[dict[str, str]], None] | None,
    receipt: Path | None,
) -> int:
    """Serve one worker turn; without `emit` agent text is printed as it arrives."""
    server: AppServer | None = None
    messages: dict[str, str] = {}
    try:
        brief = job["brief"]
        worktree = Path(job["worktree"])
        server = AppServer(job["command"], worktree)
        server.request(
            "initialize",
            {
                "clientInfo": {"name": "harness-worker", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        server.send({"method": "initialized", "params": {}})
        effort = brief.get("resolved_effort")
        trusted = trusted_hooks(server, worktree)
        started = server.request(
            "thread/start", thread_params(brief, worktree, trusted)
        )
        expected = {"model": brief["resolved_model"], "cwd": str(worktree)}
        if effort:
            expected["reasoningEffort"] = effort
        for field, value in expected.items():
            if started.get(field) != value:
                raise ValueError(
                    f"native thread/start {field} mismatch: {started.get(field)!r}"
                )
        profile = started.get("activePermissionProfile")
        if not isinstance(profile, dict) or profile.get("id") != PERMISSION_PROFILE:
            raise ValueError(
                "native thread/start did not apply the worker permission profile"
            )
        thread = started.get("thread")
        if not isinstance(thread, dict) or not isinstance(thread.get("id"), str):
            raise ValueError("native thread/start returned no thread identity")
        require_hooks(server, thread["id"])
        probe = server.request(
            "command/exec",
            {
                "command": [
                    sys.executable,
                    str(Path(__file__).with_name("worker_write_probe.py").resolve()),
                    *job["write_probe"],
                ],
                "cwd": str(worktree),
                "permissionProfile": PERMISSION_PROFILE,
                "timeoutMs": 5000,
                "outputBytesCap": 2048,
            },
        )
        if probe.get("exitCode") != 0:
            raise ValueError(
                f"native worker write probe failed: {probe.get('stderr', '')}"
            )
        evidence = {
            "source": "thread/start",
            "thread_id": thread["id"],
            **{field: started[field] for field in expected},
        }
        prompt = job["prompt"] + (
            "\nNative runtime evidence for THIS worker session (not a separate probe):\n"
            + json.dumps(evidence)
            + "\nUse this observed model identity for your own mandatory "
            "self-report. Still probe Git in your actual CWD and stop on any mismatch.\n"
        )
        server.request(
            "turn/start",
            {
                "threadId": thread["id"],
                "input": [{"type": "text", "text": prompt}],
            },
        )
        write_receipt(receipt, {"ready": True, "evidence": evidence})
        if emit is not None:
            emit({"kind": "system", "text": "Runtime session connected"})
        while True:
            message = (
                server.notifications.popleft()
                if server.notifications
                else server.receive()
            )
            method = message.get("method")
            payload = message.get("params")
            if not isinstance(payload, dict):
                continue
            if method == "item/agentMessage/delta":
                delta = payload.get("delta", "")
                if emit is None:
                    print(delta, end="", flush=True)
                else:
                    item_id = str(payload.get("itemId"))
                    messages[item_id] = messages.get(item_id, "") + str(delta)
            elif emit is not None and method in ("item/started", "item/completed"):
                item = payload.get("item")
                if not isinstance(item, dict):
                    continue
                kind = item.get("type")
                if method == "item/started":
                    if isinstance(kind, str) and kind not in NON_TOOL_ITEMS:
                        emit({"kind": "tool", "text": kind})
                elif text := messages.pop(str(item.get("id")), ""):
                    emit({"kind": "output", "text": text})
            elif method == "error":
                if emit is not None:
                    error = payload.get("error")
                    detail = error.get("message") if isinstance(error, dict) else None
                    if not isinstance(detail, str) or not detail:
                        detail = "native worker error"
                    emit({"kind": "error", "text": detail})
                raise ValueError(f"native worker error: {payload}")
            elif method == "turn/completed":
                turn = payload.get("turn")
                status = turn.get("status") if isinstance(turn, dict) else None
                if emit is not None:
                    for text in messages.values():
                        if text:
                            emit({"kind": "output", "text": text})
                    messages.clear()
                    emit(
                        {
                            "kind": "result" if status == "completed" else "error",
                            "text": f"Turn {status or 'ended without status'}",
                        }
                    )
                if status != "completed":
                    raise ValueError(f"native worker turn did not complete: {turn}")
                return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        safe_error = worker_common.safe_error_detail(exc, "worker failed")
        if receipt is not None and not receipt.exists():
            write_receipt(receipt, {"ready": False, "error": safe_error})
        print(f"codex worker failed: {safe_error}", file=sys.stderr, flush=True)
        return exit_status(exc.code) if isinstance(exc, WorkerExited) else 1
    finally:
        if server is not None:
            server.close()


def required_sandbox_dirs(role: str) -> frozenset[str]:
    """The ``.harness/.sandboxes`` directories without which ``role`` cannot do its work.

    Every role stages its self-report in the inbox and runs its checks through the bounded
    wrapper, whose temporary data lives in ``runs/qa``; a developer also runs the full
    verification and the test-author, which write ``runs/tests``. The other shared
    directories (``logs`` and the caches) only help a check, so the launch goes on without them.
    """
    required = {"scratch/inbox", "runs/qa"}
    if role == "developer":
        required.add("runs/tests")
    return frozenset(required)


def shared_artifact_dirs(repo: Path, role: str, *, create: bool) -> tuple[Path, ...]:
    """The shared check directories to grant ``role``, with its required ones verified.

    A directory reached through a symlink, or blocked by a non-directory, is neither created
    nor granted. A required one refuses the launch; any other is skipped with a warning and the
    launch continues with the remaining grants. Creation never follows a symlink, so one planted
    between a check and a ``mkdir`` is detected instead of written through.
    """
    required = required_sandbox_dirs(role)
    granted = []
    for name in ("scratch/inbox", *SHARED_ARTIFACT_DIRS):
        directory = repo / ".harness/.sandboxes" / name
        problem = _real_directory_problem(repo, directory, create=create)
        if problem is None and create:
            # A parent swapped for a symlink after its own check redirects the path.
            problem = _real_directory_problem(repo, directory, create=False)
        if problem is None:
            if name in SHARED_ARTIFACT_DIRS:
                granted.append(directory)
            continue
        component, symlink = problem
        reason = "is a symlink" if symlink else "exists and is not a directory"
        if name in required:
            kind = "a symlink" if symlink else "not a directory"
            raise ValueError(
                f"required path is {kind}: {directory} ({component} {reason}); "
                f"the {role} worker cannot run without writing it"
            )
        label = "symlink not granted" if symlink else "non-directory not granted"
        print(
            f"warning: {label}: {directory} ({component} {reason}); "
            "the launch continues without this write grant",
            file=sys.stderr,
            flush=True,
        )
    return tuple(granted)


def _real_directory_problem(
    base: Path, directory: Path, *, create: bool
) -> tuple[Path, bool] | None:
    """The first component of ``directory`` below ``base`` that is not a real directory, and
    whether it is a symlink; None for a real directory chain.

    With ``create`` each missing component is made by a single ``mkdir`` and then verified
    without following symlinks. Without it, a missing component ends the walk: the real
    launch creates it.
    """
    current = base
    for part in directory.relative_to(base).parts:
        current = current / part
        if create:
            try:
                current.mkdir()
            except FileExistsError:
                pass
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(mode):
            return current, True
        if not stat.S_ISDIR(mode):
            return current, False
    return None


def start(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    brief_path = Path(args.brief).resolve()
    brief = cast(Brief, json.loads(brief_path.read_text(encoding="utf-8")))
    staging = worker_common.validate_external_brief(brief, repo)
    worktree = Path.cwd().resolve()
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    skip = skill_session.skip_reason(brief, os.environ)
    if skip is not None:
        print(f"codex worker: skill profile not applied: {skip}", file=sys.stderr, flush=True)
    flow_stage = brief.get("flow_stage")
    skill_session.require_profile_settled(
        repo,
        worktree,
        role_profile=skip is None and "skill_profile" in brief,
        expected_flow_stage=flow_stage if isinstance(flow_stage, dict) else None,
    )
    mwg_cli = modern_web_guidance.require_worker_ready(repo, worktree, brief)
    prompt = build_prompt(brief, brief_path, repo, worktree, sha, mwg_cli=mwg_cli)
    if args.extra_prompt_file:
        prompt += "\n" + Path(args.extra_prompt_file).read_text(encoding="utf-8")
    # A writable mount cannot create itself under a read-only parent inside Codex,
    # so a real launch creates the directories first; a dry run only inspects them.
    shared_artifacts = shared_artifact_dirs(
        repo, brief["role"], create=not args.dry_run
    )
    command = worker_command(
        brief,
        repo,
        worktree,
        args.codex_bin,
        shared_artifacts=shared_artifacts,
        hooks=worker_common.hook_settings(
            worker_common.project_guard(repo, worktree), "codex", worktree
        )["hooks"],
        network_access=args.network_access == "enabled",
    )
    if args.dry_run:
        if skip is None:
            skill_session.verify_brief(repo, brief)
        print(
            json.dumps(
                {
                    "cwd": str(worktree),
                    "command": command,
                    "prompt": prompt,
                    # The hashes to trust are known only to the running app-server.
                    "thread_start": thread_params(brief, worktree, {}),
                }
            )
        )
        return 0
    # The probe checks exactly the shared directories granted above; `shared_artifact_dirs`
    # already created them without following a symlink.
    write_probe = worker_write_probe.write_targets(
        worktree, staging.parent, shared_artifacts, writer=brief["access"] == "write"
    )
    job: Job = {
        "command": command,
        "prompt": prompt,
        "brief": brief,
        "worktree": str(worktree),
        "write_probe": write_probe,
    }
    # The role's skill profile from the brief snapshot (ADR 0044 §2): switched links until exit.
    with (
        skill_session.exit_on_sigterm(),
        modern_web_guidance.cli_environment(mwg_cli),
        worker_common.checked_programs(repo, worktree),
    ):
        session = (
            None if skip is not None else skill_session.apply(repo, worktree, brief)
        )
        if brief.get("execution"):
            # Supervised: the runtime launches only briefs with `execution`. The turn runs in
            # this process, so the app-server stays in its group and its exit is this exit.
            try:
                code = serve_turn(job, emit=emit_event, receipt=None)
            finally:
                restored = skill_session.release(session, "codex worker")
            return code if code or restored else 1
        if session is not None:
            # The detached worker restores the links itself when it exits.
            job["skill_session"] = str(session)
        code = 1
        try:
            code = start_detached(brief, log_path(brief), worktree, job)
        finally:
            # A refused or failed start leaves no worker behind to restore them.
            if code:
                skill_session.release(session, "codex worker")
        return code


def start_detached(brief: Brief, log: Path, worktree: Path, job: Job) -> int:
    """Start the detached worker and return after its native readiness."""
    return worker_common.start_detached_worker(
        adapter_script=Path(__file__),
        label="codex worker",
        brief=brief,
        log=log,
        worktree=worktree,
        job=job,
        startup_timeout=STARTUP_CHECK_SECONDS,
        readiness_timeout=READINESS_REQUESTS * STARTUP_CHECK_SECONDS + 2,
        post_ready_timeout=POST_READY_CHECK_SECONDS,
        popen=subprocess.Popen,
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    dispatch = sub.add_parser(
        "dispatch", help="start a worker for one approved dispatch"
    )
    dispatch.add_argument("--repo", required=True, help="main project root")
    dispatch.add_argument("--brief", required=True, help="immutable dispatch brief")
    dispatch.add_argument("--codex-bin", default="codex", help="Codex executable")
    dispatch.add_argument(
        "--network-access",
        choices=("disabled", "enabled"),
        default="disabled",
        help="native command network policy; enabled also permits local socketpair IPC",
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
    worker = sub.add_parser("_run", help=argparse.SUPPRESS)
    worker.set_defaults(handler=run_worker)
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
        safe_error = worker_common.safe_error_detail(exc, "unknown error")
        print(f"codex worker could not start: {safe_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
