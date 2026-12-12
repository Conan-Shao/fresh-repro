"""8.4 文章（report/article.md）：数据全部引用生成的报告，不手写数字（CLAUDE.md）。

文章里的数据只有这几种写法，每个都要在 report/formal/report.md 里原样出现：
- 百分数，一位小数：67.5%
- 带符号的百分点，一位小数：−23.3（报告里的负号是 U+2212）
- 变异分数，两位小数：0.45
- 括号里的次数和占比：35（43.8%）这种由上面的百分数覆盖
别的数字（PLAN 编号、年份、几道题）不受这条限制，但写之前也要对过报告。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTICLE = ROOT / "report" / "article.md"
REPORT = ROOT / "report" / "formal" / "report.md"

DATA = re.compile(r"[−+]\d+\.\d(?!\d)|(?<![\d.])\d+\.\d%|(?<![\d.])0\.\d\d(?!\d)")


def data_numbers(text: str) -> list[str]:
    return DATA.findall(text)


def test_data_numbers_finds_the_three_forms():
    text = "修好率 67.5%，差 −23.3 个点，变异分数 0.45；PLAN 9.4、2026 年、40 题不算"
    assert data_numbers(text) == ["67.5%", "−23.3", "0.45"]


def test_every_number_in_the_article_comes_from_the_report():
    article = ARTICLE.read_text(encoding="utf-8")
    report = REPORT.read_text(encoding="utf-8")
    numbers = data_numbers(article)
    assert numbers, "the article quotes no data at all"
    missing = sorted({n for n in numbers if n not in report})
    assert not missing, f"not in report/formal/report.md: {missing}"


def test_the_article_links_the_report():
    article = ARTICLE.read_text(encoding="utf-8")
    assert "formal/report.md" in article and "draft.md" in article
