"""报告的图用的中文字体（9.17）：Noto Sans SC 截出来的一部分，改名 FreshRepro Sans SC。

图里的文字转成路径，字体跟着仓库走，换台机器画出来也一字不差。字形是 scripts/subset_fonts.py
截的：可打印的 ASCII、EXTRA 里的符号，和 FIGURE_TEXT_MODULES 里出现过的非 ASCII 字符。
图里出现了字体里没有的字时 missing() 能查出来，figures 画图时报错，不悄悄画成方框。
许可证：SIL OFL 1.1，全文在 OFL.txt。
"""

from __future__ import annotations

import functools
import string
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAMILY = "FreshRepro Sans SC"
FILES = {"regular": "FreshReproSansSC-Regular.ttf", "bold": "FreshReproSansSC-Bold.ttf"}

FIGURE_TEXT_MODULES = (
    "figures.py",
    "behavior.py",
    "attribution.py",
    "report.py",
    "stats.py",
    "cleanup/rules.py",
    "cleanup/report.py",
)
"""图里的文字从这几个模块来（标题、面板名、图例、类别名），它们源码里的非 ASCII 字符都截进字体。"""

EXTRA = "→−–—·×…“”‘’（），、：；。％＄≥≤±"
"""常用的符号，源码里暂时没有也留着。"""


def wanted_chars() -> set[str]:
    """截字体要留的字符。"""
    chars = set(string.printable) - set("\t\n\r\x0b\x0c")
    chars |= set(EXTRA)
    root = HERE.parent
    for name in FIGURE_TEXT_MODULES:
        chars |= {c for c in (root / name).read_text(encoding="utf-8") if ord(c) > 127}
    return chars


def path(weight: str = "regular") -> Path:
    return HERE / FILES[weight]


@functools.cache
def covered() -> frozenset[str]:
    """两个字重都有的字符。"""
    from fontTools.ttLib import TTFont

    sets = []
    for weight in FILES:
        with TTFont(path(weight), lazy=True) as font:
            sets.append({chr(c) for c in font.getBestCmap()})
    return frozenset(set.intersection(*sets))


def missing(text: str) -> list[str]:
    """text 里字体没有的字符（空白不算），按出现的顺序，不重复。"""
    have = covered()
    out: list[str] = []
    for c in text:
        if not c.isspace() and c not in have and c not in out:
            out.append(c)
    return out


@functools.cache
def register() -> str:
    """把两个字重加进 matplotlib 的字体表（只加一次），返回字体族名。"""
    from matplotlib import font_manager

    for weight in FILES:
        font_manager.fontManager.addfont(str(path(weight)))
    return FAMILY


__all__ = ["EXTRA", "FAMILY", "FILES", "FIGURE_TEXT_MODULES", "covered", "missing", "path",
           "register", "wanted_chars"]  # fmt: skip
