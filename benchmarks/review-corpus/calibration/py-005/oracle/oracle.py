from invariant import violated
from ratings import average_rating

if average_rating([4, 5]) != 4.5:
    raise SystemExit("the average of real ratings is wrong")
if average_rating([]) is not None:
    violated("no-ratings-no-average", f"average_rating([]) is {average_rating([])}")
