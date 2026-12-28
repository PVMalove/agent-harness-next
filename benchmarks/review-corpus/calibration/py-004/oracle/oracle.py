from invariant import violated
from wallet import InsufficientFunds, Wallet

wallet = Wallet(100)
wallet.reserve("first", 60)
try:
    wallet.reserve("second", 60)
except InsufficientFunds:
    pass
if wallet.reserved > wallet.balance:
    violated("reserved-within-balance", f"reserved {wallet.reserved} of {wallet.balance}")
