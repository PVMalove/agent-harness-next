"""Общий консервативный контракт оценки размера полезной нагрузки для переносимых ресурсов."""

from __future__ import annotations

TOKEN_ESTIMATOR_VERSION = "utf8-bytes-per-2-v1"

_NON_ASCII = bytes(range(128, 256))


def utf8_byte_counts(data: bytes) -> tuple[int, int]:
    """Вернуть число ASCII-байтов и не-ASCII-байтов в полезной нагрузке UTF-8."""
    ascii_bytes = len(data.translate(None, _NON_ASCII))
    return ascii_bytes, len(data) - ascii_bytes


def estimate_tokens_for_counts(ascii_bytes: int, non_ascii_bytes: int) -> int:
    """Вернуть оценку токенов для полезной нагрузки с заданными числами ASCII- и не-ASCII-байтов."""
    return (ascii_bytes + non_ascii_bytes + 1) // 2


def estimate_tokens(text: str) -> int:
    """Вернуть детерминированную консервативную оценку токенов без токенизатора провайдера.

    Два байта UTF-8 на токен оставляют запас для кода, идентификаторов и символов non-ASCII.
    Это ограничение бюджета полезной нагрузки, а не оценка биллинга провайдера.
    """
    return estimate_tokens_for_counts(*utf8_byte_counts(text.encode("utf-8")))


def estimate_tokens_for_bytes(byte_count: int) -> int:
    """Вернуть оценку для `byte_count` байт UTF-8, когда известен только размер.

    Без содержимого все байты считаются не-ASCII: это верхняя граница оценки.
    """
    return estimate_tokens_for_counts(0, byte_count)
