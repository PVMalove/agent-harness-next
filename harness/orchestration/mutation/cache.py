"""The local mutation cache for advisory and diagnostic runs only (ADR 0054, section 5).

A `blocking` run never reads or writes it. The key covers every input that can change a report:
the source and test tree, the tool, the policy, the waivers, the environment and the diff. A
cached report is parsed again on read; any problem is a miss, never an error.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import cast

from ...repo_map.change_impact import ChangedPath
from ...repo_map.policy import EXCLUDED_DIRS
from .fingerprint import sha256_json
from .model import AdapterIdentity, MutationPolicy
from .report import MutationReportError, parse


def cache_allowed(mode: str, *, diagnostic: bool, enabled: bool) -> bool:
    """Whether a run may use the cache: a `blocking` run without `diagnostic` never does."""
    return enabled and (diagnostic or mode == "advisory")


def _tree_digest(workspace: Path, suffixes: tuple[str, ...]) -> list[list[str]]:
    """Sorted `(path, sha256)` of every source and test file the adapter's language covers."""
    entries: list[list[str]] = []
    for directory, subdirs, names in os.walk(workspace):
        subdirs[:] = sorted(name for name in subdirs if name not in EXCLUDED_DIRS)
        for name in names:
            if PurePosixPath(name).suffix not in suffixes:
                continue
            path = Path(directory) / name
            entries.append(
                [
                    path.relative_to(workspace).as_posix(),
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                ]
            )
    return sorted(entries)


def cache_key(
    workspace: Path,
    *,
    identity: AdapterIdentity,
    suffixes: tuple[str, ...],
    policy: MutationPolicy,
    waivers_path: Path,
    environment_fingerprint: str,
    image_digest: str | None,
    changed: Sequence[ChangedPath],
    tests: Sequence[str],
) -> str:
    """The sha256 of everything a mutation report depends on."""
    waivers = (
        hashlib.sha256(waivers_path.read_bytes()).hexdigest()
        if waivers_path.is_file()
        else None
    )
    return sha256_json(
        {
            "tree": _tree_digest(workspace, suffixes),
            "tool": identity.tool,
            "tool_version": identity.tool_version,
            "policy": dataclasses.asdict(policy),
            "waivers": waivers,
            "environment_fingerprint": environment_fingerprint,
            "image_digest": image_digest,
            "changed": [[item.status, item.path, item.old_path] for item in changed],
            "tests": list(tests),
        }
    )


def read_cached(cache_dir: Path, key: str) -> str | None:
    """The cached report text for `key`, or `None` on any miss or damage."""
    try:
        value: object = json.loads((cache_dir / f"{key}.json").read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return None
        envelope = cast(Mapping[str, object], value)
        payload = envelope.get("payload")
        if (
            envelope.get("key") != key
            or not isinstance(payload, str)
            or envelope.get("sha256") != hashlib.sha256(payload.encode("utf-8")).hexdigest()
        ):
            return None
        parse(payload)
        return payload
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, MutationReportError):
        return None


def write_cached(cache_dir: Path, key: str, payload: str) -> None:
    """Write the report atomically when possible; a failed write is silently skipped."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        envelope = json.dumps(
            {
                "key": key,
                "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
                "payload": payload,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        descriptor, temporary = tempfile.mkstemp(
            dir=cache_dir, prefix=f".{key}.", suffix=".tmp"
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(envelope)
            Path(temporary).replace(cache_dir / f"{key}.json")
        except OSError:
            Path(temporary).unlink(missing_ok=True)
            raise
    except OSError:
        return
