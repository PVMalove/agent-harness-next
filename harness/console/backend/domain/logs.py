"""Domain model for structured Serilog-style console and runtime logs.

Pure data, context enrichment via ``contextvars``, longest-prefix level resolution,
redaction before sinks/wire, and server-side filtering. No I/O, framework, or console
application/api/infrastructure imports.
"""

from __future__ import annotations

import contextlib
import contextvars
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Literal, cast

from harness.orchestration.contract import LOGGING_ENRICH_FIELDS, LOGGING_LEVELS
from harness.orchestration.worker_observation import redact_visible

VERBOSE_LEVEL = 5

LogLevel = Literal["Verbose", "Debug", "Information", "Warning", "Error", "Fatal"]
LogSource = Literal["console", "runtime"]
LogScalar = str | int | float | bool | None

MAX_SEARCH_CHARS = 200
MAX_PROPERTY_STRING_CHARS = 1024
MAX_PROPERTIES = 32
MAX_MESSAGE_CHARS = 8192

ENRICH_FIELDS: tuple[str, ...] = tuple(LOGGING_ENRICH_FIELDS)
_ENRICH_FIELD_SET: frozenset[str] = frozenset(ENRICH_FIELDS)

LEVEL_TO_STDLIB: dict[LogLevel, int] = {
    "Verbose": VERBOSE_LEVEL,
    "Debug": 10,
    "Information": 20,
    "Warning": 30,
    "Error": 40,
    "Fatal": 50,
}

_VALID_LEVELS: frozenset[str] = frozenset(LOGGING_LEVELS)

SENSITIVE_KEY = re.compile(
    r"(?:token|secret|password|passwd|credential|api[_-]?key|authorization|bearer|cookie|session[_-]?id)",
    re.I,
)

_AUTH_HEADER_VALUE = re.compile(r"(?i)\b(Bearer|Basic)\s+([^\s,;\"'}<>]+)")
_KNOWN_TOKEN_PREFIX = re.compile(
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{16,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{16,}"
    r"|\bsk-[A-Za-z0-9_-]{12,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
)
_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:token|access_token|api[_-]?key|secret|password|auth)=)([^&\s#\"'<>]+)"
)
_JSON_SECRET = re.compile(
    r'(?i)("(?:[\w-]*(?:token|secret|password|passwd|credential|api[_-]?key|authorization)[\w-]*)"\s*:\s*")([^"]*)(")'
)

_LOG_CONTEXT: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "harness_console_log_context", default={}
)


def utc_now_rfc3339() -> str:
    """Current UTC timestamp in RFC 3339 format with microsecond precision."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def normalize_log_level(value: object, *, fallback: LogLevel = "Information") -> LogLevel:
    """Map a Serilog level string (case-insensitive) to a canonical ``LogLevel``."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped in _VALID_LEVELS:
            return cast(LogLevel, stripped)
        lowered = stripped.lower()
        for candidate in LOGGING_LEVELS:
            if candidate.lower() == lowered:
                return cast(LogLevel, candidate)
        if lowered == "info":
            return "Information"
        if lowered in {"warn", "warning"}:
            return "Warning"
        if lowered in {"critical", "fatal"}:
            return "Fatal"
    return fallback


def stdlib_to_log_level(levelno: int) -> LogLevel:
    """Convert Python stdlib logging numeric level to the nearest Serilog ``LogLevel``."""
    if levelno >= 50:
        return "Fatal"
    if levelno >= 40:
        return "Error"
    if levelno >= 30:
        return "Warning"
    if levelno >= 20:
        return "Information"
    if levelno >= 10:
        return "Debug"
    return "Verbose"


def level_rank(level: str) -> int:
    """Numeric rank matching ``LEVEL_TO_STDLIB`` for comparisons."""
    return LEVEL_TO_STDLIB[normalize_log_level(level)]


def is_level_enabled(level: str, minimum: str) -> bool:
    """True when ``level`` meets or exceeds ``minimum``."""
    return level_rank(level) >= level_rank(minimum)


def source_context_matches(source_context: str, prefix: str) -> bool:
    """True when ``source_context`` equals ``prefix`` or is nested under ``prefix.``."""
    return source_context == prefix or source_context.startswith(prefix + ".")


