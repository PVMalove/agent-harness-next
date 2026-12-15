"""Shared fixtures and test doubles for ``tests/repo_map/``."""

from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest

from harness.repo_map import parser_bundle


def uv_available() -> bool:
    """Return True when the ``uv`` executable is available on PATH."""
    return shutil.which("uv") is not None


def forbid_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any socket construction or outbound connection fail the test immediately."""

    def _raise(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("unexpected network call during repo map build")

    monkeypatch.setattr(socket.socket, "__init__", _raise)
    monkeypatch.setattr(socket, "create_connection", _raise)


def make_file_facts(
    *,
    signatures: list[tuple[str, list[str]]] | None = None,
    imports: list[tuple[str, int, list[str]]] | None = None,
    definitions: list[str] | None = None,
    references: list[str] | None = None,
    status: str = "ok",
) -> dict[str, object]:
    """Build a ``FileFacts`` record matching the tree-sitter worker wire shape."""
    return {
        "parser_status": status,
        "signatures": [
            {"text": text, "symbols": symbols} for text, symbols in signatures or []
        ],
        "imports": [
            {"module": module, "level": level, "names": names}
            for module, level, names in imports or []
        ],
        "definitions": definitions or [],
        "references": references or [],
    }


def fake_python_bundle(
    monkeypatch: pytest.MonkeyPatch, facts: dict[str, dict[str, object]]
) -> list[dict[str, object]]:
    """Stand in for a verified tree-sitter bundle in-process: canned facts, no subprocess."""
    lock = parser_bundle.BundleLock(
        core_version="0.26.0",
        core_abi_range="13-15",
        worker_script="worker.py",
        script_sha256="0" * 64,
        grammars=(
            parser_bundle.GrammarSpec(
                name="python",
                version="0.25.0",
                abi=15,
                sha256="1" * 64,
                extensions=(".py",),
            ),
        ),
        wheelhouses={},
        raw_sha256="2" * 64,
    )
    applied = parser_bundle.AppliedBundle(
        lock=lock,
        install_dir=Path("unused"),
        worker_script=Path("unused"),
        python_tag="cp3x",
        platform_tag="test",
        bundle_source="local-cache",
        worker_extensions={".py": "python"},
    )
    requests: list[dict[str, object]] = []

    def _run(
        _python: str,
        _script: Path,
        _install: Path,
        request: dict[str, object],
        **_: object,
    ) -> dict[str, object]:
        requests.append(request)
        paths = request["paths"]
        assert isinstance(paths, dict)
        return {"files": {path: facts.get(path, make_file_facts()) for path in paths}}

    monkeypatch.setattr(parser_bundle, "acquire_bundle", lambda **_: applied)
    monkeypatch.setattr(parser_bundle, "run_bundle_parser", _run)
    return requests
