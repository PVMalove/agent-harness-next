"""A wallet that reserves money before it is spent."""


class InsufficientFunds(Exception):
    """The wallet does not have enough free money."""


class Wallet:
    """Holds a balance; a part of it can be reserved for pending purchases."""

    def __init__(self, balance: int) -> None:
        if balance < 0:
            raise ValueError("balance must not be negative")
        self.balance = balance
        self._holds: dict[str, int] = {}

    @property
    def reserved(self) -> int:
        """The sum of all open reservations."""
        return sum(self._holds.values())

    def reserve(self, hold_id: str, amount: int) -> None:
        """Reserve money for one purchase."""
        if amount <= 0:
            raise ValueError("amount must be positive")
        if hold_id in self._holds:
            raise ValueError(f"reservation {hold_id} already exists")
        if amount > self.balance - self.reserved:
            raise InsufficientFunds(hold_id)
        self._holds[hold_id] = amount

    def capture(self, hold_id: str) -> None:
        """Spend the reserved money."""
        self.balance -= self._holds.pop(hold_id)

    def release(self, hold_id: str) -> None:
        """Return the reserved money to the free part."""
        self._holds.pop(hold_id)
