from invariant import violated
from pagination import page_count

for total, size, expected in ((20, 10, 2), (0, 10, 0), (1, 10, 1), (9, 10, 1), (11, 10, 2)):
    actual = page_count(total, size)
    if actual != expected:
        violated("page-count-minimal", f"page_count({total}, {size}) is {actual}")
