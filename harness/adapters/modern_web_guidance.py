#!/usr/bin/env python3
"""Prepare, verify, and execute the pinned Modern Web Guidance CLI (#1172).

Only the Python standard library is imported so this module runs standalone inside
`.harness/adapters/` without importing the `harness` package.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

PIN_PATH = Path(__file__).resolve().parent / "modern_web_guidance_pin.json"
CACHE_REL = ".harness/.sandboxes/cache/modern-web-guidance"
PROVENANCE_NAME = "provenance.json"
WRAPPER_NAME = "modern-web-guidance"
WINDOWS_WRAPPER_NAME = "modern-web-guidance.cmd"
RESOURCE_ID = "modern-web-guidance"
RESOURCE_SPEC = f"skill:{RESOURCE_ID}"
CLI_ENV_VAR = "HARNESS_MWG_CLI"
VERSION_ENV_VAR = "HARNESS_MWG_VERSION"
ENTRYPOINT_ENV_VAR = "HARNESS_MWG_ENTRYPOINT"
# A cold start of Node.js on a loaded Windows machine takes longer than 15 seconds.
NODE_PROBE_TIMEOUT_SECONDS = 60
_NODE_MAJOR_RE = re.compile(r"^v?(\d+)\.")


class ModernWebGuidanceError(ValueError):
    """Pinned Modern Web Guidance preparation, verification, or invocation error."""

    def __init__(self, message: str, remedy: str) -> None:
        super().__init__(message)
        self.message = message
        self.remedy = remedy

    def __str__(self) -> str:
        return f"{self.message}; remedy: {self.remedy}"


@dataclass(frozen=True)
class InstalledCli:
    """Verified local installation of the pinned Modern Web Guidance CLI."""

    root: Path
    package_dir: Path
    entrypoint: Path
    bin_dir: Path
    wrapper: Path
    version: str
    pin_sha256: str
    provenance: dict[str, object]


def _prepare_remedy(repo: Path) -> str:
    script = (repo / ".harness/adapters/modern_web_guidance.py").resolve()
    if not script.is_file():
        script = Path(__file__).resolve()
    return (
        f"run {shlex.quote(sys.executable)} {shlex.quote(str(script))} "
        f"prepare --repo {shlex.quote(str(repo.resolve()))}"
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_sha256(payload: Mapping[str, object]) -> str:
    raw = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return _sha256_bytes(raw)


def _sri_sha512(data: bytes) -> str:
    digest = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    return f"sha512-{digest}"


def load_pin(path: Path | None = None) -> dict[str, object]:
    """Load and minimally validate the shipped Modern Web Guidance pin JSON."""
    target = path if path is not None else PIN_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModernWebGuidanceError(
            f"cannot read Modern Web Guidance pin '{target}': {exc}",
            remedy="restore harness/adapters/modern_web_guidance_pin.json via harness update",
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("git"), dict) or not isinstance(data.get("cli"), dict):
        raise ModernWebGuidanceError(
            f"invalid Modern Web Guidance pin schema in '{target}'",
            remedy="restore harness/adapters/modern_web_guidance_pin.json via harness update",
        )
    return data


def _min_node_major(cli_info: Mapping[str, object]) -> int:
    raw = cli_info.get("min_node_major", 22)
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    raise ModernWebGuidanceError(
        f"invalid min_node_major {raw!r} in pin",
        remedy="restore harness/adapters/modern_web_guidance_pin.json",
    )


def _pin_parts(pin: Mapping[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    git_info = pin.get("git")
    cli_info = pin.get("cli")
    if not isinstance(git_info, dict) or not isinstance(cli_info, dict):
        raise ModernWebGuidanceError(
            "pin is missing 'git' or 'cli' metadata",
            remedy="restore harness/adapters/modern_web_guidance_pin.json",
        )
    return git_info, cli_info


def resource_definition(pin: Mapping[str, object] | None = None) -> dict[str, object]:
    """Return the canonical `.harness/flows.json` resource definition for MWG."""
    active = dict(pin) if pin is not None else load_pin()
    git_info, _ = _pin_parts(active)
    return {
        "kind": "skill",
        "source": {
            "type": "git",
            "url": str(git_info["url"]),
            "commit": str(git_info["commit"]),
            "path": str(git_info["path"]),
        },
    }


def profile_definition(pin: Mapping[str, object] | None = None) -> dict[str, object]:
    """Return the canonical `.harness/flows.json` profile definition for MWG."""
    active = dict(pin) if pin is not None else load_pin()
    resource_id = str(active.get("id") or RESOURCE_ID)
    return {"resources": [resource_id]}


def install_dir(repo: Path, pin: Mapping[str, object] | None = None) -> Path:
    """Return the deterministic cache directory for the pinned MWG CLI."""
    active = dict(pin) if pin is not None else load_pin()
    _, cli_info = _pin_parts(active)
    version = str(cli_info["version"])
    sha256 = str(cli_info["sha256"])
    return repo.resolve() / CACHE_REL / f"{version}-{sha256[:16]}"


def _check_node(node_bin: str, min_major: int, repo: Path) -> str:
    resolved = shutil.which(node_bin) if os.sep not in node_bin else node_bin
    if not resolved or not Path(resolved).is_file():
        raise ModernWebGuidanceError(
            f"Node.js executable '{node_bin}' was not found",
            remedy=f"install Node.js >={min_major} and ensure '{node_bin}' is on PATH, then {_prepare_remedy(repo)}",
        )
    try:
        result = subprocess.run(
            [resolved, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=NODE_PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ModernWebGuidanceError(
            f"failed to execute Node.js '{resolved}': {exc}",
            remedy=f"install a working Node.js >={min_major}",
        ) from exc
    version_text = result.stdout.strip()
    match = _NODE_MAJOR_RE.match(version_text)
    if result.returncode != 0 or match is None:
        raise ModernWebGuidanceError(
            f"could not determine Node.js version from '{resolved}' (output: {version_text!r})",
            remedy=f"install Node.js >={min_major}",
        )
    major = int(match.group(1))
    if major < min_major:
        raise ModernWebGuidanceError(
            f"Node.js {version_text} is older than required major version >={min_major}",
            remedy=f"upgrade Node.js to >={min_major}",
        )
    return resolved


def _read_tarball_bytes(
    *, tarball_url: str, tarball_path: Path | None, repo: Path
) -> bytes:
    if tarball_path is not None:
        try:
            return tarball_path.read_bytes()
        except OSError as exc:
            raise ModernWebGuidanceError(
                f"cannot read tarball '{tarball_path}': {exc}",
                remedy=f"provide a readable tarball path to --tarball, or run {_prepare_remedy(repo)}",
            ) from exc
    parsed = urlsplit(tarball_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ModernWebGuidanceError(
            f"refusing non-HTTPS tarball URL '{tarball_url}'",
            remedy="restore harness/adapters/modern_web_guidance_pin.json",
        )
    try:
        with urllib.request.urlopen(tarball_url, timeout=60) as response:  # noqa: S310
            return bytes(response.read())
    except OSError as exc:
        raise ModernWebGuidanceError(
            f"failed to download pinned tarball from '{tarball_url}': {exc}",
            remedy=f"check network access to {parsed.hostname} or pass --tarball <path>",
        ) from exc


def _verify_tarball_hashes(raw: bytes, cli_info: Mapping[str, object], repo: Path) -> None:
    expected_sri = str(cli_info["integrity"])
    actual_sri = _sri_sha512(raw)
    if actual_sri != expected_sri:
        raise ModernWebGuidanceError(
            f"tarball sha512 integrity mismatch: expected {expected_sri}, got {actual_sri}",
            remedy=f"redownload the pinned tarball and rerun {_prepare_remedy(repo)}",
        )
    expected_sha256 = str(cli_info["sha256"])
    actual_sha256 = _sha256_bytes(raw)
    if actual_sha256 != expected_sha256:
        raise ModernWebGuidanceError(
            f"tarball sha256 mismatch: expected {expected_sha256}, got {actual_sha256}",
            remedy=f"redownload the pinned tarball and rerun {_prepare_remedy(repo)}",
        )
    expected_shasum = cli_info.get("shasum")
    if isinstance(expected_shasum, str) and expected_shasum:
        actual_shasum = hashlib.sha1(raw).hexdigest()  # noqa: S324
        if actual_shasum != expected_shasum:
            raise ModernWebGuidanceError(
                f"tarball shasum mismatch: expected {expected_shasum}, got {actual_shasum}",
                remedy=f"redownload the pinned tarball and rerun {_prepare_remedy(repo)}",
            )


def _validate_member_path(member: tarfile.TarInfo) -> PurePosixPath:
    if member.issym() or member.islnk() or member.isdev() or member.ischr() or member.isblk() or member.isfifo():
        raise ModernWebGuidanceError(
            f"unsafe tar member type for '{member.name}'",
            remedy="use the unmodified upstream tarball matching the pin",
        )
    raw_name = member.name
    if "\\" in raw_name or raw_name.startswith("/"):
        raise ModernWebGuidanceError(
            f"unsafe tar member path '{raw_name}'",
            remedy="use the unmodified upstream tarball matching the pin",
        )
    posix = PurePosixPath(raw_name)
    if posix.is_absolute() or ".." in posix.parts or not posix.parts:
        raise ModernWebGuidanceError(
            f"unsafe tar member path '{raw_name}'",
            remedy="use the unmodified upstream tarball matching the pin",
        )
    if posix.parts[0] != "package":
        raise ModernWebGuidanceError(
            f"unsafe tar member outside package/ prefix: '{raw_name}'",
            remedy="use the unmodified upstream tarball matching the pin",
        )
    return posix


def _extract_tarball_safe(raw: bytes, staging: Path) -> None:
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
            members = archive.getmembers()
            validated = [(member, _validate_member_path(member)) for member in members]
            for member, rel in validated:
                dest = staging / Path(*rel.parts)
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        raise ModernWebGuidanceError(
                            f"cannot extract regular tar member '{member.name}'",
                            remedy="use the unmodified upstream tarball matching the pin",
                        )
                    dest.write_bytes(extracted.read())
    except tarfile.TarError as exc:
        raise ModernWebGuidanceError(
            f"corrupted tarball archive: {exc}",
            remedy="use the unmodified upstream tarball matching the pin",
        ) from exc


def _rmtree_readonly(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if os.name == "posix":
        for root, dirs, files in os.walk(path, topdown=True):
            root_path = Path(root)
            with contextlib.suppress(OSError):
                os.chmod(root_path, 0o755)
            for name in dirs:
                with contextlib.suppress(OSError):
                    os.chmod(root_path / name, 0o755)
            for name in files:
                with contextlib.suppress(OSError):
                    os.chmod(root_path / name, 0o644)
    shutil.rmtree(path, ignore_errors=False)


def _make_readonly(root: Path, wrappers: Sequence[Path]) -> None:
    if os.name != "posix":
        return
    wrapper_set = {path.resolve() for path in wrappers}
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        base = Path(dirpath)
        for filename in filenames:
            target = base / filename
            mode = 0o555 if target.resolve() in wrapper_set else 0o444
            os.chmod(target, mode)
        for dirname in dirnames:
            os.chmod(base / dirname, 0o555)
    os.chmod(root, 0o555)


def _write_wrappers(
    staging_bin: Path, final_entrypoint: Path, node_bin: str
) -> tuple[Path, Path]:
    staging_bin.mkdir(parents=True, exist_ok=True)
    posix_wrapper = staging_bin / WRAPPER_NAME
    posix_wrapper.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(node_bin)} {shlex.quote(str(final_entrypoint))} \"$@\"\n",
        encoding="utf-8",
    )
    windows_wrapper = staging_bin / WINDOWS_WRAPPER_NAME
    windows_wrapper.write_text(
        f'@echo off\r\n"{node_bin}" "{final_entrypoint}" %*\r\n',
        encoding="utf-8",
    )
    if os.name == "posix":
        os.chmod(posix_wrapper, 0o555)
    return posix_wrapper, windows_wrapper


def _relative_under_target(root: Path, member_path: str) -> Path:
    parts = PurePosixPath(member_path).parts
    return root / Path(*parts)


def prepare_cli(
    repo: Path,
    *,
    tarball_path: Path | None = None,
    pin: Mapping[str, object] | None = None,
    node_bin: str = "node",
) -> InstalledCli:
    """Download or read, verify, unpack, and atomically publish the pinned MWG CLI."""
    repo_root = repo.resolve()
    active_pin = dict(pin) if pin is not None else load_pin()
    git_info, cli_info = _pin_parts(active_pin)
    min_node_major = _min_node_major(cli_info)
    resolved_node = _check_node(node_bin, min_node_major, repo_root)

    raw = _read_tarball_bytes(
        tarball_url=str(cli_info["tarball_url"]),
        tarball_path=tarball_path,
        repo=repo_root,
    )
    _verify_tarball_hashes(raw, cli_info, repo_root)

    target = install_dir(repo_root, active_pin)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".partial-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    staging.mkdir(parents=True, exist_ok=False)
    try:
        _extract_tarball_safe(raw, staging)
        pkg_json_path = staging / "package" / "package.json"
        try:
            pkg_meta = json.loads(pkg_json_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ModernWebGuidanceError(
                f"invalid or missing package/package.json in tarball: {exc}",
                remedy="use the unmodified upstream tarball matching the pin",
            ) from exc
        expected_version = str(cli_info["version"])
        if pkg_meta.get("version") != expected_version:
            raise ModernWebGuidanceError(
                f"tarball package.json version {pkg_meta.get('version')!r} != pinned {expected_version!r}",
                remedy="use the unmodified upstream tarball matching the pin",
            )

        entry_rel = str(cli_info["entrypoint"])
        staging_entry = _relative_under_target(staging, entry_rel)
        if not staging_entry.is_file():
            raise ModernWebGuidanceError(
                f"pinned CLI entrypoint '{entry_rel}' missing from tarball",
                remedy="use the unmodified upstream tarball matching the pin",
            )
        entry_sha256 = _sha256_file(staging_entry)
        expected_entry_sha256 = cli_info.get("entrypoint_sha256")
        if isinstance(expected_entry_sha256, str) and expected_entry_sha256 and entry_sha256 != expected_entry_sha256:
            raise ModernWebGuidanceError(
                f"CLI entrypoint sha256 mismatch: expected {expected_entry_sha256}, got {entry_sha256}",
                remedy="use the unmodified upstream tarball matching the pin",
            )

        licenses_dir = staging / "licenses"
        licenses_dir.mkdir(parents=True, exist_ok=True)
        src_license = _relative_under_target(staging, str(cli_info.get("license_path", "package/LICENSE")))
        src_notices = _relative_under_target(staging, str(cli_info.get("notices_path", "package/THIRD_PARTY_NOTICES")))
        if not src_license.is_file() or not src_notices.is_file():
            raise ModernWebGuidanceError(
                "tarball is missing LICENSE or THIRD_PARTY_NOTICES",
                remedy="use the unmodified upstream tarball matching the pin",
            )
        dst_license = licenses_dir / "LICENSE"
        dst_notices = licenses_dir / "THIRD_PARTY_NOTICES"
        dst_license.write_bytes(src_license.read_bytes())
        dst_notices.write_bytes(src_notices.read_bytes())
        license_sha256 = _sha256_file(dst_license)
        notices_sha256 = _sha256_file(dst_notices)
        expected_lic_sha = active_pin.get("license_sha256")
        if isinstance(expected_lic_sha, str) and expected_lic_sha and license_sha256 != expected_lic_sha:
            raise ModernWebGuidanceError(
                f"LICENSE sha256 mismatch: expected {expected_lic_sha}, got {license_sha256}",
                remedy="use the unmodified upstream tarball matching the pin",
            )
        expected_notices_sha = active_pin.get("notices_sha256")
        if isinstance(expected_notices_sha, str) and expected_notices_sha and notices_sha256 != expected_notices_sha:
            raise ModernWebGuidanceError(
                f"THIRD_PARTY_NOTICES sha256 mismatch: expected {expected_notices_sha}, got {notices_sha256}",
                remedy="use the unmodified upstream tarball matching the pin",
            )

        final_entrypoint = _relative_under_target(target, entry_rel)
        posix_wrapper, win_wrapper = _write_wrappers(
            staging / "bin", final_entrypoint, resolved_node
        )

        # Smoke-check the extracted entrypoint before publishing.
        try:
            version_check = subprocess.run(
                [resolved_node, str(staging_entry), "--version"],
                capture_output=True,
                text=True,
                check=False,
                timeout=NODE_PROBE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ModernWebGuidanceError(
                f"the extracted CLI did not answer --version: {exc}",
                remedy=f"ensure Node.js >={min_node_major} works and rerun {_prepare_remedy(repo_root)}",
            ) from exc
        if version_check.returncode != 0 or version_check.stdout.strip() != expected_version:
            raise ModernWebGuidanceError(
                f"CLI --version check failed: rc={version_check.returncode}, stdout={version_check.stdout.strip()!r}, stderr={version_check.stderr.strip()!r}",
                remedy=f"ensure Node.js >={min_node_major} works and rerun {_prepare_remedy(repo_root)}",
            )

        pin_sha256 = _canonical_sha256(active_pin)
        provenance: dict[str, object] = {
            "schema_version": 1,
            "package": str(cli_info["package"]),
            "version": expected_version,
            "tarball_url": str(cli_info["tarball_url"]),
            "integrity": str(cli_info["integrity"]),
            "sha256": str(cli_info["sha256"]),
            "shasum": str(cli_info.get("shasum", "")),
            "git_url": str(git_info["url"]),
            "git_commit": str(git_info["commit"]),
            "git_path": str(git_info["path"]),
            "license": str(active_pin.get("license", "Apache-2.0")),
            "entrypoint": entry_rel,
            "entrypoint_sha256": entry_sha256,
            "license_sha256": license_sha256,
            "notices_sha256": notices_sha256,
            "pin_sha256": pin_sha256,
            "node_bin": resolved_node,
        }
        (staging / PROVENANCE_NAME).write_text(
            json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        _make_readonly(staging, (posix_wrapper, win_wrapper))

        if target.exists():
            try:
                existing = verify_cli(repo_root, pin=active_pin, node_bin=node_bin)
            except ModernWebGuidanceError:
                stale = target.parent / f".stale-{os.getpid()}-{uuid.uuid4().hex[:12]}"
                os.replace(target, stale)
                try:
                    os.replace(staging, target)
                except OSError:
                    os.replace(stale, target)
                    raise
                _rmtree_readonly(stale)
            else:
                _rmtree_readonly(staging)
                return existing
        else:
            os.replace(staging, target)
    except Exception:
        if staging.exists():
            _rmtree_readonly(staging)
        raise

    return verify_cli(repo_root, pin=active_pin, node_bin=node_bin)


def verify_cli(
    repo: Path,
    *,
    pin: Mapping[str, object] | None = None,
    node_bin: str = "node",
) -> InstalledCli:
    """Fail-closed verification of the prepared Modern Web Guidance CLI installation."""
    repo_root = repo.resolve()
    active_pin = dict(pin) if pin is not None else load_pin()
    _, cli_info = _pin_parts(active_pin)
    min_node_major = _min_node_major(cli_info)
    _check_node(node_bin, min_node_major, repo_root)

    target = install_dir(repo_root, active_pin)
    remedy = _prepare_remedy(repo_root)
    if not target.is_dir():
        raise ModernWebGuidanceError(
            f"pinned Modern Web Guidance CLI is not prepared at '{target}'",
            remedy=remedy,
        )
    prov_path = target / PROVENANCE_NAME
    try:
        provenance = json.loads(prov_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModernWebGuidanceError(
            f"missing or unreadable CLI provenance '{prov_path}': {exc}",
            remedy=remedy,
        ) from exc
    if not isinstance(provenance, dict):
        raise ModernWebGuidanceError(
            f"invalid CLI provenance format in '{prov_path}'",
            remedy=remedy,
        )
    expected_version = str(cli_info["version"])
    if (
        provenance.get("version") != expected_version
        or provenance.get("integrity") != cli_info["integrity"]
        or provenance.get("sha256") != cli_info["sha256"]
    ):
        raise ModernWebGuidanceError(
            f"CLI provenance in '{prov_path}' does not match the pinned release {expected_version}",
            remedy=remedy,
        )
    pkg_json_path = target / "package" / "package.json"
    try:
        pkg_meta = json.loads(pkg_json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModernWebGuidanceError(
            f"missing or unreadable CLI package.json '{pkg_json_path}': {exc}",
            remedy=remedy,
        ) from exc
    if pkg_meta.get("version") != expected_version:
        raise ModernWebGuidanceError(
            f"installed CLI version {pkg_meta.get('version')!r} != pinned {expected_version!r}",
            remedy=remedy,
        )

    entry_rel = str(cli_info["entrypoint"])
    entrypoint = _relative_under_target(target, entry_rel)
    if not entrypoint.is_file():
        raise ModernWebGuidanceError(
            f"installed CLI entrypoint '{entrypoint}' is missing",
            remedy=remedy,
        )
    actual_entry_sha = _sha256_file(entrypoint)
    expected_entry_sha = cli_info.get("entrypoint_sha256") or provenance.get("entrypoint_sha256")
    if actual_entry_sha != expected_entry_sha:
        raise ModernWebGuidanceError(
            f"CLI entrypoint sha256 mismatch (tampered): expected {expected_entry_sha}, got {actual_entry_sha}",
            remedy=remedy,
        )

    lic_path = target / "licenses" / "LICENSE"
    notices_path = target / "licenses" / "THIRD_PARTY_NOTICES"
    if not lic_path.is_file() or not notices_path.is_file():
        raise ModernWebGuidanceError(
            f"installed CLI license files are missing under '{target / 'licenses'}'",
            remedy=remedy,
        )
    if _sha256_file(lic_path) != provenance.get("license_sha256"):
        raise ModernWebGuidanceError(
            "installed LICENSE checksum mismatch",
            remedy=remedy,
        )
    if _sha256_file(notices_path) != provenance.get("notices_sha256"):
        raise ModernWebGuidanceError(
            "installed THIRD_PARTY_NOTICES checksum mismatch",
            remedy=remedy,
        )

    bin_dir = target / "bin"
    wrapper = bin_dir / (WINDOWS_WRAPPER_NAME if os.name == "nt" else WRAPPER_NAME)
    if not wrapper.is_file():
        raise ModernWebGuidanceError(
            f"installed CLI wrapper '{wrapper}' is missing",
            remedy=remedy,
        )
    return InstalledCli(
        root=target,
        package_dir=target / "package",
        entrypoint=entrypoint,
        bin_dir=bin_dir,
        wrapper=wrapper,
        version=expected_version,
        pin_sha256=_canonical_sha256(active_pin),
        provenance=provenance,
    )


def run_cli(
    repo: Path,
    argv: Sequence[str],
    *,
    pin: Mapping[str, object] | None = None,
    node_bin: str = "node",
    capture_output: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Verify the pinned CLI and invoke it directly via Node.js (never npx/@latest)."""
    installed = verify_cli(repo, pin=pin, node_bin=node_bin)
    active_pin = dict(pin) if pin is not None else load_pin()
    _, cli_info = _pin_parts(active_pin)
    resolved_node = _check_node(node_bin, _min_node_major(cli_info), repo.resolve())
    return subprocess.run(
        [resolved_node, str(installed.entrypoint), *argv],
        capture_output=capture_output,
        text=True,
        check=False,
    )


