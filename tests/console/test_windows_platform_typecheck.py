"""Windows type check of the console modules that use POSIX-only ``os`` functions (#1658).

``os.getuid`` and ``os.fchmod`` exist only on POSIX. mypy narrows such attributes by a
``sys.platform`` comparison, not by ``os.name``, so a guard written as ``os.name == "posix"`` is
rejected by the ``verify-windows`` job of CI even though it is safe at runtime.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mypy import api as mypy_api

REPO_ROOT = Path(__file__).resolve().parents[2]
INFRASTRUCTURE = "harness/console/backend/infrastructure"
POSIX_ONLY_MODULES = (
    f"{INFRASTRUCTURE}/logging_setup.py",
    f"{INFRASTRUCTURE}/runtime_telemetry.py",
)


def test_posix_only_calls_pass_the_windows_type_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(REPO_ROOT)
    stdout, stderr, status = mypy_api.run(
        [
            "--platform",
            "win32",
            "--cache-dir",
            os.fspath(tmp_path / "mypy-cache"),
            "--no-error-summary",
            *POSIX_ONLY_MODULES,
        ]
    )

    assert status in (0, 1), f"mypy failed with status {status}: {stderr or stdout}"
    own_errors = [
        line
        for line in stdout.splitlines()
        if ": error:" in line
        and line.replace("\\", "/").startswith(POSIX_ONLY_MODULES)
    ]
    assert own_errors == []
