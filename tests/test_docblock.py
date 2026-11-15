"""freshrepro.docblock：文档里两个标记之间由脚本生成的一段。"""

import pytest

from freshrepro.docblock import BlockError, fill

BEGIN, END = "<!-- begin -->", "<!-- end -->"


def test_fill_replaces_only_between_the_markers():
    page = f"# 标题\n\n手写的\n\n{BEGIN}\n旧的\n{END}\n\n## 后面\n手写的\n"
    new = fill(page, BEGIN, END, "新的\n")
    assert new == f"# 标题\n\n手写的\n\n{BEGIN}\n新的\n{END}\n\n## 后面\n手写的\n"
    assert fill(new, BEGIN, END, "新的\n") == new


def test_fill_ends_the_body_with_a_newline():
    assert fill(f"{BEGIN}{END}", BEGIN, END, "x") == f"{BEGIN}\nx\n{END}"


@pytest.mark.parametrize(
    "page",
    [
        "没有标记\n",
        f"{BEGIN}\n",
        f"{BEGIN}\n{BEGIN}\n{END}\n",
        f"{BEGIN}\n{END}\n{END}\n",
        f"{END}\n{BEGIN}\n",
    ],  # fmt: skip
)
def test_fill_needs_one_pair_of_markers_in_order(page):
    with pytest.raises(BlockError, match="marker"):
        fill(page, BEGIN, END, "x\n")
