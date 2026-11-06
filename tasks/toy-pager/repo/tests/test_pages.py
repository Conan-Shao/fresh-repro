import pytest
from pager import page, page_count


def test_exact_multiple():
    assert page_count(9, 3) == 3
    assert page(list(range(1, 10)), 3, 3) == [7, 8, 9]


def test_empty():
    assert page_count(0, 10) == 0
    assert page([], 1, 10) == []


def test_first_page():
    assert page(list(range(1, 10)), 1, 3) == [1, 2, 3]


def test_past_the_end():
    assert page(list(range(1, 10)), 4, 3) == []


def test_rejects_bad_arguments():
    with pytest.raises(ValueError):
        page_count(5, 0)
    with pytest.raises(ValueError):
        page([1], 0, 10)
