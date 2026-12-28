"""Synchronisation of contacts with an external address book."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Contact:
    """One contact; a higher revision is newer."""

    contact_id: str
    revision: int
    email: str


def merge(existing: list[Contact], incoming: list[Contact]) -> list[Contact]:
    """Return one contact per id, the newest one, in the order of first appearance."""
    result = list(existing)
    positions = {contact.contact_id: index for index, contact in enumerate(existing)}
    for contact in incoming:
        position = positions.get(contact.contact_id)
        if position is None:
            positions[contact.contact_id] = len(result)
            result.append(contact)
        elif contact.revision > result[position].revision:
            result[position] = contact
    return result
