"""Целостность закреплённого upstream Unslop и сохранение CITATION.cff в снимках ресурсов."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from harness import resource_snapshots
from scripts.verification import vendor_pin

EXPECTED_COMMIT = "7b01aa91a3f0074dadc00d6d4b3d098ab12dcbfd"


def _copy_unslop_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    pin_dir = tmp_path / "third_party" / "unslop"
    adapter_pin = tmp_path / "harness" / "adapters" / "unslop_pin.json"
    pin_dir.mkdir(parents=True)
    adapter_pin.parent.mkdir(parents=True)
    for name in ("PIN.json", "UPSTREAM.lock", "LICENSE", "CITATION.cff"):
        (pin_dir / name).write_bytes((vendor_pin.UNSLOP_MANIFEST_DIR / name).read_bytes())
    adapter_pin.write_bytes((vendor_pin.UNSLOP_ADAPTER_PIN).read_bytes())
    monkeypatch.setattr(vendor_pin, "UNSLOP_MANIFEST_DIR", pin_dir)
    monkeypatch.setattr(vendor_pin, "UNSLOP_ADAPTER_PIN", adapter_pin)
    return pin_dir, adapter_pin


def test_real_unslop_pin_passes() -> None:
    vendor_pin.check_unslop_pin()
    pin = json.loads((vendor_pin.UNSLOP_MANIFEST_DIR / "PIN.json").read_text(encoding="utf-8"))
    assert pin["git"]["commit"] == EXPECTED_COMMIT
    assert pin["license"] == "CC-BY-4.0"


def test_unslop_pin_fails_on_adapter_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, adapter_pin = _copy_unslop_pin(tmp_path, monkeypatch)
    adapter_pin.write_text('{"drifted": true}\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="unslop_pin.json"):
        vendor_pin.check_unslop_pin()


def test_unslop_pin_fails_on_short_or_invalid_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_dir, adapter_pin = _copy_unslop_pin(tmp_path, monkeypatch)
    pin = json.loads((pin_dir / "PIN.json").read_text(encoding="utf-8"))
    pin["git"]["commit"] = "7b01aa9"
    payload = (json.dumps(pin, indent=2) + "\n").encode("utf-8")
    (pin_dir / "PIN.json").write_bytes(payload)
    adapter_pin.write_bytes(payload)
    with pytest.raises(SystemExit, match="commit"):
        vendor_pin.check_unslop_pin()


@pytest.mark.parametrize("filename", ["LICENSE", "CITATION.cff"])
def test_unslop_pin_fails_on_tampered_license_or_citation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str
) -> None:
    pin_dir, _ = _copy_unslop_pin(tmp_path, monkeypatch)
    (pin_dir / filename).write_text("tampered\n", encoding="utf-8")
    with pytest.raises(SystemExit, match=filename):
        vendor_pin.check_unslop_pin()


def test_unslop_pin_fails_on_empty_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_dir, adapter_pin = _copy_unslop_pin(tmp_path, monkeypatch)
    pin = json.loads((pin_dir / "PIN.json").read_text(encoding="utf-8"))
    pin["attribution"]["author"] = "   "
    payload = (json.dumps(pin, indent=2) + "\n").encode("utf-8")
    (pin_dir / "PIN.json").write_bytes(payload)
    adapter_pin.write_bytes(payload)
    with pytest.raises(SystemExit, match="attribution"):
        vendor_pin.check_unslop_pin()


def test_unslop_pin_fails_on_missing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_dir, _ = _copy_unslop_pin(tmp_path, monkeypatch)
    (pin_dir / "UPSTREAM.lock").unlink()
    with pytest.raises(SystemExit, match="UPSTREAM.lock"):
        vendor_pin.check_unslop_pin()


def test_resource_snapshot_preserves_citation_cff(tmp_path: Path) -> None:
    upstream = tmp_path / "upstream"
    skill_dir = upstream / "skills" / "unslop"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: unslop\ndescription: Read-only UI craft review\n---\n# Unslop\n",
        encoding="utf-8",
    )
    (upstream / "LICENSE").write_text("CC-BY-4.0\n", encoding="utf-8")
    citation = "cff-version: 1.2.0\ntitle: unslop\n"
    (upstream / "CITATION.cff").write_text(citation, encoding="utf-8")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=upstream, text=True).strip()

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    commit = git("rev-parse", "HEAD")

    main = tmp_path / "main"
    main.mkdir()
    resource = resource_snapshots._git_resource(
        main,
        "unslop",
        "skill",
        {"type": "git", "url": upstream.as_uri(), "commit": commit, "path": "skills/unslop"},
    )
    assert "licenses/unslop/LICENSE" in resource.licenses
    assert "licenses/unslop/CITATION.cff" in resource.licenses
    assert resource.licenses["licenses/unslop/CITATION.cff"].data == citation.encode("utf-8")
    assert (
        hashlib.sha256(resource.licenses["licenses/unslop/CITATION.cff"].data).hexdigest()
        == hashlib.sha256(citation.encode("utf-8")).hexdigest()
    )
