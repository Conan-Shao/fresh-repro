"""文档里由脚本生成的一段：两个标记之间的内容由脚本写，标记外是手写的。

数据卡的统计（fresh-repro dataset card）、报告初稿的设置（fresh-repro frozen settings）都用它。
这样文档里的数字和设置总是从同一个来源算出来，单测查它们是不是最新的。
"""

from __future__ import annotations


class BlockError(ValueError):
    pass


def fill(page: str, begin: str, end: str, body: str) -> str:
    """把 page 里 begin 和 end 之间换成 body，其余不动。begin、end 各要正好一个，begin 在前。"""
    if page.count(begin) != 1 or page.count(end) != 1:
        raise BlockError(f"need exactly one pair of markers: {begin!r} and {end!r}")
    head, rest = page.split(begin)
    if end not in rest:
        raise BlockError(f"markers out of order: {end!r} comes before {begin!r}")
    _, tail = rest.split(end)
    if not body.endswith("\n"):
        body += "\n"
    return f"{head}{begin}\n{body}{end}{tail}"


__all__ = ["BlockError", "fill"]
