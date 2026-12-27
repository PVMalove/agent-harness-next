"""Целостность закреплённого snapshot вендорных скиллов mattpocock."""

from __future__ import annotations

import hashlib
import json
import re
import sys

from scripts.verification.paths import CAPABILITIES, ROOT

VENDOR_MANIFEST_DIR = ROOT / "third_party" / "mattpocock-skills"
VENDOR_SNAPSHOT = ROOT / "skills" / "vendor" / "mattpocock"
MWG_MANIFEST_DIR = ROOT / "third_party" / "modern-web-guidance"
MWG_ADAPTER_PIN = ROOT / "harness" / "adapters" / "modern_web_guidance_pin.json"
UNSLOP_MANIFEST_DIR = ROOT / "third_party" / "unslop"
UNSLOP_ADAPTER_PIN = ROOT / "harness" / "adapters" / "unslop_pin.json"
_HEX_COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def _manifest_skills() -> list[str]:
    """Скиллы закреплённого plugin.json и проверка совпадения с mattpocock-suite в CAPABILITIES.json."""
    plugin = json.loads(
        (VENDOR_MANIFEST_DIR / "plugin.json").read_text(encoding="utf-8")
    )
    capabilities = json.loads(CAPABILITIES.read_text(encoding="utf-8"))
    expected = [entry.removeprefix("./skills/") for entry in plugin["skills"]]
    actual = [
        entry.removeprefix("vendor/mattpocock/")
        for entry in capabilities["mattpocock-suite"]["skills"]
    ]
    if expected != actual:
        sys.exit("mattpocock-suite does not match the pinned plugin manifest")
    return expected


def _check_checksums() -> None:
    """Сверить каждый файл snapshot с SHA256SUMS и число файлов с числом строк."""
    checksum_lines = (
        (VENDOR_MANIFEST_DIR / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    )
    vendor_files = sorted(path for path in VENDOR_SNAPSHOT.rglob("*") if path.is_file())
    if len(checksum_lines) != len(vendor_files):
        sys.exit(
            f"vendor file count mismatch: checksums={len(checksum_lines)} snapshot={len(vendor_files)}"
        )
    entries = [line.split("  ", 1) for line in checksum_lines]
    # Equal counts alone let a duplicated or foreign line leave a snapshot file unverified.
    if sorted(relative for _, relative in entries) != sorted(
        path.relative_to(ROOT).as_posix() for path in vendor_files
    ):
        sys.exit("vendor snapshot files differ from the SHA256SUMS entries")
    for expected_hash, relative in entries:
        actual_hash = hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            sys.exit(f"vendor checksum mismatch: {relative}")


def check_modern_web_guidance_pin() -> None:
    """Проверить паритет PIN.json, наличие UPSTREAM.lock/THIRD_PARTY_NOTICES и SHA-256 LICENSE."""
    for name in ("UPSTREAM.lock", "PIN.json", "LICENSE", "THIRD_PARTY_NOTICES"):
        if not (MWG_MANIFEST_DIR / name).is_file():
            sys.exit(f"modern-web-guidance pin file missing: {name}")
    if not MWG_ADAPTER_PIN.is_file():
        sys.exit("modern_web_guidance_pin.json is missing under harness/adapters/")
    pin_bytes = (MWG_MANIFEST_DIR / "PIN.json").read_bytes()
    if MWG_ADAPTER_PIN.read_bytes() != pin_bytes:
        sys.exit(
            "harness/adapters/modern_web_guidance_pin.json drifted from third_party/modern-web-guidance/PIN.json"
        )
    pin = json.loads(pin_bytes.decode("utf-8"))
    expected_license_sha = pin.get("license_sha256")
    actual_license_sha = hashlib.sha256(
        (MWG_MANIFEST_DIR / "LICENSE").read_bytes()
    ).hexdigest()
    if actual_license_sha != expected_license_sha:
        sys.exit(
            f"modern-web-guidance LICENSE checksum mismatch: expected={expected_license_sha} actual={actual_license_sha}"
        )


def check_unslop_pin() -> None:
    """Проверить закрепление upstream Unslop: файлы, паритет PIN.json, commit SHA, SHA-256 и attribution."""
    for name in ("UPSTREAM.lock", "PIN.json", "LICENSE", "CITATION.cff"):
        if not (UNSLOP_MANIFEST_DIR / name).is_file():
            sys.exit(f"unslop pin file missing: {name}")
    if not UNSLOP_ADAPTER_PIN.is_file():
        sys.exit("unslop_pin.json is missing under harness/adapters/")
    pin_bytes = (UNSLOP_MANIFEST_DIR / "PIN.json").read_bytes()
    if UNSLOP_ADAPTER_PIN.read_bytes() != pin_bytes:
        sys.exit(
            "harness/adapters/unslop_pin.json drifted from third_party/unslop/PIN.json"
        )
    pin = json.loads(pin_bytes.decode("utf-8"))
    git_meta = pin.get("git")
    commit = git_meta.get("commit") if isinstance(git_meta, dict) else None
    if not isinstance(commit, str) or not _HEX_COMMIT_RE.fullmatch(commit):
        sys.exit(f"unslop git.commit must be a full 40- or 64-char lowercase hex SHA: {commit!r}")
    for filename, key in (("LICENSE", "license_sha256"), ("CITATION.cff", "citation_sha256")):
        expected_sha = pin.get(key)
        actual_sha = hashlib.sha256(
            (UNSLOP_MANIFEST_DIR / filename).read_bytes()
        ).hexdigest()
        if actual_sha != expected_sha:
            sys.exit(
                f"unslop {filename} checksum mismatch: expected={expected_sha} actual={actual_sha}"
            )
    attribution = pin.get("attribution")
    required_attribution = ("author", "alias", "url", "repository", "citation_file")
    if not isinstance(attribution, dict) or any(
        not isinstance(attribution.get(field), str) or not attribution[field].strip()
        for field in required_attribution
    ):
        sys.exit("unslop attribution metadata is missing or contains empty fields")


def check_vendor_pin() -> None:
    """Проверить манифест, число скиллов и SHA-256 каждого файла вендорного snapshot."""
    expected = _manifest_skills()
    skills = sorted(VENDOR_SNAPSHOT.rglob("SKILL.md"))
    if len(skills) != len(expected):
        sys.exit(
            f"vendor count mismatch: manifest={len(expected)} snapshot={len(skills)}"
        )
    _check_checksums()
    check_modern_web_guidance_pin()
    check_unslop_pin()
