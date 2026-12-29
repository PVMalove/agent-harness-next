"""Paging of a list for an API response."""

from collections.abc import Sequence


def page_count(total_items: int, page_size: int) -> int:
    """Return how many pages are needed to show every item."""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    if total_items < 0:
        raise ValueError("total_items must not be negative")
    return (total_items + page_size - 1) // page_size


def page_items(items: Sequence[str], page: int, page_size: int) -> list[str]:
    """Return the items of one page; pages are numbered from 1."""
    if page < 1:
        raise ValueError("page must be 1 or greater")
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    start = (page - 1) * page_size
    return list(items[start : start + page_size])
