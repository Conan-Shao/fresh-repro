from qsparse import build_query, parse_query


def test_pairs():
    assert parse_query("a=1&b=two") == {"a": "1", "b": "two"}


def test_leading_question_mark_and_empty_pairs():
    assert parse_query("?a=1&&b=2&") == {"a": "1", "b": "2"}


def test_key_without_value():
    assert parse_query("flag&a=1") == {"flag": "", "a": "1"}


def test_decoding():
    assert parse_query("q=hello+world&path=%2Ftmp") == {"q": "hello world", "path": "/tmp"}


def test_round_trip():
    params = {"expr": "a=b", "name": "x y"}
    assert parse_query(build_query(params)) == params
