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
import shutil
import stat
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from harness import flows
from harness.adapters import worktree_profile_lock as profile_lock
from harness.health.project_files import frontmatter_text_metadata
from harness.json_types import JsonObject
from harness.skill_profiles import (
    NAME_PATTERN,
    SKILLS_REL,
    SkillProfileError,
    disk_roles,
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


def prepare_profile(main: Path, name: str) -> PreparedProfile:
    """Check and store the snapshot of profile `name`; the caller holds `store_lock(main)`.

    A missing resource, a source outside the project, a resource the runtime cannot load, a name
    collision or a skill reference outside the profile raises ResourceSnapshotError before the store
    changes. An intact snapshot with the same id is reused; a corrupted one is replaced by the same
    bytes and named in `restored`.
    """
    main = main.resolve()
    config, digest = _load_profile(main, name)
    catalog: dict[str, JsonObject] = config["resources"]
    resources = [
        _collect(main, resource_id, catalog[resource_id])
        for resource_id in config["profiles"][name]["resources"]
    ]
    for resource in resources:
        _check_runtime(resource)
    links_in_snapshot = _links(name, resources)
    _check_siblings(main, name, resources)
    provenance: JsonObject = {
        "schema": 1,
        "resources": [_provenance(resource) for resource in sorted(
            resources, key=lambda item: item.resource_id
        )],
    }
    snapshot_id = hashlib.sha256(profile_lock.canonical_json(provenance)).hexdigest()
    store = store_path(main)
    restored = _store(store, snapshot_id, provenance, resources)
    root = store / snapshot_id
    return PreparedProfile(
        snapshot=snapshot_id,
        links={link: str(root / inside) for link, inside in links_in_snapshot.items()},
        flows_sha256=digest,
        restored=restored,
    )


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
    problems = problems or flows.validate_config(config, disk_roles(main))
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
        raise ResourceSnapshotError(
            f"resource '{resource_id}': Git sources are not supported yet",
            remedy=SOURCE_REMEDY,
        )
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
