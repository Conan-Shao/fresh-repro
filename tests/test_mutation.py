"""freshrepro.mutation：只变异 fix.patch 改到的函数（PLAN 判分第 6 步）。"""

import ast

import pytest

from freshrepro.mutation import Mutant, function_spans, mutants, sample

SOURCE = '''\
"""Module docstring."""

LIMIT = 10


def outside(a, b):
    return a + b


class Box:
    def size(self, n):
        """Docstring is not mutated."""
        if n < 0 or n > LIMIT:
            return None
        if not self.ok:
            return False
        return n * 2 - 1


def last(x):
    return x == 3
'''


def labels(found: list[Mutant]) -> list[str]:
    return [m.what for m in found]


def test_function_spans_find_the_enclosing_function():
    spans = function_spans(SOURCE, {13})
    assert [(s.name, s.start, s.end) for s in spans] == [("Box.size", 11, 17)]


def test_function_spans_ignore_lines_outside_functions():
    assert function_spans(SOURCE, {3}) == []


def test_function_spans_innermost_only():
    source = "def outer():\n    def inner():\n        return 1\n    return inner\n"
    assert [s.name for s in function_spans(source, {3})] == ["outer.inner"]
    assert [s.name for s in function_spans(source, {4})] == ["outer"]


def test_operators_of_plan_step_6():
    found = labels(mutants(SOURCE, "src/box.py", function_spans(SOURCE, {13})))
    # 比较符
    assert "< → <=" in found and "> → >=" in found
    # 算术符
    assert "* → /" in found and "- → +" in found
    # 布尔取反
    assert "or → and" in found and "not x → x" in found and "False → True" in found
    # 常量加减一
    assert "0 → 1" in found and "0 → -1" in found and "2 → 3" in found and "2 → 1" in found
    # return 改 None
    assert "return … → return None" in found


def test_only_the_selected_function_is_mutated():
    found = mutants(SOURCE, "src/box.py", function_spans(SOURCE, {13}))
    assert found and all(11 <= m.line <= 17 for m in found)
    assert "== → !=" not in labels(found)  # last() 不在范围里
    assert "+ → -" not in labels(found)  # outside() 也不在


def test_docstrings_and_return_none_are_left_alone():
    found = mutants(SOURCE, "src/box.py", function_spans(SOURCE, {13}))
    assert not any("Docstring" in m.what for m in found)
    # `return None` 本来就是 None，不再生成变异
    assert sum(m.what == "return … → return None" for m in found) == 2


def test_each_mutant_is_valid_python_with_one_change():
    for m in mutants(SOURCE, "src/box.py", function_spans(SOURCE, {13})):
        ast.parse(m.source)
        assert m.source != ast.unparse(ast.parse(SOURCE))


def test_mutants_are_deterministic():
    spans = function_spans(SOURCE, {13})
    assert mutants(SOURCE, "x.py", spans) == mutants(SOURCE, "x.py", spans)


@pytest.mark.parametrize("n, limit, expected", [(5, 20, 5), (40, 20, 20), (21, 20, 20), (0, 20, 0)])
def test_sample_size(n, limit, expected):
    items = [Mutant("f.py", i, str(i), "") for i in range(n)]
    assert len(sample(items, limit)) == expected


def test_sample_spreads_evenly_and_is_stable():
    items = [Mutant("f.py", i, str(i), "") for i in range(40)]
    chosen = sample(items, 20)
    assert chosen == sample(items, 20)
    assert [m.line for m in chosen] == list(range(0, 40, 2))
