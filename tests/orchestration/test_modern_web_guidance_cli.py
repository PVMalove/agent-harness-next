"""Tests for the pinned Modern Web Guidance stdlib CLI manager (#1172)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from harness.adapters import modern_web_guidance as mwg
from harness.flows import _validate_resources


def _build_fixture_tarball(
    tmp_path: Path,
    *,
    version: str = "1.0.5",
    entrypoint_code: str = (
        'const args = process.argv.slice(2);\n'
        'if (args[0] === "--version") { console.log("1.0.5"); process.exit(0); }\n'
        'console.log(JSON.stringify({ version: "1.0.5", args }));\n'
    ),
    extra_member: tuple[str, int, str] | None = None,
) -> tuple[Path, dict[str, object]]:
    """Build an offline fixture tarball and matching pin dictionary."""
    tgz = tmp_path / f"mwg-{version}.tgz"
    lic = b"Apache License 2.0 fixture\n"
    notices = b"Third-party notices fixture\n"
    entry = entrypoint_code.encode("utf-8")
    pkg = json.dumps(
        {
            "name": "modern-web-guidance",
            "version": version,
            "engines": {"node": ">=22.0.0"},
        }
    ).encode("utf-8")

    with tarfile.open(tgz, "w:gz") as tf:
        for rel, content in (
            ("package/package.json", pkg),
            ("package/LICENSE", lic),
            ("package/THIRD_PARTY_NOTICES", notices),
            ("package/skills/modern-web-guidance/modern-web.mjs", entry),
        ):
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(content))
        if extra_member is not None:
            name, mtype, linkname = extra_member
            bad = tarfile.TarInfo(name)
            bad.type = mtype  # type: ignore[assignment]
            bad.linkname = linkname
            bad.size = 0
            tf.addfile(bad)

    raw = tgz.read_bytes()
    sri = "sha512-" + base64.b64encode(hashlib.sha512(raw).digest()).decode("ascii")
    sha256 = hashlib.sha256(raw).hexdigest()
    shasum = hashlib.sha1(raw).hexdigest()
    pin: dict[str, object] = {
        "schema_version": 1,
        "id": "modern-web-guidance",
        "license": "Apache-2.0",
        "license_sha256": hashlib.sha256(lic).hexdigest(),
        "notices_sha256": hashlib.sha256(notices).hexdigest(),
        "git": {
            "url": "https://github.com/GoogleChrome/modern-web-guidance",
            "commit": "f86bda736bdb4cf7391e097b74adb0c2c8b700d0",
            "source_ref": "refs/tags/v1.0.5",
            "path": "skills/modern-web-guidance",
            "skill_sha256": "a" * 64,
        },
        "cli": {
            "package": "modern-web-guidance",
            "version": version,
            "tarball_url": "https://registry.npmjs.org/modern-web-guidance/-/modern-web-guidance-1.0.5.tgz",
            "integrity": sri,
            "sha256": sha256,
            "shasum": shasum,
            "entrypoint": "package/skills/modern-web-guidance/modern-web.mjs",
            "entrypoint_sha256": hashlib.sha256(entry).hexdigest(),
            "license_path": "package/LICENSE",
            "notices_path": "package/THIRD_PARTY_NOTICES",
            "min_node_major": 22,
        },
    }
    return tgz, pin


def test_real_pin_matches_flows_resource_schema() -> None:
    pin = mwg.load_pin()
    assert pin["id"] == "modern-web-guidance"
    assert pin["license"] == "Apache-2.0"
    git_info = pin["git"]
    cli_info = pin["cli"]
    assert isinstance(git_info, dict) and isinstance(cli_info, dict)
    assert git_info["commit"] == "f86bda736bdb4cf7391e097b74adb0c2c8b700d0"
    assert cli_info["version"] == "1.0.5"

    resource = mwg.resource_definition(pin)
    problems, names = _validate_resources({"modern-web-guidance": resource})
    assert problems == []
    assert names == {"modern-web-guidance"}

    profile = mwg.profile_definition(pin)
    assert profile == {"resources": ["modern-web-guidance"]}


def test_prepare_verify_run_and_readonly_provenance(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    tgz, pin = _build_fixture_tarball(tmp_path)

    installed = mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)
    assert installed.root == mwg.install_dir(repo, pin)
    assert installed.version == "1.0.5"
    assert installed.entrypoint.is_file()
    assert installed.wrapper.is_file()

    # Provenance and license copies are preserved.
    git_info = pin["git"]
    cli_info = pin["cli"]
    assert isinstance(git_info, dict) and isinstance(cli_info, dict)
    provenance = json.loads((installed.root / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["version"] == "1.0.5"
    assert provenance["integrity"] == cli_info["integrity"]
    assert provenance["sha256"] == cli_info["sha256"]
    assert provenance["git_commit"] == git_info["commit"]
    assert provenance["license_sha256"] == pin["license_sha256"]
    assert provenance["notices_sha256"] == pin["notices_sha256"]
    assert (installed.root / "licenses" / "LICENSE").is_file()
    assert (installed.root / "licenses" / "THIRD_PARTY_NOTICES").is_file()

    # Files are read-only on POSIX.
    if os.name == "posix":
        assert stat.S_IMODE(installed.entrypoint.stat().st_mode) & 0o222 == 0
        assert stat.S_IMODE(installed.wrapper.stat().st_mode) & 0o222 == 0
        assert stat.S_IMODE(installed.wrapper.stat().st_mode) & 0o111 != 0

    verified = mwg.verify_cli(repo, pin=pin)
    assert verified.root == installed.root

    completed = mwg.run_cli(repo, ["search", "dialog"], pin=pin)
    assert completed.returncode == 0
    payload = json.loads(completed.stdout)
    assert payload == {"version": "1.0.5", "args": ["search", "dialog"]}


def test_prepare_rejects_corrupted_tarball_before_extraction(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    tgz, pin = _build_fixture_tarball(tmp_path)
    data = bytearray(tgz.read_bytes())
    data[-1] ^= 0x01
    tgz.write_bytes(bytes(data))

    with pytest.raises(mwg.ModernWebGuidanceError, match="integrity|sha512"):
        mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)
    assert not mwg.install_dir(repo, pin).exists()


@pytest.mark.parametrize(
    "extra",
    [
        ("package/../evil.txt", tarfile.REGTYPE, ""),
        ("/abs/evil.txt", tarfile.REGTYPE, ""),
        ("package/link", tarfile.SYMTYPE, "/etc/passwd"),
        ("package/hard", tarfile.LNKTYPE, "package/package.json"),
    ],
)
def test_prepare_rejects_unsafe_tar_members(
    tmp_path: Path, extra: tuple[str, int, str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    tgz, pin = _build_fixture_tarball(tmp_path, extra_member=extra)

    with pytest.raises(mwg.ModernWebGuidanceError, match="unsafe"):
        mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)
    assert not mwg.install_dir(repo, pin).exists()


def test_prepare_explains_a_cli_that_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    tgz, pin = _build_fixture_tarball(tmp_path)
    real_run = subprocess.run

    def run(argv: list[str], **options: object) -> object:
        if argv[1].endswith("modern-web.mjs"):
            raise subprocess.TimeoutExpired(argv, 1)
        return real_run(argv, **options)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(mwg.ModernWebGuidanceError, match="did not answer --version"):
        mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)
    assert not mwg.install_dir(repo, pin).exists()


def test_verify_detects_tampered_entrypoint(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    tgz, pin = _build_fixture_tarball(tmp_path)
    installed = mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)

    if os.name == "posix":
        os.chmod(installed.entrypoint.parent, 0o755)
        os.chmod(installed.entrypoint, 0o644)
    installed.entrypoint.write_text('console.log("tampered");\n', encoding="utf-8")

    with pytest.raises(mwg.ModernWebGuidanceError, match="sha256|checksum|tampered"):
        mwg.verify_cli(repo, pin=pin)


def test_module_is_stdlib_only_standalone_script() -> None:
    script = Path(mwg.__file__).resolve()
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(script), "verify", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "verify" in result.stdout
