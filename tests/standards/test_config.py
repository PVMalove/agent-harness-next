"""Tests for standards.schema.json and harness.standards.config (R2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.configuration_schema import value_problems
from harness.health.project_files import (
    STANDARDS_CONFIG_REL,
    STANDARDS_INDEX_REL,
    STANDARDS_LOCAL_LOCK_REL,
)
from harness.json_types import JsonObject
from harness.standards import StandardsError
from harness.standards.config import (
    KNOWN_ARCHITECTURES,
    KNOWN_LANGUAGES,
    KNOWN_SCALE_PROFILES,
    KNOWN_TECHNOLOGIES,
    active_technologies,
    allowed_technologies,
    load_config,
    load_raw_config,
    parse_config,
    validate_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
STANDARDS_SCHEMA_PATH = REPO_ROOT / "harness/project/standards.schema.json"
PROJECT_SCHEMA_PATH = REPO_ROOT / "harness/project/project.schema.json"


def _load_standards_schema() -> JsonObject:
    loaded = json.loads(STANDARDS_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_project_files_exposes_standards_path_constants() -> None:
    assert STANDARDS_CONFIG_REL == Path(".harness/standards.json")
    assert STANDARDS_INDEX_REL == Path(".harness/standards/INDEX.md")
    assert STANDARDS_LOCAL_LOCK_REL == Path(".harness/overlays/standards-local.lock")


def test_project_schema_has_no_standards_key() -> None:
    project_schema = json.loads(PROJECT_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(project_schema, dict)
    properties = project_schema.get("properties")
    assert isinstance(properties, dict)
    assert "standards" not in properties


@pytest.mark.parametrize(
    ("payload", "expected_valid"),
    [
        ({}, True),
        (
            {
                "$schema": "./standards.schema.json",
                "languages": ["python", "csharp"],
                "technologies": list(KNOWN_TECHNOLOGIES),
                "custom_technologies": ["internal_bus", "custom-queue-2"],
                "scale_profile": "highload",
                "architecture": "microservices",
                "context_package": {"max_tokens": 6000},
                "rag": {
                    "enabled": True,
                    "vector": False,
                    "top_k": 8,
                    "min_similarity": 0.35,
                    "max_tokens": 3000,
                    "model": "bge-small",
                },
            },
            True,
        ),
        ({"unknown_top_level": True}, False),
        ({"languages": []}, False),
        ({"languages": ["go"]}, False),
        ({"languages": ["python", "python"]}, False),
        ({"technologies": ["unknown-store"]}, False),
        ({"technologies": ["clickhouse", "nats-jetstream", "pgvector"]}, True),
        (
            {
                "technologies": ["custom-mq"],
                "custom_technologies": ["custom-mq"],
            },
            False,
        ),
        ({"technologies": ["redis", "redis"]}, False),
        ({"custom_technologies": ["BadSlug"]}, False),
        ({"custom_technologies": ["has space"]}, False),
        ({"custom_technologies": ["trailing-newline\n"]}, False),
        ({"custom_technologies": ["dup", "dup"]}, False),
        ({"scale_profile": "enterprise"}, False),
        ({"architecture": "serverless"}, False),
        ({"context_package": {"max_tokens": 0}}, False),
        ({"context_package": {"max_tokens": True}}, False),
        ({"context_package": {"unknown": 1}}, False),
        ({"rag": {"enabled": "yes"}}, False),
        ({"rag": {"vector": 1}}, False),
        ({"rag": {"top_k": 0}}, False),
        ({"rag": {"top_k": False}}, False),
        ({"rag": {"min_similarity": -0.01}}, False),
        ({"rag": {"min_similarity": 1.01}}, False),
        ({"rag": {"min_similarity": True}}, False),
        ({"rag": {"max_tokens": 0}}, False),
        ({"rag": {"model": ""}}, False),
        ({"rag": {"extra": "nope"}}, False),
    ],
)
def test_schema_and_python_validator_parity(
    payload: JsonObject, expected_valid: bool
) -> None:
    schema = _load_standards_schema()
    schema_errors = value_problems(payload, schema, schema)
    python_errors = validate_config(payload)
    if expected_valid:
        assert schema_errors == []
        assert python_errors == []
    else:
        assert schema_errors != []
        assert python_errors != []


def test_known_enums_match_contract() -> None:
    assert KNOWN_LANGUAGES == ("any", "python", "csharp")
    schema = json.loads(STANDARDS_SCHEMA_PATH.read_text(encoding="utf-8"))
    technologies = schema["properties"]["technologies"]["items"]["enum"]
    assert tuple(technologies) == KNOWN_TECHNOLOGIES
    assert len(set(technologies)) == 36
    assert KNOWN_SCALE_PROFILES == ("core", "production", "highload")
    assert KNOWN_ARCHITECTURES == ("monolith", "modular-monolith", "microservices")


def test_load_config_missing_file_returns_safe_fallback(tmp_path: Path) -> None:
    raw, errors = load_raw_config(tmp_path)
    assert raw is None
    assert errors == []

    config = load_config(tmp_path)
    assert config.scale_profile == "core"
    assert config.languages == ("any",)
    assert config.technologies == ()
    assert config.custom_technologies == ()
    assert config.architecture is None
    assert config.context_package.max_tokens == 4000
    assert config.rag.enabled is False
    assert config.rag.vector is False
    assert config.rag.top_k == 5
    assert config.rag.min_similarity == 0.0
    assert config.rag.max_tokens == 4000
    assert config.rag.model is None


def test_load_config_valid_file_and_technology_helpers(tmp_path: Path) -> None:
    config_path = tmp_path / STANDARDS_CONFIG_REL
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        json.dumps(
            {
                "languages": ["python"],
                "technologies": ["postgresql", "redis"],
                "custom_technologies": ["acme-bus"],
                "scale_profile": "production",
                "architecture": "modular-monolith",
                "context_package": {"max_tokens": 2500},
                "rag": {"enabled": True, "min_similarity": 1},
            }
        ),
        encoding="utf-8",
    )

    config = load_config(tmp_path)
    assert config.languages == ("python",)
    assert config.technologies == ("postgresql", "redis")
    assert config.custom_technologies == ("acme-bus",)
    assert config.scale_profile == "production"
    assert config.architecture == "modular-monolith"
    assert config.context_package.max_tokens == 2500
    assert config.rag.enabled is True
    assert config.rag.min_similarity == 1.0
    assert active_technologies(config) == frozenset({"postgresql", "redis", "acme-bus"})
    assert "acme-bus" in allowed_technologies(config)
    assert "kafka" in allowed_technologies(config)
    assert "unknown-store" not in allowed_technologies(config)


def test_load_config_invalid_json_raises_standards_error_with_target_remedy(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / STANDARDS_CONFIG_REL
    config_path.parent.mkdir(parents=True)
    config_path.write_text("{broken json", encoding="utf-8")

    with pytest.raises(StandardsError) as exc_info:
        load_config(tmp_path)

    assert ".harness/standards.json" in exc_info.value.remedy
    assert "harness/project/" not in exc_info.value.remedy


def test_parse_config_collects_multiple_errors_in_single_pass() -> None:
    errors = validate_config(
        {
            "unknown": 1,
            "languages": ["go"],
            "technologies": ["unknown-store"],
            "scale_profile": "mega",
        }
    )
    assert len(errors) >= 4

    with pytest.raises(StandardsError) as exc_info:
        parse_config({"unknown": 1})
    assert ".harness/standards.json" in exc_info.value.remedy
    assert "harness/project/" not in exc_info.value.remedy
