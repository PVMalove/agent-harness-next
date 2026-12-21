"""Stdlib document model, YAML frontmatter parser, and H2 section parser (ADR 0052)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .config import (
    KNOWN_LANGUAGES,
    KNOWN_SCALE_PROFILES,
    StandardsConfig,
    allowed_technologies,
    default_config,
)

KNOWN_AUDIENCES: tuple[str, ...] = (
    "architect",
    "developer",
    "code-review",
    "test-author",
    "qa",
)
KNOWN_TIERS: tuple[str, ...] = KNOWN_SCALE_PROFILES
TIER_ORDER: dict[str, int] = {"core": 0, "production": 1, "highload": 2}
KNOWN_MATURITIES: tuple[str, ...] = ("reference", "example", "theory-only")
KNOWN_EVIDENCE_KINDS: tuple[str, ...] = ("code", "test", "adr", "config", "spec", "doc")
KNOWN_OVERRIDE_MODES: tuple[str, ...] = ("replace", "extend")
ALLOWED_EXTEND_SECTIONS: tuple[str, ...] = (
    "Additional Rules",
    "Exceptions",
    "Project Examples",
    "Project Anti-Patterns",
)
KNOWN_SUPPLIED_CATEGORIES: tuple[str, ...] = (
    "architecture",
    "common",
    "python",
    "csharp",
)
LANGUAGE_SPECIFIC_CATEGORIES: dict[str, str] = {
    "python": "python",
    "csharp": "csharp",
}
LOCAL_CATEGORY = "local"
TEMPLATES_CATEGORY = "_templates"
INDEX_FILENAME = "INDEX.md"
VALID_CATALOG_CATEGORIES = frozenset((*KNOWN_SUPPLIED_CATEGORIES, LOCAL_CATEGORY))

BASE_MAX_LINES = 120
EXTEND_COMBINED_MAX_LINES = 180
LOCAL_PRIORITY_MARKER = "<!-- harness-standard-priority: local-override -->"

STANDARD_ID_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_-]*"
_STANDARD_ID_RE = re.compile(STANDARD_ID_PATTERN)
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_INT_RE = re.compile(r"-?(?:0|[1-9][0-9]*)")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_-]+):(?:\s+(.*))?$")
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_H1_RE = re.compile(r"^#[ \t]+(.+?)[ \t]*#*$")
_H2_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*#*$")
ADR_REF_RE = re.compile(r"(?:(?i:\bADR[-\s]?[0-9]{4}\b)|docs/adr/[0-9]{4}[^\s)]*\.md)")

_FRONTMATTER_KEYS = frozenset(
    {
        "id",
        "title",
        "audience",
        "languages",
        "technologies",
        "tier",
        "maturity",
        "evidence",
        "implements",
        "related",
        "overrides",
    }
)
_OVERRIDE_KEYS = frozenset({"id", "mode", "base_sha256"})
_EVIDENCE_KEYS = frozenset({"repo", "path", "kind"})
_UNSUPPORTED_BLOCK_SCALARS = frozenset({"|", ">", "|-", ">-", "|+", ">+"})

type YamlScalar = str | int | bool | None
type YamlMapping = dict[str, YamlValue]
type YamlValue = YamlScalar | list[YamlValue] | YamlMapping

Severity = Literal["error", "warning"]
SourceKind = Literal["first-party", "local", "local-replace", "local-extend"]


class FrontmatterParseError(ValueError):
    """Raised when YAML frontmatter violates the supported strict grammar."""


@dataclass(frozen=True)
class EvidenceRef:
    """Single provenance evidence reference in standard frontmatter."""

    repo: str
    path: str
    kind: str


@dataclass(frozen=True)
class OverrideSpec:
    """Local overlay declaration (`replace` or `extend`) targeting a base standard."""

    id: str
    mode: str
    base_sha256: str


@dataclass(frozen=True)
class MarkdownSection:
    """One H2 section extracted from a standard document body."""

    heading: str
    body: str
    line_number: int


@dataclass(frozen=True)
class ParsedH2Document:
    """Result of scanning a markdown body for H2 sections outside fenced blocks."""

    sections: tuple[MarkdownSection, ...]
    stray_lines: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class ValidationIssue:
    """Single structured error or warning emitted during standards validation."""

    severity: Severity
    code: str
    message: str
    path: str | None = None
    standard_id: str | None = None
    hint: str | None = None


@dataclass(frozen=True)
class ValidationReport:
    """Deterministic collection of validation errors and warnings."""

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        """Return only error-severity issues."""
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        """Return only warning-severity issues."""
        return tuple(issue for issue in self.issues if issue.severity == "warning")

    @property
    def ok(self) -> bool:
        """Return True when no error-severity issues are present."""
        return not any(issue.severity == "error" for issue in self.issues)


@dataclass(frozen=True)
class StandardDocument:
    """Parsed standard markdown file with normalized metadata and raw byte digest."""

    id: str
    title: str
    audience: tuple[str, ...]
    languages: tuple[str, ...]
    technologies: tuple[str, ...]
    tier: str
    maturity: str
    evidence: tuple[EvidenceRef, ...]
    implements: tuple[str, ...]
    related: tuple[str, ...]
    overrides: OverrideSpec | None
    path: Path
    rel_path: str
    category: str
    is_local: bool
    raw_bytes: bytes
    raw_text: str
    sha256: str
    line_count: int
    body: str
    body_line_count: int
    explicit_fields: frozenset[str]


@dataclass(frozen=True)
class ResolvedStandard:
    """Effective standard after applying any local `replace` or `extend` overlay."""

    id: str
    title: str
    audience: tuple[str, ...]
    languages: tuple[str, ...]
    technologies: tuple[str, ...]
    tier: str
    maturity: str
    evidence: tuple[EvidenceRef, ...]
    implements: tuple[str, ...]
    related: tuple[str, ...]
    source_kind: SourceKind
    base_document: StandardDocument | None
    local_document: StandardDocument | None
    stale: bool
    effective_markdown: str
    effective_sha256: str
    effective_line_count: int
    warnings: tuple[ValidationIssue, ...] = ()


def sort_issues(issues: list[ValidationIssue]) -> tuple[ValidationIssue, ...]:
    """Return issues in a deterministic canonical order."""
    return tuple(
        sorted(
            issues,
            key=lambda item: (
                0 if item.severity == "error" else 1,
                item.path or "",
                item.code,
                item.standard_id or "",
                item.message,
            ),
        )
    )


def _strip_inline_comment(text: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if in_double:
            if char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if char == "'":
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char == "#" and (index == 0 or text[index - 1].isspace()):
            return text[:index].rstrip()
    return text.rstrip()


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    depth_square = 0
    depth_curly = 0
    for char in text:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if in_double:
            current.append(char)
            if char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            current.append(char)
            if char == "'":
                in_single = False
            continue
        if char == '"':
            in_double = True
            current.append(char)
        elif char == "'":
            in_single = True
            current.append(char)
        elif char == "[":
            depth_square += 1
            current.append(char)
        elif char == "]":
            depth_square -= 1
            if depth_square < 0:
                raise FrontmatterParseError("unbalanced ']' in inline YAML")
            current.append(char)
        elif char == "{":
            depth_curly += 1
            current.append(char)
        elif char == "}":
            depth_curly -= 1
            if depth_curly < 0:
                raise FrontmatterParseError("unbalanced '}' in inline YAML")
            current.append(char)
        elif char == delimiter and depth_square == 0 and depth_curly == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if in_single or in_double or depth_square != 0 or depth_curly != 0:
        raise FrontmatterParseError("unterminated quote or bracket in inline YAML")
    tail = "".join(current).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _parse_scalar(raw: str) -> YamlScalar:
    cleaned = _strip_inline_comment(raw).strip()
    if not cleaned:
        return None
    if cleaned in _UNSUPPORTED_BLOCK_SCALARS:
        raise FrontmatterParseError(f"unsupported YAML block scalar {cleaned!r}")
    if cleaned[0] in {"&", "*", "!"}:
        raise FrontmatterParseError(f"unsupported YAML construct {cleaned!r}")
    if cleaned.startswith('"'):
        if len(cleaned) < 2 or not cleaned.endswith('"'):
            raise FrontmatterParseError("unterminated double-quoted string")
        try:
            decoded = json.loads(cleaned)
        except ValueError as exc:
            raise FrontmatterParseError(f"invalid double-quoted string: {exc}") from exc
        if not isinstance(decoded, str):
            raise FrontmatterParseError("invalid double-quoted scalar")
        return decoded
    if cleaned.startswith("'"):
        if len(cleaned) < 2 or not cleaned.endswith("'"):
            raise FrontmatterParseError("unterminated single-quoted string")
        inner = cleaned[1:-1]
        if "'" in inner.replace("''", ""):
            raise FrontmatterParseError("unescaped single quote inside scalar")
        return inner.replace("''", "'")
    lowered = cleaned.lower()
    if lowered in {"null", "~"}:
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_RE.fullmatch(cleaned):
        return int(cleaned)
    return cleaned


def _parse_inline_mapping(raw: str) -> YamlMapping:
    cleaned = _strip_inline_comment(raw).strip()
    if not (cleaned.startswith("{") and cleaned.endswith("}")):
        raise FrontmatterParseError("unterminated inline YAML mapping")
    inner = cleaned[1:-1].strip()
    if not inner:
        return {}
    result: YamlMapping = {}
    for entry in _split_top_level(inner, ","):
        if not entry:
            raise FrontmatterParseError("empty entry in inline YAML mapping")
        match = _KEY_LINE_RE.match(entry)
        if not match:
            raise FrontmatterParseError(f"invalid inline mapping entry: {entry!r}")
        key, val_raw = match.groups()
        if key in result:
            raise FrontmatterParseError(f"duplicate frontmatter key: {key!r}")
        result[key] = _parse_inline_value(val_raw or "")
    return result


def _parse_inline_list(raw: str) -> list[YamlValue]:
    cleaned = _strip_inline_comment(raw).strip()
    if not (cleaned.startswith("[") and cleaned.endswith("]")):
        raise FrontmatterParseError("unterminated inline YAML list")
    inner = cleaned[1:-1].strip()
    if not inner:
        return []
    items: list[YamlValue] = []
    for entry in _split_top_level(inner, ","):
        if not entry:
            raise FrontmatterParseError("empty item in inline YAML list")
        items.append(_parse_inline_value(entry))
    return items


def _parse_inline_value(raw: str) -> YamlValue:
    cleaned = _strip_inline_comment(raw).strip()
    if cleaned.startswith("["):
        return _parse_inline_list(cleaned)
    if cleaned.startswith("{"):
        return _parse_inline_mapping(cleaned)
    return _parse_scalar(cleaned)


def _line_indent(line: str) -> int:
    count = 0
    for char in line:
        if char == " ":
            count += 1
        elif char == "\t":
            raise FrontmatterParseError("tab indentation is not allowed in frontmatter")
        else:
            break
    return count


def _next_significant_index(lines: list[str], start: int) -> int | None:
    index = start
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped and not stripped.startswith("#"):
            return index
        index += 1
    return None


def _parse_block_mapping(
    lines: list[str], start: int, expected_indent: int, *, allow_nested: bool
) -> tuple[YamlMapping, int]:
    mapping: YamlMapping = {}
    index = start
    while index < len(lines):
        raw_line = lines[index]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        indent = _line_indent(raw_line)
        if indent < expected_indent:
            break
        if indent > expected_indent:
            raise FrontmatterParseError(
                f"unexpected indentation at frontmatter line {index + 2}"
            )
        match = _KEY_LINE_RE.match(stripped)
        if not match:
            raise FrontmatterParseError(
                f"expected 'key: value' at frontmatter line {index + 2}"
            )
        key, inline_raw = match.groups()
        if key in mapping:
            raise FrontmatterParseError(f"duplicate frontmatter key: {key!r}")
        if inline_raw is not None and _strip_inline_comment(inline_raw).strip():
            mapping[key] = _parse_inline_value(inline_raw)
            index += 1
            continue
        next_idx = _next_significant_index(lines, index + 1)
        if next_idx is None:
            mapping[key] = None
            index += 1
            continue
        next_indent = _line_indent(lines[next_idx])
        if next_indent <= expected_indent:
            mapping[key] = None
            index += 1
            continue
        if not allow_nested:
            raise FrontmatterParseError(
                f"nested block under {key!r} exceeds supported frontmatter depth"
            )
        next_stripped = lines[next_idx].strip()
        if next_stripped == "-" or next_stripped.startswith("- "):
            items, index = _parse_block_list(lines, next_idx, next_indent)
            mapping[key] = items
        else:
            nested, index = _parse_block_mapping(
                lines, next_idx, next_indent, allow_nested=False
            )
            mapping[key] = nested
    return mapping, index


def _parse_block_list(
    lines: list[str], start: int, list_indent: int
) -> tuple[list[YamlValue], int]:
    items: list[YamlValue] = []
    index = start
    while index < len(lines):
        raw_line = lines[index]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        indent = _line_indent(raw_line)
        if indent < list_indent:
            break
        if indent > list_indent:
            raise FrontmatterParseError(
                f"unexpected indentation inside list at frontmatter line {index + 2}"
            )
        if not (stripped == "-" or stripped.startswith("- ")):
            break
        after_dash = stripped[1:].strip() if len(stripped) > 1 else ""
        if not after_dash:
            next_idx = _next_significant_index(lines, index + 1)
            if next_idx is None or _line_indent(lines[next_idx]) <= list_indent:
                items.append(None)
                index += 1
                continue
            item_indent = _line_indent(lines[next_idx])
            item_map, index = _parse_block_mapping(
                lines, next_idx, item_indent, allow_nested=False
            )
            items.append(item_map)
            continue
        if after_dash.startswith("{"):
            items.append(_parse_inline_mapping(after_dash))
            index += 1
            continue
        kv_match = _KEY_LINE_RE.match(after_dash)
        if kv_match:
            first_key, first_val_raw = kv_match.groups()
            item_map = {}
            if (
                first_val_raw is None
                or not _strip_inline_comment(first_val_raw).strip()
            ):
                item_map[first_key] = None
            else:
                item_map[first_key] = _parse_inline_value(first_val_raw)
            index += 1
            next_idx = _next_significant_index(lines, index)
            if next_idx is not None and _line_indent(lines[next_idx]) > list_indent:
                sibling_indent = _line_indent(lines[next_idx])
                siblings, index = _parse_block_mapping(
                    lines, next_idx, sibling_indent, allow_nested=False
                )
                for sib_key, sib_val in siblings.items():
                    if sib_key in item_map:
                        raise FrontmatterParseError(
                            f"duplicate key {sib_key!r} in frontmatter list entry"
                        )
                    item_map[sib_key] = sib_val
            items.append(item_map)
            continue
        items.append(_parse_inline_value(after_dash))
        index += 1
    return items, index


def parse_frontmatter(raw_text: str) -> tuple[YamlMapping, str, int]:
    """Split YAML frontmatter from markdown body and return `(mapping, body, body_line_count)`."""
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise FrontmatterParseError("missing opening '---' YAML frontmatter delimiter")
    closing_index: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_index = idx
            break
    if closing_index is None:
        raise FrontmatterParseError(
            "unterminated YAML frontmatter (missing closing '---')"
        )
    fm_lines = lines[1:closing_index]
    body_lines = lines[closing_index + 1 :]
    mapping, consumed = _parse_block_mapping(fm_lines, 0, 0, allow_nested=True)
    if consumed < len(fm_lines):
        raise FrontmatterParseError(
            f"unparsed content at frontmatter line {consumed + 2}"
        )
    body_text = "\n".join(body_lines)
    if body_lines and raw_text.endswith("\n"):
        body_text += "\n"
    return mapping, body_text, len(body_lines)


def parse_h2_sections(body: str) -> ParsedH2Document:
    """Extract H2 sections and pre-section/stray lines while ignoring fenced code blocks."""
    lines = body.splitlines()
    sections: list[MarkdownSection] = []
    stray_lines: list[tuple[int, str]] = []

    fence_char: str | None = None
    fence_len = 0
    seen_h1 = False
    current_heading: str | None = None
    current_line_number = 0
    current_lines: list[str] = []

    for line_no, line in enumerate(lines, start=1):
        if fence_char is not None:
            stripped = line.strip()
            if (
                len(line) - len(line.lstrip(" ")) <= 3
                and len(stripped) >= fence_len
                and set(stripped) == {fence_char}
            ):
                fence_char = None
                fence_len = 0
            if current_heading is not None:
                current_lines.append(line)
            else:
                stray_lines.append((line_no, line))
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            marker, info = fence_match.groups()
            if marker[0] == "~" or "`" not in info:
                fence_char = marker[0]
                fence_len = len(marker)
                if current_heading is not None:
                    current_lines.append(line)
                else:
                    stray_lines.append((line_no, line))
                continue

        h2_match = _H2_RE.match(line)
        if h2_match:
            if current_heading is not None:
                sections.append(
                    MarkdownSection(
                        heading=current_heading,
                        body="\n".join(current_lines),
                        line_number=current_line_number,
                    )
                )
            current_heading = h2_match.group(1).strip()
            current_line_number = line_no
            current_lines = []
            continue

        h1_match = _H1_RE.match(line)
        if h1_match:
            if current_heading is None and not seen_h1:
                seen_h1 = True
                continue
            stray_lines.append((line_no, line))
            continue

        if current_heading is not None:
            current_lines.append(line)
        elif line.strip():
            stray_lines.append((line_no, line))

    if current_heading is not None:
        sections.append(
            MarkdownSection(
                heading=current_heading,
                body="\n".join(current_lines),
                line_number=current_line_number,
            )
        )

    return ParsedH2Document(sections=tuple(sections), stray_lines=tuple(stray_lines))


def _is_valid_relative_posix_path(value: str) -> bool:
    if not value or value.startswith("/") or "\\" in value:
        return False
    if _DRIVE_PREFIX_RE.match(value):
        return False
    parts = value.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _extract_unique_string_list(
    raw: YamlValue,
    *,
    field_name: str,
    rel_path: str,
    standard_id: str | None,
    code: str,
    issues: list[ValidationIssue],
    allow_empty: bool = True,
    empty_code: str | None = None,
) -> tuple[str, ...]:
    if not isinstance(raw, list):
        issues.append(
            ValidationIssue(
                severity="error",
                code=code,
                path=rel_path,
                standard_id=standard_id,
                message=f"frontmatter {field_name!r} must be a list of strings",
            )
        )
        return ()
    if not raw and not allow_empty:
        issues.append(
            ValidationIssue(
                severity="error",
                code=empty_code or code,
                path=rel_path,
                standard_id=standard_id,
                message=f"frontmatter {field_name!r} must not be empty",
            )
        )
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, str) or not item.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code=code,
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"frontmatter {field_name}[{index}] must be a non-empty string",
                )
            )
            continue
        if item in seen:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code=code,
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"frontmatter {field_name!r} contains duplicate value {item!r}",
                )
            )
            continue
        seen.add(item)
        result.append(item)
    return tuple(result)


def _parse_overrides(
    raw: YamlValue,
    *,
    rel_path: str,
    standard_id: str | None,
    issues: list[ValidationIssue],
) -> OverrideSpec | None:
    if not isinstance(raw, dict):
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_override",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'overrides' must be a mapping with id, mode, base_sha256",
            )
        )
        return None
    extra = sorted(set(raw) - _OVERRIDE_KEYS)
    missing = sorted(_OVERRIDE_KEYS - set(raw))
    if extra:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_override",
                path=rel_path,
                standard_id=standard_id,
                message=f"frontmatter 'overrides' has unknown key(s): {', '.join(extra)}",
            )
        )
    if missing:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_override",
                path=rel_path,
                standard_id=standard_id,
                message=f"frontmatter 'overrides' is missing key(s): {', '.join(missing)}",
            )
        )
        return None

    target_id = raw.get("id")
    mode = raw.get("mode")
    base_sha256 = raw.get("base_sha256")
    valid = True
    if not isinstance(target_id, str) or _STANDARD_ID_RE.fullmatch(target_id) is None:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_override",
                path=rel_path,
                standard_id=standard_id,
                message="overrides.id must match standard identifier syntax",
            )
        )
        valid = False
    if not isinstance(mode, str) or mode not in KNOWN_OVERRIDE_MODES:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_override",
                path=rel_path,
                standard_id=standard_id,
                message=(
                    "overrides.mode must be one of: " + ", ".join(KNOWN_OVERRIDE_MODES)
                ),
            )
        )
        valid = False
    if (
        not isinstance(base_sha256, str)
        or _SHA256_HEX_RE.fullmatch(base_sha256) is None
    ):
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_override",
                path=rel_path,
                standard_id=standard_id,
                message="overrides.base_sha256 must be a 64-character lowercase SHA-256 hex digest",
            )
        )
        valid = False
    if (
        not valid
        or not isinstance(target_id, str)
        or not isinstance(mode, str)
        or not isinstance(base_sha256, str)
    ):
        return None
    return OverrideSpec(id=target_id, mode=mode, base_sha256=base_sha256)


def _parse_evidence(
    raw: YamlValue,
    *,
    rel_path: str,
    standard_id: str | None,
    issues: list[ValidationIssue],
) -> tuple[EvidenceRef, ...]:
    if not isinstance(raw, list):
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_evidence",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'evidence' must be a list of {repo, path, kind} entries",
            )
        )
        return ()
    entries: list[EvidenceRef] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_evidence",
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"evidence[{index}] must be a mapping with repo, path, kind",
                )
            )
            continue
        extra = sorted(set(item) - _EVIDENCE_KEYS)
        missing = sorted(_EVIDENCE_KEYS - set(item))
        if extra or missing:
            parts: list[str] = []
            if missing:
                parts.append(f"missing {', '.join(missing)}")
            if extra:
                parts.append(f"unknown {', '.join(extra)}")
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_evidence",
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"evidence[{index}] schema error: {'; '.join(parts)}",
                )
            )
            continue
        repo = item["repo"]
        ev_path = item["path"]
        kind = item["kind"]
        ok = True
        if not isinstance(repo, str) or not repo.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_evidence",
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"evidence[{index}].repo must be a non-empty string",
                )
            )
            ok = False
        if not isinstance(ev_path, str) or not _is_valid_relative_posix_path(ev_path):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_evidence",
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"evidence[{index}].path must be a relative POSIX path without '..'",
                )
            )
            ok = False
        if not isinstance(kind, str) or kind not in KNOWN_EVIDENCE_KINDS:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_evidence",
                    path=rel_path,
                    standard_id=standard_id,
                    message=(
                        f"evidence[{index}].kind must be one of: "
                        + ", ".join(KNOWN_EVIDENCE_KINDS)
                    ),
                )
            )
            ok = False
        if (
            ok
            and isinstance(repo, str)
            and isinstance(ev_path, str)
            and isinstance(kind, str)
        ):
            entries.append(EvidenceRef(repo=repo, path=ev_path, kind=kind))
    return tuple(entries)


def infer_rel_path_and_category(
    path: Path, standards_root: Path | None
) -> tuple[str, str]:
    """Compute the POSIX relative path and top-level category directory for a file."""
    if standards_root is not None:
        try:
            rel = path.resolve().relative_to(standards_root.resolve())
            rel_posix = rel.as_posix()
            category = rel.parts[0] if len(rel.parts) >= 2 else ""
            return rel_posix, category
        except ValueError:
            pass
    parent_name = path.parent.name
    if parent_name in (*KNOWN_SUPPLIED_CATEGORIES, LOCAL_CATEGORY, TEMPLATES_CATEGORY):
        return f"{parent_name}/{path.name}", parent_name
    return path.name, ""


def parse_document_text(
    raw_bytes: bytes,
    *,
    path: Path,
    rel_path: str,
    category: str,
    config: StandardsConfig | None = None,
) -> tuple[StandardDocument | None, list[ValidationIssue]]:
    """Parse and validate frontmatter metadata for one standard document."""
    effective_config = config or default_config()
    issues: list[ValidationIssue] = []

    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                message=f"file is not valid UTF-8: {exc}",
            )
        )
        return None, issues

    try:
        mapping, body, body_line_count = parse_frontmatter(raw_text)
    except FrontmatterParseError as exc:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                message=str(exc),
            )
        )
        return None, issues

    extra_keys = sorted(set(mapping) - _FRONTMATTER_KEYS)
    if extra_keys:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                message=f"unknown frontmatter key(s): {', '.join(extra_keys)}",
            )
        )

    raw_id = mapping.get("id")
    standard_id: str | None = None
    if not isinstance(raw_id, str) or _STANDARD_ID_RE.fullmatch(raw_id) is None:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                message="frontmatter 'id' is required and must match [A-Za-z0-9][A-Za-z0-9_-]*",
            )
        )
    else:
        standard_id = raw_id

    overrides: OverrideSpec | None = None
    if "overrides" in mapping:
        overrides = _parse_overrides(
            mapping["overrides"],
            rel_path=rel_path,
            standard_id=standard_id,
            issues=issues,
        )

    is_extend = overrides is not None and overrides.mode == "extend"

    title = ""
    if "title" in mapping:
        raw_title = mapping["title"]
        if not isinstance(raw_title, str) or not raw_title.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_frontmatter",
                    path=rel_path,
                    standard_id=standard_id,
                    message="frontmatter 'title' must be a non-empty string",
                )
            )
        else:
            title = raw_title.strip()
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'title' is required",
            )
        )

    audience: tuple[str, ...] = ()
    if "audience" in mapping:
        parsed_audience = _extract_unique_string_list(
            mapping["audience"],
            field_name="audience",
            rel_path=rel_path,
            standard_id=standard_id,
            code="invalid_audience",
            issues=issues,
            allow_empty=False,
        )
        valid_audience: list[str] = []
        for role in parsed_audience:
            if role not in KNOWN_AUDIENCES:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_audience",
                        path=rel_path,
                        standard_id=standard_id,
                        message=(
                            f"audience {role!r} is not allowed; expected one of: "
                            + ", ".join(KNOWN_AUDIENCES)
                        ),
                    )
                )
            else:
                valid_audience.append(role)
        audience = tuple(valid_audience)
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_audience",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'audience' is required",
            )
        )

    languages: tuple[str, ...] = ()
    if "languages" in mapping:
        parsed_langs = _extract_unique_string_list(
            mapping["languages"],
            field_name="languages",
            rel_path=rel_path,
            standard_id=standard_id,
            code="invalid_language",
            empty_code="missing_language",
            issues=issues,
            allow_empty=False,
        )
        valid_langs: list[str] = []
        for lang in parsed_langs:
            if lang not in KNOWN_LANGUAGES:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_language",
                        path=rel_path,
                        standard_id=standard_id,
                        message=(
                            f"language {lang!r} is not allowed; expected one of: "
                            + ", ".join(KNOWN_LANGUAGES)
                        ),
                    )
                )
            else:
                valid_langs.append(lang)
        languages = tuple(valid_langs)
        expected_dir_lang = LANGUAGE_SPECIFIC_CATEGORIES.get(category)
        if expected_dir_lang is not None and parsed_langs:
            if "any" in languages:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_language",
                        path=rel_path,
                        standard_id=standard_id,
                        message=(
                            f"language-specific category '{category}/' must not use 'any'"
                        ),
                    )
                )
            if expected_dir_lang not in languages:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_language",
                        path=rel_path,
                        standard_id=standard_id,
                        message=(
                            f"document under '{category}/' must declare language "
                            f"{expected_dir_lang!r}"
                        ),
                    )
                )
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="missing_language",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'languages' is required",
            )
        )

    technologies: tuple[str, ...] = ()
    allowed_techs = allowed_technologies(effective_config)
    if "technologies" in mapping:
        parsed_techs = _extract_unique_string_list(
            mapping["technologies"],
            field_name="technologies",
            rel_path=rel_path,
            standard_id=standard_id,
            code="unknown_technology",
            issues=issues,
            allow_empty=True,
        )
        valid_techs: list[str] = []
        for tech in parsed_techs:
            if tech not in allowed_techs:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="unknown_technology",
                        path=rel_path,
                        standard_id=standard_id,
                        message=(
                            f"technology {tech!r} is not in built-in catalog or "
                            "custom_technologies"
                        ),
                    )
                )
            else:
                valid_techs.append(tech)
        technologies = tuple(valid_techs)
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'technologies' is required (use [] when none)",
            )
        )

    tier = ""
    if "tier" in mapping:
        raw_tier = mapping["tier"]
        if not isinstance(raw_tier, str) or raw_tier not in KNOWN_TIERS:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_tier",
                    path=rel_path,
                    standard_id=standard_id,
                    message=f"tier {raw_tier!r} must be one of: {', '.join(KNOWN_TIERS)}",
                )
            )
        else:
            tier = raw_tier
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_tier",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'tier' is required",
            )
        )

    maturity = ""
    if "maturity" in mapping:
        raw_maturity = mapping["maturity"]
        if not isinstance(raw_maturity, str) or raw_maturity not in KNOWN_MATURITIES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_maturity",
                    path=rel_path,
                    standard_id=standard_id,
                    message=(
                        f"maturity {raw_maturity!r} must be one of: "
                        + ", ".join(KNOWN_MATURITIES)
                    ),
                )
            )
        else:
            maturity = raw_maturity
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_maturity",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'maturity' is required",
            )
        )

    evidence: tuple[EvidenceRef, ...] = ()
    if "evidence" in mapping:
        evidence = _parse_evidence(
            mapping["evidence"],
            rel_path=rel_path,
            standard_id=standard_id,
            issues=issues,
        )
    elif not is_extend:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_evidence",
                path=rel_path,
                standard_id=standard_id,
                message="frontmatter 'evidence' is required (use [] for theory-only)",
            )
        )

    if (
        maturity in {"reference", "example"}
        and (not is_extend or "evidence" in mapping)
        and not evidence
    ):
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_evidence",
                path=rel_path,
                standard_id=standard_id,
                message=(
                    f"maturity {maturity!r} requires at least one valid evidence entry"
                ),
            )
        )

    implements: tuple[str, ...] = ()
    if "implements" in mapping:
        raw_impl = _extract_unique_string_list(
            mapping["implements"],
            field_name="implements",
            rel_path=rel_path,
            standard_id=standard_id,
            code="invalid_frontmatter",
            issues=issues,
            allow_empty=True,
        )
        valid_impl: list[str] = []
        for ref in raw_impl:
            if _STANDARD_ID_RE.fullmatch(ref) is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_frontmatter",
                        path=rel_path,
                        standard_id=standard_id,
                        message=f"implements entry {ref!r} is not a valid standard id",
                    )
                )
            else:
                valid_impl.append(ref)
        implements = tuple(valid_impl)

    related: tuple[str, ...] = ()
    if "related" in mapping:
        raw_rel = _extract_unique_string_list(
            mapping["related"],
            field_name="related",
            rel_path=rel_path,
            standard_id=standard_id,
            code="invalid_frontmatter",
            issues=issues,
            allow_empty=True,
        )
        valid_rel: list[str] = []
        for ref in raw_rel:
            if _STANDARD_ID_RE.fullmatch(ref) is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_frontmatter",
                        path=rel_path,
                        standard_id=standard_id,
                        message=f"related entry {ref!r} is not a valid standard id",
                    )
                )
            else:
                valid_rel.append(ref)
        related = tuple(valid_rel)

    if standard_id is None:
        return None, issues

    doc = StandardDocument(
        id=standard_id,
        title=title,
        audience=audience,
        languages=languages,
        technologies=technologies,
        tier=tier,
        maturity=maturity,
        evidence=evidence,
        implements=implements,
        related=related,
        overrides=overrides,
        path=path,
        rel_path=rel_path,
        category=category,
        is_local=(category == LOCAL_CATEGORY),
        raw_bytes=raw_bytes,
        raw_text=raw_text,
        # CRLF and LF checkouts of one document share its digest, so `base_sha256` holds on Windows.
        sha256=hashlib.sha256(raw_bytes.replace(b"\r\n", b"\n")).hexdigest(),
        line_count=len(raw_text.splitlines()),
        body=body,
        body_line_count=body_line_count,
        explicit_fields=frozenset(mapping.keys()),
    )
    return doc, issues


def parse_document_file(
    path: Path,
    *,
    standards_root: Path | None = None,
    config: StandardsConfig | None = None,
) -> tuple[StandardDocument | None, list[ValidationIssue]]:
    """Read and parse a single standard markdown file from disk."""
    rel_path, category = infer_rel_path_and_category(path, standards_root)
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        return None, [
            ValidationIssue(
                severity="error",
                code="invalid_frontmatter",
                path=rel_path,
                message=f"cannot read standard file: {exc}",
            )
        ]
    return parse_document_text(
        raw_bytes,
        path=path,
        rel_path=rel_path,
        category=category,
        config=config,
    )


def discover_standard_files(
    standards_root: Path,
) -> tuple[list[Path], list[ValidationIssue]]:
    """Discover markdown standard files under `standards_root` and flag orphan files."""
    if not standards_root.exists():
        return [], []
    if not standards_root.is_dir():
        return [], [
            ValidationIssue(
                severity="error",
                code="orphan_file",
                path=standards_root.as_posix(),
                message="standards root must be a directory",
            )
        ]
    discovered: list[Path] = []
    issues: list[ValidationIssue] = []
    root_resolved = standards_root.resolve()
    md_files = sorted(
        (path for path in root_resolved.rglob("*.md") if path.is_file()),
        key=lambda item: item.relative_to(root_resolved).as_posix(),
    )
    for path in md_files:
        rel = path.relative_to(root_resolved)
        rel_posix = rel.as_posix()
        if rel_posix == INDEX_FILENAME:
            continue
        if len(rel.parts) >= 2 and rel.parts[0] == TEMPLATES_CATEGORY:
            continue
        if len(rel.parts) >= 2 and rel.parts[0] in VALID_CATALOG_CATEGORIES:
            discovered.append(path)
            continue
        issues.append(
            ValidationIssue(
                severity="error",
                code="orphan_file",
                path=rel_posix,
                message=(
                    "standard markdown file must live under architecture/, common/, "
                    "python/, csharp/, or local/"
                ),
            )
        )
    return discovered, issues
