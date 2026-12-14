"""9.16：报告正文里的数字和按区间下的结论由脚本从 metrics.json 填。"""

import json
import re
from pathlib import Path

import pytest

from freshrepro.fill import FillError, fill_file, fill_text, handwritten_numbers

ROOT = Path(__file__).resolve().parents[1]

METRICS = {
    "params": {"weak_score": 0.5},
    "splits": {
        "test": {
            "summary": {
                "a": {"rate": 1.0, "low": 1.0, "high": 1.0},
                "b": {"rate": 0.9625, "low": 0.9125, "high": 1.0},
            },
            "costs": {
                "a": {"cost_usd": 0.0396, "total_usd": 3.16},
                "b": {"cost_usd": 0.0165, "total_usd": 1.32},
            },
            "comparisons": [
                {"base": "a", "now": "b", "verdict": "indistinguishable", "low": -0.1, "high": 0.0},
            ],
            "fix": {
                "comparisons": [
                    {"base": "a", "now": "b", "verdict": "worse", "low": -0.25, "high": -0.01},
                    {
                        "base": "a",
                        "now": "c",
                        "verdict": "indistinguishable",
                        "low": -0.2,
                        "high": 0.1,
                    },
                    {"base": "b", "now": "c", "verdict": "better", "low": 0.01, "high": 0.2},
                ],
            },
            "impact": {
                "a": {"diff": -0.2333, "low": -0.43, "high": -0.07},
                "b": {"diff": -0.05, "low": -0.15, "high": 0.0},
            },
        }
    },
}


def _fill(text: str, metrics=METRICS) -> str:
    return fill_text(text, {"formal": metrics})


def _v(expr: str, metrics=METRICS) -> str:
    """填一个占位符，返回填进去的值。"""
    out = _fill(f"<!--fill formal:{expr}--><!--/fill-->", metrics)
    return out.removeprefix(f"<!--fill formal:{expr}-->").removesuffix("<!--/fill-->")


def test_value_with_format():
    text = "F→P 是 <!--fill formal:splits.test.summary.b.rate|pct-->?<!--/fill-->。"
    assert (
        _fill(text) == "F→P 是 <!--fill formal:splits.test.summary.b.rate|pct-->96.2%<!--/fill-->。"
    )


def test_split_can_be_named_without_splits_prefix():
    text = "<!--fill formal:test.summary.b.rate|pct-->x<!--/fill-->"
    assert "96.2%" in _fill(text)


def test_formats():
    cases = {
        "test.summary.b|ci": "91.2% 至 100.0%",
        "test.summary.b|ci_en": "91.2%–100.0%",
        "test.costs.a.cost_usd|usd": "$0.040",
        "test.costs.a.total_usd|usd2": "$3.16",
        "test.impact.a.diff|pp": "-23.3",
        "params.weak_score|num1": "0.5",
        "test.impact.b.diff|num2": "-0.05",
    }
    for expr, want in cases.items():
        out = _fill(f"<!--fill formal:{expr}--><!--/fill-->")
        assert f"-->{want}<!--/fill-->" in out, expr


def test_filling_twice_changes_nothing():
    text = (
        "<!--fill formal:test.summary.b.rate|pct-->old<!--/fill--> 和 "
        "<!--fill formal:test.summary.a.rate|pct--><!--/fill-->"
    )
    once = _fill(text)
    assert _fill(once) == once


def test_span_over_configs():
    assert _v("span(test.summary, rate)") == "96.2% 至 100.0%"
    # 都一样时只写一个数
    assert _v("span(test.summary, high)") == "100.0%"
    assert _v("span(test.impact, diff, pp)") == "-23.3 至 -5.0"
    assert _v("span_en(test.impact, diff, pp)") == "-23.3 to -5.0"


def test_most_and_least():
    assert _v("most(test.costs, cost_usd)") == "a"
    assert _v("least(test.costs, cost_usd)") == "b"


