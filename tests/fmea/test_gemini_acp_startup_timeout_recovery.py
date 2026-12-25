"""FMEA gemini-acp-startup-timeout: ACP initialize timeout with sandbox=true recovers with --sandbox=false."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import textwrap
from pathlib import Path
from unittest import mock

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from tests.orchestration.test_gemini_worker_adapter import (
    FAKE_ACP_SCRIPT,
    _make_fixture,
    write_fake_gemini_bin,
)

ROOT = Path(__file__).resolve().parents[2]
ADAPTER_PATH = ROOT / "harness/adapters/gemini_worker.py"
SPEC = importlib.util.spec_from_file_location("gemini_worker_fmea", ADAPTER_PATH)
assert SPEC and SPEC.loader
gemini_worker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gemini_worker)


SANDBOX_GUARD = textwrap.dedent(
    """\
    import sys as _sys, time as _time
    if "--sandbox=false" not in _sys.argv[1:]:
        _sys.stderr.write(
            "FatalSandboxError: Sandbox image 'us-docker.pkg.dev/gemini-code-dev/gemini-cli/sandbox:0.73.0' is missing\\n"
        )
        _sys.stderr.flush()
        _time.sleep(30)
        _sys.exit(1)
    """
)
FAKE_SANDBOX_ACP = FAKE_ACP_SCRIPT.replace(
    "#!/usr/bin/env python3\n",
    "#!/usr/bin/env python3\n" + SANDBOX_GUARD,
    1,
)


@pytest.mark.fmea
def test_gemini_acp_startup_timeout_recovers_with_sandbox_disabled(
    tmp_path: Path,
) -> None:
    entry = find_entry(FmeaId.GEMINI_ACP_STARTUP_TIMEOUT)
    assert entry is not None
    assert gemini_worker.GEMINI_ACP_STARTUP_TIMEOUT_FMEA == (
        str(FmeaId.GEMINI_ACP_STARTUP_TIMEOUT),
        entry.title,
    )
    assert gemini_worker.GEMINI_ACP_STARTUP_TIMEOUT_REMEDY == entry.recovery

    repo, worktree, brief_path, _staging, _fake = _make_fixture(
        tmp_path, supervised=True
    )
    sandbox_bin = write_fake_gemini_bin(
        tmp_path, "fake-gemini-sandbox", FAKE_SANDBOX_ACP
    )

    # Trigger failure when --sandbox=false is omitted (simulating legacy behavior / sandbox=True)
    orig_worker_command = gemini_worker.worker_command

    def legacy_command(*args: object, **kwargs: object) -> list[str]:
        kwargs["sandbox"] = True
        return [str(part) for part in orig_worker_command(*args, **kwargs)]

    stdout_fail, stderr_fail = io.StringIO(), io.StringIO()
    old_cwd = Path.cwd()
    os.chdir(worktree)
    try:
        with (
            mock.patch.object(gemini_worker, "STARTUP_CHECK_SECONDS", 2.0),
            mock.patch.object(
                gemini_worker, "worker_command", side_effect=legacy_command
            ),
            contextlib.redirect_stdout(stdout_fail),
            contextlib.redirect_stderr(stderr_fail),
        ):
            fail_code = gemini_worker.main(
                [
                    "dispatch",
                    "--repo",
                    str(repo),
                    "--brief",
                    str(brief_path),
                    "--gemini-bin",
                    str(sandbox_bin),
                ]
            )
    finally:
        os.chdir(old_cwd)

    err_text = stderr_fail.getvalue()
    assert fail_code == 1
    assert "initialize" in err_text
    assert "FatalSandboxError" in err_text
    assert f"REMEDY: {entry.recovery}" in err_text
    assert f"FMEA: {entry.id} ({entry.title})" in err_text

    # Recovery: default worker_command passes --sandbox=false and succeeds cleanly.
    stdout_ok, stderr_ok = io.StringIO(), io.StringIO()
    os.chdir(worktree)
    try:
        with (
            mock.patch.object(gemini_worker, "POST_READY_CHECK_SECONDS", 0.1),
            contextlib.redirect_stdout(stdout_ok),
            contextlib.redirect_stderr(stderr_ok),
        ):
            ok_code = gemini_worker.main(
                [
                    "dispatch",
                    "--repo",
                    str(repo),
                    "--brief",
                    str(brief_path),
                    "--gemini-bin",
                    str(sandbox_bin),
                ]
            )
    finally:
        os.chdir(old_cwd)

    assert ok_code == 0, stderr_ok.getvalue()
