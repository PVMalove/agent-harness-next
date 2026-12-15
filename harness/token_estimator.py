"""Общий консервативный контракт оценки размера полезной нагрузки для переносимых ресурсов."""

from __future__ import annotations

LEGACY_TOKEN_ESTIMATOR_VERSION = "utf8-bytes-per-2-v1"
TOKEN_ESTIMATOR_VERSION = "utf8-ascii-split-v3"

# ADR 0044 (#1487), «Коэффициенты оценщика»: токены на байт в миллионных долях, чтобы `ceil`
# считался целочисленно и совпадал с golden-значениями без ошибки округления float.
# Оба коэффициента не превышают 1.0 токена на байт UTF-8 (физический предел byte-level BPE),
# а `NON_ASCII_MICROTOKENS_PER_BYTE >= ASCII_MICROTOKENS_PER_BYTE`, поэтому оценка по размеру
# остаётся верхней границей для любой полезной нагрузки.
ASCII_MICROTOKENS_PER_BYTE = 365_000
NON_ASCII_MICROTOKENS_PER_BYTE = 450_000
_MICROTOKENS_PER_TOKEN = 1_000_000

_NON_ASCII = bytes(range(128, 256))


def utf8_byte_counts(data: bytes) -> tuple[int, int]:
    """Вернуть число ASCII-байтов и не-ASCII-байтов в полезной нагрузке UTF-8."""
    ascii_bytes = len(data.translate(None, _NON_ASCII))
    return ascii_bytes, len(data) - ascii_bytes


def estimate_tokens_for_counts(ascii_bytes: int, non_ascii_bytes: int) -> int:
    """Вернуть оценку токенов для полезной нагрузки с заданными числами ASCII- и не-ASCII-байтов.

    Оценка — `ceil(k_ascii * ascii_bytes + k_non_ascii * non_ascii_bytes)` с коэффициентами
    ADR 0044 в целочисленной арифметике.
    """
    microtokens = (
        ASCII_MICROTOKENS_PER_BYTE * ascii_bytes
        + NON_ASCII_MICROTOKENS_PER_BYTE * non_ascii_bytes
    )
    return -(-microtokens // _MICROTOKENS_PER_TOKEN)


def estimate_tokens(text: str) -> int:
    """Вернуть детерминированную консервативную оценку токенов без токенизатора провайдера.

    Коэффициенты ADR 0044 для ASCII- и не-ASCII-байтов UTF-8 покрывают замеры Codex и Claude Code
    на зафиксированном корпусе. Это ограничение бюджета полезной нагрузки, а не оценка биллинга
    провайдера.
    """
    return estimate_tokens_for_counts(*utf8_byte_counts(text.encode("utf-8")))


def estimate_tokens_for_bytes(byte_count: int) -> int:
    """Вернуть оценку для `byte_count` байт UTF-8, когда известен только размер.

    Без содержимого все байты считаются не-ASCII: это верхняя граница оценки.
    """
    return estimate_tokens_for_counts(0, byte_count)
