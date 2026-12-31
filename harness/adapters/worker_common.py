"""Shared stdlib helpers for external worker adapters (Gemini CLI, Codex CLI).

Only the Python standard library and sibling ``worker_write_probe`` are imported so standalone
adapters in ``.harness/adapters/`` never import the ``harness`` package.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import IO, TYPE_CHECKING, NamedTuple, NotRequired, Protocol, TypedDict

if TYPE_CHECKING:
    from . import modern_web_guidance, worker_write_probe
elif __package__:
    from . import modern_web_guidance, worker_write_probe
else:
    import modern_web_guidance  # type: ignore[import-not-found]
    import worker_write_probe  # type: ignore[import-not-found]


class PopenFactory(Protocol):
    """Minimal callable contract matching ``subprocess.Popen`` for detached worker launch."""

    def __call__(
        self,
        args: list[str],
        *,
        cwd: Path,
        stdin: int,
        stdout: IO[bytes],
        stderr: int,
        env: dict[str, str],
        start_new_session: bool,
    ) -> subprocess.Popen[bytes]: ...


class Liveness(TypedDict):
    heartbeat_every_seconds: int


class Brief(TypedDict):
    """The brief fields external worker adapters read; the coordinator owns the full contract."""

    dispatch_id: str
    role: str
    resolved_model: str
    resolved_effort: NotRequired[str | None]
    allowed_tools: list[str]
    report_staging_path: str
    context_package_id: str
    liveness: Liveness
    resolved_transport: str
    purpose: str
    access: NotRequired[str]
    runtime_access: NotRequired[dict[str, object]]
    execution: NotRequired[dict[str, object]]
    context_package_summary: NotRequired[dict[str, object] | None]
    flow_stage: NotRequired[dict[str, object] | None]


class WorkerExited(ValueError):
    """The child runtime ended before the turn completed; ``code`` is its exit code."""

    def __init__(self, code: int, detail: str = "") -> None:
        clean = worker_write_probe.safe_detail(detail) if detail else ""
        super().__init__(
            f"native runtime exited with {code}" + (f": {clean}" if clean else "")
        )
        self.code = code


# The developer skill line of a developer prompt (#1161). Adapters are stdlib-only and installed
# outside the hashed orchestration package, so this repeats the literal of
# harness/orchestration/core/developer_skill.py; a parity test keeps both equal.
DEVELOPER_SKILL_RELATIVE = ".harness/skills/developer/SKILL.md"
DEVELOPER_SKILL_INSTRUCTION = (
    "Developer skill: read the installed developer skill {path} before implementation and apply "
    "its scope, test-first and evidence discipline. The immutable brief and the developer role "
    "contract stay authoritative for assignment, scope, commits and the completion report; the "
    "skill grants no path, tool or approval. If the file is missing or unreadable, stop before "
    "any edit with outcome blocked and name the path in blockers."
)

# The contract reads of every worker prompt (#1249). Adapters are stdlib-only and installed
# outside the hashed orchestration package, so this repeats the literal of
# harness/orchestration/core/worker_contract.py; a parity test keeps both equal.
CONTRACT_ROLES_RELATIVE = ".harness/orchestration/roles"
PROJECT_ROLES_RELATIVE = ".harness/roles"
CONTRACT_RULES_RELATIVE = ".claude/rules"
CONTRACT_INSTRUCTION = (
    "Contracts: before task work, read the common role contract {roles}/common.md and your role "
    "contract {roles}/{role}.md. Write English coordination text by {rules}/technical-english.md "
    "and Russian report text by {rules}/technical-russian.md."
)
PROJECT_CONTRACT_INSTRUCTION = (
    "Contracts: before task work, read the common role contract {roles}/common.md and your role "
    "contract {project_roles}/{role}.md. Write English coordination text by {rules}/technical-english.md "
    "and Russian report text by {rules}/technical-russian.md."
)


def contract_instruction(repo: Path, role: str) -> str:
    """Return the contract-reading line pointing built-in roles to orchestration/roles and project roles to .harness/roles."""
    builtin_roles = (repo / CONTRACT_ROLES_RELATIVE).resolve()
    project_roles = (repo / PROJECT_ROLES_RELATIVE).resolve()
    rules = (repo / CONTRACT_RULES_RELATIVE).resolve()
    if not (builtin_roles / f"{role}.md").is_file() and (project_roles / f"{role}.md").is_file():
        return PROJECT_CONTRACT_INSTRUCTION.format(
            roles=builtin_roles,
            project_roles=project_roles,
            rules=rules,
            role=role,
        )
    return CONTRACT_INSTRUCTION.format(roles=builtin_roles, rules=rules, role=role)

HOST_START = """\
You are the {role} worker for dispatch {dispatch_id}.
Brief: {brief}
Report staging path: {staging}
Coordinator CLI: {cli}
Expected worker checkout: {worktree}
Expected startup SHA: {sha}
Before task work, run git rev-parse --show-toplevel, git branch --show-current and git rev-parse HEAD
in your runtime's current directory. Compare the top-level path and HEAD with the expected values
above, and the branch with the brief. Stop on any mismatch; do not reset Git history or claim
another checkout as your actual directory. Confirm your active model and the probed Git top-level:
{cli} dispatch self-report --dispatch {dispatch_id} --model "<actual active model>" --worktree "<probed Git top-level>"
Proceed only after a successful self-report; escalate a mismatch or unavailable model identity.
Immediately after self-report and at least every {heartbeat} seconds while working, run:
{cli} dispatch heartbeat --dispatch {dispatch_id}
"""

CONTAINER_START = """\
You are the {role} worker for dispatch {dispatch_id}, running in a container.
Brief: {brief}
Report staging path: {staging}
Expected worker checkout: {worktree}
Expected startup SHA: {sha}
Before task work, run git rev-parse --show-toplevel, git branch --show-current and git rev-parse HEAD
in your current directory. Compare them with the expected values above and the branch with the
brief. Stop on any mismatch; do not reset Git history.
The coordinator on the host records your model and your heartbeat from your output stream. No
coordinator command runs in this container: never run dispatch self-report, dispatch heartbeat or
report submit.
"""

FOREGROUND_RULE = (
    "Run every command, checks and tests included, in the foreground and wait for its result; this\n"
    "session cannot run background tasks, and your final reply ends it.\n"
)

WORK = """\
Allowed tools: {allowed_tools}. Follow the brief tool allowlist throughout the task.
Context Package {package}: start from its summary in the brief. Read only the indicated
start_line-end_line ranges needed for the task.
{foreground_rule}{context_hint}Work within the brief; escalate a blocker for anything the brief and the package leave out.
Before your final reply, write the completion report JSON to the exact report staging path using
the common and role-specific report contract, with report_language: ru.
Use exact English enums: outcome = completed | blocked | failed; checks_run[].result = pass | fail | not_run.
Set blockers and risks (also in every review axis) to {{"status": "none", "details": ""}} when absent,
or {{"status": "present", "details": "<Russian description>"}} when present. A none status requires empty
details; present requires a non-empty description. Put other explanations in output. Strings, translated
statuses, passed and not-run are invalid; no aliases or old report formats are accepted.
"""

HOST_END = """\
Then run:
{cli} report submit --compact --file "{staging}"
Confirm the ledger receipt in one line. Relay any blocked transition or required next action.
If submission returns ledger_busy, retry after its interval. If submission otherwise fails before
recording, return the command and error as a blocker; keep the report file.
If the result includes completion, relay it to the coordinator for report complete; the report is
already recorded, so submit it only once. Chat text alone does not complete the dispatch.
"""

HOST_CONTEXT = """\
For more, read one section of the pinned package:
{cli} context-package show --dispatch {dispatch_id} --section <section>
(for example related_tests, precedent_cards, memory or goal).
"""

CONTAINER_END = """\
Then stop. The coordinator submits the staged report on the host; your final reply names the
report staging path.
"""


UNSLOP_FIX_INSTRUCTION = (
    "Unslop fix profile: apply skill:unslop only to Unslop findings in carried_items. "
    "Task requirements (definition_of_done, prohibited_changes) and the project's documented "
    "design system always take precedence over aesthetic rules from skill:unslop. "
    "Never edit the pinned upstream SKILL.md snapshot manually."
)


UNSLOP_SKILL_LINK_PATHS: frozenset[str] = frozenset(
    {".claude/skills/unslop", ".agents/skills/unslop"}
)


def unslop_skill_links(links: object) -> list[str]:
    """Return link keys that target the pinned skill:unslop directory."""
    if not isinstance(links, Mapping):
        return []
    return [
        rel
        for rel in links
        if isinstance(rel, str)
        and rel.replace("\\", "/").rstrip("/") in UNSLOP_SKILL_LINK_PATHS
    ]


def unslop_fix_instruction(brief: Mapping[str, object]) -> str:
    """Return the Unslop fix-profile instruction iff a frontend-developer stage links skill:unslop."""
    if brief.get("role") != "frontend-developer":
        return ""
    flow_stage = brief.get("flow_stage")
    links = flow_stage.get("links") if isinstance(flow_stage, Mapping) else None
    return UNSLOP_FIX_INSTRUCTION if unslop_skill_links(links) else ""


def build_worker_prompt(
    brief: Brief,
    brief_path: Path,
    repo: Path,
    worktree: Path,
    sha: str,
    *,
    container: bool = False,
    include_foreground_rule: bool = True,
    adapter_file: Path | None = None,
    mwg_cli: modern_web_guidance.InstalledCli | None = None,
) -> str:
    """Build the standardized external worker prompt for host or container execution."""
    cli = " ".join(
        shlex.quote(part)
        for part in (
            sys.executable,
            str(repo / ".harness" / "orchestration" / "coordinator.py"),
            "--repo",
            str(repo),
        )
    )
    template = (
        CONTAINER_START + WORK + CONTAINER_END
        if container
        else HOST_START + WORK + HOST_END
    )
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
        allowed_tools=", ".join(brief["allowed_tools"]),
        foreground_rule=FOREGROUND_RULE if include_foreground_rule else "",
        context_hint=(
            ""
            if container
            else HOST_CONTEXT.format(cli=cli, dispatch_id=brief["dispatch_id"])
        ),
    )
    prompt += contract_instruction(repo, brief["role"]) + "\n"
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
    unslop_line = unslop_fix_instruction(brief)
    if unslop_line:
        prompt += unslop_line + "\n"
    if (
        container
        and adapter_file is not None
        and (brief.get("context_package_summary") or {}).get("review_focus")
    ):
        read_context = shlex.join(
            [
                "python3",
                str(adapter_file.resolve()),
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
    return prompt


def validate_external_brief(brief: Brief, repo: Path) -> Path:
    """Validate common external-worker brief invariants and return the staging path."""
    role = brief.get("role")
    if role in ("qa", "mutation-qa"):
        raise ValueError(f"role {role} requires the coordinator QA runner")
    if brief.get("purpose") == "publish":
        raise ValueError("purpose publish requires the coordinator publish boundary")
    if brief.get("resolved_transport") != "external":
        raise ValueError("resolved_transport must be external")
    allowed = brief.get("allowed_tools")
    if (
        not isinstance(allowed, list)
        or not allowed
        or any(not isinstance(tool, str) or not tool.strip() for tool in allowed)
    ):
        raise ValueError("allowed_tools must be a non-empty list of tool names")
    if (
        not isinstance(brief.get("resolved_model"), str)
        or not brief["resolved_model"].strip()
    ):
        raise ValueError("resolved_model must be a non-empty string")
    staging = Path(brief["report_staging_path"])
    incoming = repo / ".harness/.sandboxes/scratch/inbox"
    if not staging.is_absolute() or staging.parent.resolve() != incoming.resolve():
        raise ValueError(
            "report_staging_path must be in the incoming reports directory"
        )
    return staging


GUARD_RELATIVE = ".claude/hooks/guard.py"
# Longer than the watchdog of the core, which answers for a rule that hangs.
GUARD_TIMEOUT_SECONDS = 70
# How much longer the core waits here for a person who answers in the console (ADR 0059).
HUMAN_SECONDS = 300


class HookAnswer(NamedTuple):
    """What the project hooks decide about a tool call: ``allow``, ``ask`` a person or ``deny``."""

    decision: str = "allow"
    reason: str = ""


def project_guard(repo: Path, worktree: Path) -> Path:
    """The hook core that checks this worker (ADR 0059): the one of the main checkout, which the
    worker cannot write. A container holds only the worker's own checkout."""
    for root in (repo, worktree):
        path = root / GUARD_RELATIVE
        if path.is_file():
            return path
    raise ValueError(
        f"project hooks are not installed: {GUARD_RELATIVE} is missing; "
        "run `harness update <repo>`, then repeat the launch; a container also needs a worktree "
        "from `coordinator.py worktree create`, which copies the hooks"
    )


