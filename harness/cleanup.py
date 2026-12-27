"""Предварительный просмотр и удаление только известных временных данных в проектном `.harness`."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from ctypes import wintypes
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from harness.git_worktrees import (
    GIT_TIMEOUT_SECONDS as GIT_TIMEOUT_SECONDS,
    git_run,
    registered_worktrees,
)
from harness.json_types import JsonObject
from harness.orchestration import container_executor
from harness.orchestration.core.constants import (
    AGENT_INBOX_REL,
    CONTAINER_ENGINES,
    REVIEW_CONTEXT_PREFIX,
    DispatchState,
)
from harness.orchestration.core.state_view import read_with_batches
from harness.orchestration.ledger.repository import open_state_repository
from harness.orchestration.runtime_client import (
    RuntimeClient,
    RuntimeClientError,
    read_state,
)
from harness.repo_map.bundle_install import INSTALL_DIR_HASH_PREFIX
from harness.repo_map.bundle_lock import LOCK_FILENAME, BundleFormatError, parse_lock
from harness.storage import (
    LEGACY_STORAGE_DIRS,
    SANDBOXES_DIR,
    sandboxes_root,
    storage_root,
)

TERMINAL_BATCH_STATES = {"completed", "failed", "abandoned", "not-required"}
LEGACY_TOP_LEVEL_DIRS = LEGACY_STORAGE_DIRS
_INSTALL_DIR_RE = re.compile(
    rf"[0-9a-f]{{{INSTALL_DIR_HASH_PREFIX}}}-cp[0-9]+-[A-Za-z0-9_]+"
)
# Where the agent application keeps the worktrees it creates itself (Claude Code `EnterWorktree`).
# `git worktree move` cannot bring one into `.sandboxes/worktrees` inside the agent sandbox (#1180).
AGENT_WORKTREES = Path(".claude") / "worktrees"
# The protocol minor of `worktree.remove`, and the answers of a runtime that does not serve it.
WORKTREE_PROTOCOL_MINOR = 8
_NO_WORKTREE_OPERATION = frozenset({"protocol_unsupported", "unknown_operation"})
# Why the worktrees stay when the batches that own them were not read: the general reason, and the
# runtime-store one that names the process to start. Each is a key of the console's REASONS_RU.
LEDGER_UNAVAILABLE = "Git or ledger state unavailable"
RUNTIME_UNAVAILABLE = (
    "runtime does not answer: start `harness-runtime serve --repo <repo>`"
)


@dataclass(frozen=True)
class _Unread:
    """The batches of the worktrees were not read; `reason` is LEDGER_ or RUNTIME_UNAVAILABLE."""

    reason: str


class CleanupItem(TypedDict):
    """Элемент плана очистки (файл, директория, worktree, контейнер или сеть)."""

    kind: str
    path: str
    branch: NotRequired[str | None]
    batch_id: NotRequired[str]
    state: NotRequired[str]
    dispatch: NotRequired[str]
    engine: NotRequired[str]
    engine_id: NotRequired[str]


class CleanupPlan(TypedDict):
    """План очистки временных данных с перечнем удаляемых и пропущенных путей."""

    mode: str
    root: str
    min_age_hours: float
    remove: list[CleanupItem]
    skipped: list[dict[str, str]]


class CleanupResult(TypedDict):
    """Результат выполнения очистки с перечнем удалённых, ошибочных и пропущенных элементов."""

    removed: list[str]
    worktrees: list[CleanupItem]
    failed: list[dict[str, str]]
    skipped: list[dict[str, str]]


def plan_digest(plan: CleanupPlan) -> str:
    """Bind confirmation to the exact set of deletions, including mode and storage owner."""
    payload = {
        "mode": plan["mode"],
        "root": plan["root"],
        "min_age_hours": plan["min_age_hours"],
        "remove": plan["remove"],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class WorktreeFact:
    path: Path
    branch: str | None
    dirty: int | None
    reason: str

    @property
    def removable(self) -> bool:
        return not self.reason


def _worktree_fact(
    checkout: Path,
    root: Path,
    path: Path,
    branch: str | None,
    active: set[Path] | _Unread,
    min_age_hours: float,
) -> WorktreeFact:
    status = _git(path, "status", "--porcelain", "-z", "--untracked-files=all")
    # Rename/copy entries carry a second NUL-separated pathname, not a second file.
    records = iter(status.stdout.split("\0"))
    dirty = 0
    for record in records:
        if record:
            dirty += 1
            if record[0] in "RC" or record[1:2] in ("R", "C"):
                next(records, None)
    reason = ""
    if path == checkout:
        reason = "current checkout"
    elif not _managed_worktree(checkout, root, path):
        reason = "not a direct managed worktree"
    elif isinstance(active, _Unread):
        reason = active.reason
    elif path in active:
        reason = "referenced by an active batch"
    elif branch is not None and not _branch_allowed(root, branch):
        reason = "unowned local branch"
    elif not _old_enough(path, min_age_hours):
        reason = "worktree newer than minimum age"
    elif status.returncode != 0:
        reason = "worktree status unavailable"
    elif dirty:
        reason = "worktree has uncommitted changes"
    elif _locked(path):
        reason = "worktree is locked"
    elif not _worktree_preserved(checkout, path, branch):
        reason = "local commits are not preserved on origin"
    return WorktreeFact(path, branch, dirty if status.returncode == 0 else None, reason)


def worktree_facts(repo: Path, *, min_age_hours: float = 24) -> list[WorktreeFact]:
    """Read real registered trees; unknown Git state never becomes an empty success."""
    checkout = repo.expanduser().resolve()
    root = storage_root(checkout)
    if root.is_symlink() or (root / SANDBOXES_DIR).is_symlink():
        raise ValueError("storage root must not be a symlink")
    registered = _registered_worktrees(checkout)
    if registered is None:
        raise ValueError("Git unavailable")
    active = _active_paths(_worktree_batches(root))
    return [
        _worktree_fact(checkout, root, path, branch, active, min_age_hours)
        for path, branch in registered.items()
    ]


def _managed_worktree_parents(checkout: Path, root: Path) -> tuple[Path, ...]:
    """The directories whose direct children the cleanup may remove as worktrees."""
    return (
        sandboxes_root(checkout) / "worktrees",
        root / "worktrees",
        checkout / AGENT_WORKTREES,
    )


def _managed_worktree(checkout: Path, root: Path, path: Path) -> bool:
    """A real directory that is a direct child of a managed parent that is no symlink."""
    return not path.is_symlink() and any(
        not parent.is_symlink() and path.parent == parent.resolve()
        for parent in _managed_worktree_parents(checkout, root)
    )


SANDBOX_MOUNT = (
    "mount point of a live sandbox session; it goes away when that session ends"
)


def sandbox_residue(path: Path) -> bool:
    """An unregistered directory that holds only directories and empty files, no symlink.

    The Claude Code sandbox recreates such a directory before every command of a session that
    once had a write grant or its cwd there: the removed worktree path itself, or masks like
    `.claude/.cc-writes` and empty `settings.json` under a `cd` target (#1194).
    """
    try:
        for current, directories, files in os.walk(path, onerror=_raise):
            for name in (*directories, *files):
                entry = Path(current, name)
                if entry.is_symlink() or (
                    name in files and (not entry.is_file() or entry.stat().st_size)
                ):
                    return False
    except OSError:
        return False
    return not path.is_symlink() and path.is_dir()


def _raise(error: OSError) -> None:
    raise error


def holds_mount(path: Path) -> bool:
    """Whether the path or anything below it is a mount point (a live sandbox binds it)."""
    try:
        return os.path.ismount(path) or any(
            os.path.ismount(Path(current, name))
            for current, directories, files in os.walk(path)
            for name in (*directories, *files)
        )
    except OSError:
        return True


def _locked(worktree: Path) -> bool:
    """Whether `git worktree lock` protects the worktree; a live agent session locks its own."""
    git_dir = _git(worktree, "rev-parse", "--absolute-git-dir")
    return (
        git_dir.returncode == 0 and (Path(git_dir.stdout.strip()) / "locked").exists()
    )


def _remove_registered_worktree(checkout: Path, root: Path, path: Path) -> None:
    """Remove one registered worktree, keeping its branch; OSError names why it stays.

    With the runtime store the runtime removes it: it works outside the agent sandbox, where
    `.git/worktrees` is read-only (#1180). A runtime that does not serve the operation, and the
    file-ledger epoch, leave the removal to the local git.
    """
    if open_state_repository(
        root / "orchestration" / "state"
    ).capabilities.uses_runtime_worktree_ops:
        try:
            RuntimeClient(checkout).call(
                "worktree.remove",
                operation_id=f"cleanup.worktree-remove-{uuid.uuid4().hex}",
                payload={"path": str(path)},
                timeout_seconds=120,
                requires_minor=WORKTREE_PROTOCOL_MINOR,
            )
            return
        except RuntimeClientError as exc:
            if exc.code not in _NO_WORKTREE_OPERATION:
                raise OSError(
                    f"harness-runtime did not remove it: [{exc.code}] {exc.message}"
                ) from exc
    result = _git(checkout, "worktree", "remove", str(path))
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or "git worktree remove failed")


def remove_worktree(repo: Path, path: Path) -> None:
    """Recheck every protection at execution; remove only the checkout, keeping its branch."""
    target = path.expanduser()
    target = (target if target.is_absolute() else repo / target).resolve()
    fact = next((item for item in worktree_facts(repo) if item.path == target), None)
    if fact is None or not fact.removable:
        raise ValueError(fact.reason if fact else "worktree is not registered")
    checkout = repo.expanduser().resolve()
    try:
        _remove_registered_worktree(checkout, storage_root(checkout), target)
    except OSError as exc:
        raise ValueError(str(exc)) from exc


def _git(repo: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Выполнить команду Git в указанном репозитории без возбуждения исключения при ошибке."""
    return git_run(repo, *arguments, timeout=GIT_TIMEOUT_SECONDS)


def _inside(root: Path, candidate: Path) -> bool:
    """Проверить, что путь лежит строго внутри корневой директории и не является symlink."""
    if candidate.is_symlink():
        return False
    try:
        resolved, resolved_root = candidate.resolve(), root.resolve()
        return resolved.is_relative_to(resolved_root) and resolved != resolved_root
    except OSError:
        return False


def _old_enough(path: Path, hours: float) -> bool:
    """Проверить, что файл или директория старше заданного количества часов."""
    try:
        return time.time() - path.stat().st_mtime >= hours * 3600
    except OSError:
        return False


def _pid_active(pid: int) -> bool:
    """Проверить активность процесса с указанным PID в операционной системе."""
    if sys.platform == "win32":
        if pid > 0xFFFFFFFF:
            return False
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        get_exit_code.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such PID
        try:
            exit_code = wintypes.DWORD()
            if not get_exit_code(handle, ctypes.byref(exit_code)):
                return True  # An inconclusive probe must preserve the run.
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            close_handle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _run_active(path: Path) -> bool:
    """Проверить активность запуска по файлу маркера .active.json в директории."""
    marker = path / ".active.json"
    if not marker.is_file():
        return False
    try:
        pid = json.loads(marker.read_text(encoding="utf-8"))["pid"]
        if not isinstance(pid, int) or pid <= 0:
            return True
        return _pid_active(pid)
    except OSError:
        return True
    except (ValueError, KeyError, TypeError):
        return True


def _registered_worktrees(repo: Path) -> dict[Path, str | None] | None:
    """Получить зарегистрированные в Git worktree и связанные с ними ветки."""
    return registered_worktrees(repo, runner=_git)


def _active_worktrees(root: Path) -> set[Path] | None:
    """Получить множество путей worktree, занятых активными батчами оркестрации."""
    active = _active_paths(_worktree_batches(root))
    return None if isinstance(active, _Unread) else active


def _active_paths(
    batches: dict[Path, tuple[str, str]] | _Unread,
) -> set[Path] | _Unread:
    """Оставить worktree нетерминальных batch; _Unread сохраняет причину, по которой ledger не прочитан."""
    if isinstance(batches, _Unread):
        return batches
    return {
        path
        for path, (_, state) in batches.items()
        if state not in TERMINAL_BATCH_STATES
    }


def _remember_batch(
    batches: dict[Path, tuple[str, str]], path: Path, batch_id: str, state: str
) -> None:
    """Запомнить batch его worktree; терминальный batch не затирает нетерминальный."""
    known = batches.get(path)
    if (
        known is None
        or known[1] in TERMINAL_BATCH_STATES
        or state not in TERMINAL_BATCH_STATES
    ):
        batches[path] = (batch_id, state)


def _read_batches(root: Path) -> dict[str, JsonObject] | _Unread:
    """Read batch records from the authoritative store, or the legacy snapshot."""
    state = root / "orchestration" / "state"
    if not state.exists():
        return {}
    if open_state_repository(state).is_runtime_store:

        def read(
            collections: Sequence[str], paths: Sequence[str]
        ) -> Mapping[str, object]:
            return read_state(
                client,
                {"collections": list(collections), "paths": list(paths)},
                operation_id=f"cleanup.read-{uuid.uuid4().hex}",
                timeout_seconds=5,
            ).records

        try:
            client = RuntimeClient(root.parent)
            # The whole `batches` of a long history outgrows one runtime frame: by path, through
            # the plan every batch has under its own id.
            stored = read_with_batches(read)
            if any(not isinstance(batch, dict) for batch in stored.values()):
                return _Unread(LEDGER_UNAVAILABLE)
            return {
                Path(str(key)).stem: cast(JsonObject, batch)
                for key, batch in stored.items()
            }
        except RuntimeClientError as error:
            if error.code == "runtime_unavailable":
                return _Unread(RUNTIME_UNAVAILABLE)
            return _Unread(LEDGER_UNAVAILABLE)
        except (OSError, ValueError):
            return _Unread(LEDGER_UNAVAILABLE)
    pointer = state / "ledger.json"
    try:
        if pointer.exists():
            generation = json.loads(pointer.read_text(encoding="utf-8"))["generation"]
            if not isinstance(generation, str) or not re.fullmatch(
                r"generation-[A-Za-z0-9-]+", generation
            ):
                return _Unread(LEDGER_UNAVAILABLE)
            records = state / "generations" / generation / "batches"
        else:
            records = state / "batches"
        if not records.exists():
            return _Unread(LEDGER_UNAVAILABLE) if pointer.exists() else {}
        batches = {
            record.stem: json.loads(record.read_text(encoding="utf-8"))
            for record in records.glob("batch-*.json")
        }
        if any(not isinstance(batch, dict) for batch in batches.values()):
            return _Unread(LEDGER_UNAVAILABLE)
        return batches
    except (OSError, ValueError, KeyError, TypeError):
        return _Unread(LEDGER_UNAVAILABLE)


def _worktree_batches(
    root: Path,
    records: dict[str, JsonObject] | _Unread | None = None,
) -> dict[Path, tuple[str, str]] | _Unread:
    if records is None:
        records = _read_batches(root)
    if isinstance(records, _Unread):
        return records
    batches: dict[Path, tuple[str, str]] = {}
    for key, record in records.items():
        state = record.get("state")
        if not isinstance(state, str):
            return _Unread(LEDGER_UNAVAILABLE)
        value = record.get("worktree")
        if not isinstance(value, str) or not value:
            if state in TERMINAL_BATCH_STATES:
                continue
            return _Unread(LEDGER_UNAVAILABLE)
        path = Path(value)
        _remember_batch(
            batches,
            (root.parent / path).resolve(),
            str(record.get("batch_id", key)),
            state,
        )
    return batches


def _pending_dispatches(
    root: Path,
    records: dict[str, JsonObject] | _Unread | None = None,
) -> set[str] | _Unread:
    if records is None:
        records = _read_batches(root)
    if isinstance(records, _Unread):
        return records
    pending: set[str] = set()
    for record in records.values():
        state = record.get("state")
        if not isinstance(state, str):
            return _Unread(LEDGER_UNAVAILABLE)
        if state in TERMINAL_BATCH_STATES:
            continue
        entries = record.get("dispatches", [])
        if not isinstance(entries, list):
            return _Unread(LEDGER_UNAVAILABLE)
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(
                entry.get("dispatch_id"), str
            ):
                return _Unread(LEDGER_UNAVAILABLE)
            if not entry.get("report") and entry.get("state") not in (
                DispatchState.REPORTED,
                DispatchState.ABANDONED,
                DispatchState.CANCELLED,
            ):
                pending.add(entry["dispatch_id"])
    return pending


def _docker_selected(root: Path) -> bool:
    """Проверить, что проект выбрал встроенный docker-исполнитель; иначе runtime не опрашивается."""
    try:
        config = json.loads((root / "orchestration.json").read_text(encoding="utf-8"))
        selected = config["extensions"]["runtime_access"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return bool(selected == container_executor.EXTENSION_NAME)


def _container_engines(root: Path) -> list[str]:
    """Движки, которые называет access_policy проекта (defaults, roles.*, operations.*)."""
    try:
        config = json.loads((root / "orchestration.json").read_text(encoding="utf-8"))
        policy = config.get("access_policy") or {}
        layers = [policy.get("defaults") or {}]
        for section in ("roles", "operations"):
            layers.extend((policy.get(section) or {}).values())
    except (OSError, ValueError, AttributeError, TypeError):
        return [CONTAINER_ENGINES[0]]
    engines = {
        str(layer["container"].get("engine", CONTAINER_ENGINES[0]))
        for layer in layers
        if isinstance(layer, dict) and isinstance(layer.get("container"), dict)
    }
    return sorted(engines & set(CONTAINER_ENGINES)) or [CONTAINER_ENGINES[0]]


def _container_group_reason(group: list[dict[str, object]]) -> str | None:
    """Причина, по которой ресурсы dispatch нельзя удалять, или `None`, если можно."""
    worker = next((item for item in group if item["role"] == "worker"), None)
    if worker is not None and worker["state"] not in {"exited", "dead"}:
        return (
            "worker is not stopped; harness never stops it: stop it explicitly "
            f"({worker['engine']} stop {worker['name']}) first"
        )
    live = sorted(
        {
            str(item["execution_state"])
            for item in group
            if item.get("execution_state") not in (None, "exited", "lost")
        }
    )
    if live:
        return f"its execution is {', '.join(live)} in the runtime"
    return None


def _plan_containers(
    checkout: Path,
    root: Path,
    remove: list[CleanupItem],
    skipped: list[dict[str, str]],
    *,
    runtime_unavailable: str | None = None,
) -> None:
    """Добавить в план ресурсы контейнеров этого репозитория, у которых нет живого владельца.

    Объекты перечисляет только harness-runtime (`container.objects`): он фильтрует их по
    собственной метке репозитория и знает состояние исполнения каждого объекта.
    """
    if not _docker_selected(root):
        return
    if runtime_unavailable is not None:
        skipped.append(
            {
                "path": "container resources",
                "reason": (
                    f"harness-runtime did not list them: [runtime_unavailable] {runtime_unavailable}"
                ),
            }
        )
        return
    try:
        reply = RuntimeClient(checkout).call(
            "container.objects",
            operation_id=f"cleanup.container-objects-{uuid.uuid4().hex}",
            payload={"engines": _container_engines(root)},
            timeout_seconds=60,
        )
        objects = reply.result["objects"]
        if not isinstance(objects, list):
            raise ValueError("objects is not a list")
    except RuntimeClientError as exc:
        skipped.append(
            {
                "path": "container resources",
                "reason": f"harness-runtime did not list them: [{exc.code}] {exc.message}",
            }
        )
        return
    except (KeyError, TypeError, ValueError):
        skipped.append(
            {
                "path": "container resources",
                "reason": "harness-runtime answer unreadable",
            }
        )
        return
    groups: dict[str, list[dict[str, object]]] = {}
    for item in objects:
        groups.setdefault(str(item["dispatch"]), []).append(dict(item))
    order = ("worker", "proxy", "network")
    for dispatch_id in sorted(groups):
        group = sorted(
            groups[dispatch_id], key=lambda item: order.index(str(item["role"]))
        )
        reason = _container_group_reason(group)
        if reason is not None:
            skipped.append({"path": f"harness-{dispatch_id}", "reason": reason})
            continue
        remove.extend(
            {
                "kind": str(item["kind"]),
                "path": str(item["name"]),
                "dispatch": dispatch_id,
                "engine": str(item["engine"]),
                "engine_id": str(item["id"]),
            }
            for item in group
        )


def _remove_containers(
    checkout: Path, items: list[CleanupItem]
) -> tuple[list[str], list[dict[str, str]]]:
    """Удалить ресурсы контейнеров через `container.remove`; отсутствующий считается удалённым."""
    by_id = {item["engine_id"]: item["path"] for item in items}
    by_label = {f"{item['kind']} {item['path']}": item["path"] for item in items}
    try:
        reply = RuntimeClient(checkout).call(
            "container.remove",
            operation_id=f"cleanup.container-remove-{uuid.uuid4().hex}",
            payload={
                "objects": [
                    {"engine": item["engine"], "id": item["engine_id"]}
                    for item in items
                ]
            },
            timeout_seconds=120,
        )
        result = reply.result
    except RuntimeClientError as exc:
        reason = f"harness-runtime did not remove them: [{exc.code}] {exc.message}"
        return [], [{"path": item["path"], "reason": reason} for item in items]

    def path(named: object) -> str:
        text = str(named)
        return by_label.get(text) or by_id.get(text) or text

    removed = [path(label) for label in (*result["removed"], *result["missing"])]
    failed = [
        {"path": path(item["object"]), "reason": str(item["reason"])}
        for item in result["failed"]
    ]
    return removed, failed


def _origin_ref_current(repo: Path, upstream_ref: str) -> bool:
    """Проверить, что локальный `origin/*` ref совпадает с актуальным состоянием remote."""
    tracking = _git(repo, "rev-parse", upstream_ref)
    if tracking.returncode != 0:
        return False
    try:
        remote = subprocess.run(
            [
                "git",
                "-C",
                str(repo.resolve()),
                "ls-remote",
                "--exit-code",
                "origin",
                f"refs/heads/{upstream_ref.removeprefix('origin/')}",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (
        remote.returncode == 0
        and remote.stdout.split("\t", 1)[0] == tracking.stdout.strip()
    )


def _branch_recoverable(repo: Path, branch: str) -> bool:
    """Проверить, что локальная ветка полностью сохранена на remote-репозитории origin."""
    upstream = _git(repo, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}")
    if upstream.returncode != 0 or not upstream.stdout.strip().startswith("origin/"):
        return False
    upstream_ref = upstream.stdout.strip()
    if not _origin_ref_current(repo, upstream_ref):
        return False
    return (
        _git(repo, "merge-base", "--is-ancestor", branch, upstream_ref).returncode == 0
    )


def _worktree_preserved(repo: Path, worktree: Path, branch: str | None) -> bool:
    """Проверить, что состояние worktree (ветка или detached HEAD) сохранено на origin."""
    if branch is not None:
        return _branch_recoverable(repo, branch)
    head = _git(worktree, "rev-parse", "HEAD")
    if head.returncode != 0:
        return False
    containing = _git(
        repo,
        "for-each-ref",
        "--contains",
        head.stdout.strip(),
        "--format=%(refname)",
        "refs/remotes/origin",
    )
    return containing.returncode == 0 and any(
        _origin_ref_current(repo, ref.removeprefix("refs/remotes/"))
        for ref in containing.stdout.split()
        if ref != "refs/remotes/origin/HEAD"
    )


def _branch_allowed(root: Path, branch: str) -> bool:
    """Проверить, что ветка — интеграционная или соответствует шаблону проекта."""
    if branch.startswith("integration/"):
        return True
    project = root / "project.json"
    try:
        pattern = json.loads(project.read_text(encoding="utf-8"))["branch_pattern"]
        return isinstance(pattern, str) and re.fullmatch(pattern, branch) is not None
    except (OSError, ValueError, KeyError, TypeError, re.error):
        return re.fullmatch(r"feature/issue-[0-9]+-.+", branch) is not None


def _stale_bundle_installs(bundle_root: Path, min_age_hours: float) -> list[Path]:
    """Найти устаревшие установки bundle, сохранив локальный offline registry."""
    if not bundle_root.is_dir() or bundle_root.is_symlink():
        return []
    try:
        lock = parse_lock((bundle_root / "registry" / LOCK_FILENAME).read_bytes())
        current = lock.raw_sha256[:INSTALL_DIR_HASH_PREFIX]
    except (OSError, BundleFormatError):
        current = None
    return [
        path
        for path in sorted(bundle_root.iterdir())
        if path.is_dir()
        and _INSTALL_DIR_RE.fullmatch(path.name)
        and path.name.split("-", 1)[0] != current
        and _inside(bundle_root, path)
        and _old_enough(path, min_age_hours)
    ]


def _plan_runs(
    root: Path,
    sandboxes: Path,
    *,
    registered: dict[Path, str | None] | None,
    min_age_hours: float,
    keep_dispatch_input: Callable[[Path, str, str], bool],
    remove: list[CleanupItem],
    skipped: list[dict[str, str]],
) -> None:
    """Plan cleanup entries under `.sandboxes/runs` (including `tests` and `qa` subtrees)."""
    runs_dir = sandboxes / "runs"
    if not runs_dir.is_dir() or runs_dir.is_symlink():
        return

    def _process_run_entry(path: Path, is_qa: bool = False) -> None:
        if path.is_symlink() or not _inside(root, path):
            skipped.append({"path": str(path), "reason": "not a local directory"})
        elif path.is_file():
            if _old_enough(path, min_age_hours):
                if (
                    path.parent == runs_dir
                    and path.name.startswith(f"{REVIEW_CONTEXT_PREFIX}dispatch-")
                    and path.suffix == ".json"
                    and keep_dispatch_input(
                        path,
                        path.stem.removeprefix(REVIEW_CONTEXT_PREFIX),
                        "review context",
                    )
                ):
                    return
                remove.append({"kind": "file", "path": str(path)})
            else:
                skipped.append(
                    {
                        "path": str(path),
                        "reason": "active or newer than minimum age",
                    }
                )
        elif path.is_dir():
            if is_qa and (
                registered is None
                or any(tree.is_relative_to(path.resolve()) for tree in registered)
            ):
                skipped.append(
                    {
                        "path": str(path),
                        "reason": "registered QA worktree or Git unavailable",
                    }
                )
            elif _run_active(path) or not _old_enough(path, min_age_hours):
                skipped.append(
                    {
                        "path": str(path),
                        "reason": "active or newer than minimum age",
                    }
                )
            else:
                remove.append({"kind": "directory", "path": str(path)})

    for entry in sorted(runs_dir.iterdir()):
        if (
            not entry.is_symlink()
            and entry.is_dir()
            and entry.name in ("tests", "qa")
            and not (entry / ".active.json").is_file()
        ):
            for child in sorted(entry.iterdir()):
                _process_run_entry(child, is_qa=(entry.name == "qa"))
        else:
            _process_run_entry(entry, is_qa=False)


def _plan_transit_files(
    root: Path,
    sandboxes: Path,
    *,
    min_age_hours: float,
    keep_dispatch_input: Callable[[Path, str, str], bool],
    remove: list[CleanupItem],
    skipped: list[dict[str, str]],
) -> None:
    """Plan cleanup for transit files in `scratch`, `pr_body`, and `logs`."""
    inbox = root.parent / AGENT_INBOX_REL
    telemetry_dirs = (sandboxes / "logs" / "runtime", sandboxes / "logs" / "console")
    for category in ("scratch", "pr_body", "logs"):
        parent = sandboxes / category
        if not parent.is_dir() or parent.is_symlink():
            continue
        for path in sorted(parent.rglob("*")):
            if category == "logs" and any(
                path.is_relative_to(telemetry_dir) for telemetry_dir in telemetry_dirs
            ):
                continue
            if (
                path.is_file()
                and _inside(root, path)
                and _old_enough(path, min_age_hours)
            ):
                if (
                    path.parent == inbox
                    and path.name.startswith("dispatch-")
                    and path.suffix == ".json"
                    and keep_dispatch_input(path, path.stem, "staged report")
                ):
                    continue
                remove.append({"kind": "file", "path": str(path)})
            elif path.is_file() and _inside(root, path):
                skipped.append(
                    {
                        "path": str(path),
                        "reason": "active or newer than minimum age",
                    }
                )


def _plan_legacy_dirs(
    root: Path,
    *,
    min_age_hours: float,
    remove: list[CleanupItem],
    skipped: list[dict[str, str]],
) -> None:
    """Plan cleanup for legacy top-level directories outside `.sandboxes`."""
    for name in LEGACY_TOP_LEVEL_DIRS:
        legacy_dir = root / name
        if (
            not legacy_dir.is_dir()
            or legacy_dir.is_symlink()
            or not _inside(root, legacy_dir)
        ):
            continue
        if (
            not _old_enough(legacy_dir, min_age_hours)
            or _run_active(legacy_dir)
            or any(_run_active(sub) for sub in legacy_dir.rglob("*") if sub.is_dir())
        ):
            skipped.append(
                {
                    "path": str(legacy_dir),
                    "reason": "active or newer than minimum age",
                }
            )
        else:
            remove.append({"kind": "directory", "path": str(legacy_dir)})


def _plan_hard_cache_and_reports(
    root: Path,
    sandboxes: Path,
    *,
    min_age_hours: float,
    remove: list[CleanupItem],
) -> None:
    """Plan hard-mode cleanup under `.sandboxes/cache` and `.sandboxes/reports`."""
    for category in ("cache", "reports"):
        parent = sandboxes / category
        if not parent.is_dir() or parent.is_symlink():
            continue
        for entry in sorted(parent.iterdir()):
            if (
                category == "cache"
                and entry.name == "repo_map"
                and not entry.is_symlink()
                and entry.is_dir()
                and _inside(root, entry)
            ):
                results = entry / "results"
                if (
                    not results.is_symlink()
                    and results.is_dir()
                    and _inside(root, results)
                ):
                    remove.append({"kind": "directory", "path": str(results)})
                bundle_root = entry / "parser_bundle"
                remove.extend(
                    {"kind": "directory", "path": str(path)}
                    for path in _stale_bundle_installs(bundle_root, min_age_hours)
                )
                continue
            if entry.is_file() and _inside(root, entry):
                remove.append({"kind": "file", "path": str(entry)})
            elif not entry.is_symlink() and entry.is_dir() and _inside(root, entry):
                remove.append({"kind": "directory", "path": str(entry)})


def _plan_hard_worktrees(
    checkout: Path,
    root: Path,
    sandboxes: Path,
    *,
    registered: dict[Path, str | None] | None,
    records: dict[str, JsonObject] | _Unread,
    min_age_hours: float,
    remove: list[CleanupItem],
    skipped: list[dict[str, str]],
) -> None:
    """Plan hard-mode cleanup for managed worktrees and sandbox residues."""
    worktree_roots = [sandboxes / "worktrees"]
    if (root / "worktrees").resolve() != (sandboxes / "worktrees").resolve():
        worktree_roots.append(root / "worktrees")
    worktree_roots.append(checkout / AGENT_WORKTREES)

    batches = _worktree_batches(root, records)
    active = _active_paths(batches)
    for worktrees in worktree_roots:
        if not worktrees.is_dir() or worktrees.is_symlink():
            continue
        if registered is None or isinstance(active, _Unread):
            skipped.append(
                {
                    "path": str(worktrees),
                    "reason": (
                        LEDGER_UNAVAILABLE
                        if registered is None or not isinstance(active, _Unread)
                        else active.reason
                    ),
                }
            )
            continue
        for path, branch in registered.items():
            if path == checkout or not path.is_relative_to(worktrees.resolve()):
                continue
            reason = _worktree_fact(
                checkout, root, path, branch, active, min_age_hours
            ).reason
            batch = None if isinstance(batches, _Unread) else batches.get(path)
            if reason:
                kept = {"path": str(path), "reason": reason}
                if batch is not None:
                    kept.update(batch_id=batch[0], state=batch[1])
                skipped.append(kept)
            else:
                item: CleanupItem = {
                    "kind": "worktree",
                    "path": str(path),
                    "branch": branch,
                }
                if batch is not None:
                    item["batch_id"], item["state"] = batch
                remove.append(item)
        for entry in sorted(worktrees.iterdir()):
            resolved = entry.resolve()
            if (
                resolved in registered
                or resolved in active
                or not sandbox_residue(entry)
            ):
                continue
            if holds_mount(entry):
                skipped.append({"path": str(entry), "reason": SANDBOX_MOUNT})
            else:
                remove.append({"kind": "residue", "path": str(entry)})


def plan_cleanup(
    repo: Path,
    mode: str,
    *,
    min_age_hours: float = 24,
    runtime_unavailable: str | None = None,
) -> CleanupPlan:
    """Сформировать точный план удаления и пропуска временных данных без изменения файловой системы."""
    if mode not in {"soft", "hard"} or min_age_hours < 0:
        raise ValueError(
            "cleanup mode must be soft or hard and minimum age cannot be negative"
        )
    checkout = repo.expanduser().resolve()
    # One `storage_root` (two Git calls) serves both roots: `sandboxes_root` is its `.sandboxes`.
    storage = storage_root(checkout)
    if storage.is_symlink() or (storage / SANDBOXES_DIR).is_symlink():
        raise ValueError("storage root must not be a symlink")
    root = storage.resolve()
    sandboxes = (storage / SANDBOXES_DIR).resolve()
    remove: list[CleanupItem] = []
    skipped: list[dict[str, str]] = []
    registered = _registered_worktrees(checkout)
    cached_records: dict[str, JsonObject] | _Unread | None = (
        _Unread(RUNTIME_UNAVAILABLE) if runtime_unavailable is not None else None
    )
    runtime_down = runtime_unavailable

    def batch_records() -> dict[str, JsonObject] | _Unread:
        nonlocal cached_records, runtime_down
        if cached_records is None:
            cached_records = _read_batches(root)
            if (
                isinstance(cached_records, _Unread)
                and cached_records.reason == RUNTIME_UNAVAILABLE
                and runtime_down is None
            ):
                runtime_down = RUNTIME_UNAVAILABLE
        return cached_records

    pending_dispatches: set[str] | _Unread | None = None

    def keep_dispatch_input(path: Path, dispatch_id: str, description: str) -> bool:
        nonlocal pending_dispatches
        if pending_dispatches is None:
            pending_dispatches = _pending_dispatches(root, batch_records())
        if isinstance(pending_dispatches, _Unread):
            reason = pending_dispatches.reason
        elif dispatch_id in pending_dispatches:
            reason = f"{description} is pending for dispatch {dispatch_id}"
        else:
            return False
        skipped.append({"path": str(path), "reason": reason})
        return True

    _plan_runs(
        root,
        sandboxes,
        registered=registered,
        min_age_hours=min_age_hours,
        keep_dispatch_input=keep_dispatch_input,
        remove=remove,
        skipped=skipped,
    )
    _plan_transit_files(
        root,
        sandboxes,
        min_age_hours=min_age_hours,
        keep_dispatch_input=keep_dispatch_input,
        remove=remove,
        skipped=skipped,
    )
    _plan_legacy_dirs(
        root,
        min_age_hours=min_age_hours,
        remove=remove,
        skipped=skipped,
    )
    if mode == "hard":
        _plan_hard_cache_and_reports(
            root, sandboxes, min_age_hours=min_age_hours, remove=remove
        )
        _plan_hard_worktrees(
            checkout,
            root,
            sandboxes,
            registered=registered,
            records=batch_records(),
            min_age_hours=min_age_hours,
            remove=remove,
            skipped=skipped,
        )
    _plan_containers(checkout, root, remove, skipped, runtime_unavailable=runtime_down)
    return {
        "mode": mode,
        "root": str(root),
        "min_age_hours": min_age_hours,
        "remove": remove,
        "skipped": skipped,
    }


def _clear_read_only(
    func: Callable[[str], object], path: str, _exc: BaseException
) -> None:
    """Снять флаг «только для чтения» и повторить операцию удаления файла."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def apply_cleanup(
    repo: Path,
    plan: CleanupPlan,
    *,
    confirm: str | None = None,
) -> CleanupResult:
    """Применить свежий план очистки для того же корня `.harness` с защитой от расхождений."""
    if plan["mode"] == "hard" and confirm != "HARD":
        raise ValueError("hard cleanup requires confirm='HARD'")
    checkout = repo.expanduser().resolve()
    fresh = plan_cleanup(checkout, plan["mode"], min_age_hours=plan["min_age_hours"])
    if fresh["root"] != plan["root"] or fresh["remove"] != plan["remove"]:
        raise ValueError("cleanup plan changed; preview again before applying")
    root = Path(fresh["root"])
    removed: list[str] = []
    worktrees: list[CleanupItem] = []
    failed: list[dict[str, str]] = []
    containers: list[CleanupItem] = []
    for item in fresh["remove"]:
        if item["kind"] in {"container", "network"}:
            containers.append(item)
            continue
        path = Path(item["path"])
        if not (
            _managed_worktree(checkout, root, path)
            if item["kind"] in ("worktree", "residue")
            else _inside(root, path)
        ):
            failed.append({"path": str(path), "reason": "path escaped storage root"})
            continue
        try:
            if item["kind"] == "worktree":
                if "branch" not in item:
                    raise OSError("worktree item missing branch name")
                branch = item["branch"]
                if not _worktree_preserved(checkout, path, branch):
                    raise OSError("worktree is no longer preserved on origin")
                _remove_registered_worktree(checkout, root, path)
                if branch is not None:
                    result = _git(checkout, "branch", "-D", branch)
                    if result.returncode != 0:
                        raise OSError(
                            result.stderr.strip() or "local branch removal failed"
                        )
                worktrees.append(item)
            elif item["kind"] == "residue":
                if not sandbox_residue(path):
                    raise OSError("directory is no longer empty sandbox residue")
                if holds_mount(path):
                    raise OSError(SANDBOX_MOUNT)
                shutil.rmtree(path, onexc=_clear_read_only)
            elif item["kind"] == "directory":
                # Windows needs an extended-length path for nested test fixtures.
                target = (
                    "\\\\?\\" + str(path)
                    if os.name == "nt" and not str(path).startswith("\\\\?\\")
                    else path
                )
                shutil.rmtree(target, onexc=_clear_read_only)
            else:
                path.unlink()
            removed.append(str(path))
        except OSError as exc:
            failed.append({"path": str(path), "reason": str(exc)})
    if containers:
        container_removed, container_failed = _remove_containers(checkout, containers)
        removed.extend(container_removed)
        failed.extend(container_failed)
    return {
        "removed": removed,
        "worktrees": worktrees,
        "failed": failed,
        "skipped": fresh["skipped"],
    }
