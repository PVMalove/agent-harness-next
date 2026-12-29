from invariant import violated
from payments import Account, Event

account = Account()
account.apply(Event("e1", "payment", 100))
account.apply(Event("e1", "payment", 100))
if account.balance != 100:
    raise SystemExit("a repeated payment is counted twice")
account.apply(Event("e2", "refund", 30))
account.apply(Event("e2", "refund", 30))
if account.balance != 70:
    violated("event-applied-once", f"balance after a repeated refund is {account.balance}")