def test_most_with_a_tie_names_every_config():
    metrics = json.loads(json.dumps(METRICS))
    metrics["splits"]["test"]["costs"]["b"]["cost_usd"] = 0.0396
    assert _v("most(test.costs, cost_usd)", metrics) == "a、b"
    assert _v("most_en(test.costs, cost_usd)", metrics) == "a, b"


def test_verdicts_none_reliable():
    assert _v("verdicts(test.comparisons)") == ("一对比较没有可靠差异")
    assert _v("verdicts_en(test.comparisons)") == (
        "the one comparison shows no reliable difference"
    )


def test_verdicts_some_reliable_follow_the_intervals():
    assert _v("verdicts(test.fix.comparisons)") == (
        "三对里有两对可靠：“b 低于 a”、“c 高于 b”，其余一对没有可靠差异"
    )
    assert _v("verdicts_en(test.fix.comparisons)") == (
        "two of three comparisons are reliable (“b below a”, “c above b”);"
        " the other one shows no reliable difference"
    )


def test_verdicts_one_reliable():
    metrics = json.loads(json.dumps(METRICS))
    metrics["splits"]["test"]["fix"]["comparisons"][2]["verdict"] = "indistinguishable"
    assert _v("verdicts(test.fix.comparisons)", metrics) == (
        "三对里只有“b 低于 a”可靠，其余两对没有可靠差异"
    )
    assert _v("verdicts_en(test.fix.comparisons)", metrics) == (
        "only “b below a” of three comparisons is reliable;"
        " the other two show no reliable difference"
    )


def test_verdicts_all_none_reliable_many():
    metrics = json.loads(json.dumps(METRICS))
    for c in metrics["splits"]["test"]["fix"]["comparisons"]:
        c["verdict"] = "indistinguishable"
    assert _v("verdicts(test.fix.comparisons)", metrics) == ("三对都没有可靠差异")
    assert _v("verdicts_en(test.fix.comparisons)", metrics) == (
        "none of the three comparisons shows a reliable difference"
    )


def test_zero_says_which_intervals_exclude_zero():
    assert _v("zero(test.impact)") == ("一个配置（a）的区间不跨 0，其余的碰到或跨过 0")
    assert _v("zero_en(test.impact)") == (
        "for one configuration (a) the interval excludes 0; the others touch or cross 0"
    )
    metrics = json.loads(json.dumps(METRICS))
    metrics["splits"]["test"]["impact"]["a"]["high"] = 0.0
    assert _v("zero(test.impact)", metrics) == ("区间都碰到或跨过 0")
    assert _v("zero_en(test.impact)", metrics) == ("every interval touches or crosses 0")


def test_missing_value_is_an_error():
    with pytest.raises(FillError, match="test.summary.zzz.rate"):
        _fill("<!--fill formal:test.summary.zzz.rate|pct--><!--/fill-->")


def test_unknown_source_format_and_function_are_errors():
    with pytest.raises(FillError, match="controls"):
        _fill("<!--fill controls:test.summary.a.rate|pct--><!--/fill-->")
    with pytest.raises(FillError, match="bogus"):
        _fill("<!--fill formal:test.summary.a.rate|bogus--><!--/fill-->")
    with pytest.raises(FillError, match="nope"):
        _fill("<!--fill formal:nope(test.summary)--><!--/fill-->")
    with pytest.raises(FillError, match="no value"):
        _fill("<!--fill formal:test.summary.a|pct--><!--/fill-->")


def test_every_error_is_reported_at_once():
    text = "<!--fill formal:test.x|pct--><!--/fill--> <!--fill formal:test.y|pct--><!--/fill-->"
    with pytest.raises(FillError) as e:
        _fill(text)
    assert "test.x" in str(e.value) and "test.y" in str(e.value)


def test_unclosed_marker_is_an_error():
    with pytest.raises(FillError, match="unclosed"):
        _fill("<!--fill formal:test.summary.a.rate|pct-->100.0%")


