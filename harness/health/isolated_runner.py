"""Изолированный runner одного теста (site/docs/hooks/run-test.md, docs/adr/0014).

`.claude/hooks/run-test.sh <test-id>` запускает один выбранный тест командой `test_runner` из
`.harness/project.json` внутри bubblewrap: checkout, `.git` и конфигурация runner доступны тесту
и его потомкам только на чтение, сокеты сервисов хоста в `/run` скрыты, запись разрешена в
каталоги `test_paths`, в `/tmp` (свой пустой каталог запуска, как hermetic `/tmp` в Bazel) и в
свежие `cache/` и `reports/` запуска. Тест никогда не запускается без песочницы, подтверждённой
probe: любой провал до запуска даёт отказ. Вывод —
одна JSON-строка не длиннее 512 байт без путей, вывода теста и окружения; полный лог остаётся
локальным артефактом запуска.

С `--mutant-ref <finding_ref>` тест запускается дважды: на кандидате и на одном мутанте, который
виден только внутри песочницы (`isolated_runner_mutant.py`, docs/adr/0054, раздел 6).

Модуль использует только stdlib и поставляется в `.harness/health/` целевого проекта; shim
`run-test.sh` загружает его через `python3 -I -B`, не исполняя ничего из зон записи.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import (
    IO,
    BinaryIO,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Protocol,
    Sequence,
    cast,
)

from harness.storage import storage_path

from .project_files import (
    TEST_ID_PLACEHOLDER,
    test_paths_problems,
    test_runner_problems,
)

PROJECT_JSON_REL = Path(".harness") / "project.json"
# A pytest node id or a unittest dotted id: no leading '-', whitespace or shell metacharacter.
TEST_ID_PATTERN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/\[\]-]{0,199}")
# The only supported zone form is '<literal directory>/**'.
ZONE_SUFFIX = "/**"
GLOB_CHARACTERS = frozenset("*?[]{}\\")
# Top-level directories that hold the repository, the harness and runtime configuration. The runner
# works without the hooks of the project, so the directories of every AI are listed here; a test
# compares them with the adapters and with test-author-guard.py.
PROTECTED_TOP_LEVEL = frozenset(
    {
        ".git",
        ".harness",
        ".agents",
        ".claude",
        ".codex",
        ".cursor",
        ".gemini",
        ".grok",
    }
)
# The sandbox's /tmp, as in Bazel's hermetic /tmp: each launch mounts its own fresh, empty
# directory of the run here (`_launch_tmp`), never the host's /tmp. HOME and TMPDIR of the test
# point here; the short path keeps database sockets within AF_UNIX's 107-byte limit.
SANDBOX_TMP = "/tmp"
# The sandbox replaces these with its own /tmp, /run, /dev and /proc: a checkout below them is
# invisible.
MASKED_ROOTS = (SANDBOX_TMP, "/run", "/dev", "/proc")
# Host service sockets live in /run (/var/run links there): the D-Bus buses and the systemd user
# manager in /run/user/<uid>, container engines. A read-only bind does not stop connect(), and such
# a service starts processes outside the sandbox, so the sandbox mounts an empty tmpfs over /run
# and the probe requires both paths to be empty.
HIDDEN_ROOTS = ("/run", "/var/run")
ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
_DOTNET_PASSTHROUGH = ("DOTNET_ROOT", "NUGET_PACKAGES")
_DOTNET_BUILD_ERROR = re.compile(
    rb"(?::\s*error\s+(?:CS|FS|VB|NETSDK|NU)\d+:|(?:^|\n)\s*error\s+(?:CS|FS|VB|NETSDK|NU)\d+:)"
)
TIMEOUT_SECONDS = 300.0
PROBE_TIMEOUT_SECONDS = 60.0
LOG_LIMIT_BYTES = 4 * 1024 * 1024
LOG_TRUNCATED = b"\n[run-test: log truncated at 4 MiB]\n"
OUTPUT_LIMIT_BYTES = 512
# The `--probe` answer when the runner itself fails; run-test.sh prints the same line.
PROBE_RUNNER_UNAVAILABLE = (
    '{"status":"unavailable","reason":"runner_unavailable","detail":null}'
)
# Readers of a finished process: a pipe still open after this long is abandoned.
DRAIN_SECONDS = 5.0
STATUS_LIMIT_BYTES = 64 * 1024
READ_CHUNK = 65536

EXIT_PASSED = 0
EXIT_FAILED = 1
EXIT_REFUSED = 3

ISOLATION_UNAVAILABLE = "isolation_unavailable"
REFUSAL_REASONS = frozenset(
    {
        "runner_unavailable",
        "test_id_invalid",
        "config_invalid",
        "test_paths_missing",
        "test_runner_missing",
        "write_zone_rejected",
        "build_failed",
        "build_timeout",
        "database_unavailable",
        "mutant_ref_invalid",
        "language_not_supported",
        "mutant_not_found",
        "mutation_unavailable",
        ISOLATION_UNAVAILABLE,
    }
)
ISOLATION_DETAILS = frozenset(
    {"platform", "bwrap_missing", "checkout_masked", "sandbox_failed", "probe_failed"}
)

# Runs inside the sandbox with HIDDEN_ROOTS and two paths: creating the first path in the checkout
# root must fail with EROFS, every hidden root must be empty or absent, and a write to the second
# path in the run cache must pass. The runner checks the files from outside and removes them.
PROBE_SCRIPT = (
    "import errno, json, os, sys\n"
    "plan, *hidden, blocked, allowed = sys.argv[1:]\n"
    "valid = True\n"
    "for path, writable in json.loads(plan):\n"
    "    try:\n"
    "        with open(path, 'x') as handle: handle.write('ok')\n"
    "    except OSError as error:\n"
    "        valid = valid and not writable and error.errno == errno.EROFS\n"
    "    else:\n"
    "        valid = valid and writable\n"
    "try:\n"
    "    os.close(os.open(blocked, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))\n"
    "except OSError as error:\n"
    "    denied = error.errno == errno.EROFS\n"
    "else:\n"
    "    denied = False\n"
    "empty = not any(os.path.isdir(root) and os.listdir(root) for root in hidden)\n"
    "with open(allowed, 'w') as handle:\n"
    "    handle.write('ok')\n"
    "sys.exit(0 if denied and empty and valid else 1)\n"
)


class Refused(Exception):
    """The runner refuses before the test runs; `detail` only explains isolation_unavailable."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        assert reason in REFUSAL_REASONS
        assert (detail in ISOLATION_DETAILS) == (reason == ISOLATION_UNAVAILABLE)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Build:
    command: list[str]
    artifact_paths: list[str]


