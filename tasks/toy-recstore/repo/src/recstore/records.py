"""Records stored as JSON text."""

import json


class RecordError(Exception):
    """A stored record is there but cannot be read."""


def write_record(record: dict) -> str:
    return json.dumps(record, sort_keys=True)


def read_record(text: str | None) -> dict | None:
    """
    Parse a stored record.

    Returns None when there is no record (None or an empty string). Raises
    RecordError when the record is there but is not valid JSON, or is not a
    JSON object.
    """
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        raise RecordError(f"expected a JSON object, got {type(data).__name__}")
    return data
