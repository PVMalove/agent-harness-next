"""Целостность закреплённого snapshot вендорных скиллов mattpocock."""

from __future__ import annotations

import hashlib
import json
import sys

from scripts.verification.paths import CAPABILITIES, ROOT

VENDOR_MANIFEST_DIR = ROOT / "third_party" / "mattpocock-skills"
VENDOR_SNAPSHOT = ROOT / "skills" / "vendor" / "mattpocock"
MWG_MANIFEST_DIR = ROOT / "third_party" / "modern-web-guidance"
MWG_ADAPTER_PIN = ROOT / "harness" / "adapters" / "modern_web_guidance_pin.json"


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
