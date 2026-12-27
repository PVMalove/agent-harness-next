"""Shared structured logging context and CLI binding for orchestration modules.

Owns the single process-wide ``ContextVar`` for ``LOGGING_ENRICH_FIELDS`` so
orchestration and console backend share one nested context without split-brain
state. Attaches a ``NullHandler`` to ``harness.orchestration`` so standalone CLI
invocations do not leak unformatted warnings via ``logging.lastResort`` while
keeping propagation enabled for ``UnifiedLogHandler``, ``caplog``, and
``assertLogs``.
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import logging
import uuid
from collections.abc import Callable, Iterator, Mapping
from functools import wraps
from typing import TypeVar

from harness.errors import HarnessError

_R = TypeVar("_R")

# Kept local to avoid a circular import (contract.py -> core.scope -> core.logging_context).
# Verified against harness.orchestration.contract.LOGGING_ENRICH_FIELDS in tests.
ENRICH_FIELDS: tuple[str, ...] = (
    "saga_id",
    "step_id",
    "epic_id",
    "batch_id",
    "dispatch_id",
    "ticket",
    "correlation_id",
)
_ENRICH_FIELD_SET: frozenset[str] = frozenset(ENRICH_FIELDS)

_LOG_CONTEXT: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "harness_log_context", default={}
)

_CLI_LOGGER_NAME = "harness.orchestration.cli"
_PACKAGE_LOGGER_NAME = "harness.orchestration"
_BOUND_ATTR = "_harness_log_bound"

_NAMESPACE_ALIASES: tuple[tuple[str, str], ...] = (
    ("saga_id", "saga_id"),
    ("saga", "saga_id"),
    ("step_id", "step_id"),
    ("step", "step_id"),
    ("epic_id", "epic_id"),
    ("epic", "epic_id"),
    ("batch_id", "batch_id"),
    ("batch", "batch_id"),
    ("dispatch_id", "dispatch_id"),
    ("dispatch", "dispatch_id"),
    ("ticket", "ticket"),
    ("correlation_id", "correlation_id"),
    ("operation_id", "correlation_id"),
)


def _install_null_handler() -> None:
    package_logger = logging.getLogger(_PACKAGE_LOGGER_NAME)
    if not any(
        isinstance(handler, logging.NullHandler) for handler in package_logger.handlers
    ):
        package_logger.addHandler(logging.NullHandler())


_install_null_handler()


def current_log_context() -> dict[str, str]:
    """Return a shallow copy of the currently bound enrichment fields."""
    return dict(_LOG_CONTEXT.get())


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
            current[key] = str(value)
    token = _LOG_CONTEXT.set(current)
    try:
        yield
    finally:
        _LOG_CONTEXT.reset(token)


def new_correlation_id(prefix: str = "cli") -> str:
    """Generate a compact correlation identifier for a command or request."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def extract_enrich_fields(*sources: object) -> dict[str, str]:
    """Safely extract non-empty ``LOGGING_ENRICH_FIELDS`` from dicts or namespaces without mutating."""
    extracted: dict[str, str] = {}
    for source in sources:
        if source is None:
            continue
        if isinstance(source, Mapping):
            for key in ENRICH_FIELDS:
                if key in extracted:
                    continue
                value = source.get(key)
                if value is not None and value != "":
                    extracted[key] = str(value)
            for attr_name, target_key in _NAMESPACE_ALIASES:
                if target_key in extracted:
                    continue
                value = source.get(attr_name)
                if value is not None and value != "":
                    extracted[target_key] = str(value)
            continue
        for attr_name, target_key in _NAMESPACE_ALIASES:
            if target_key in extracted:
                continue
            value = getattr(source, attr_name, None)
            if (
                isinstance(value, (str, int))
                and not isinstance(value, bool)
                and str(value)
            ):
                extracted[target_key] = str(value)
    return extracted


def log_guard_event(
    logger: logging.Logger,
    event: str,
    message: str,
    *args: object,
    level: int = logging.WARNING,
    source_context: str | None = None,
    **extra: object,
) -> None:
    """Emit a structured guard/check event enriched with ``current_log_context()``."""
    payload: dict[str, object] = dict(current_log_context())
    payload["event"] = event
    payload["source_context"] = source_context or logger.name
    for key, value in extra.items():
        if value is not None:
            payload[key] = value
    logger.log(level, message, *args, extra=payload)


def bind_cli_handler(
    handler: Callable[[argparse.Namespace], _R],
    *,
    command: str,
    subcommand: str | None = None,
) -> Callable[[argparse.Namespace], _R]:
    """Wrap a CLI subparser handler with structured log context and error logging."""
    if getattr(handler, _BOUND_ATTR, False):
        return handler

    cli_logger = logging.getLogger(_CLI_LOGGER_NAME)
    operation = " ".join(part for part in (command, subcommand) if part)

    @wraps(handler)
    def _wrapped(args: argparse.Namespace) -> _R:
        fields = extract_enrich_fields(args)
        current = current_log_context()
        if "correlation_id" not in fields and "correlation_id" not in current:
            fields["correlation_id"] = new_correlation_id("cli")
        with log_context(**fields):
            try:
                return handler(args)
            except HarnessError as exc:
                log_guard_event(
                    cli_logger,
                    "cli.handler_error",
                    "CLI command %s failed: %s",
                    operation or command,
                    exc.message,
                    level=logging.WARNING,
                    source_context=_CLI_LOGGER_NAME,
                    command=command,
                    subcommand=subcommand,
                )
                raise

    setattr(_wrapped, _BOUND_ATTR, True)
    return _wrapped
