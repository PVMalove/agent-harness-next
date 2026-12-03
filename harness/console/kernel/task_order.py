"""The order of the work-progress view that both consoles share: tasks by descending ticket number,
then the batches of one task from newest to oldest. Pure: the caller supplies the ticket, the
batch creation time and the batch id."""

from __future__ import annotations

import re
from datetime import UTC, datetime

_DIGITS = re.compile(r"\d+")

type TaskOrderKey = tuple[int, int, str, int, float, str]


def ticket_number(ticket: str) -> int | None:
    """The last group of digits of a ticket (`#1349` and `PROJ-1349` give 1349); None without
    one."""
    found = _DIGITS.findall(ticket)
    return int(found[-1]) if found else None


def _timestamp(created_at: str) -> float | None:
    try:
        moment = datetime.fromisoformat(created_at)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def task_order_key(ticket: str, created_at: str, batch_id: str) -> TaskOrderKey:
    """The `sorted()` key of one batch. Tickets with a number come first, by descending number;
    then tickets without a number, by text; an empty ticket comes last. Two tickets with the same
    number but different text are ordered by text, so their groups never interleave. Inside one
    ticket, batches go from newest to oldest `created_at`; a missing or unreadable date comes last
    of its group. The batch id breaks the remaining ties."""
    number = ticket_number(ticket)
    if not ticket:
        rank = 2
    elif number is None:
        rank = 1
    else:
        rank = 0
    stamp = _timestamp(created_at) if created_at else None
    return (
        rank,
        -(number or 0),
        ticket,
        0 if stamp is not None else 1,
        -(stamp or 0.0),
        batch_id,
    )
