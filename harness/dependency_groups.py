"""Optional dependency groups of a uv project and the ones a venv already holds (#1598).

`uv sync --locked` removes the packages of every dependency group it is not given. A venv that
holds an optional group, such as `standards-rag`, is therefore checked and synced with `--group`
for that group, so a sync never undoes `harness standards rag-runtime-install`.

Standard library only: `scripts/sync_dev_venv.py` imports it with the bootstrap Python.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from pathlib import Path

# The group `uv sync` installs by default; every other group is optional.
DEFAULT_GROUP = "dev"
_REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def normalize_name(name: str) -> str:
    """Distribution name normalized by PEP 503, so `Foo_Bar` and `foo-bar` compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower()


def optional_groups(pyproject: Path) -> dict[str, frozenset[str]]:
    """Map each optional group of `pyproject` to the normalized names of its packages.

    A missing or malformed file has no groups. Entries other than requirement strings, such as
    `{include-group = ...}`, are skipped.
    """
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}
    groups = data.get("dependency-groups")
    if not isinstance(groups, dict):
        return {}
    result: dict[str, frozenset[str]] = {}
    for group, requirements in groups.items():
        if group == DEFAULT_GROUP or not isinstance(requirements, list):
            continue
        names = frozenset(
            normalize_name(match.group(0))
            for requirement in requirements
            if isinstance(requirement, str)
            and (match := _REQUIREMENT_NAME.match(requirement))
        )
        if names:
            result[str(group)] = names
    return result


def installed_distributions(venv: Path) -> frozenset[str]:
    """Normalized names of the distributions installed in `venv` (POSIX and Windows layouts)."""
    site_dirs = [
        *venv.glob("lib/python*/site-packages"),
        venv / "Lib" / "site-packages",
    ]
    return frozenset(
        normalize_name(entry.name.split("-", 1)[0])
        for site in site_dirs
        for entry in site.glob("*.dist-info")
    )


def installed_optional_groups(checkout: Path, venv: Path) -> list[str]:
    """Optional groups of `checkout` whose every package is installed in `venv`, in file order.

    Requiring every package keeps a group out when only a shared package, such as `numpy`, came
    from another source.
    """
    installed = installed_distributions(venv)
    return [
        group
        for group, names in optional_groups(checkout / "pyproject.toml").items()
        if names <= installed
    ]


def group_args(groups: Iterable[str]) -> list[str]:
    """`uv sync` arguments that select `groups`: `--group <name>` for each one."""
    return [arg for group in groups for arg in ("--group", group)]