def effective_minimum_level(
    default_level: str,
    overrides: Mapping[str, str],
    source_context: str,
) -> LogLevel:
    """Resolve minimum level by longest dotted-segment prefix match (#1591 semantics)."""
    best_prefix: str | None = None
    for prefix in overrides:
        if source_context_matches(source_context, prefix):
            if best_prefix is None or len(prefix) > len(best_prefix):
                best_prefix = prefix
    if best_prefix is not None:
        return normalize_log_level(overrides[best_prefix])
    return normalize_log_level(default_level)


@contextlib.contextmanager
def log_context(**fields: str | None) -> Iterator[None]:
    """Bind enrichment fields (``LOGGING_ENRICH_FIELDS``) to the current async/thread context."""
    current = dict(_LOG_CONTEXT.get())
    for key, value in fields.items():
        if key not in _ENRICH_FIELD_SET:
            continue
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    token = _LOG_CONTEXT.set(current)
    try:
        yield
    finally:
        _LOG_CONTEXT.reset(token)


def current_log_context() -> dict[str, str]:
    """Shallow copy of the currently bound enrichment fields."""
    return dict(_LOG_CONTEXT.get())


_URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+")


def _redact_url(
    url: str,
    secrets_sorted: list[str],
) -> str:
    """Redact credentials in URLs without stripping unrelated query parameters like ``&other=1``."""
    result = url
    for secret in secrets_sorted:
        if secret in result:
            result = result.replace(secret, "<redacted>")
    result = _QUERY_SECRET.sub(r"\1<redacted>", result)
    result = _KNOWN_TOKEN_PREFIX.sub("<redacted>", result)
    # Redact userinfo credentials (https://user:pass@host) while keeping host and path intact.
    result = re.sub(r"(https?://)([^/@\s]+)@", r"\1<redacted>@", result)
    # Preserve unrelated query parameters when running redact_visible on env secrets.
    base, sep, query = result.partition("?")
    if not sep:
        return redact_visible(base)
    redacted_parts: list[str] = []
    for part in query.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            if SENSITIVE_KEY.search(k):
                redacted_parts.append(f"{k}=<redacted>")
            else:
                redacted_parts.append(f"{k}={redact_visible(v)}")
        else:
            redacted_parts.append(redact_visible(part))
    return f"{redact_visible(base)}?{'&'.join(redacted_parts)}"


