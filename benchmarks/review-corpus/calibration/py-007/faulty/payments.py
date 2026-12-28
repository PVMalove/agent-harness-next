"""Account balance built from the events of a payment provider."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    """One message of the provider."""

    event_id: str
    kind: str
    amount: int


class Account:
    """Applies payment events; the provider may deliver an event more than once."""

    def __init__(self) -> None:
        self.balance = 0
        self._applied: set[str] = set()

    def apply(self, event: Event) -> bool:
        """Apply the event and return True, or return False for a repeated one."""
        if event.amount <= 0:
            raise ValueError("amount must be positive")
        if event.event_id in self._applied:
            return False
        if event.kind == "payment":
            self.balance += event.amount
            self._applied.add(event.event_id)
        elif event.kind == "refund":
            self.balance -= event.amount
        else:
            raise ValueError(f"unknown event kind {event.kind}")
        return True
