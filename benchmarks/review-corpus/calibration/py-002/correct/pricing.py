"""Order totals with a volume discount."""

from dataclasses import dataclass

DISCOUNT_THRESHOLD_CENTS = 100_00
DISCOUNT_PERCENT = 10


@dataclass(frozen=True)
class Line:
    """One order line."""

    unit_price_cents: int
    quantity: int


def subtotal_cents(lines: list[Line]) -> int:
    """Return the sum of the lines before any discount."""
    return sum(line.unit_price_cents * line.quantity for line in lines)


def discount_cents(subtotal: int) -> int:
    """Return the discount for a subtotal, rounded down to a whole cent."""
    if subtotal >= DISCOUNT_THRESHOLD_CENTS:
        return subtotal * DISCOUNT_PERCENT // 100
    return 0


def total_cents(lines: list[Line]) -> int:
    """Return the amount the customer pays."""
    subtotal = subtotal_cents(lines)
    return subtotal - discount_cents(subtotal)
