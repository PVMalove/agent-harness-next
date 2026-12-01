"""The shared token estimator counts ASCII and non-ASCII UTF-8 bytes separately."""

from __future__ import annotations

from harness.token_estimator import (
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
