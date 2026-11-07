import pytest
from todostate import Item, State, dump, load


def test_round_trip():
    state = State(items=[Item("buy milk"), Item("call bob", done=True)])
    assert load(dump(state)) == state


def test_reads_2_0_files():
    data = {"version": 2, "items": [{"title": "buy milk", "completed": True}]}
    assert load(data) == State(items=[Item("buy milk", done=True)])


def test_rejects_newer_formats():
    with pytest.raises(ValueError):
        load({"version": 3, "items": []})
