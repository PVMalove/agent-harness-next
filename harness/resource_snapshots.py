"""Immutable, content-addressed snapshots of a worktree resource profile (#1166).

`prepare_profile` reads the resources of one `.harness/flows.json` profile, checks them and stores
them as one read-only snapshot in `.harness/.sandboxes/resource-snapshots/<id>/` of the main
checkout: `skills/<name>/`, `rules/<name>.md`, `agents/<name>.md`, `licenses/<resource>/` and
`provenance.json`. The id is the SHA-256 of the canonical provenance, so the same sources give the
same id again and a changed source gives a new snapshot; an existing snapshot never changes.
`harness worktree-profile` points its managed links into the snapshot.

The module is the only owner of the store. Every check runs before the first write to a worktree;
`worktree_profile_lock.verify_snapshot` repeats the integrity check before a worker launch.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import stat
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from harness import flows
from harness.adapters import worktree_profile_lock as profile_lock
from harness.health.project_files import frontmatter_text_metadata
from harness.json_types import JsonObject
from harness.skill_profiles import (
    NAME_PATTERN,
    SKILLS_REL,
    SkillProfileError,
    role_inventory,
    scan_dependencies,
)

STORE_WAIT_SECONDS = 600.0
KIND_DIRS = {"skill": "skills", "rule": "rules", "agent": "agents"}
KIND_ROOTS = {
    "skill": (".claude/skills", ".agents/skills"),
    "rule": (".claude/rules",),
    "agent": (".claude/agents",),
}
INSTALLED_PATHS = {
    "skill": ".harness/skills/{name}",
    "rule": ".claude/rules/{name}.md",
    "agent": ".claude/agents/{name}.md",
}
RUNTIMES = {"skill": "Claude Code and Codex", "rule": "Claude Code", "agent": "Claude Code"}
SOURCE_REMEDY = "fix the resource source in .harness/flows.json or the resource itself and repeat"
REFS_DIR = "refs"
HOLDER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
GIT_CACHE_REL = ".harness/.sandboxes/cache/resource-sources"
GIT_TIMEOUT_SECONDS = 600
# Git may use only the transports `flows.url_problems` accepts; `ext::` and the rest stay off.
_PROTOCOLS = (
    "-c", "protocol.allow=never",
    "-c", "protocol.https.allow=always",
    "-c", "protocol.ssh.allow=always",
    "-c", "protocol.file.allow=always",
)
_USERINFO = re.compile(r"(?<=://)[^/@\s]+@")
_LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"
_LICENSE = re.compile(r"^(?:LICEN[CS]E|COPYING|NOTICE|CITATION(?:\.cff)?)", re.IGNORECASE)


class ResourceSnapshotError(SkillProfileError):
    """A resource snapshot cannot be prepared or kept; `remedy` names the next step."""


@dataclass(frozen=True)
class FileEntry:
    """The bytes of one snapshot file and whether it is executable."""

    data: bytes
    executable: bool


@dataclass(frozen=True)
class Resource:
    """One profile resource read from its source; file keys are snapshot-relative paths."""

    resource_id: str
    kind: str
    name: str
    source: JsonObject
    files: dict[str, FileEntry]
    licenses: dict[str, FileEntry]

    @property
    def link(self) -> str:
        return f"{KIND_DIRS[self.kind]}/{self.name}"


@dataclass(frozen=True)
class PreparedProfile:
    """A stored snapshot: its id, the managed links into it and the flows.json digest."""

    snapshot: str
    links: dict[str, str]
    flows_sha256: str
    restored: tuple[str, ...]
    relative_links: dict[str, str] = field(default_factory=dict)


def store_path(main: Path) -> Path:
    """The snapshot store of a main checkout."""
    return main / profile_lock.SNAPSHOTS_REL


@contextlib.contextmanager
def store_lock(main: Path) -> Iterator[Path]:
    """Hold the store lock for the block and yield the store; wait for a running holder."""
    store = store_path(main)
    store.mkdir(parents=True, exist_ok=True)
    stack = contextlib.ExitStack()
    try:
        stack.enter_context(
            profile_lock.hold(
                store, name=profile_lock.STORE_LOCK_NAME, wait_seconds=STORE_WAIT_SECONDS
            )
        )
    except profile_lock.SwitchBusy:
        raise ResourceSnapshotError(
            f"the resource snapshot store '{store}' stays busy",
            remedy="wait until the other harness command finishes and repeat the command",
        ) from None
    with stack:
        yield store


def _prepare_from_config(
    main: Path, name: str, config: JsonObject, flows_sha256: str
) -> PreparedProfile:
    """Check and store the snapshot of profile `name` from a validated `config`."""
    main = main.resolve()
    profiles: dict[str, JsonObject] = config.get("profiles", {})
    if name not in profiles:
        raise ResourceSnapshotError(
            f"unknown profile '{name}' (defined: {', '.join(sorted(profiles)) or 'none'})",
            remedy="pass a profile defined in .harness/flows.json",
        )
    catalog: dict[str, JsonObject] = config["resources"]
    resources = [
        _collect(main, resource_id, catalog[resource_id])
        for resource_id in profiles[name]["resources"]
    ]
    for resource in resources:
        _check_runtime(resource)
    links_in_snapshot = _links(name, resources)
    _check_siblings(main, name, resources)
    provenance: JsonObject = {
        "schema": 1,
        "resources": [
            _provenance(resource)
            for resource in sorted(resources, key=lambda item: item.resource_id)
        ],
    }
    snapshot_id = hashlib.sha256(profile_lock.canonical_json(provenance)).hexdigest()
    store = store_path(main)
    restored = _store(store, snapshot_id, provenance, resources)
    root = store / snapshot_id
    return PreparedProfile(
        snapshot=snapshot_id,
        links={link: str(root / inside) for link, inside in links_in_snapshot.items()},
        flows_sha256=flows_sha256,
        restored=restored,
        relative_links=dict(links_in_snapshot),
    )


def prepare_profile(main: Path, name: str) -> PreparedProfile:
    """Check and store the snapshot of profile `name`; the caller holds `store_lock(main)`.

    A missing resource, a source outside the project, a resource the runtime cannot load, a name
    collision or a skill reference outside the profile raises ResourceSnapshotError before the store
    changes. An intact snapshot with the same id is reused; a corrupted one is replaced by the same
    bytes and named in `restored`.
    """
    main = main.resolve()
    config, digest = _load_profile(main, name)
    return _prepare_from_config(main, name, config, digest)


def _pin_locked(store: Path, holder: str, snapshot_ids: Sequence[str]) -> None:
    """Write `refs/<holder>.json` while the caller holds `store_lock`."""
    unique = sorted(set(snapshot_ids))
    for snapshot_id in unique:
        problems = profile_lock.verify_snapshot(store, snapshot_id)
        if problems:
            raise ResourceSnapshotError(
                problems[0], remedy="apply the profile again to restore the snapshot"
            )
    (store / REFS_DIR).mkdir(exist_ok=True)
    profile_lock.write(
        store / REFS_DIR / f"{holder}.json",
        {"holder": holder, "snapshots": unique},
    )


def prepare_and_pin_profiles_locked(
    main: Path,
    profile_names: Sequence[str],
    *,
    holder: str,
    config: JsonObject,
    flows_sha256: str,
) -> dict[str, JsonObject]:
    """Prepare and pin every named profile while the caller holds `store_lock(main)`.

    Returns `{profile_name: {"resources": [...], "snapshot": "<64-hex>", "links": {wt_rel: snap_rel}}}`
    with snapshot-relative link targets only (no absolute host paths).
    """
    if not HOLDER_PATTERN.fullmatch(holder):
        raise ResourceSnapshotError(
            f"invalid snapshot holder {holder!r}",
            remedy=f"use a name matching {HOLDER_PATTERN.pattern}",
        )
    main = main.resolve()
    store = store_path(main)
    profiles_cfg: dict[str, JsonObject] = config.get("profiles", {})
    pinned: dict[str, JsonObject] = {}
    snapshots: list[str] = []
    for name in dict.fromkeys(profile_names):
        prepared = _prepare_from_config(main, name, config, flows_sha256)
        pinned[name] = {
            "resources": list(profiles_cfg[name]["resources"]),
            "snapshot": prepared.snapshot,
            "links": dict(prepared.relative_links),
        }
        snapshots.append(prepared.snapshot)
    if snapshots:
        _pin_locked(store, holder, snapshots)
    return pinned


def prepare_and_pin_profiles(
    main: Path,
    profile_names: Sequence[str],
    *,
    holder: str,
    config: JsonObject,
    flows_sha256: str,
) -> dict[str, JsonObject]:
    """Prepare and pin every named profile inside one `store_lock(main)`."""
    with store_lock(main):
        return prepare_and_pin_profiles_locked(
            main, profile_names, holder=holder, config=config, flows_sha256=flows_sha256
        )


def references(main: Path) -> dict[str, list[str]]:
    """`{snapshot id: [holder]}` of every worktree manifest, journal and run pin of the repository.

    A worktree whose directory is gone still holds its snapshot through its Git admin directory.
    An unreadable manifest, journal or pin raises ResourceSnapshotError: nothing may be pruned then.
    """
    main = main.resolve()
    found = _git_run(main, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if found.returncode:
        raise ResourceSnapshotError(
            f"cannot find the Git directory of '{main}': {_last_line(found)}",
            remedy="pass the main checkout of a Git repository",
        )
    held: dict[str, list[str]] = {}

    def hold(snapshot: object, holder: str) -> None:
        if isinstance(snapshot, str) and holder not in held.setdefault(snapshot, []):
            held[snapshot].append(holder)

    admin_root = Path(found.stdout.decode("utf-8", "replace").strip()) / "worktrees"
    for admin in sorted(admin_root.iterdir() if admin_root.is_dir() else []):
        holder = f"worktree:{admin.name}"
        manifest = _read_state(admin / profile_lock.MANIFEST_NAME)
        if manifest is not None:
            hold(manifest.get("snapshot"), holder)
        journal = _read_state(admin / profile_lock.JOURNAL_NAME)
        if journal is not None:
            for side in ("from", "to"):
                state = journal.get(side)
                if isinstance(state, dict):
                    hold(state.get("snapshot"), holder)
    pins = store_path(main) / REFS_DIR
    for path in sorted(pins.glob("*.json") if pins.is_dir() else []):
        pin_data = _read_state(path)
        snapshots = pin_data.get("snapshots") if pin_data is not None else None
        if not isinstance(snapshots, list):
            raise ResourceSnapshotError(
                f"'{path}' is not a snapshot pin", remedy=f"restore or delete '{path}'"
            )
        for snapshot in snapshots:
            hold(snapshot, f"run:{path.stem}")
    return held


def _read_state(path: Path) -> dict[str, object] | None:
    try:
        return profile_lock.read(path)
    except profile_lock.StateError as exc:
        raise ResourceSnapshotError(
            f"{exc}; the snapshots it may hold cannot be determined",
            remedy=f"restore '{path}' or remove it by hand, then repeat the command",
        ) from None


def pin(main: Path, holder: str, snapshot_ids: list[str]) -> None:
    """Hold intact snapshots for a run named `holder` until `release`; a repeat replaces the pin."""
    if not HOLDER_PATTERN.fullmatch(holder):
        raise ResourceSnapshotError(
            f"invalid snapshot holder {holder!r}", remedy=f"use a name matching {HOLDER_PATTERN.pattern}"
        )
    with store_lock(main) as store:
        _pin_locked(store, holder, snapshot_ids)


def release(main: Path, holder: str) -> None:
    """Drop the pin of run `holder`; a missing pin is not an error."""
    if not HOLDER_PATTERN.fullmatch(holder):
        raise ResourceSnapshotError(
            f"invalid snapshot holder {holder!r}", remedy=f"use a name matching {HOLDER_PATTERN.pattern}"
        )
    with store_lock(main) as store:
        (store / REFS_DIR / f"{holder}.json").unlink(missing_ok=True)


def listing(main: Path, *, prune: bool = False) -> JsonObject:
    """Every stored or referenced snapshot with its status and holders; `prune` first removes
    snapshots no holder references and leftover `.partial-*` and `.quarantine-*` directories."""
    with store_lock(main) as store:
        held = references(main)
        removed: list[str] = []
        if prune:
            for entry in sorted(store.iterdir()):
                name = entry.name
                leftover = name.startswith((".partial-", ".quarantine-"))
                if leftover or (profile_lock.SNAPSHOT_ID.fullmatch(name) and name not in held):
                    remove_tree(entry)
                    removed.append(name)
        stored = {
            entry.name for entry in store.iterdir() if profile_lock.SNAPSHOT_ID.fullmatch(entry.name)
        }
        snapshots = []
        for snapshot_id in sorted(stored | set(held)):
            problems = profile_lock.verify_snapshot(store, snapshot_id)
            status = "ok" if not problems else ("missing" if snapshot_id not in stored else "corrupted")
            snapshots.append(
                {"id": snapshot_id, "status": status, "holders": held.get(snapshot_id, [])}
            )
    answer: JsonObject = {"store": str(store), "snapshots": snapshots}
    if prune:
        answer["removed"] = removed
    return answer


def remove_tree(path: Path) -> None:
    """Delete a snapshot tree: clear the read-only flags first; a link is removed, not followed."""
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
        return
    for current, directories, names in os.walk(path, followlinks=False):
        os.chmod(current, stat.S_IRWXU)
        for entry in names:
            if not (Path(current) / entry).is_symlink():
                os.chmod(Path(current) / entry, stat.S_IRUSR | stat.S_IWUSR)
        directories[:] = [d for d in directories if not (Path(current) / d).is_symlink()]
    shutil.rmtree(path)


def _load_profile(main: Path, name: str) -> tuple[JsonObject, str]:
    """The validated flows.json and its digest; refuse a missing file or an unknown profile."""
    config, problems = flows.load_config(main)
    if config is None and not problems:
        raise ResourceSnapshotError(
            f"'{main / flows.CONFIG_REL}' does not exist",
            remedy="define the profile in .harness/flows.json and repeat the command",
        )
    if not problems:
        roles, role_dependencies, role_problems = role_inventory(main)
        problems = [
            *role_problems,
            *flows.validate_config(config, roles, role_dependencies=role_dependencies),
        ]
    if problems or config is None:
        raise ResourceSnapshotError(
            "invalid .harness/flows.json: " + "; ".join(problems), remedy=flows.REMEDY
        )
    profiles: dict[str, JsonObject] = config.get("profiles", {})
    if name not in profiles:
        raise ResourceSnapshotError(
            f"unknown profile '{name}' (defined: {', '.join(sorted(profiles)) or 'none'})",
            remedy="pass a profile defined in .harness/flows.json",
        )
    digest = hashlib.sha256(profile_lock.canonical_json(config)).hexdigest()
    return config, digest


def _collect(main: Path, resource_id: str, resource: JsonObject) -> Resource:
    kind = str(resource["kind"])
    source: JsonObject = resource["source"]
    if source["type"] == "git":
        return _git_resource(main, resource_id, kind, source)
    if source["type"] == "installed":
        name = str(source["name"]) + ("" if kind == "skill" else ".md")
        relative = INSTALLED_PATHS[kind].format(name=source["name"])
    else:
        relative = str(source["path"]).replace("\\", "/")
        name = PurePosixPath(relative).name
    link = f"{KIND_DIRS[kind]}/{name}"
    path = _contained(main, resource_id, main / relative)
    if kind == "skill":
        if not (path.is_dir() and (path / "SKILL.md").is_file()):
            raise _not_expected(resource_id, main / relative, "a directory with SKILL.md")
        files = {
            f"{link}/{inside}": entry
            for inside, entry in _directory_files(main, resource_id, path).items()
        }
    else:
        if not (path.is_file() and name.endswith(".md")):
            raise _not_expected(resource_id, main / relative, "a .md file")
        files = {link: _read(path)}
    return Resource(resource_id, kind, name, dict(source), files, {})


def _not_expected(resource_id: str, path: Path, expected: str) -> ResourceSnapshotError:
    return ResourceSnapshotError(
        f"resource '{resource_id}': '{path}' is not {expected}",
        remedy="fix source.path in .harness/flows.json or install the resource",
    )


def _contained(main: Path, resource_id: str, path: Path) -> Path:
    """The resolved path; refuse a missing path or one that resolves outside the project."""
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ResourceSnapshotError(
            f"missing resource '{resource_id}': '{path}' does not exist",
            remedy="fix source.path in .harness/flows.json or install the resource",
        ) from None
    if not resolved.is_relative_to(main):
        raise ResourceSnapshotError(
            f"resource '{resource_id}': '{path}' resolves outside the project",
            remedy="keep the resource and every link inside it within the project",
        )
    return resolved


def _directory_files(main: Path, resource_id: str, root: Path) -> dict[str, FileEntry]:
    """Every file of a skill directory by its relative path; links are checked, never followed."""
    files: dict[str, FileEntry] = {}
    for current, directories, names in os.walk(root, followlinks=False):
        base = Path(current)
        directories[:] = sorted(d for d in directories if d != "__pycache__")
        for directory in directories:
            if (base / directory).is_symlink():
                raise ResourceSnapshotError(
                    f"resource '{resource_id}': '{base / directory}': directory links inside a "
                    "resource are not supported",
                    remedy="replace the directory link with real files",
                )
        for entry in sorted(names):
            if entry.endswith(".pyc"):
                continue
            path = base / entry
            if path.is_symlink():
                path = _contained(main, resource_id, path)
            files[(base / entry).relative_to(root).as_posix()] = _read(path)
    return files


def redact(text: str) -> str:
    """Drop the userinfo of every `scheme://user[:secret]@` URL in a diagnostic."""
    return _USERINFO.sub("", text)


def _git_run(cwd: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    """Run Git without a prompt and with only the transports a Git source may use."""
    argv = ["git", "-c", f"safe.directory={cwd}", *_PROTOCOLS, "-C", str(cwd), *arguments]
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 1, b"", f"git unavailable: {exc}".encode())


def _last_line(result: subprocess.CompletedProcess[bytes]) -> str:
    lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
    return redact(lines[-1]) if lines else f"git exited with {result.returncode}"


def _has_commit(cache: Path, commit: str) -> bool:
    return not _git_run(cache, "cat-file", "-e", f"{commit}^{{commit}}").returncode


def _fetch(main: Path, resource_id: str, url: str, commit: str) -> Path:
    """The bare cache that holds `commit`: fetch the commit, else every branch, at most once."""
    cache = main / GIT_CACHE_REL / f"{hashlib.sha256(url.encode()).hexdigest()[:16]}.git"
    if not (cache / "HEAD").is_file():
        cache.mkdir(parents=True, exist_ok=True)
        initialized = _git_run(cache, "init", "--bare", "-q")
        if initialized.returncode:
            raise _unavailable(resource_id, url, commit, _last_line(initialized))
    if _has_commit(cache, commit):
        return cache
    result = _git_run(
        cache, "fetch", "--no-tags", "--depth", "1", "--", url, f"{commit}:refs/harness/{commit}"
    )
    if result.returncode:
        result = _git_run(cache, "fetch", "--no-tags", "--", url, "+refs/heads/*:refs/harness/heads/*")
    if result.returncode:
        raise _unavailable(resource_id, url, commit, _last_line(result))
    if not _has_commit(cache, commit):
        raise _unavailable(resource_id, url, commit, "the commit is not on any branch")
    return cache


def _unavailable(resource_id: str, url: str, commit: str, detail: str) -> ResourceSnapshotError:
    return ResourceSnapshotError(
        f"resource '{resource_id}': source unavailable: {redact(url)} at {commit}: {detail}",
        remedy="check the URL, the commit and the Git credential helper, then repeat the command",
    )


def _git_entries(cache: Path, commit: str, path: str | None) -> list[tuple[str, str, str, str]]:
    """`(mode, type, oid, path)` under `path` at `commit`, recursively; the root level for None."""
    selection = ["-r", commit, "--", path] if path is not None else [commit]
    result = _git_run(cache, "ls-tree", "-z", "--full-tree", *selection)
    entries: list[tuple[str, str, str, str]] = []
    for record in result.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        mode, kind, oid = meta.split(" ")
        entries.append((mode, kind, oid, path))
    return entries


def _git_resource(main: Path, resource_id: str, kind: str, source: JsonObject) -> Resource:
    """Read a Git resource at its pinned commit; refuse submodules, links and Git LFS."""
    url, commit = str(source["url"]), str(source["commit"])
    path = str(source["path"]).replace("\\", "/").strip("/")
    cache = _fetch(main, resource_id, url, commit)
    name = PurePosixPath(path).name
    link = f"{KIND_DIRS[kind]}/{name}"
    entries = [
        entry
        for entry in _git_entries(cache, commit, path)
        if entry[3] == path or entry[3].startswith(path + "/")
    ]
    if not entries:
        raise ResourceSnapshotError(
            f"missing resource '{resource_id}': '{path}' does not exist at {commit}",
            remedy="fix source.path or source.commit in .harness/flows.json",
        )
    files: dict[str, FileEntry] = {}
    for mode, _kind, oid, entry_path in entries:
        inside = entry_path[len(path) + 1 :]
        parts = PurePosixPath(inside).parts
        if "__pycache__" in parts or inside.endswith(".pyc"):
            continue
        if mode == "160000":
            raise _git_refused(resource_id, entry_path, "Git submodules are not supported")
        if mode == "120000":
            raise _git_refused(
                resource_id, entry_path, "symbolic links in a Git resource are not supported"
            )
        data = _git_run(cache, "cat-file", "blob", oid).stdout
        if data.startswith(_LFS_POINTER):
            raise _git_refused(resource_id, entry_path, "Git LFS is not supported")
        key = f"{link}/{inside}" if inside else link
        files[key] = FileEntry(data, mode == "100755")
    _refuse_lfs_attributes(cache, resource_id, commit, [entry[3] for entry in entries])
    if kind == "skill" and f"{link}/SKILL.md" not in files:
        raise _git_refused(resource_id, path, "is not a directory with SKILL.md")
    if kind != "skill" and (set(files) != {link} or not name.endswith(".md")):
        raise _git_refused(resource_id, path, "is not a .md file")
    licenses = {
        f"licenses/{resource_id}/{entry_path}": FileEntry(
            _git_run(cache, "cat-file", "blob", oid).stdout, mode == "100755"
        )
        for mode, entry_kind, oid, entry_path in _git_entries(cache, commit, None)
        if entry_kind == "blob" and mode in {"100644", "100755"} and _LICENSE.match(entry_path)
    }
    return Resource(resource_id, kind, name, dict(source), files, licenses)


def _refuse_lfs_attributes(cache: Path, resource_id: str, commit: str, paths: list[str]) -> None:
    result = _git_run(cache, "check-attr", "-z", "--source", commit, "filter", "--", *paths)
    fields = result.stdout.decode("utf-8", "surrogateescape").split("\0")
    for index in range(0, len(fields) - 2, 3):
        if fields[index + 2] == "lfs":
            raise _git_refused(resource_id, fields[index], "Git LFS is not supported")


def _git_refused(resource_id: str, path: str, problem: str) -> ResourceSnapshotError:
    return ResourceSnapshotError(
        f"resource '{resource_id}': '{path}': {problem}",
        remedy="pin a commit whose resource holds only plain files, or vendor the files locally",
    )


def _read(path: Path) -> FileEntry:
    executable = os.name != "nt" and bool(path.stat().st_mode & stat.S_IXUSR)
    return FileEntry(path.read_bytes(), executable)


def _check_runtime(resource: Resource) -> None:
    """Refuse a resource the runtime that discovers it cannot load."""
    problem: str | None = None
    if resource.kind == "rule":
        try:
            resource.files[resource.link].data.decode("utf-8")
        except UnicodeDecodeError:
            problem = f"'{resource.link}' is not UTF-8 text"
    else:
        where = f"{resource.link}/SKILL.md" if resource.kind == "skill" else resource.link
        try:
            name, _ = frontmatter_text_metadata(resource.files[where].data.decode("utf-8"), where)
        except (UnicodeDecodeError, ValueError) as exc:
            problem = str(exc)
        else:
            if resource.kind == "skill" and name != resource.name:
                problem = (
                    f"frontmatter name '{name}' differs from the link name '{resource.name}'"
                )
            elif resource.kind == "skill" and not NAME_PATTERN.fullmatch(resource.name):
                problem = f"skill name '{resource.name}' must match {NAME_PATTERN.pattern}"
    if problem is not None:
        raise ResourceSnapshotError(
            f"resource '{resource.resource_id}' is incompatible with "
            f"{RUNTIMES[resource.kind]}: {problem}",
            remedy=SOURCE_REMEDY,
        )


def _links(profile: str, resources: list[Resource]) -> dict[str, str]:
    """`{worktree link: snapshot-relative target}`; refuse two resources with one link name."""
    links: dict[str, str] = {}
    for resource in resources:
        for root in KIND_ROOTS[resource.kind]:
            link = f"{root}/{resource.name}"
            if link in links:
                raise ResourceSnapshotError(
                    f"two resources of profile '{profile}' share the link name '{link}'",
                    remedy="keep one resource per file name in a profile",
                )
            links[link] = resource.link
    return links


def _check_siblings(main: Path, profile: str, resources: list[Resource]) -> None:
    """Refuse a skill whose `../<skill>/` reference names a known skill outside the profile."""
    members = {resource.name for resource in resources if resource.kind == "skill"}
    root = main / SKILLS_REL
    installed = {
        path.name for path in (root.iterdir() if root.is_dir() else []) if (path / "SKILL.md").is_file()
    }
    for resource in resources:
        if resource.kind != "skill":
            continue
        contents = {key: entry.data for key, entry in resource.files.items()}
        hard, _ = scan_dependencies(resource.name, contents, installed | members)
        outside = sorted(hard - members)
        if outside:
            raise ResourceSnapshotError(
                f"resource '{resource.resource_id}' requires skill '{outside[0]}', which profile "
                f"'{profile}' does not include",
                remedy=f"add skill '{outside[0]}' to profile '{profile}' or drop the reference",
            )


def _entries(files: dict[str, FileEntry]) -> JsonObject:
    return {
        relative: {"sha256": hashlib.sha256(entry.data).hexdigest(), "executable": entry.executable}
        for relative, entry in sorted(files.items())
    }


def _provenance(resource: Resource) -> JsonObject:
    return {
        "id": resource.resource_id,
        "kind": resource.kind,
        "link": resource.link,
        "source": resource.source,
        "files": _entries(resource.files),
        "licenses": _entries(resource.licenses),
    }


def _store(
    store: Path, snapshot_id: str, provenance: JsonObject, resources: list[Resource]
) -> tuple[str, ...]:
    """Write the snapshot unless an intact one exists; quarantine a corrupted one first."""
    final = store / snapshot_id
    restored: tuple[str, ...] = ()
    if final.exists() or final.is_symlink():
        if not profile_lock.verify_snapshot(store, snapshot_id):
            return ()
        os.replace(final, store / f".quarantine-{uuid.uuid4().hex}")
        restored = (snapshot_id,)
    partial = store / f".partial-{uuid.uuid4().hex}"
    try:
        for resource in resources:
            for relative, entry in {**resource.files, **resource.licenses}.items():
                path = partial / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(entry.data)
                path.chmod(0o555 if entry.executable else 0o444)
        partial.mkdir(parents=True, exist_ok=True)
        provenance_path = partial / profile_lock.PROVENANCE_NAME
        provenance_path.write_bytes(profile_lock.canonical_json(provenance))
        provenance_path.chmod(0o444)
        for current, _directories, _names in os.walk(partial, topdown=False):
            os.chmod(current, 0o555)
        os.replace(partial, final)
    except BaseException:
        with contextlib.suppress(OSError):
            remove_tree(partial)
        raise
    return restored
