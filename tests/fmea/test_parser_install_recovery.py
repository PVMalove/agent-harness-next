"""FMEA parser-*: a parser installation input or download fails; recovery after the fix (ADR 0041)."""

from __future__ import annotations

import hashlib
import io
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.repo_map.bundle_fetch import (
    ParserInstallError,
    WheelPin,
    download_wheel,
    install_languages,
    load_pins,
    wheels_for,
)
from harness.repo_map.bundle_pins import GRAMMARS
from tests.repo_map.test_bundle_fetch import _fetch, _git_repo, _pair, _pins, _stub_acquire

URLOPEN = "harness.repo_map.bundle_fetch.urllib.request.urlopen"
WHEEL = b"wheel bytes"


def _assert_fmea(error: ParserInstallError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


@pytest.mark.fmea
def test_parser_wheel_download_failed_recovers_when_the_network_is_back(tmp_path: Path) -> None:
    pin = WheelPin(
        "d",
        "1",
        "d-1-py3-none-any.whl",
        hashlib.sha256(WHEEL).hexdigest(),
        "https://files.pythonhosted.org/d.whl",
        ("p",),
    )
    destination = tmp_path / pin.filename

    with patch(URLOPEN, side_effect=urllib.error.URLError("network is unreachable")):
        with pytest.raises(ParserInstallError) as caught:
            download_wheel(pin, destination)
    _assert_fmea(caught.value, FmeaId.PARSER_WHEEL_DOWNLOAD_FAILED)
    assert pin.filename in caught.value.message

    with patch(URLOPEN, return_value=io.BytesIO(WHEEL)):
        download_wheel(pin, destination)
    assert destination.read_bytes() == WHEEL


@pytest.mark.fmea
def test_parser_language_unknown_recovers_with_a_listed_language(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "project")
    pins = _pins(_pair())

    with pytest.raises(ParserInstallError) as caught:
        install_languages(repo, ["cobol"], pins=pins, fetch=_fetch, acquire=_stub_acquire)
    _assert_fmea(caught.value, FmeaId.PARSER_LANGUAGE_UNKNOWN)
    assert "python" in caught.value.message

    result = install_languages(repo, ["python"], pins=pins, fetch=_fetch, acquire=_stub_acquire)
    assert result.languages == ("python",)


@pytest.mark.fmea
def test_parser_platform_unsupported_recovers_in_a_supported_interpreter() -> None:
    pins = load_pins()
    grammars = list(GRAMMARS)[:1]

    with pytest.raises(ParserInstallError) as caught:
        wheels_for(pins, "cp399-plan9_x", grammars)
    _assert_fmea(caught.value, FmeaId.PARSER_PLATFORM_UNSUPPORTED)

    assert wheels_for(pins, "cp312-linux_x86_64", grammars)