@dataclass(frozen=True)
class Settings:
    test_paths: list[str]
    command: list[str]
    build: Build | None = None
    database: dict[str, object] | None = None


@dataclass(frozen=True)
class Mount:
    source: Path
    target: Path
    writable: bool = False


@dataclass(frozen=True)
class Mutant:
    """A repository-relative source file and its content with one mutant applied."""

    path: str
    source: bytes


@dataclass(frozen=True)
class Outcome:
    """One runner answer before rendering."""

    test_id: str | None
    result: str
    reason: str
    detail: str | None = None
    exit_code: int | None = None
    run_id: str | None = None

    @property
    def status(self) -> int:
        """Process exit status: 0 passed or killed_mutant, 3 refused, 1 any other answer."""
        if self.result in ("passed", "killed_mutant"):
            return EXIT_PASSED
        if self.result == "refused":
            return EXIT_REFUSED
        return EXIT_FAILED


@dataclass(frozen=True)
class Launch:
    """What one sandboxed process run produced."""

    # bwrap reported the child pid: the sandbox was set up and the command was started in it.
    started: bool
    exit_code: int | None
    timed_out: bool = False
    database_unavailable: bool = False


class Launcher(Protocol):
    """Runs the argv that `build` returns for the status fd and streams its output to `log`."""

    def __call__(
        self,
        build: Callable[[int], list[str]],
        *,
        env: Mapping[str, str],
        log: Path,
        timeout: float,
        session: bool = False,
    ) -> Launch: ...


def valid_test_id(value: object) -> bool:
    """True for an id the runner may pass to the test command as one argument."""
    return isinstance(value, str) and TEST_ID_PATTERN.fullmatch(value) is not None


def render(outcome: Outcome) -> str:
    """The one sanitized output line: fixed keys, at most OUTPUT_LIMIT_BYTES bytes."""
    line = json.dumps(
        {
            "test_id": outcome.test_id if valid_test_id(outcome.test_id) else None,
            "result": outcome.result,
            "reason": outcome.reason,
            "detail": outcome.detail,
            "exit_code": outcome.exit_code,
            "run_id": outcome.run_id,
        },
        separators=(",", ":"),
    )
    assert len(line.encode("utf-8")) <= OUTPUT_LIMIT_BYTES
    return line


