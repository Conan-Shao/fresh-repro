import pytest
from recstore import RecordError, read_record, write_record


def test_round_trip():
    record = {"id": 7, "name": "lamp"}
    assert read_record(write_record(record)) == record


@pytest.mark.parametrize("text", [None, ""])
def test_no_record(text):
    assert read_record(text) is None


def test_not_an_object():
    with pytest.raises(RecordError):
        read_record("[1, 2, 3]")