@contextlib.contextmanager
def checked_programs(repo: Path, worktree: Path) -> Iterator[None]:
    """Put the wrappers of `git`, `gh` and `glab` first on PATH: the hooks see the command of the
    model, and the wrappers see what a script inside that command runs (ADR 0059)."""
    path = os.environ.get("PATH", "")
    if os.name != "nt":  # there a program is found by `.exe`, so a wrapper is never found
        wrappers = project_guard(repo, worktree).parent / "wrappers"
        os.environ["PATH"] = f"{wrappers}{os.pathsep}{path}"
    try:
        yield
    finally:
        os.environ["PATH"] = path


def run_guard(
    guard: Path,
    worktree: Path,
    *arguments: str,
    event: object = None,
    dispatch: str = "",
    patience: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Run the core for one event of an AI, or `--settings` for the hook settings of that AI."""
    # A coordinator started from an AI session exports the main checkout here.
    names = ("CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "HARNESS_PROJECT_DIR")
    env = {**os.environ, **dict.fromkeys(names, str(worktree))}
    if dispatch:
        # The console shows a hook request under its dispatch; only a runtime launch sets this.
        env["HARNESS_DISPATCH_ID"] = dispatch
    if patience:
        arguments += ("--wait", str(patience))
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(guard), *arguments],
        cwd=worktree,
        env=env,
        input="" if event is None else json.dumps(event),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=GUARD_TIMEOUT_SECONDS + patience,
        check=False,
    )


def brings_hooks(worktree: Path, settings: str, runtime: str) -> bool:
    """Whether the checkout itself starts the project hooks of `runtime` before a tool call."""
    try:
        text = (worktree / settings).read_text(encoding="utf-8")
    except OSError:
        return False
    return f" {runtime} PreToolUse" in text and (worktree / GUARD_RELATIVE).is_file()


def hook_settings(guard: Path, runtime: str, worktree: Path) -> dict[str, object]:
    """The settings of `runtime` that start the core of `guard` whatever the checkout holds; their
    hook table is under `hooks`."""
    done = run_guard(guard, worktree, runtime, "--settings")
    try:
        settings = json.loads(done.stdout)
    except ValueError:
        settings = None
    if (
        not isinstance(settings, dict)
        or not isinstance(settings.get("hooks"), dict)
        or not settings["hooks"]
    ):
        raise ValueError(
            f"project hooks printed no settings (exit code {done.returncode}); run "
            "`harness health <repo>`: it names the command that restores the hooks"
        )
    return settings


def ask_hooks(
    guard: Path,
    runtime: str,
    events: list[dict[str, object]],
    worktree: Path,
    dispatch: str,
    *,
    attended: bool = False,
) -> HookAnswer:
    """What the project hooks decide about a tool call of an ACP session.

    Such a session runs no project hooks (ADR 0050), so the adapter asks the core itself before it
    grants a permission. A person may lift some refusals: the core waits for the answer from the
    console, or, when the adapter asks its operator about every call (`attended`), returns the
    question. An answer that is no decision is a refusal."""
    arguments = [runtime, "PreToolUse", *(["--ask"] if attended else [])]
    patience = 0 if attended else HUMAN_SECONDS
    questions: list[str] = []
    for event in events:
        try:
            done = run_guard(
                guard,
                worktree,
                *arguments,
                event=event,
                dispatch=dispatch,
                patience=patience,
            )
            answer = json.loads(done.stdout or "{}")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return HookAnswer(
                "deny", f"project hooks gave no decision: {type(exc).__name__}"
            )
        said = answer.get("decision") if isinstance(answer, dict) else None
        reason = str(answer.get("reason") or "") if said else done.stderr
        reason = reason.strip().split("\n{", 1)[0]
        if said == "deny" or done.returncode != 0:
            return HookAnswer(
                "deny",
                reason or f"project hooks failed with exit code {done.returncode}",
            )
        if said == "ask":
            questions.append(reason)
    return HookAnswer("ask", "\n".join(questions)) if questions else HookAnswer()


def ask_worker_hooks(
    guard: Path,
    runtime: str,
    events: list[dict[str, object]],
    brief: Brief,
    worktree: Path,
    written: list[str],
    is_report: Callable[[str, Path, Path], bool],
    *,
    attended: bool = False,
) -> HookAnswer:
    """What the project hooks decide about a tool call of the role; `written` are the files it
    writes. The staged report lies outside the worktree they protect: the brief itself names it."""
    staging = Path(brief["report_staging_path"])
    if written and all(is_report(path, staging, worktree) for path in written):
        return HookAnswer(reason="report staging write allowed")
    return ask_hooks(
        guard, runtime, events, worktree, brief["dispatch_id"], attended=attended
    )


def log_path(brief: Brief) -> Path:
    """The worker's stdout+stderr log; console observation reads it by the same rule."""
    return (
        Path(brief["report_staging_path"]).parent.parent
        / "worker-logs"
        / f"{brief['dispatch_id']}.log"
    )


def write_receipt(receipt: Path | None, result: dict[str, object]) -> None:
    """Tell a detached launcher the readiness verdict; atomic replace avoids partial JSON."""
    if receipt is None:
        return
    partial = receipt.with_name(receipt.name + ".partial")
    partial.write_text(json.dumps(result), encoding="utf-8")
    partial.replace(receipt)


def emit_event(event: dict[str, str]) -> None:
    """One allowlisted event line for the runtime's run log; never raw protocol JSON."""
    print(json.dumps({"type": "harness-event", **event}), flush=True)


def exit_status(code: int) -> int:
    """A failed worker's status: its code, 128 + signal, or 1 for a clean early exit."""
    if code < 0:
        return 128 - code
    return code or 1


def safe_error_detail(exc: BaseException | object, fallback: str) -> str:
    """Redact credentials and control characters from an error detail string."""
    return (
        worker_write_probe.safe_detail(str(exc), limit=1200, keep_head=True) or fallback
    )


def start_detached_worker(
    *,
    adapter_script: Path,
    label: str,
    brief: Brief,
    log: Path,
    worktree: Path,
    job: Mapping[str, object],
    startup_timeout: float,
    readiness_timeout: float,
    post_ready_timeout: float,
    popen: PopenFactory | None = None,
) -> int:
    """Launch a detached ``_run`` child and wait for its atomic readiness receipt."""
    log.parent.mkdir(parents=True, exist_ok=True)
    receipt = log.with_name(f"{brief['dispatch_id']}.ready.json")
    receipt.unlink(missing_ok=True)
    # The commands of the role carry the same label as the hooks that check them.
    env = {**os.environ, "HARNESS_DISPATCH_ID": str(brief["dispatch_id"])}
    with log.open("ab") as sink:
        if popen is not None:
            process = popen(
                [sys.executable, str(adapter_script.resolve()), "_run"],
                cwd=worktree,
                stdin=subprocess.PIPE,
                stdout=sink,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
        else:
            process = subprocess.Popen(
                [sys.executable, str(adapter_script.resolve()), "_run"],
                cwd=worktree,
                stdin=subprocess.PIPE,
                stdout=sink,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
    if process.stdin is None:
        raise OSError(f"{label} child process opened without stdin pipe")
    try:
        process.stdin.write(
            json.dumps({**job, "receipt": str(receipt)}).encode("utf-8")
        )
        process.stdin.close()
    except BrokenPipeError:
        process.wait(timeout=startup_timeout)
    deadline = time.monotonic() + readiness_timeout
    while time.monotonic() < deadline:
        if receipt.exists():
            try:
                result = json.loads(receipt.read_text(encoding="utf-8"))
            except ValueError:
                time.sleep(0.02)
                continue
            if isinstance(result, dict) and result.get("ready") is True:
                try:
                    process.wait(timeout=post_ready_timeout)
                except subprocess.TimeoutExpired:
                    return 0
                break
            process.wait(timeout=3)
            error = result.get("error") if isinstance(result, dict) else None
            safe_error = (
                safe_error_detail(error, "worker startup failed")
                if error
                else "worker startup failed"
            )
            print(f"{label} could not start: {safe_error}", file=sys.stderr)
            return 1
        if process.poll() is not None:
            break
        time.sleep(0.02)
    if process.poll() is None:
        if sys.platform != "win32":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=3)
    tail = worker_write_probe.safe_detail(
        log.read_text(encoding="utf-8", errors="replace")[-500:]
    )
    print(f"{label} failed before native readiness: {tail}", file=sys.stderr)
    return 1


def read_context_section(args: argparse.Namespace) -> int:
    """Read one verified section from a container review's pinned Context Package."""
    brief = json.loads(Path(args.brief).read_bytes())
    dispatch_id = brief["dispatch_id"]
    if (
        brief.get("role")
        not in {"code-review", "review-standards", "review-spec", "review-unslop"}
        or not (brief.get("context_package_summary") or {}).get("review_focus")
        or not re.fullmatch(r"dispatch-[a-zA-Z0-9-]+", dispatch_id)
    ):
        raise ValueError("expected a compact review brief")
    runs = Path(args.repo).resolve() / ".harness/.sandboxes/runs"
    path = runs / f"review-context-{dispatch_id}.json"
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != brief["context_package_sha256"]:
        raise ValueError("review Context Package hash differs from the approved brief")
    package = json.loads(content)
    if package.get("context_package_id") != brief["context_package_id"]:
        raise ValueError("review Context Package does not match the approved brief")
    if args.section not in package:
        raise ValueError(
            "requested section is absent from the pinned review Context Package"
        )
    print(json.dumps({args.section: package[args.section]}, ensure_ascii=False))
    return 0
