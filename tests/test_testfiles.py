"""freshrepro.testfiles：哪些文件算测试（PLAN 判分第 2 步）。"""

import pytest

from freshrepro.testfiles import is_test_file


@pytest.mark.parametrize(
    "path, expected",
    [
        ("tests/test_a.py", True),
        ("tests/helpers.py", True),  # tests/ 下的都算
        ("src/pkg/tests/data.py", True),
        ("test_a.py", True),
        ("pkg/a_test.py", True),
        ("conftest.py", True),
        ("src/pkg/conftest.py", True),
        ("src/pkg/a.py", False),
        ("src/pkg/testing.py", False),
        ("src/pkg/contest.py", False),
        ("pyproject.toml", False),
        ("tests.md", False),
        ("bin/tests", False),  # 名叫 tests 的文件不是 tests/ 目录
    ],
)
def test_is_test_file(path, expected):
    assert is_test_file(path) is expected
