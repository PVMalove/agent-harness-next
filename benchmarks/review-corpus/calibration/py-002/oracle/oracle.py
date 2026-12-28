from invariant import violated
from pricing import discount_cents

if discount_cents(9999) != 0 or discount_cents(10001) != 1000:
    raise SystemExit("the discount is wrong away from the threshold")
if discount_cents(10000) != 1000:
    violated("discount-from-threshold", f"discount for 10000 cents is {discount_cents(10000)}")
