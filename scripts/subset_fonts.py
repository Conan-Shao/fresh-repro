"""9.17：从 Noto Sans SC 截出报告的图要用的字形，写到 src/freshrepro/fonts/。

图里的文字转成路径（SVG 一字不差，不依赖看图机器上的字体），所以字体要跟着仓库走。完整的
Noto Sans SC 一个字重 10 MB，这里只留：可打印的 ASCII、几个常用符号，和图里的文字可能用到的
那几个模块里出现过的非 ASCII 字符（FIGURE_TEXT_MODULES）。改了图里的中文、出现了新字时重跑：

    uv run python scripts/subset_fonts.py <NotoSansSC_400Regular.ttf> <NotoSansSC_700Bold.ttf>

源字体从 npm 的 @expo-google-fonts/noto-sans-sc 取（Google Fonts 的同一份字体，SIL OFL 1.1）：

    npm pack @expo-google-fonts/noto-sans-sc@0.4.4

许可证要求改过的字体不用保留字体名（Reserved Font Name 'Source'），截过的字体改名叫
FreshRepro Sans SC；版权和许可证信息照留，许可证全文在 fonts/OFL.txt。
tests/test_figures.py 查图里会用到的字都在截出的字体里，画图时缺字会报错。
"""

from __future__ import annotations

import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freshrepro.fonts import FAMILY, FILES, wanted_chars  # noqa: E402

OUT = ROOT / "src" / "freshrepro" / "fonts"


def _rename(font: TTFont, weight: str) -> None:
    """字体族名、全名、PostScript 名换成 FAMILY（OFL：改过的字体不用原名里的保留字）。"""
    style = "Bold" if weight == "bold" else "Regular"
    names = {
        1: FAMILY,
        2: style,
        3: f"{FAMILY.replace(' ', '')}-{style};subset of Noto Sans SC",
        4: f"{FAMILY} {style}",
        6: f"{FAMILY.replace(' ', '')}-{style}",
        16: FAMILY,
        17: style,
    }
    table = font["name"]
    for record in list(table.names):
        if record.nameID in names:
            table.removeNames(nameID=record.nameID)
    for name_id, text in names.items():
        table.setName(text, name_id, 3, 1, 0x409)
        table.setName(text, name_id, 1, 0, 0)


def subset_one(source: Path, weight: str) -> Path:
    options = subset.Options()
    options.name_IDs = ["*"]  # 版权、许可证这些名字照留
    options.name_languages = ["*"]
    options.hinting = False  # 转成路径用不上，去掉更小
    options.notdef_outline = True
    options.recalc_timestamp = False  # 同样的输入写出一样的文件
    font = TTFont(source, recalcTimestamp=False)  # head.modified 照留源字体的，不写今天
    sub = subset.Subsetter(options)
    sub.populate(text="".join(sorted(wanted_chars())))
    sub.subset(font)
    _rename(font, weight)
    out = OUT / FILES[weight]
    font.save(out)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    for source, weight in zip(argv, ("regular", "bold"), strict=True):
        out = subset_one(Path(source), weight)
        print(f"{out.relative_to(ROOT)}: {out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