def requires_mwg(brief: Mapping[str, object]) -> bool:
    """Return True when the dispatch requires Modern Web Guidance."""
    if brief.get("role") == "frontend-developer":
        return True
    flow_stage = brief.get("flow_stage")
    if isinstance(flow_stage, Mapping):
        deps = flow_stage.get("required_resources")
        if isinstance(deps, list) and RESOURCE_SPEC in deps:
            return True
    return False


def handoff_metadata(installed: InstalledCli) -> dict[str, object]:
    """Compact handoff descriptor returned by coordinator send/resume responses."""
    return {
        "version": installed.version,
        "root": str(installed.root),
        "bin_dir": str(installed.bin_dir),
        "wrapper": str(installed.wrapper),
        "entrypoint": str(installed.entrypoint),
    }


def prompt_instruction(
    repo: Path,
    brief: Mapping[str, object],
    installed: InstalledCli | None = None,
) -> str:
    """Return the worker prompt line binding Modern Web Guidance to the pinned CLI."""
    if not requires_mwg(brief):
        return ""
    repo_root = repo.resolve()
    script = (repo_root / ".harness/adapters/modern_web_guidance.py").resolve()
    if not script.is_file():
        script = Path(__file__).resolve()
    run_cmd = shlex.join(
        [sys.executable, str(script), "run", "--repo", str(repo_root), "--"]
    )
    if installed is not None:
        pinned_ref = (
            f"version {installed.version} at {installed.wrapper} "
            f"(also exposed as ${CLI_ENV_VAR} and `modern-web-guidance` on PATH)"
        )
    else:
        pinned_ref = f"the pinned CLI exposed as ${CLI_ENV_VAR} and `modern-web-guidance` on PATH"
    return (
        f"Modern Web Guidance CLI: use only {pinned_ref}, or run `{run_cmd} <args...>`. "
        "Never run npx modern-web-guidance@latest or pnpx modern-web-guidance@latest. "
        "Do not edit the upstream modern-web-guidance SKILL.md snapshot manually."
    )


