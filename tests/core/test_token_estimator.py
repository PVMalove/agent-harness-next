"""The shared token estimator counts ASCII and non-ASCII UTF-8 bytes separately."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from harness.token_estimator import (
    LEGACY_TOKEN_ESTIMATOR_VERSION,
    TOKEN_ESTIMATOR_VERSION,
    estimate_tokens,
    estimate_tokens_for_bytes,
    estimate_tokens_for_counts,
    utf8_byte_counts,
)


def test_utf8_byte_counts_split_ascii_and_non_ascii_bytes() -> None:
    assert utf8_byte_counts(b"") == (0, 0)
    assert utf8_byte_counts("abc".encode()) == (3, 0)
    assert utf8_byte_counts("я€a".encode()) == (1, 5)


def test_text_estimate_is_the_estimate_of_its_byte_counts() -> None:
    for text in ("", "plain ascii", "Русский текст", "mixed: я€ and ascii"):
        assert estimate_tokens(text) == estimate_tokens_for_counts(
            *utf8_byte_counts(text.encode("utf-8"))
        )


def test_size_only_estimate_treats_every_byte_as_non_ascii() -> None:
    for byte_count in (0, 1, 2, 3, 17, 1000):
        assert estimate_tokens_for_bytes(byte_count) == estimate_tokens_for_counts(
            0, byte_count
        )


CORPUS = Path(__file__).parent / "fixtures" / "token_estimator_corpus"

# ADR 0044, "Корпус и замер Codex", "Замер Claude Code" and "Коэффициенты оценщика": the byte copy
# of each corpus file at b3ba27f43ac3ab93d7bfcb73627f68dcba342494, its ASCII and non-ASCII byte
# counts, the golden estimate and the Codex and Claude measurements it must cover.
GOLDEN = [
    (
        "corpus-1.txt",
        "47097481b6003a5c5b50526c6b3048695a15907c48e8c73ebc32399dfb3ff6f1",
        (3880, 0),
        1417,
        (758, 1239),
    ),
    (
        "corpus-2.txt",
        "86b66bba9b707030b1620ddec1b925bc177db90c6cc971ae36d02355b7733e57",
        (2151, 15),
        792,
        (480, 792),
    ),
    (
        "corpus-3.txt",
        "3ec74ea67873d39e8a4852cd86758a6e03e6c1c696f8a608fcfc98b31643d887",
        (2312, 951),
        1272,
        (655, 975),
    ),
    (
        "corpus-4.txt",
        "b79b8e7a515be3db00664f71e282ceb75d7adf452a177e6c20ca1abdb1a28692",
        (6632, 181),
        2503,
        (1384, 2231),
    ),
]


def test_versions_name_the_current_and_the_legacy_formula() -> None:
    assert TOKEN_ESTIMATOR_VERSION == "utf8-ascii-split-v3"
    assert LEGACY_TOKEN_ESTIMATOR_VERSION == "utf8-bytes-per-2-v1"


@pytest.mark.parametrize(("name", "sha256", "counts", "golden", "measured"), GOLDEN)
def test_corpus_estimate_equals_golden_and_covers_every_measurement(
    name: str,
    sha256: str,
    counts: tuple[int, int],
    golden: int,
    measured: tuple[int, int],
) -> None:
    data = (CORPUS / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sha256
    assert utf8_byte_counts(data) == counts
    text = data.decode("utf-8")
    first = estimate_tokens(text)
    assert first == golden
    assert estimate_tokens(text) == first
    assert estimate_tokens_for_counts(*counts) == golden
    assert first >= max(measured)


@pytest.mark.parametrize("chars", [0, 1, 2, 7, 1000])
def test_size_only_estimate_equals_the_estimate_of_non_ascii_text(chars: int) -> None:
    assert estimate_tokens_for_bytes(2 * chars) == estimate_tokens("я" * chars)
    assert estimate_tokens_for_bytes(3 * chars) == estimate_tokens("€" * chars)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "a",
        "я",
        "€",
        "🚀",
        "def plan_route(order_id: int) -> str:\n    \"\"\"Построить маршрут доставки заказа.\"\"\"\n    return f\"маршрут-{order_id}\"\n",
        "Кириллица в ADR и комментариях: " * 200,
    ],
)
def test_estimate_never_exceeds_utf8_byte_count(text: str) -> None:
    raw = text.encode("utf-8")
    estimated = estimate_tokens(text)
    assert estimated <= len(raw)
    assert estimate_tokens_for_bytes(len(raw)) <= len(raw)
    assert estimated <= estimate_tokens_for_bytes(len(raw))


def test_cyrillic_and_mixed_python_corpus_stays_within_bounded_error() -> None:
    # ADR 0044 corpus-3 (technical-russian.md, 951 non-ASCII bytes): measured Claude = 975.
    # Relative overestimation must stay within 35% (v2 was +659%).
    corpus_3 = (CORPUS / "corpus-3.txt").read_text(encoding="utf-8")
    est_3 = estimate_tokens(corpus_3)
    assert 975 <= est_3 <= int(975 * 1.35)

    # Mixed Python module with Russian docstrings and Cyrillic ADR summaries (~40 KB like #1487).
    mixed_python = (
        'def build_schedule(orders: list[dict[str, object]]) -> list[str]:\n'
        '    """Сформировать расписание маршрутов доставки по заказам клиента.\n'
        '    Учитывает окна приёмки, ограничения транспорта и приоритет маршрута.\n'
        '    """\n'
        '    return [str(item.get("id", "")) for item in orders]\n'
    ) * 120
    raw = mixed_python.encode("utf-8")
    est_mixed = estimate_tokens(mixed_python)
    assert 0.35 * len(raw) <= est_mixed <= 0.50 * len(raw)
