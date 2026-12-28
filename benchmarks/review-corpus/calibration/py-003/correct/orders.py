"""The life cycle of an order."""

from enum import Enum


class Status(Enum):
    """States of an order."""

    NEW = "new"
    PAID = "paid"
    SHIPPED = "shipped"
    CANCELLED = "cancelled"


class TransitionError(Exception):
    """The order cannot move to the requested state."""


class Order:
    """An order that is paid, then shipped, or cancelled on the way."""

    def __init__(self) -> None:
        self.status = Status.NEW
        self.refund_due = False

    def pay(self) -> None:
        """Record the payment."""
        if self.status is not Status.NEW:
            raise TransitionError(f"cannot pay an order that is {self.status.value}")
        self.status = Status.PAID

    def ship(self) -> None:
        """Hand the order to the carrier."""
        if self.status is not Status.PAID:
            raise TransitionError(f"cannot ship an order that is {self.status.value}")
        self.status = Status.SHIPPED

    def cancel(self) -> None:
        """Cancel the order; a paid order gets a refund."""
        if self.status not in (Status.NEW, Status.PAID):
            raise TransitionError(f"cannot cancel an order that is {self.status.value}")
        self.refund_due = self.status is Status.PAID
        self.status = Status.CANCELLED
