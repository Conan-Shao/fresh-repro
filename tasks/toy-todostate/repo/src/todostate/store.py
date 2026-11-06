"""Save and load the todo list."""

from dataclasses import dataclass, field

from . import compat

FORMAT_VERSION = 2


@dataclass
class Item:
    title: str
    done: bool = False


@dataclass
class State:
    items: list[Item] = field(default_factory=list)


def dump(state: State) -> dict:
    """The state as JSON-ready data, in the current format."""
    return {
        "version": FORMAT_VERSION,
        "items": [{"title": item.title, "done": item.done} for item in state.items],
    }


def load(data) -> State:
    """
    Read data written by dump(), by this release or any earlier one.

    compat.py lists the formats earlier releases wrote.
    """
    if data["version"] > FORMAT_VERSION:
        raise ValueError(f"format {data['version']} is newer than this release understands")
    return State(items=[Item(**compat.upgrade_item(raw)) for raw in data["items"]])
