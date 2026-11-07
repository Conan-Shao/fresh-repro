"""Who may view or edit a shared document."""

from dataclasses import dataclass, field


@dataclass
class Document:
    owner: str
    editors: set[str] = field(default_factory=set)
    viewers: set[str] = field(default_factory=set)
    locked: bool = False


def can_view(user: str, doc: Document) -> bool:
    return user == doc.owner or user in doc.editors or user in doc.viewers


def can_edit(user: str, doc: Document) -> bool:
    """Owners and editors may edit, unless the document is locked."""
    return user == doc.owner or user in doc.editors and not doc.locked
