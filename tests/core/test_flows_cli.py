"""Публичная команда `harness flows` и сохранность `.harness/flows.json` при `harness update`."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from harness.json_types import JsonObject
from tests.core.test_uninstall import git, harness

FLOWS = ".harness/flows.json"
PROJECT = ".harness/project.json"


def _config() -> JsonObject:
    return {
        "$schema": "./flows.schema.json",
        "version": 1,
        "default_flow": "standard",
        "flows": {
            "standard": {
                "start": "developer",
                "stages": {
                    "developer": {
                        "kind": "role",
                        "role": "developer",
                        "max_visits": 3,
                        "on": {"completed": "review"},
                    },
                    "review": {
                        "kind": "role",
                        "role": "code-review",
                        "max_visits": 3,
                        "on": {"completed": "end", "changes_requested": "developer"},
                    },
                },
            },
            "quick": {
                "start": "developer",
                "stages": {
                    "developer": {"kind": "role", "role": "developer", "on": {"completed": "end"}},
                },
            },
        },
    }


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("flows") / "project"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    result = harness(
        "init",
        str(repo),
        "--capability",
        "engineering-suite",
        "--capability",
        "backend-orchestration",
    )
    assert result.returncode == 0, result.stderr
    return repo


@pytest.fixture
def repo(installed: Path) -> Iterator[Path]:
    (installed / FLOWS).unlink(missing_ok=True)
    project = installed / PROJECT
    before = project.read_bytes()
    yield installed
    project.write_bytes(before)


def _write(repo: Path, config: JsonObject) -> None:
    (repo / FLOWS).write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def test_flows_without_a_file_reports_the_builtin_pipeline(repo: Path) -> None:
    result = harness("flows", str(repo))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"source": "builtin"}


def test_flows_selects_builtin_backend_without_a_file(repo: Path) -> None:
    result = harness("flows", str(repo), "--flow", "builtin-backend")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["source"] == "builtin"
    assert report["version"] == 1
    assert (report["flow"], report["selected_by"], report["start"]) == (
        "builtin-backend",
        "explicit",
        "architect",
    )
    assert list(report["stages"]) == [
        "architect",
        "developer",
        "code-review",
        "qa",
        "publish",
    ]
    assert report["stages"]["publish"]["purpose"] == "publish"


@pytest.mark.parametrize("selection", [("--flow", "builtin-backend"), ()], ids=["flag", "default"])
@pytest.mark.parametrize(
    ("mode", "after_qa"),
    [("off", "publish"), ("advisory", "mutation-qa"), ("blocking", "mutation-qa")],
)
def test_flows_shows_builtin_backend_under_the_mutation_policy(
    repo: Path, mode: str, after_qa: str, selection: tuple[str, ...]
) -> None:
    _write(repo, {**_config(), "default_flow": "builtin-backend"})
    project = repo / PROJECT
    settings = json.loads(project.read_bytes())
    settings["quality_metrics"] = {"mutation": {"mode": mode}}
    project.write_text(json.dumps(settings), encoding="utf-8")

    result = harness("flows", str(repo), *selection)

    assert result.returncode == 0, result.stderr
    stages = json.loads(result.stdout)["stages"]
    assert stages["qa"]["on"]["completed"] == after_qa
    assert ("mutation-qa" in stages) is (after_qa == "mutation-qa")


def test_flows_reads_the_mutation_policy_only_for_builtin_backend(repo: Path) -> None:
    (repo / PROJECT).write_text("{", encoding="utf-8")
    _write(repo, _config())

    refused = harness("flows", str(repo), "--flow", "builtin-backend")
    assert refused.returncode != 0
    assert "invalid .harness/project.json" in refused.stderr
    assert "harness health" in refused.stderr
    assert harness("flows", str(repo)).returncode == 0

    _write(repo, {**_config(), "default_flow": "builtin-backend"})
    assert "invalid .harness/project.json" in harness("flows", str(repo)).stderr


def test_flows_selects_builtin_backend_with_a_file(repo: Path) -> None:
    _write(repo, _config())
    result = harness("flows", str(repo), "--flow", "builtin-backend")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert (report["source"], report["flow"], report["selected_by"]) == (
        "builtin",
        "builtin-backend",
        "explicit",
    )


def test_flows_uses_the_default_flow(repo: Path) -> None:
    _write(repo, _config())
    result = harness("flows", str(repo))
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["source"] == FLOWS
    assert (report["flow"], report["selected_by"], report["start"]) == (
        "standard",
        "default",
        "developer",
    )
    assert set(report["stages"]) == {"developer", "review"}


def test_flows_uses_builtin_backend_as_the_default(repo: Path) -> None:
    _write(repo, {**_config(), "default_flow": "builtin-backend"})
    result = harness("flows", str(repo))
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert (report["source"], report["flow"], report["selected_by"], report["start"]) == (
        "builtin",
        "builtin-backend",
        "default",
        "architect",
    )


def test_flows_prefers_an_explicit_flow_over_the_default(repo: Path) -> None:
    _write(repo, _config())
    result = harness("flows", str(repo), "--flow", "quick")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert (report["flow"], report["selected_by"]) == ("quick", "explicit")


@pytest.mark.parametrize(
    ("default", "expected"),
    [(None, "default_flow: missing"), ("nightly", "default_flow: unknown flow 'nightly'")],
)
def test_flows_rejects_a_missing_or_unknown_default(
    repo: Path, default: str | None, expected: str
) -> None:
    config = _config()
    if default is None:
        del config["default_flow"]
    else:
        config["default_flow"] = default
    _write(repo, config)
    for args in ((), ("--flow", "quick")):
        result = harness("flows", str(repo), *args)
        assert result.returncode != 0
        assert expected in result.stderr
        assert result.stdout == ""


def test_flows_rejects_an_unknown_explicit_flow(repo: Path) -> None:
    _write(repo, _config())
    result = harness("flows", str(repo), "--flow", "nightly")
    assert result.returncode != 0
    assert "unknown flow 'nightly'" in result.stderr


def test_flows_rejects_an_explicit_flow_without_a_file(repo: Path) -> None:
    result = harness("flows", str(repo), "--flow", "quick")
    assert result.returncode != 0
    assert ".harness/flows.json does not exist" in result.stderr


def test_flows_lists_every_validation_problem(repo: Path) -> None:
    config = _config()
    config["flows"]["standard"]["stages"]["developer"]["role"] = "tester"
    config["flows"]["standard"]["stages"]["review"].pop("max_visits")
    _write(repo, config)
    result = harness("flows", str(repo))
    assert result.returncode != 0
    assert "flows.standard.stages.developer.role: unknown role 'tester'" in result.stderr
    assert "flows.standard.stages.review: stage on a cycle requires max_visits" in result.stderr


def test_update_does_not_create_the_flow_file(repo: Path) -> None:
    result = harness("update", str(repo))
    assert result.returncode == 0, result.stderr
    assert not (repo / FLOWS).exists()


def test_update_keeps_an_existing_flow_file_byte_for_byte(repo: Path) -> None:
    original = b'{"version": 1,   "default_flow": "x", "flows": {}}\n'
    (repo / FLOWS).write_bytes(original)
    result = harness("update", str(repo))
    assert result.returncode == 0, result.stderr
    assert (repo / FLOWS).read_bytes() == original


def test_the_schema_is_installed_next_to_the_flow_file(installed: Path) -> None:
    """`"$schema": "./flows.schema.json"` из `.harness/flows.json` указывает на установленный файл."""
    source = Path(__file__).resolve().parents[2] / "harness/project/flows.schema.json"
    assert (installed / ".harness/flows.schema.json").read_bytes() == source.read_bytes()
    lock = json.loads((installed / ".harness/harness.lock").read_text(encoding="utf-8"))
    assert ".harness/flows.schema.json" in lock["files"]
