"""Project-level JSON configuration file readers shared by ``core.config`` and ``core.workspace``."""

from __future__ import annotations

from pathlib import Path

from harness.configuration import parse_config_json, read_config_file
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.release.config import ReleaseConfig, parse_release


def _configuration_data(raw: bytes | None, label: str) -> JsonObject:
    try:
        data = parse_config_json(raw) if raw is not None else {}
    except ValueError:
        raise CoordinatorError(
            f"cannot read {label}", remedy="repair the configuration"
        ) from None
    if not isinstance(data, dict):
        raise CoordinatorError(
            f"{label} must be an object", remedy="repair the configuration"
        )
    return data


def _configuration_object(path: Path, label: str) -> JsonObject:
    try:
        raw = read_config_file(path)
    except (OSError, ValueError):
        raise CoordinatorError(
            f"cannot read {label}",
            remedy="repair the configuration or recover its transaction",
        ) from None
    return _configuration_data(raw, label)


def _project(repo: Path) -> JsonObject:
    return _configuration_object(repo / ".harness/project.json", "project config")


def _release(repo: Path) -> ReleaseConfig:
    try:
        return parse_release(_project(repo))
    except ValueError:
        raise CoordinatorError(
            "invalid release in project config", remedy="repair the configuration"
        ) from None