SKILL_CANDIDATE_RELS = (
    ".claude/skills/modern-web-guidance/SKILL.md",
    ".agents/skills/modern-web-guidance/SKILL.md",
)


def require_worker_ready(
    repo: Path,
    worktree: Path,
    brief: Mapping[str, object],
    *,
    pin: Mapping[str, object] | None = None,
    node_bin: str = "node",
) -> InstalledCli | None:
    """Fail-closed startup check for MWG skill presence, flow contract, and pinned CLI."""
    if not requires_mwg(brief):
        return None
    flow_stage = brief.get("flow_stage")
    if isinstance(flow_stage, Mapping):
        deps = flow_stage.get("required_resources")
        if not isinstance(deps, list) or RESOURCE_SPEC not in deps:
            raise ModernWebGuidanceError(
                f"flow stage for '{brief.get('role')}' is missing required resource '{RESOURCE_SPEC}'",
                remedy=(
                    f"add '{RESOURCE_SPEC}' to the stage's profile in .harness/flows.json "
                    "and propose a new dispatch"
                ),
            )
    wt_root = worktree.resolve()
    skill_found = any(
        (candidate := wt_root / rel).is_file() and os.access(candidate, os.R_OK)
        for rel in SKILL_CANDIDATE_RELS
    )
    if not skill_found:
        checked = ", ".join(SKILL_CANDIDATE_RELS)
        raise ModernWebGuidanceError(
            f"Modern Web Guidance skill (SKILL.md) is missing or unreadable in worktree '{wt_root}' "
            f"(checked: {checked})",
            remedy=(
                "apply the Modern Web Guidance profile containing 'skill:modern-web-guidance' "
                "to the worktree and resend the dispatch"
            ),
        )
    return verify_cli(repo, pin=pin, node_bin=node_bin)


