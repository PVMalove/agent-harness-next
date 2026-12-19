"""Configuration loader and stdlib schema validator for `.harness/standards.json` (ADR 0052)."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from harness.errors import HarnessError
from harness.health.project_files import STANDARDS_CONFIG_REL
from harness.json_types import JsonObject

KNOWN_LANGUAGES: tuple[str, ...] = ("any", "python", "csharp")
KNOWN_TECHNOLOGIES: tuple[str, ...] = (
    "postgresql",
    "mssql",
    "mongodb",
    "opensearch",
    "redis",
    "rabbitmq",
    "kafka",
    "s3",
    "grpc",
    "websocket",
    "keycloak",
    "docker",
    "kubernetes",
    "helm",
    "argocd",
    "lgtm",
    "k6",
    "nginx",
    "mysql",
    "sqlite",
    "cassandra",
    "clickhouse",
    "nats-jetstream",
    "flink",
    "dynamodb",
    "qdrant",
    "pgvector",
    "envoy",
    "opentelemetry",
    "prometheus",
    "terraform",
    "hls",
    "pgbouncer",
    "loki",
    "locust",
    "tls",
)
KNOWN_SCALE_PROFILES: tuple[str, ...] = ("core", "production", "highload")
KNOWN_ARCHITECTURES: tuple[str, ...] = (
    "monolith",
    "modular-monolith",
    "microservices",
)
CUSTOM_TECHNOLOGY_PATTERN = r"[a-z0-9][a-z0-9_-]*"
_CUSTOM_TECHNOLOGY_RE = re.compile(CUSTOM_TECHNOLOGY_PATTERN)

_TOP_LEVEL_KEYS = frozenset(
    {
        "$schema",
        "languages",
        "technologies",
        "custom_technologies",
        "scale_profile",
        "architecture",
        "context_package",
        "rag",
    }
)
_CONTEXT_PACKAGE_KEYS = frozenset({"max_tokens"})
_RAG_KEYS = frozenset(
    {"enabled", "vector", "top_k", "min_similarity", "max_tokens", "model"}
)
_JSON_READ_ERRORS = (OSError, UnicodeDecodeError, ValueError, RecursionError)
_CONFIG_REMEDY = (
    "fix `.harness/standards.json` to match the standards configuration schema "
    "or remove it to use the default `core`/`any` profile"
)


class StandardsError(HarnessError):
    """Configuration, validation, or index generation failure in the standards library."""


@dataclass(frozen=True)
class ContextPackageConfig:
    """Budget configuration for Context Package standards injection."""

    max_tokens: int = 4000


@dataclass(frozen=True)
class RagConfig:
    """Retrieval configuration for optional standards search."""

    enabled: bool = False
    vector: bool = False
    top_k: int = 5
    min_similarity: float = 0.0
    max_tokens: int = 4000
    model: str | None = None


@dataclass(frozen=True)
class StandardsConfig:
    """Normalized standards configuration parsed from `.harness/standards.json`."""

    languages: tuple[str, ...] = ("any",)
    technologies: tuple[str, ...] = ()
    custom_technologies: tuple[str, ...] = ()
    scale_profile: str = "core"
    architecture: str | None = None
    context_package: ContextPackageConfig = field(default_factory=ContextPackageConfig)
    rag: RagConfig = field(default_factory=RagConfig)


def default_config() -> StandardsConfig:
    """Return the safe fallback configuration when `.harness/standards.json` is absent."""
    return StandardsConfig()


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _validate_string_enum_list(
    value: object,
    *,
    field_name: str,
    allowed: tuple[str, ...],
    min_items: int = 0,
) -> list[str]:
    prefix = f".harness/standards.json {field_name}"
    if not isinstance(value, list):
        return [f"{prefix} must be a list of strings"]
    problems: list[str] = []
    if len(value) < min_items:
        problems.append(f"{prefix} must contain at least {min_items} item(s)")
    seen: set[str] = set()
    allowed_set = frozenset(allowed)
    for index, item in enumerate(value):
        if not isinstance(item, str):
            problems.append(f"{prefix}[{index}] must be a string")
            continue
        if item not in allowed_set:
            problems.append(
                f"{prefix}[{index}]={item!r} is not allowed; expected one of: {', '.join(allowed)}"
            )
        if item in seen:
            problems.append(f"{prefix} contains duplicate value {item!r}")
        seen.add(item)
    return problems


def _validate_custom_technologies(value: object) -> list[str]:
    prefix = ".harness/standards.json custom_technologies"
    if not isinstance(value, list):
        return [f"{prefix} must be a list of slug strings"]
    problems: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str):
            problems.append(f"{prefix}[{index}] must be a string")
            continue
        if _CUSTOM_TECHNOLOGY_RE.fullmatch(item) is None:
            problems.append(
                f"{prefix}[{index}]={item!r} must match {CUSTOM_TECHNOLOGY_PATTERN!r}"
            )
        if item in seen:
            problems.append(f"{prefix} contains duplicate value {item!r}")
        seen.add(item)
    return problems


def _validate_context_package(value: object) -> list[str]:
    prefix = ".harness/standards.json context_package"
    if not isinstance(value, dict):
        return [f"{prefix} must be a JSON object"]
    problems: list[str] = []
    extra = sorted(str(key) for key in set(value) - _CONTEXT_PACKAGE_KEYS)
    if extra:
        problems.append(f"{prefix} has unknown field(s): {', '.join(extra)}")
    if "max_tokens" in value:
        max_tokens = value["max_tokens"]
        if not _is_int(max_tokens) or max_tokens < 1:
            problems.append(f"{prefix}.max_tokens must be an integer >= 1")
    return problems


def _validate_rag(value: object) -> list[str]:
    prefix = ".harness/standards.json rag"
    if not isinstance(value, dict):
        return [f"{prefix} must be a JSON object"]
    problems: list[str] = []
    extra = sorted(str(key) for key in set(value) - _RAG_KEYS)
    if extra:
        problems.append(f"{prefix} has unknown field(s): {', '.join(extra)}")
    for bool_field in ("enabled", "vector"):
        if bool_field in value and not isinstance(value[bool_field], bool):
            problems.append(f"{prefix}.{bool_field} must be a boolean")
    for int_field in ("top_k", "max_tokens"):
        if int_field in value:
            raw_int = value[int_field]
            if not _is_int(raw_int) or raw_int < 1:
                problems.append(f"{prefix}.{int_field} must be an integer >= 1")
    if "min_similarity" in value:
        raw_sim = value["min_similarity"]
        if not _is_finite_number(raw_sim) or not (0.0 <= float(raw_sim) <= 1.0):
            problems.append(
                f"{prefix}.min_similarity must be a finite number between 0.0 and 1.0"
            )
    if "model" in value:
        model = value["model"]
        if not isinstance(model, str) or len(model) < 1:
            problems.append(f"{prefix}.model must be a non-empty string")
    return problems


def validate_config(data: object) -> list[str]:
    """Validate raw `.harness/standards.json` data and return all schema problems."""
    if not isinstance(data, dict):
        return [".harness/standards.json must be a JSON object"]

    problems: list[str] = []
    extra = sorted(str(key) for key in set(data) - _TOP_LEVEL_KEYS)
    if extra:
        problems.append(
            f".harness/standards.json has unknown field(s): {', '.join(extra)}"
        )

    if "$schema" in data and not isinstance(data["$schema"], str):
        problems.append(".harness/standards.json $schema must be a string")

    if "languages" in data:
        problems.extend(
            _validate_string_enum_list(
                data["languages"],
                field_name="languages",
                allowed=KNOWN_LANGUAGES,
                min_items=1,
            )
        )

    if "technologies" in data:
        problems.extend(
            _validate_string_enum_list(
                data["technologies"],
                field_name="technologies",
                allowed=KNOWN_TECHNOLOGIES,
                min_items=0,
            )
        )

    if "custom_technologies" in data:
        problems.extend(_validate_custom_technologies(data["custom_technologies"]))

    if "scale_profile" in data:
        scale_profile = data["scale_profile"]
        if (
            not isinstance(scale_profile, str)
            or scale_profile not in KNOWN_SCALE_PROFILES
        ):
            problems.append(
                ".harness/standards.json scale_profile must be one of: "
                + ", ".join(KNOWN_SCALE_PROFILES)
            )

    if "architecture" in data:
        architecture = data["architecture"]
        if not isinstance(architecture, str) or architecture not in KNOWN_ARCHITECTURES:
            problems.append(
                ".harness/standards.json architecture must be one of: "
                + ", ".join(KNOWN_ARCHITECTURES)
            )

    if "context_package" in data:
        problems.extend(_validate_context_package(data["context_package"]))

    if "rag" in data:
        problems.extend(_validate_rag(data["rag"]))

    return problems


def parse_config(data: object) -> StandardsConfig:
    """Validate raw JSON data and construct an immutable `StandardsConfig`."""
    problems = validate_config(data)
    if problems or not isinstance(data, dict):
        raise StandardsError(
            "Invalid .harness/standards.json: " + "; ".join(problems),
            remedy=_CONFIG_REMEDY,
        )

    languages = tuple(data["languages"]) if "languages" in data else ("any",)
    technologies = tuple(data["technologies"]) if "technologies" in data else ()
    custom_technologies = (
        tuple(data["custom_technologies"]) if "custom_technologies" in data else ()
    )
    scale_profile = str(data.get("scale_profile", "core"))
    architecture = str(data["architecture"]) if "architecture" in data else None

    cp_raw = data.get("context_package")
    context_package = (
        ContextPackageConfig(max_tokens=int(cp_raw.get("max_tokens", 4000)))
        if isinstance(cp_raw, dict)
        else ContextPackageConfig()
    )

    rag_raw = data.get("rag")
    if isinstance(rag_raw, dict):
        rag = RagConfig(
            enabled=bool(rag_raw.get("enabled", False)),
            vector=bool(rag_raw.get("vector", False)),
            top_k=int(rag_raw.get("top_k", 5)),
            min_similarity=float(rag_raw.get("min_similarity", 0.0)),
            max_tokens=int(rag_raw.get("max_tokens", 4000)),
            model=str(rag_raw["model"]) if "model" in rag_raw else None,
        )
    else:
        rag = RagConfig()

    return StandardsConfig(
        languages=languages,
        technologies=technologies,
        custom_technologies=custom_technologies,
        scale_profile=scale_profile,
        architecture=architecture,
        context_package=context_package,
        rag=rag,
    )


def load_raw_config(repo: Path) -> tuple[JsonObject | None, list[str]]:
    """Read and validate `.harness/standards.json`; return `(None, [])` when absent."""
    config_path = repo / STANDARDS_CONFIG_REL
    if not config_path.exists():
        return None, []
    if not config_path.is_file():
        return None, [".harness/standards.json must be a regular file"]
    try:
        parsed = json.loads(config_path.read_text(encoding="utf-8"))
    except _JSON_READ_ERRORS as exc:
        return None, [f"cannot read .harness/standards.json: {exc}"]
    if not isinstance(parsed, dict):
        return None, [".harness/standards.json must be a JSON object"]
    return parsed, validate_config(parsed)


def load_config(repo: Path) -> StandardsConfig:
    """Load `.harness/standards.json`, returning safe defaults when the file is absent."""
    raw, problems = load_raw_config(repo)
    if raw is None and not problems:
        return default_config()
    if problems or raw is None:
        raise StandardsError(
            "Invalid .harness/standards.json: " + "; ".join(problems),
            remedy=_CONFIG_REMEDY,
        )
    return parse_config(raw)


def allowed_technologies(config: StandardsConfig) -> frozenset[str]:
    """Return every technology slug valid in standard frontmatter for `config`."""
    return frozenset(KNOWN_TECHNOLOGIES) | frozenset(config.custom_technologies)


def active_technologies(config: StandardsConfig) -> frozenset[str]:
    """Return technologies actively enabled in the project for index filtering."""
    return frozenset(config.technologies) | frozenset(config.custom_technologies)
