"""The shared look of a worker session: a role label, the ticket, the dispatch and a status caption.

The dashboard's session list and the worker view's session list build their cards here, so a role
and a state read the same on both. Status is never colour alone: the caption is the status symbol
plus words, and the role label is the role's name."""

from __future__ import annotations

from datetime import datetime
import unicodedata

from rich.table import Table
from rich.text import Text

from ..kernel import brand
from ..kernel.duration import compact_duration
from ..kernel.status import Status, session_status
from . import icons


# The width of the role column of a session card: `code-review`, the longest pipeline role (#1388).
ROLE_WIDTH = 11


def role_label(role: str) -> Text:
    """The role name in its own colour; a role outside `brand.ROLE_COLORS` is shown plainly in the muted tone.
    Trailing padding does not change the colour."""
    color = brand.ROLE_COLORS.get(role.rstrip(), brand.PALETTE["muted"])
    return Text(role, style=f"bold {color}")


def status_caption(status: Status, language: str) -> Text:
    """The status as symbol plus words, in the status colour."""
    return Text(icons.render_status(status, language), style=status.color)


def session_card(
    *,
    role: str,
    dispatch_id: str,
    state: str,
    moment: str = "",
    outcome: str = "",
    deleting: bool = False,
    fast_implement: bool = False,
) -> Text:
    """One line: the status icon, the role, the short dispatch and `moment` (its start while it
    runs, its end once finished). The group line above carries the task and the batch. A failed
    or blocked report `outcome` picks that icon; a batch marked for deletion shows the trash icon
    instead of the status (#1388). A direct /fast-implement run carries its badge. The help
    screen's legend names every icon."""
    status = session_status(state, outcome)
    # One line, never wrapped: a list too narrow cuts the moment rather than adding a second line.
    card = Text(no_wrap=True, overflow="ellipsis")
    if deleting:
        card.append(icons.DELETE, style=brand.PALETTE["error"])
    else:
        card.append(icons.status_symbol(status), style=status.color)
    card.append(" ")
    # The role is padded to one width, so the dispatches and moments of a list line up.
    card.append_text(role_label(role.ljust(ROLE_WIDTH)))
    if fast_implement:
        card.append(" /fast-implement", style=brand.PALETTE["primary"])
    card.append(f" {brand.short_dispatch(dispatch_id)}", style=brand.PALETTE["muted"])
    if moment:
        card.append(f" {moment}", style=brand.PALETTE["muted"])
    return card


def elapsed_text(start: datetime | None, now: datetime, language: str) -> str:
    """How long ago `start` was, in the largest unit of `compact_duration`: `2 мин`, `3 ч`,
    `2 дн` — as the web console cuts an age; empty when the start is unknown or later than `now`."""
    if start is None or start > now:
        return ""
    whole = compact_duration(int((now - start).total_seconds()), language)
    return " ".join(whole.split()[:2])


def session_row(
    *,
    ticket: str,
    role: str,
    dispatch_id: str,
    state: str,
    language: str,
    elapsed: str,
    title: str = "",
    narrow: bool = False,
) -> Table:
    """One line per session: ticket and role, the dispatch (cut to the room left), the status
    caption and how long ago the dispatch was recorded."""
    # Fixed widths for all but the dispatch, so the rows of a list line up in columns.
    row = Table.grid(expand=True, padding=(0, 1))
    row.add_column(min_width=16, no_wrap=True)
    row.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    row.add_column(width=22, no_wrap=True, overflow="ellipsis")
    row.add_column(width=6, justify="right", no_wrap=True)
    identity = Text(ticket, style=f"bold {brand.PALETTE['foreground']}")
    identity.append(" ")
    identity.append_text(role_label(role))
    title = " ".join(
        "".join(
            " " if unicodedata.category(char).startswith("C") else char
            for char in title
        ).split()
    )
    description = brand.short_dispatch(dispatch_id)
    if title and not narrow:
        # A dispatch ID of another form must leave room for the title in the home column.
        description = f"{brand.shorten(description, 16)} · {title}"
    row.add_row(
        identity,
        Text(description, style=brand.PALETTE["muted"]),
        status_caption(session_status(state), language),
        Text(elapsed, style=brand.PALETTE["muted"]),
    )
    return row