def render_probe(detail: str | None) -> str:
    """The `--probe` line: ok, or unavailable with the isolation detail."""
    if detail is None:
        return json.dumps({"status": "ok"}, separators=(",", ":"))
    reason = ISOLATION_UNAVAILABLE if detail in ISOLATION_DETAILS else detail
    return json.dumps(
        {
            "status": "unavailable",
            "reason": reason,
            "detail": detail if reason == ISOLATION_UNAVAILABLE else None,
        },
        separators=(",", ":"),
    )


def load_settings(repo: Path) -> Settings:
    """`test_paths` and `test_runner.command` from the project config, checked by the health
    validators; any other state is a refusal."""
    try:
        data = json.loads((repo / PROJECT_JSON_REL).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refused("test_paths_missing") from None
    except (OSError, ValueError, RecursionError):
        raise Refused("config_invalid") from None
    if not isinstance(data, dict):
        raise Refused("config_invalid")
    if "test_paths" not in data:
        raise Refused("test_paths_missing")
    if test_paths_problems(data["test_paths"]):
        raise Refused("config_invalid")
    if "test_runner" not in data:
        raise Refused("test_runner_missing")
    if test_runner_problems(data["test_runner"]):
        raise Refused("config_invalid")
    build = data["test_runner"].get("build")
    return Settings(
        list(data["test_paths"]),
        list(data["test_runner"]["command"]),
        Build(build["command"], build["artifact_paths"]) if build else None,
        data["test_runner"].get("database"),
    )


def write_zones(repo: Path, globs: Iterable[str]) -> list[Path]:
    """Directories the test may write, one per `test_paths` glob; `repo` must be resolved.

    Only '<literal directory>/**' outside the protected top-level directories is accepted. The
    directory must exist, no component of its path may be a symlink, no zone may contain another,
    and no regular file in it may have a second hard link: each of these would give the test a
    writable alias of the checkout.
    """
    zones = [_zone(repo, glob) for glob in globs]
    for zone in zones:
        if any(other != zone and other in zone.parents for other in zones):
            raise Refused("write_zone_rejected")
    if len(set(zones)) != len(zones):
        raise Refused("write_zone_rejected")
    return zones


def _zone(repo: Path, glob: str) -> Path:
    """The directory of one '<literal directory>/**' glob; any other form is refused."""
    if not glob.endswith(ZONE_SUFFIX):
        raise Refused("write_zone_rejected")
    parts = glob[: -len(ZONE_SUFFIX)].split("/")
    if any(
        part in ("", ".", "..") or GLOB_CHARACTERS.intersection(part) for part in parts
    ):
        raise Refused("write_zone_rejected")
    if parts[0].lower() in PROTECTED_TOP_LEVEL:
        raise Refused("write_zone_rejected")
    zone = repo
    for part in parts:
        zone = zone / part
        try:
            mode = os.lstat(zone).st_mode
        except OSError:
            raise Refused("write_zone_rejected") from None
        if not stat.S_ISDIR(mode):
            raise Refused("write_zone_rejected")
    if Path(os.path.realpath(zone)) != zone or _has_linked_file(zone):
        raise Refused("write_zone_rejected")
    return zone


def artifact_zones(
    repo: Path, build: Build | None, test_zones: Sequence[Path]
) -> list[Path]:
    """Only empty, disjoint target directories can hide fresh run-owned artifacts."""
    if build is None:
        return []
    targets = write_zones(repo, build.artifact_paths)
    try:
        if any(any(target.iterdir()) for target in targets):
            raise Refused("write_zone_rejected")
    except OSError:
        raise Refused("write_zone_rejected") from None
    if any(
        left == right or left in right.parents or right in left.parents
        for left in targets
        for right in test_zones
    ):
        raise Refused("write_zone_rejected")
    return targets


def _has_linked_file(zone: Path) -> bool:
    """True when a regular file below `zone` has more than one hard link (or cannot be read)."""

    def failed(error: OSError) -> None:
        raise error

    try:
        for directory, _, files in os.walk(zone, onerror=failed):
            for name in files:
                info = os.lstat(os.path.join(directory, name))
                if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                    return True
    except OSError:
        return True
    return False


def _masked(path: Path) -> bool:
    """True when the sandbox hides `path` behind its own /tmp, /run, /dev or /proc."""
    text = path.as_posix()
    return any(text == root or text.startswith(root + "/") for root in MASKED_ROOTS)


def sandbox_argv(
    bwrap: str,
    repo: Path,
    binds: Sequence[Path | Mount],
    command: Sequence[str],
    status_fd: int,
    tmp: Path,
) -> list[str]:
    """The bubblewrap argv of ADR 0035: a read-only root, private /dev and /proc, the launch's own
    `tmp` as /tmp, an empty /run without host sockets, writable `binds`, every namespace unshared
    and no capabilities; `command` runs without a shell."""
    argv = [
        bwrap,
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--bind",
        str(tmp),
        SANDBOX_TMP,
        "--tmpfs",
        "/run",
    ]
    for path in binds:
        if isinstance(path, Mount):
            argv += [
                "--bind" if path.writable else "--ro-bind",
                str(path.source),
                str(path.target),
            ]
        else:
            argv += ["--bind", str(path), str(path)]
    argv += [
        "--chdir",
        str(repo),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--json-status-fd",
        str(status_fd),
        "--",
        *command,
    ]
    return argv


def command_for(command: Sequence[str], test_id: str) -> list[str]:
    """The configured argv with its one `{test_id}` element replaced by the id."""
    return [test_id if part == TEST_ID_PLACEHOLDER else part for part in command]


def sandbox_environment(
    cache: Path, reports: Path, environ: Mapping[str, str]
) -> dict[str, str]:
    """The test's whole environment: allowlisted locale and PATH plus the run's own locations."""
    env = {name: environ[name] for name in ENV_ALLOWLIST if name in environ}
    env.update(
        HOME=SANDBOX_TMP,
        TMPDIR=SANDBOX_TMP,
        XDG_CACHE_HOME=str(cache),
        PYTHONPYCACHEPREFIX=str(cache / "pycache"),
        HARNESS_TEST_CACHE_DIR=str(cache),
        HARNESS_TEST_REPORT_DIR=str(reports),
    )
    return env


def _is_dotnet_command(command: Sequence[str]) -> bool:
    """True when ``command[0]`` invokes the ``dotnet`` CLI."""
    return bool(command) and Path(command[0]).name.lower() in {"dotnet", "dotnet.exe"}


def _dotnet_environment(
    base: Mapping[str, str], environ: Mapping[str, str], *, has_build: bool
) -> dict[str, str]:
    """Extend ``sandbox_environment`` for ``dotnet`` inside the read-only sandbox."""
    env = dict(base)
    env.update(
        DOTNET_CLI_HOME=SANDBOX_TMP,
        NUGET_SCRATCH=f"{SANDBOX_TMP}/nuget-scratch",
        DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_NOLOGO="1",
        DOTNET_EnableDiagnostics="0",
        UseSharedCompilation="false",
        MSBUILDDISABLENODEREUSE="1",
    )
    for name in _DOTNET_PASSTHROUGH:
        if name in environ:
            env[name] = environ[name]
    if not has_build:
        env["UseArtifactsOutput"] = "true"
        env["ArtifactsPath"] = f"{SANDBOX_TMP}/dotnet-artifacts"
    return env


def _has_dotnet_build_error(log: Path) -> bool:
    """True when the capped run log contains a compiler, SDK, or NuGet restore error."""
    try:
        with open(log, "rb") as handle:
            data = handle.read(LOG_LIMIT_BYTES)
    except OSError:
        return False
    return _DOTNET_BUILD_ERROR.search(data) is not None


def launch(
    build: Callable[[int], list[str]],
    *,
    env: Mapping[str, str],
    log: Path,
    timeout: float,
    session: bool = False,
) -> Launch:
    """Run the argv `build(status_fd)` in a new session, append its capped output to `log` and
    kill its process group on timeout. `started` needs a `child-pid` record on the status fd."""
    try:
        sink = open(log, "ab")
    except OSError:
        return Launch(started=False, exit_code=None)
    read_fd, write_fd = os.pipe()
    status = bytearray()
    session_status = bytearray()
    try:
        with sink:
            try:
                process = subprocess.Popen(
                    build(write_fd),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE if session else subprocess.STDOUT,
                    env=dict(env),
                    pass_fds=(write_fd,),
                    start_new_session=True,
                )
            except (OSError, ValueError):
                return Launch(started=False, exit_code=None)
            finally:
                os.close(write_fd)
            assert process.stdout is not None
            output = process.stderr if session else process.stdout
            assert output is not None
            readers = [
                threading.Thread(target=_copy_capped, args=(output, sink), daemon=True),
                threading.Thread(
                    target=_read_status, args=(read_fd, status), daemon=True
                ),
            ]
            if session:
                readers.append(
                    threading.Thread(
                        target=_read_status,
                        args=(process.stdout.fileno(), session_status),
                        daemon=True,
                    )
                )
            for reader in readers:
                reader.start()
            timed_out = False
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_group(process)
                process.wait()
            for reader in readers:
                reader.join(DRAIN_SECONDS)
            process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
    finally:
        os.close(read_fd)
    return Launch(
        started=_child_started(bytes(status)),
        exit_code=None if timed_out else process.returncode,
        timed_out=timed_out,
        database_unavailable=session
        and bytes(session_status).strip() != b'{"database":"ready"}',
    )


def _copy_capped(source: IO[bytes], sink: BinaryIO) -> None:
    """Stream `source` into `sink` until the log holds LOG_LIMIT_BYTES, then drain it."""
    truncated = False
    # A reader abandoned after DRAIN_SECONDS meets closed files: it stops quietly.
    try:
        written = sink.tell()
        while chunk := os.read(source.fileno(), READ_CHUNK):
            if written < LOG_LIMIT_BYTES:
                part = chunk[: LOG_LIMIT_BYTES - written]
                sink.write(part)
                written += len(part)
                if len(part) == len(chunk):
                    continue
            if not truncated:
                sink.write(LOG_TRUNCATED)
                truncated = True
        sink.flush()
    except (OSError, ValueError):
        return


def _read_status(fd: int, status: bytearray) -> None:
    """Collect what bwrap writes on its status fd, up to STATUS_LIMIT_BYTES."""
    try:
        while chunk := os.read(fd, READ_CHUNK):
            status.extend(chunk[: max(0, STATUS_LIMIT_BYTES - len(status))])
    except OSError:
        return


def _child_started(status: bytes) -> bool:
    """True when one JSON document on the status fd carries `child-pid`."""
    for line in status.decode("utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and "child-pid" in record:
            return True
    return False


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    """Kill the session the process leads; --die-with-parent ends the sandboxed tree."""
    if sys.platform == "win32":
        process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        process.kill()


def new_run_id() -> str:
    """A fresh hex run id."""
    return secrets.token_hex(8)


def _require_isolation(
    repo: Path, platform: str, which: Callable[[str], str | None]
) -> str:
    """The bwrap path when this host can host the sandbox at all."""
    if platform != "linux":
        raise Refused(ISOLATION_UNAVAILABLE, "platform")
    bwrap = which("bwrap")
    if not bwrap:
        raise Refused(ISOLATION_UNAVAILABLE, "bwrap_missing")
    if _masked(repo):
        raise Refused(ISOLATION_UNAVAILABLE, "checkout_masked")
    return bwrap


def _make_run_dir(repo: Path, run_id: str) -> Path:
    """Create `.harness/.sandboxes/runs/isolated-test-<run_id>/` with empty cache/ and reports/."""
    try:
        run_dir = storage_path(repo, "runs", f"isolated-test-{run_id}")
        if _masked(run_dir.resolve()):
            raise Refused(ISOLATION_UNAVAILABLE, "checkout_masked")
        for name in ("cache", "reports"):
            (run_dir / name).mkdir(parents=True)
        return run_dir.resolve()
    except (OSError, ValueError):
        raise Refused(ISOLATION_UNAVAILABLE, "sandbox_failed") from None


@contextmanager
def _launch_tmp(run_dir: Path) -> Iterator[Path]:
    """A fresh, empty directory of the run for one launch's /tmp, removed after the launch: the
    data stays in the harness storage, and no launch sees what an earlier one left in /tmp."""
    try:
        directory = Path(tempfile.mkdtemp(prefix="tmp-", dir=run_dir))
    except OSError:
        raise Refused(ISOLATION_UNAVAILABLE, "sandbox_failed") from None
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _probe(
    *,
    bwrap: str,
    repo: Path,
    binds: Sequence[Path | Mount],
    env: Mapping[str, str],
    run_dir: Path,
    launcher: Launcher,
    run_id: str,
    readonly_targets: Sequence[Path] = (),
    overlays: Sequence[Mount] = (),
) -> None:
    """Prove with the test's own mounts that the checkout is read-only, the host sockets are
    hidden and the cache is writable. `overlays` are read-only file mounts: they are mounted, but
    no marker can be created inside a file."""
    blocked = repo / f".harness-isolation-probe-{run_id}"
    allowed = run_dir / "cache" / "isolation-probe"
    if os.path.lexists(blocked):
        raise Refused(ISOLATION_UNAVAILABLE, "probe_failed")
    marker = f".harness-mount-probe-{run_id}"
    plan = [(str(target / marker), False) for target in readonly_targets]
    cleanup = [target / marker for target in readonly_targets]
    for mount in binds:
        target = mount.target if isinstance(mount, Mount) else mount
        source = mount.source if isinstance(mount, Mount) else mount
        writable = mount.writable if isinstance(mount, Mount) else True
        plan.append((str(target / marker), writable))
        cleanup.append(source / marker)
    if any(os.path.lexists(path) for path in cleanup):
        raise Refused(ISOLATION_UNAVAILABLE, "probe_failed")
    command = [
        sys.executable,
        "-I",
        "-B",
        "-c",
        PROBE_SCRIPT,
        json.dumps(plan),
        *HIDDEN_ROOTS,
        str(blocked),
        str(allowed),
    ]
    try:
        with _launch_tmp(run_dir) as tmp:
            result = launcher(
                lambda fd: sandbox_argv(
                    bwrap, repo, [*binds, *overlays], command, fd, tmp
                ),
                env=env,
                log=run_dir / "log.txt",
                timeout=PROBE_TIMEOUT_SECONDS,
            )
        isolated = (
            result.exit_code == 0
            and not os.path.lexists(blocked)
            and _read_marker(allowed) == "ok"
        )
    finally:
        blocked.unlink(missing_ok=True)
        allowed.unlink(missing_ok=True)
        for path in cleanup:
            path.unlink(missing_ok=True)
    if not result.started:
        raise Refused(ISOLATION_UNAVAILABLE, "sandbox_failed")
    if not isolated:
        raise Refused(ISOLATION_UNAVAILABLE, "probe_failed")


def _read_marker(path: Path) -> str | None:
    """The probe marker text, or None when the probe did not write it."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def probe(
    repo: Path,
    *,
    readonly_tests: bool = False,
    launcher: Launcher = launch,
    platform: str = sys.platform,
    which: Callable[[str], str | None] = shutil.which,
    environ: Mapping[str, str] = os.environ,
) -> str | None:
    """Validate configured settings and phase mount plans without build, server or selected test.

    With no project config, retain the host-only probe. Return a fixed refusal reason/detail.
    """
    repo = repo.resolve()
    run_id = new_run_id()
    run_dir: Path | None = None
    try:
        settings = load_settings(repo) if (repo / PROJECT_JSON_REL).exists() else None
        zones = write_zones(repo, settings.test_paths) if settings else []
        targets = artifact_zones(repo, settings.build, zones) if settings else []
        bwrap = _require_isolation(repo, platform, which)
        run_dir = _make_run_dir(repo, run_id)
        cache, reports = run_dir / "cache", run_dir / "reports"
        artifacts = []
        for index, target in enumerate(targets):
            backing = run_dir / "artifacts" / str(index)
            backing.mkdir(parents=True)
            artifacts.append(Mount(backing, target))
        phases: list[tuple[list[Path | Mount], Sequence[Path]]] = []
        if settings and settings.build:
            phases.append(
                (
                    [
                        *[Mount(item.source, item.target, True) for item in artifacts],
                        cache,
                        reports,
                    ],
                    zones,
                )
            )
        test_binds: list[Path | Mount] = [
            *([] if readonly_tests else zones),
            *artifacts,
            cache,
            reports,
        ]
        phases.append((test_binds, zones if readonly_tests else []))
        for binds, readonly in phases:
            _probe(
                bwrap=bwrap,
                repo=repo,
                binds=binds,
                env=sandbox_environment(cache, reports, environ),
                run_dir=run_dir,
                launcher=launcher,
                run_id=run_id,
                readonly_targets=readonly,
            )
    except Refused as refusal:
        return (
            refusal.detail
            if refusal.reason == ISOLATION_UNAVAILABLE
            else refusal.reason
        )
    finally:
        if run_dir is not None:
            shutil.rmtree(run_dir, ignore_errors=True)
    return None


def run_test(
    repo: Path,
    test_id: str,
    *,
    mutant_ref: str | None = None,
    readonly_tests: bool = False,
    launcher: Launcher = launch,
    platform: str = sys.platform,
    which: Callable[[str], str | None] = shutil.which,
    environ: Mapping[str, str] = os.environ,
) -> Outcome:
    """Run one test in the sandbox; every check before the test fails closed with a refusal.

    Order: id, settings, zones, host, run directory, protected build, selected-phase probe, test.
    With `mutant_ref` the reference is checked right after the id, and the test runs on the
    candidate and then on that mutant.
    """
    if not valid_test_id(test_id):
        return Outcome(None, "refused", "test_id_invalid")
    repo = repo.resolve()

    def run_once(
        mutant: Mutant | None = None,
        private_zones: bool = False,
        timeout: float | None = None,
    ) -> Outcome:
        return _run_once(
            repo,
            test_id,
            mutant=mutant,
            private_zones=private_zones,
            timeout=TIMEOUT_SECONDS if timeout is None else timeout,
            readonly_tests=readonly_tests,
            launcher=launcher,
            platform=platform,
            which=which,
            environ=environ,
        )

    if mutant_ref is None:
        return run_once()
    from .isolated_runner_mutant import run_on_mutant

    return run_on_mutant(
        repo, test_id, mutant_ref, run_once, private_zones=not readonly_tests
    )


def _mutant_mount(repo: Path, mutant: Mutant, run_dir: Path) -> Mount:
    """The mutated file as a copy in the run directory, mounted read-only over the original."""
    target = repo / mutant.path
    copy = run_dir / "mutant" / target.name
    copy.parent.mkdir()
    copy.write_bytes(mutant.source)
    copy.chmod(stat.S_IMODE(target.stat().st_mode))
    return Mount(copy, target)


def _zone_copies(zones: Sequence[Path], run_dir: Path) -> list[Path | Mount]:
    """Writable copies of the test zones, so that the test never writes into the checkout."""
    copies: list[Path | Mount] = []
    for index, zone in enumerate(zones):
        copy = run_dir / "zones" / str(index)
        _copy_zone(zone, copy)
        copies.append(Mount(copy, zone, True))
    return copies


def _copy_zone(zone: Path, copy: Path) -> None:
    """Copy a directory with its symlinks kept as links, never followed out of the zone."""
    links: list[Path] = []

    def skip_links(directory: str, names: list[str]) -> list[str]:
        found = [name for name in names if Path(directory, name).is_symlink()]
        links.extend(Path(directory, name) for name in found)
        return found

    shutil.copytree(zone, copy, ignore=skip_links)
    for link in links:
        os.symlink(
            os.readlink(link),
            copy / link.relative_to(zone),
            target_is_directory=link.is_dir(),
        )


def _run_once(
    repo: Path,
    test_id: str,
    *,
    mutant: Mutant | None,
    private_zones: bool,
    timeout: float,
    readonly_tests: bool,
    launcher: Launcher,
    platform: str,
    which: Callable[[str], str | None],
    environ: Mapping[str, str],
) -> Outcome:
    """One sandboxed run in its own run directory; `mutant` is mounted over its source file."""
    run_id: str | None = None
    run_dir: Path | None = None
    try:
        settings = load_settings(repo)
        zones = write_zones(repo, settings.test_paths)
        targets = artifact_zones(repo, settings.build, zones)
        bwrap = _require_isolation(repo, platform, which)
        run_id = new_run_id()
        run_dir = _make_run_dir(repo, run_id)
        cache, reports = run_dir / "cache", run_dir / "reports"
        try:
            overlays = [_mutant_mount(repo, mutant, run_dir)] if mutant else []
            writable: list[Path | Mount] = (
                _zone_copies(zones, run_dir) if private_zones else [*zones]
            )
        except OSError:
            raise Refused(ISOLATION_UNAVAILABLE, "sandbox_failed") from None
        artifacts = []
        for index, target in enumerate(targets):
            backing = run_dir / "artifacts" / str(index)
            backing.mkdir(parents=True)
            artifacts.append(Mount(backing, target))
        if settings.build is not None:
            preparation = [Mount(item.source, item.target, True) for item in artifacts]
            prepare_binds: list[Path | Mount] = [*preparation, cache, reports]
            _probe(
                bwrap=bwrap,
                repo=repo,
                binds=prepare_binds,
                env=sandbox_environment(cache, reports, environ),
                run_dir=run_dir,
                launcher=launcher,
                run_id=run_id,
                readonly_targets=zones,
                overlays=overlays,
            )
            build_command = settings.build.command
            build_env = sandbox_environment(cache, reports, environ)
            if _is_dotnet_command(build_command):
                build_env = _dotnet_environment(build_env, environ, has_build=True)
            with _launch_tmp(run_dir) as tmp:
                built = launcher(
                    lambda fd: sandbox_argv(
                        bwrap,
                        repo,
                        [*prepare_binds, *overlays],
                        build_command,
                        fd,
                        tmp,
                    ),
                    env=build_env,
                    log=run_dir / "log.txt",
                    timeout=TIMEOUT_SECONDS,
                )
            if not built.started:
                raise Refused(ISOLATION_UNAVAILABLE, "sandbox_failed")
            if built.timed_out:
                raise Refused("build_timeout")
            if built.exit_code != 0:
                raise Refused("build_failed")
        binds: list[Path | Mount] = [
            *([] if readonly_tests else writable),
            *artifacts,
            cache,
            reports,
        ]
        env = sandbox_environment(cache, reports, environ)
        argv = command_for(settings.command, test_id)
        if _is_dotnet_command(argv):
            env = _dotnet_environment(
                env, environ, has_build=settings.build is not None
            )
        _probe(
            bwrap=bwrap,
            repo=repo,
            binds=binds,
            env=env,
            run_dir=run_dir,
            launcher=launcher,
            run_id=run_id,
            readonly_targets=zones if readonly_tests else [],
            overlays=overlays,
        )
        database = settings.database
        use_database = database is not None and any(
            fnmatch.fnmatchcase(test_id, selector)
            for selector in cast(list[str], database["test_ids"])
        )
        if use_database:
            argv = [
                sys.executable,
                "-I",
                "-B",
                str(repo / ".harness/health/isolated_runner_session.py"),
                json.dumps(database),
                json.dumps(argv),
            ]
        session_options = {"session": True} if use_database else {}
        with _launch_tmp(run_dir) as tmp:
            result = launcher(
                lambda fd: sandbox_argv(
                    bwrap, repo, [*binds, *overlays], argv, fd, tmp
                ),
                env=env,
                log=run_dir / "log.txt",
                timeout=timeout,
                **session_options,
            )
        if not result.started:
            raise Refused(ISOLATION_UNAVAILABLE, "sandbox_failed")
        if result.database_unavailable and not result.timed_out:
            raise Refused("database_unavailable")
    except Refused as refusal:
        return Outcome(
            test_id, "refused", refusal.reason, refusal.detail, run_id=run_id
        )
    finally:
        if run_dir is not None:
            for name in ("mutant", "zones"):
                shutil.rmtree(run_dir / name, ignore_errors=True)
    if result.timed_out:
        return Outcome(test_id, "timeout", "timeout", run_id=run_id)
    if result.exit_code == 0:
        return Outcome(test_id, "passed", "test_passed", exit_code=0, run_id=run_id)
    if (
        settings.build is None
        and _is_dotnet_command(argv)
        and run_dir is not None
        and _has_dotnet_build_error(run_dir / "log.txt")
    ):
        return Outcome(test_id, "refused", "build_failed", run_id=run_id)
    return Outcome(
        test_id, "failed", "test_failed", exit_code=result.exit_code, run_id=run_id
    )


def main(argv: Sequence[str]) -> int:
    """Shim entry: `argv[0]` is the repository, the rest is `<test-id>`,
    `<test-id> --mutant-ref <finding_ref>` or `--probe`.

    An unexpected runner error is reported as runner_unavailable, never as a traceback.
    """
    arguments = list(argv[1:])
    if arguments == ["--probe"]:
        try:
            detail = probe(Path(argv[0]))
        except Exception:
            print(PROBE_RUNNER_UNAVAILABLE)
            return EXIT_REFUSED
        print(render_probe(detail))
        return EXIT_PASSED if detail is None else EXIT_REFUSED
    with_mutant = len(arguments) == 3 and arguments[1] == "--mutant-ref"
    if len(arguments) != 1 and not with_mutant:
        outcome = Outcome(None, "refused", "test_id_invalid")
    else:
        try:
            outcome = run_test(
                Path(argv[0]),
                arguments[0],
                mutant_ref=arguments[2] if with_mutant else None,
            )
        except Exception:
            outcome = Outcome(None, "refused", "runner_unavailable")
    print(render(outcome))
    return outcome.status
