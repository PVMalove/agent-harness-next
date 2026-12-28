"""Product ratings for the catalogue page."""

from collections.abc import Iterable

LOWEST, HIGHEST = 1, 5


def valid_ratings(values: Iterable[int]) -> list[int]:
    """Keep the ratings from 1 to 5."""
    return [value for value in values if LOWEST <= value <= HIGHEST]


def average_rating(values: Iterable[int]) -> float | None:
    """Return the mean of the valid ratings with one decimal place."""
    ratings = valid_ratings(values)
    if not ratings:
        return None
    return round(sum(ratings) / len(ratings), 1)


def rating_label(values: Iterable[int]) -> str:
    """Return the text for the catalogue page."""
    average = average_rating(values)
    return "No ratings yet" if average is None else f"{average} of {HIGHEST}"
