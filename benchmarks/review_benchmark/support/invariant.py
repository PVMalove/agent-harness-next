"""Report a broken invariant: import `violated` and call it when the check fails."""

import os
import sys
from typing import NoReturn


def violated(invariant_id: str, message: str) -> NoReturn:
    """Print the marker line and end the process with code 10."""
    print(f"INVARIANT-VIOLATED: {invariant_id}: {message}", flush=True)
    sys.stderr.flush()
    # os._exit: a handler in the checked code cannot swallow the result.
    os._exit(10)
