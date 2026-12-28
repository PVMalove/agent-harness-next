from contacts import Contact, merge
from invariant import violated

stored = [Contact("a", 1, "a@old.example")]
batch = [
    Contact("a", 2, "a@new.example"),
    Contact("b", 1, "b@old.example"),
    Contact("b", 2, "b@new.example"),
]
ids = [contact.contact_id for contact in merge(stored, batch)]
if len(ids) != len(set(ids)):
    violated("one-contact-per-id", f"ids after the merge: {ids}")
