"""Tests for Gemini Console Advisor provider and environment.gemini_sandbox/uv_cache (#1450)."""

from __future__ import annotations

import json
import os
import stat
import sys
import textwrap
from pathlib import Path
from threading import Event
from unittest import mock

import pytest

from harness.console.backend.api.protocol import advisor as advisor_protocol
from harness.console.kernel import configuration_advisor as advisor
from harness.console.kernel.configuration import ConfigurationDraft
from harness.console.kernel.configuration_steps import steps_for
from harness.health.checks import runtime_sandbox
from harness.health.context import HealthContext

ROOT = Path(__file__).resolve().parents[2]


def _make_fake_gemini_cli(tmp_path: Path, response_json: dict[str, object]) -> Path:
    raw = json.dumps({"response": json.dumps(response_json)})
    body = textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        import sys
        if "--help" in sys.argv:
            print("Usage: gemini [options]\\n  -p, --prompt\\n  --policy <file>\\n  --output-format <fmt>")
            raise SystemExit(0)
        assert "--policy" in sys.argv
        assert "--output-format" in sys.argv
        sys.stdout.write({raw!r})
        """
    )
    if os.name == "nt":
        script_py = tmp_path / "gemini.py"
        script_py.write_text(body, encoding="utf-8")
        wrapper = tmp_path / "gemini.cmd"
        wrapper.write_text(
            f'@"{sys.executable}" "{script_py}" %*\r\n', encoding="utf-8"
        )
        return wrapper
    script = tmp_path / "gemini"
    script.write_text(body, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


@pytest.mark.real_process
def test_check_cli_gemini_missing_unauth_and_ready(tmp_path: Path) -> None:
    cancel = Event()
    with mock.patch("shutil.which", return_value=None):
        status = advisor.check_cli("gemini", cancel)
    assert status.found is False
    assert status.ready is False

    fake_bin = _make_fake_gemini_cli(tmp_path, {})
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    with (
        mock.patch("shutil.which", return_value=str(fake_bin)),
        mock.patch.dict(
            os.environ,
            {
                "GEMINI_CLI_HOME": str(empty_home),
                "GEMINI_API_KEY": "",
                "GOOGLE_API_KEY": "",
                "GOOGLE_GENAI_USE_VERTEXAI": "",
                "GOOGLE_GENAI_USE_GCA": "",
            },
            clear=False,
        ),
    ):
        unauth = advisor.check_cli("gemini", cancel)
    assert unauth.found is True
    assert unauth.version_supported is True
    assert unauth.authorized is False
    assert unauth.ready is False

    with (
        mock.patch("shutil.which", return_value=str(fake_bin)),
        mock.patch.dict(
            os.environ,
            {"GEMINI_CLI_HOME": str(empty_home), "GEMINI_API_KEY": "test-key"},
            clear=False,
        ),
    ):
        ready = advisor.check_cli("gemini", cancel)
    assert ready.found is True
    assert ready.version_supported is True
    assert ready.authorized is True
    assert ready.ready is True


@pytest.mark.real_process
def test_advise_gemini_returns_validated_advice_without_mutating_draft(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / ".harness").mkdir(parents=True)
    draft = ConfigurationDraft(
        repo,
        {
            "project.json": {
                "language": "ru",
                "base_branch": "master",
                "branch_pattern": "^feature/issue-[0-9]+-.+",
                "qa_gate_commands": ["pytest -q"],
            }
        },
        {},
    )
    steps = steps_for(draft)
    lang_step = next(step for step in steps if step.path == ("language",))
    fake_bin = _make_fake_gemini_cli(
        tmp_path,
        {
            "value": "en",
            "why": "Проект использует английский язык.",
            "impact": "Отчёты будут на английском.",
            "comparison": [{"option": "en", "tradeoff": "Английские отчёты"}],
        },
    )

    cancel = Event()
    with (
        mock.patch("shutil.which", return_value=str(fake_bin)),
        mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False),
    ):
        result = advisor.advise("gemini", draft, lang_step, cancel)
    assert result.value == "en"
    assert draft.documents["project.json"]["language"] == "ru"

    # WS protocol and schema include gemini.
    assert "gemini" in advisor_protocol.PROVIDERS
    ws_schema = json.loads(
        (ROOT / "harness/console/backend/api/ws-schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert '"gemini"' in json.dumps(ws_schema)


def test_gemini_sandbox_and_uv_cache_checks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    cache = tmp_path / "uv-cache"
    cache.mkdir()
    ctx = HealthContext(repo=repo, lock=None, online=False)

    # (a) Neither gemini nor ~/.gemini/settings.json -> skipped.
    with (
        mock.patch("shutil.which", return_value=None),
        mock.patch.dict(
            os.environ,
            {"GEMINI_CLI_HOME": str(home), "UV_CACHE_DIR": str(cache)},
            clear=False,
        ),
    ):
        assert runtime_sandbox.check_gemini_sandbox(ctx).status == "skipped"
        assert runtime_sandbox.check_gemini_uv_cache(ctx).status == "skipped"

    # (b) Valid config -> ok.
    settings = home / ".gemini" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps(
            {
                "tools": {
                    "sandbox": True,
                    "sandboxAllowedPaths": [str(cache)],
                }
            }
        ),
        encoding="utf-8",
    )
    with (
        mock.patch("shutil.which", return_value="/usr/bin/gemini"),
        mock.patch.dict(
            os.environ,
            {"GEMINI_CLI_HOME": str(home), "UV_CACHE_DIR": str(cache)},
            clear=False,
        ),
    ):
        assert runtime_sandbox.check_gemini_sandbox(ctx).status == "ok"
        assert runtime_sandbox.check_gemini_uv_cache(ctx).status == "ok"

    # (c) Sandbox enabled without cache path -> uv_cache warns.
    settings.write_text(json.dumps({"tools": {"sandbox": True}}), encoding="utf-8")
    with (
        mock.patch("shutil.which", return_value="/usr/bin/gemini"),
        mock.patch.dict(
            os.environ,
            {"GEMINI_CLI_HOME": str(home), "UV_CACHE_DIR": str(cache)},
            clear=False,
        ),
    ):
        assert runtime_sandbox.check_gemini_uv_cache(ctx).status == "warn"

    # (d) Broken JSON -> warn without leaking secret text from the file.
    settings.write_text('{broken "SUPER_SECRET_TOKEN_12345"', encoding="utf-8")
    with (
        mock.patch("shutil.which", return_value="/usr/bin/gemini"),
        mock.patch.dict(
            os.environ,
            {"GEMINI_CLI_HOME": str(home), "UV_CACHE_DIR": str(cache)},
            clear=False,
        ),
    ):
        res_sb = runtime_sandbox.check_gemini_sandbox(ctx)
        res_uv = runtime_sandbox.check_gemini_uv_cache(ctx)
        assert res_sb.status == "warn"
        assert res_uv.status == "warn"
        assert "SUPER_SECRET_TOKEN_12345" not in res_sb.message
        assert "SUPER_SECRET_TOKEN_12345" not in res_uv.message
