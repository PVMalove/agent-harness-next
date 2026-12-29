from invariant import violated
from orders import Order, TransitionError

order = Order()
order.pay()
order.ship()
try:
    order.cancel()
except TransitionError:
    pass
else:
    violated("cancel-before-shipping", f"a shipped order became {order.status.value}")