def redact_log_text(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Redact credentials, auth headers, token prefixes, query/JSON secrets and dynamic values."""
    result = text
    secrets_sorted = sorted(
        {secret for secret in extra_secrets if secret and len(secret) >= 4},
        key=len,
        reverse=True,
    )
    for secret in secrets_sorted:
        if secret in result:
            result = result.replace(secret, "<redacted>")
    result = _JSON_SECRET.sub(r"\1<redacted>\3", result)
    result = _AUTH_HEADER_VALUE.sub(r"\1 <redacted>", result)
    result = _KNOWN_TOKEN_PREFIX.sub("<redacted>", result)
    parts: list[str] = []
    pos = 0
    for match in _URL_PATTERN.finditer(result):
        if match.start() > pos:
            parts.append(redact_visible(result[pos : match.start()]))
        parts.append(_redact_url(match.group(0), secrets_sorted))
        pos = match.end()
    if pos < len(result):
        parts.append(redact_visible(result[pos:]))
    return "".join(parts)[:MAX_MESSAGE_CHARS]


def _coerce_scalar(value: object) -> LogScalar:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:MAX_PROPERTY_STRING_CHARS]


def redact_log_properties(
    properties: Mapping[str, object],
    extra_secrets: Sequence[str] = (),
) -> dict[str, LogScalar]:
    """Redact sensitive property keys and any secret text inside scalar property values."""
    cleaned: dict[str, LogScalar] = {}
    for index, (key, raw_value) in enumerate(properties.items()):
        if index >= MAX_PROPERTIES:
            break
        key_str = str(key)
        if SENSITIVE_KEY.search(key_str) and raw_value is not None:
            cleaned[key_str] = "<redacted>"
            continue
        scalar = _coerce_scalar(raw_value)
        if isinstance(scalar, str):
            scalar = redact_log_text(scalar, extra_secrets)[:MAX_PROPERTY_STRING_CHARS]
        cleaned[key_str] = scalar
    return cleaned


@dataclass(frozen=True)
class LogEvent:
    """Immutable structured log record shared by sinks, runtime reader, and `/ws` stream."""

    seq: int
    timestamp: str
    level: LogLevel
    source_context: str
    message: str
    source: LogSource = "console"
    correlation_id: str | None = None
    saga_id: str | None = None
    step_id: str | None = None
    epic_id: str | None = None
    batch_id: str | None = None
    dispatch_id: str | None = None
    ticket: str | None = None
    properties: Mapping[str, LogScalar] = field(default_factory=dict)
    message_template: str | None = None

    def with_seq(self, seq: int) -> LogEvent:
        return replace(self, seq=seq)

    def _enrich_items(self) -> dict[str, str | None]:
        return {
            "correlation_id": self.correlation_id,
            "saga_id": self.saga_id,
            "step_id": self.step_id,
            "epic_id": self.epic_id,
            "batch_id": self.batch_id,
            "dispatch_id": self.dispatch_id,
            "ticket": self.ticket,
        }

    def to_wire(self) -> dict[str, object]:
        """Wire representation for ``logs.subscribe`` entries (matches ``LogEntryPayload``)."""
        return {
            "seq": self.seq,
            "timestamp": self.timestamp,
            "level": self.level,
            "source_context": self.source_context,
            "message": self.message,
            "source": self.source,
            "correlation_id": self.correlation_id,
            "saga_id": self.saga_id,
            "step_id": self.step_id,
            "epic_id": self.epic_id,
            "batch_id": self.batch_id,
            "dispatch_id": self.dispatch_id,
            "ticket": self.ticket,
            "properties": {k: _coerce_scalar(v) for k, v in self.properties.items()},
        }

    def to_clef(self) -> dict[str, object]:
        """Compact Log Event Format (CLEF) object for rotating JSONL files."""
        payload: dict[str, object] = {
            "@t": self.timestamp,
            "@m": self.message,
            "@l": self.level,
            "SourceContext": self.source_context,
            "Source": self.source,
        }
        if self.message_template is not None:
            payload["@mt"] = self.message_template
        for key, value in self._enrich_items().items():
            if value is not None:
                payload[key] = value
        for key, prop_value in self.properties.items():
            if key not in payload:
                payload[key] = _coerce_scalar(prop_value)
        return payload


def redact_log_event(
    event: LogEvent, extra_secrets: Sequence[str] = ()
) -> LogEvent:
    """Return a copy of ``event`` with all sensitive values redacted."""

    def _clean_opt(val: str | None) -> str | None:
        if val is None:
            return None
        return redact_log_text(val, extra_secrets)

    return LogEvent(
        seq=event.seq,
        timestamp=event.timestamp,
        level=event.level,
        source_context=redact_log_text(event.source_context, extra_secrets),
        message=redact_log_text(event.message, extra_secrets),
        source=event.source,
        correlation_id=_clean_opt(event.correlation_id),
        saga_id=_clean_opt(event.saga_id),
        step_id=_clean_opt(event.step_id),
        epic_id=_clean_opt(event.epic_id),
        batch_id=_clean_opt(event.batch_id),
        dispatch_id=_clean_opt(event.dispatch_id),
        ticket=_clean_opt(event.ticket),
        properties=redact_log_properties(event.properties, extra_secrets),
        message_template=_clean_opt(event.message_template),
    )


@dataclass(frozen=True)
class LogFilter:
    """Server-side filter applied to ``logs.subscribe`` streams."""

    min_level: LogLevel | None = None
    source_context: str | None = None
    source: LogSource | None = None
    correlation_id: str | None = None
    batch_id: str | None = None
    dispatch_id: str | None = None
    ticket: str | None = None
    saga_id: str | None = None
    step_id: str | None = None
    epic_id: str | None = None
    search: str | None = None

    def matches(self, event: LogEvent) -> bool:
        if self.min_level is not None and not is_level_enabled(
            event.level, self.min_level
        ):
            return False
        if self.source_context is not None and not source_context_matches(
            event.source_context, self.source_context
        ):
            return False
        if self.source is not None and event.source != self.source:
            return False
        for field_name in (
            "correlation_id",
            "batch_id",
            "dispatch_id",
            "ticket",
            "saga_id",
            "step_id",
            "epic_id",
        ):
            expected = getattr(self, field_name)
            if expected is not None and getattr(event, field_name) != expected:
                return False
        if self.search:
            needle = self.search[:MAX_SEARCH_CHARS].lower()
            if needle in event.message.lower():
                return True
            if needle in event.source_context.lower():
                return True
            for value in event.properties.values():
                if value is not None and needle in str(value).lower():
                    return True
            return False
        return True
