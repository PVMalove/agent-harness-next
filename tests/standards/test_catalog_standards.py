"""Delivery and content contracts for the original standards."""

import json
import re
from pathlib import Path

import pytest

from harness.package_snapshot import PACKAGE, ROOT, package_files
from harness.standards.model import parse_h2_sections
from harness.standards.validate import load_and_validate_catalog

ORIGINAL = {
    f"{prefix}{n:02}"
    for prefix, count in zip("ACPS", (73, 18, 44, 58), strict=True)
    for n in range(1, count + 1)
}
# Original 193 standards per ADR 0052 / epic #1462 R5; P45-P57 stay excluded until a Python reference exists.
THEORY = {"A70", *(f"P{n}" for n in range(38, 45))}
REFERENCE = {
    "A52",
    *(f"A{n}" for n in range(54, 74)),
    *(f"S{n:02}" for n in range(1, 59)),
} - THEORY


def check_content(body: str) -> str:
    text = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    text = re.sub(r"^#+ .*", "", text, flags=re.M)
    text = " ".join(text.split())
    assert not re.search(
        r"\b(TODO|TBD|FIXME|placeholder|lorem ipsum)\b", text, re.I
    ), text
    assert len(re.findall(r"\w+", text)) >= 3, text
    return text


@pytest.mark.parametrize(
    "body", ["### Heading\n<!-- hidden -->", "...", "TODO add real example"]
)
def test_reject_empty_sections(body: str) -> None:
    with pytest.raises(AssertionError):
        check_content(body)


def test_catalog(tmp_path: Path) -> None:
    router = ".harness/skills/standards/SKILL.md"
    assert router not in package_files(["engineering-suite"])
    files = package_files(["standards-core", "standards-python", "standards-csharp"])
    assert router in files
    assert (
        files[".harness/standards.schema.json"]
        == (PACKAGE / "project/standards.schema.json").read_bytes()
    )
    for name, data in files.items():
        if name.startswith(".harness/standards/"):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    _, docs, report = load_and_validate_catalog(tmp_path)
    assert report.ok, report.errors[:2]
    ids = [doc.id for doc in docs]
    assert ORIGINAL <= set(ids)
    assert not set(ids).intersection(f"P{n}" for n in range(45, 58))
    seen = set()
    for doc in docs:
        if doc.id not in ORIGINAL:
            continue
        assert ids.count(doc.id) == 1
        assert doc.effective_line_count <= 120
        if doc.id in THEORY:
            assert doc.maturity == "theory-only"
        if doc.id in REFERENCE:
            assert doc.maturity == "reference"
        assert doc.evidence or doc.maturity == "theory-only", doc.id
        for item in doc.evidence:
            assert item.repo.strip() and item.path.strip() and item.kind.strip()
            if item.repo == "agent-harness-next" and item.kind == "code":
                assert (ROOT / item.path).is_file(), item.path
        sections = parse_h2_sections(doc.effective_markdown).sections
        template = "architect" if doc.id.startswith("A") else "developer"
        template_path = f".harness/standards/_templates/{template}-doc.md"
        required = parse_h2_sections(files[template_path].decode()).sections
        assert {s.heading for s in required} <= {s.heading for s in sections}, doc.id
        content = tuple(check_content(section.body) for section in sections)
        assert content and content not in seen, doc.id
        seen.add(content)


def test_schema_drift() -> None:
    from scripts.verify import check_standards_schema

    schema = json.loads((PACKAGE / "project/standards.schema.json").read_bytes())
    check_standards_schema(schema)
    schema["properties"]["architecture"]["enum"].pop()
    with pytest.raises(ValueError):
        check_standards_schema(schema)
