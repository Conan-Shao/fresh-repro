"""freshrepro.testfiles：哪些文件算测试（PLAN 判分第 2 步）。"""

import pytest

from freshrepro.testfiles import is_test_data_file, is_test_file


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
        # 测试目录不分大小写（11.25 决定 P7）：fonttools 的测试在 Tests/ 下，数据文件也算测试
        ("Tests/ttLib/data/font.ttx", True),
        ("Tests/feaLib/builder_test.py", True),
        ("lib/TESTS/case.json", True),
        ("Lib/fontTools/ttLib/tables/_testtools.py", False),
        ("bin/Tests", False),
    ],
)
def test_is_test_file(path, expected):
    assert is_test_file(path) is expected


@pytest.mark.parametrize(
    "path, expected",
    [
        ("tests/fixtures/optimizer/canonicalize.sql", True),
        ("Tests/data/schema.json", True),  # 测试目录不分大小写
        ("tests/main/test_main.refs", True),
        ("tests/test_core.py", False),
        ("tests/conftest.py", False),
        ("src/pkg/data.json", False),  # 不在测试目录里：是源码那边的
        ("test_core.py", False),
    ],
)
def test_is_test_data_file(path, expected):
    """9.7：测试目录里不是 Python 的文件（夹具、期望输出）。"""
    assert is_test_data_file(path) is expected