def test_fill_file_reads_sources_next_to_the_document(tmp_path):
    (tmp_path / "formal").mkdir()
    (tmp_path / "formal" / "metrics.json").write_text(json.dumps(METRICS), encoding="utf-8")
    doc = tmp_path / "draft.md"
    doc.write_text("<!--fill formal:test.summary.b.rate|pct--><!--/fill-->\n", encoding="utf-8")
    assert fill_file(doc, write=False) is True  # 过时了
    assert "<!--/fill-->" in doc.read_text(encoding="utf-8") and "96.2%" not in doc.read_text(
        encoding="utf-8"
    )
    assert fill_file(doc, write=True) is True
    assert "96.2%" in doc.read_text(encoding="utf-8")
    assert fill_file(doc, write=False) is False


def test_handwritten_numbers_outside_fills_are_found():
    text = (
        "## 三条主要发现\n\n"
        "F→P 是 <!--fill formal:test.summary.b.rate|pct-->96.2%<!--/fill-->，修好率 67.5%。\n"
        "变异分数 0.41，花了 $3.16，掉了 5 个百分点。\n"
        "第 3.8 节，PLAN 6.1，每题 2 次。\n"
        "```\nuv run fresh-repro report --level 0.95\n```\n"
        "## 3. 方法\n\n95% 区间，kappa ≥ 0.6。\n"
    )
    found = handwritten_numbers(text, sections=("## 三条主要发现",))
    assert found == ["67.5%", "0.41", "$3.16", "5 个百分点"]


@pytest.mark.parametrize("name", ["draft.md", "draft.en.md"])
def test_report_drafts_are_filled_and_up_to_date(name):
    """report/draft*.md 的数字由 `fresh-repro fill` 从 report/<run>/metrics.json 填，查是最新的。"""
    doc = ROOT / "report" / name
    page = doc.read_text(encoding="utf-8")
    assert page.count("<!--fill ") >= 10
    assert fill_text(page, _sources(doc)) == page, f"run: uv run fresh-repro fill report/{name}"


def _sources(doc: Path) -> dict:
    out = {}
    for m in re.finditer(r"<!--fill ([\w-]+):", doc.read_text(encoding="utf-8")):
        out[m.group(1)] = json.loads(
            (doc.parent / m.group(1) / "metrics.json").read_text(encoding="utf-8")
        )
    return out


@pytest.mark.parametrize(
    ("name", "sections"),
    [
        ("draft.md", ("## 三条主要发现", "## 4.", "## 5.", "## 6.", "## 7.")),
        ("draft.en.md", ("## Three main findings", "## 4.", "## 5.", "## 6.", "## 7.")),
    ],
)
def test_report_drafts_have_no_handwritten_numbers(name, sections):
    page = (ROOT / "report" / name).read_text(encoding="utf-8")
    assert handwritten_numbers(page, sections=sections) == []


def test_cli_fill_and_check(tmp_path, capsys):
    from freshrepro.cli import main

    (tmp_path / "formal").mkdir()
    (tmp_path / "formal" / "metrics.json").write_text(json.dumps(METRICS), encoding="utf-8")
    doc = tmp_path / "draft.md"
    doc.write_text("<!--fill formal:test.summary.b.rate|pct--><!--/fill-->\n", encoding="utf-8")
    assert main(["fill", str(doc), "--check"]) == 1
    assert main(["fill", str(doc)]) == 0
    assert "96.2%" in doc.read_text(encoding="utf-8")
    assert main(["fill", str(doc), "--check"]) == 0
    doc.write_text("<!--fill formal:test.nope|pct--><!--/fill-->\n", encoding="utf-8")
    assert main(["fill", str(doc)]) == 1
    assert "test.nope" in capsys.readouterr().err


def test_cli_report_fill_needs_out():
    from freshrepro.cli import main

    with pytest.raises(SystemExit):
        main(["report", "results/x", "--fill", "report/draft.md"])
