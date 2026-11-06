"""
What earlier releases wrote, and how to read it.

1.x   a bare list of titles: ["buy milk", "call bob"]
2.0   {"version": 2, "items": [{"title": ..., "completed": ...}]}
2.1+  the same, with "completed" renamed to "done"
"""


def upgrade_item(raw: dict) -> dict:
    """An item as 2.0 or later wrote it, in the current shape."""
    item = dict(raw)
    if "completed" in item:
        item["done"] = item.pop("completed")
    return item