@contextlib.contextmanager
def cli_environment(installed: InstalledCli | None) -> Iterator[None]:
    """Temporarily expose the verified pinned CLI on PATH and HARNESS_MWG_* env vars."""
    if installed is None:
        yield
        return
    keys = ("PATH", CLI_ENV_VAR, VERSION_ENV_VAR, ENTRYPOINT_ENV_VAR)
    saved = {key: os.environ.get(key) for key in keys}
    try:
        current_path = saved["PATH"] or ""
        prefix = str(installed.bin_dir)
        os.environ["PATH"] = f"{prefix}{os.pathsep}{current_path}" if current_path else prefix
        os.environ[CLI_ENV_VAR] = str(installed.wrapper)
        os.environ[VERSION_ENV_VAR] = installed.version
        os.environ[ENTRYPOINT_ENV_VAR] = str(installed.entrypoint)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare, verify, and run the pinned Modern Web Guidance CLI."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="Prepare and verify the pinned CLI tarball.")
    prep.add_argument("--repo", required=True, type=Path)
    prep.add_argument("--tarball", type=Path, default=None)
    prep.add_argument("--node", default="node")

    ver = sub.add_parser("verify", help="Verify the prepared pinned CLI installation.")
    ver.add_argument("--repo", required=True, type=Path)
    ver.add_argument("--node", default="node")

    run = sub.add_parser("run", help="Run the verified pinned CLI directly.")
    run.add_argument("--repo", required=True, type=Path)
    run.add_argument("--node", default="node")
    run.add_argument("args", nargs=argparse.REMAINDER)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            installed = prepare_cli(args.repo, tarball_path=args.tarball, node_bin=args.node)
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "version": installed.version,
                        "root": str(installed.root),
                        "wrapper": str(installed.wrapper),
                    }
                )
            )
            return 0
        if args.command == "verify":
            installed = verify_cli(args.repo, node_bin=args.node)
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "version": installed.version,
                        "root": str(installed.root),
                        "wrapper": str(installed.wrapper),
                    }
                )
            )
            return 0
        if args.command == "run":
            cli_args = list(args.args)
            if cli_args and cli_args[0] == "--":
                cli_args = cli_args[1:]
            completed = run_cli(
                args.repo, cli_args, node_bin=args.node, capture_output=False
            )
            return completed.returncode
    except ModernWebGuidanceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
