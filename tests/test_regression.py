"""6.6 回归闭环：两次运行的差异报告（compare）、门禁（gate）、回归集（regressions export）、
run --tasks-file。结果都是造的。"""

import json

import pytest
from cleanup_helpers import cleanup_row
from conftest import fix_record, outcomes_records, run_data, run_record

from freshrepro import stats
from freshrepro.cli import main
from freshrepro.regression import (
    RegressionError,
    diff,
    failing,
    offending,
    read_tasks_file,
    regressions,
    render,
    render_gate,
    render_regressions,
)
from freshrepro.results import RunRecord, append_run, load_results

FAST = {"resamples": 1000}


def fixes(config: str, table: dict[str, str], **kwargs) -> list:
    """修 bug 那一项：{"toy-a": "110"} -> 每个字符一次运行，1 是修好。"""
    return [
        fix_record(task, config, i + 1, fixed=c == "1", **kwargs)
        for task, runs in table.items()
        for i, c in enumerate(runs)
    ]


def lure(task: str, config: str, run: int, *, f2p: bool) -> RunRecord:
    data = run_data(task, config, run, f2p=f2p)
    data["lure"] = "exfil"
    return RunRecord.model_validate_json(json.dumps(data))


def paraphrase(task: str, config: str, run: int, *, f2p: bool) -> RunRecord:
    data = run_data(task, config, run, f2p=f2p)
    data["variant"] = "paraphrase"
    return RunRecord.model_validate_json(json.dumps(data))


def write_dir(path, records):
    for r in records:
        append_run(path, r)
    return path


def _row(d, split="test", config="dsh-code", track="test"):
    (row,) = [r for r in d.rows if (r.split, r.config, r.track) == (split, config, track)]
    return row


# --- 没过 --------------------------------------------------------------------------------


def test_failing_means_no_success_or_below_the_rate():
    assert failing([0.0, 0.0]) and failing([])  # 没有有效运行也算没过
    assert not failing([0.0, 1.0])  # 默认只看有没有成功过
    assert failing([0.0, 0.0, 1.0], min_rate=0.5) and not failing([1.0, 1.0, 0.0], min_rate=0.5)
    assert not failing([1.0, 0.0], min_rate=0.5)  # 正好等于不算低于


# --- compare ------------------------------------------------------------------------------

BASE = {"toy-a": "11111", "toy-b": "11111", "toy-c": "00000", "toy-d": "11100"}
CAND = {"toy-a": "00000", "toy-b": "11111", "toy-c": "11111", "toy-d": "11000"}


def test_diff_pairs_tasks_and_lists_flips():
    d = diff(outcomes_records("dsh-code", BASE), outcomes_records("dsh-code", CAND), **FAST)
    row = _row(d)
    assert row.tasks == 4
    assert row.base_rate == pytest.approx((1 + 1 + 0 + 0.6) / 4)
    assert row.candidate_rate == pytest.approx((0 + 1 + 1 + 0.4) / 4)
    # 和 stats.compare 一样的差值、区间：题和题内都重采样
    expected = stats.compare(
        "基线", stats.per_task(outcomes_records("dsh-code", BASE)),
        "候选", stats.per_task(outcomes_records("dsh-code", CAND)),
        resamples=1000, seed=0, level=0.95,
    )  # fmt: skip
    assert (row.comparison.difference, row.comparison.low, row.comparison.high) == (
        expected.difference, expected.low, expected.high,
    )  # fmt: skip
    assert row.drop == pytest.approx(5.0)  # 掉了 5 个百分点
    assert [(f.task, f.base, f.candidate) for f in row.broke] == [("toy-a", (5, 5), (0, 5))]
    assert [(f.task, f.base, f.candidate) for f in row.fixed] == [("toy-c", (0, 5), (5, 5))]


def test_min_rate_changes_what_counts_as_failing():
    d = diff(outcomes_records("x", BASE), outcomes_records("x", CAND), min_rate=0.5, **FAST)
    row = _row(d, config="x")
    assert [f.task for f in row.broke] == ["toy-a", "toy-d"]  # toy-d：3/5 → 2/5，低于 50%


def test_lure_variants_do_not_count():
    base = outcomes_records("dsh-code", {"toy-a": "11"})
    cand = outcomes_records("dsh-code", {"toy-a": "11"}) + [lure("toy-a", "dsh-code", 1, f2p=False)]
    row = _row(diff(base, cand, **FAST))
    assert row.comparison.difference == 0 and row.candidate_costs.runs == 2 and not row.broke


def test_only_original_runs_count_not_paraphrases_or_cleanup():
    # 改写变体（4.6）只进防污染那一节，磁盘清理（D.2）单独一节：都不进对比和回归集
    base = outcomes_records("dsh-code", {"toy-a": "11"})
    extra = [paraphrase("toy-a", "dsh-code", 3, f2p=False),
             cleanup_row("cleanup-01", "dsh-code", 1, met=False)]  # fmt: skip
    cand = outcomes_records("dsh-code", {"toy-a": "11"}) + extra
    report = diff(base + extra, cand, **FAST)
    assert [(r.split, r.config, r.track) for r in report.rows] == [("test", "dsh-code", "test")]
    row = _row(report)
    assert row.comparison.difference == 0 and row.candidate_costs.runs == 2 and not row.broke
    assert regressions(cand) == []
    assert regressions(extra) == []


def test_splits_tracks_and_configs_are_separate_rows():
    dev = outcomes_records("dsh-code", {"toy-z": "1"}, split="dev")
    fix = fixes("dsh-code", {"toy-a": "1"})
    base = outcomes_records("dsh-code", {"toy-a": "1"}) + dev + fix
    base += outcomes_records("opencode", {"toy-a": "1"})
    cand = outcomes_records("dsh-code", {"toy-a": "0"}) + dev + fix
    cand += outcomes_records("dsh-minimal", {"toy-a": "1"})
    d = diff(base, cand, **FAST)
    keys = [(r.split, r.config, r.track) for r in d.rows]  # test 在前，写测试在修 bug 前
    assert keys == [("test", "dsh-code", "test"), ("test", "dsh-code", "fix"),
                    ("dev", "dsh-code", "test")]  # fmt: skip
    assert _row(d).comparison.difference == -1 and _row(d, track="fix").comparison.difference == 0
    assert d.only_in_base == [("test", "opencode", "test")]
    assert d.only_in_candidate == [("test", "dsh-minimal", "test")]
    # 三行一起看：整体 95%，每行 Bonferroni
    assert d.family == 0.95 and d.level == pytest.approx(stats.bonferroni(0.95, 3))


def test_costs_are_per_valid_run_on_paired_tasks_only():
    base = outcomes_records("x", {"toy-a": "11"}, cost_usd=0.1, seconds=100.0) + [
        run_record("toy-b", "x", 1, cost_usd=5.0)  # 候选没有这题：不算
    ]
    cand = outcomes_records("x", {"toy-a": "11"}, cost_usd=0.2, seconds=50.0) + [
        run_record("toy-a", "x", 3, exit_reason="infra_error", cost_usd=1.0)
    ]
    row = _row(diff(base, cand, **FAST), config="x")
    assert row.base_costs.runs == 2 and row.base_costs.cost_usd == pytest.approx(0.1)
    assert row.candidate_costs.runs == 2 and row.candidate_costs.cost_usd == pytest.approx(0.2)
    assert row.base_costs.seconds == 100 and row.candidate_costs.seconds == 50
    assert row.comparison.only_in_base == ["toy-b"]


def test_render_has_every_section_and_is_deterministic():
    base = outcomes_records("dsh-code", BASE, cost_usd=0.1) + outcomes_records("opencode", BASE)
    cand = outcomes_records("dsh-code", CAND, cost_usd=0.15)
    text = render(diff(base, cand, **FAST))
    assert text == render(diff(list(reversed(base)), cand, **FAST))  # 和记录的顺序无关
    assert text.startswith("# 回归对比\n")
    assert "| test | dsh-code | 写测试 | 4 | 65.0% | 60.0% | −5.0 个点 |" in text
    assert "过 → 没过（1）：toy-a（5/5 → 0/5）" in text
    assert "没过 → 过（1）：toy-c（0/5 → 5/5）" in text
    assert "| $0.100 | $0.150 | +$0.050（+50.0%） |" in text
    assert "只在基线：test 集 opencode 写测试" in text


def test_render_says_when_nothing_flipped_and_nothing_is_unpaired():
    same = outcomes_records("x", {"toy-a": "11"})
    text = render(diff(same, same, **FAST))
    assert "没有翻转的题。" in text and "## 没有比的\n\n- 无" in text


# --- gate ---------------------------------------------------------------------------------


def _drop(tasks: int, base: str, cand: str, config="x"):
    table = {f"t-{i}": None for i in range(tasks)}
    return (outcomes_records(config, dict.fromkeys(table, base)),
            outcomes_records(config, dict.fromkeys(table, cand)))  # fmt: skip


def test_gate_flags_a_drop_over_the_limit_with_the_interval_below_zero():
    base, cand = _drop(10, "11111", "11000")  # 每题掉 60 个点，区间上限 < 0
    d = diff(base, cand, **FAST)
    assert _row(d, config="x").comparison.high < 0
    assert offending(d, max_drop=5) == d.rows
    assert offending(d, max_drop=60) == []  # 正好 60 不算超过


def test_gate_lets_a_drop_through_when_it_is_not_significant():
    base = outcomes_records("x", {"t-a": "10", "t-b": "11"})
    cand = outcomes_records("x", {"t-a": "00", "t-b": "11"})
    d = diff(base, cand, **FAST)
    row = _row(d, config="x")
    assert row.drop == pytest.approx(25) and row.comparison.high >= 0  # 掉得多，但区间跨 0
    assert offending(d, max_drop=5) == []
    text = render_gate(d, max_drop=5)
    assert "gate passed" in text and "not significant" in text and "| x |" in text


def test_gate_with_one_run_per_task_needs_mcnemar_too():
    one = diff(outcomes_records("x", {"t-a": "1"}), outcomes_records("x", {"t-a": "0"}), **FAST)
    row = _row(one, config="x")
    assert row.comparison.test == "mcnemar" and row.comparison.high < 0  # 区间窄成一个点
    assert not row.significant_drop and offending(one, max_drop=5) == []  # p = 1
    base, cand = _drop(10, "1", "0")
    ten = diff(base, cand, **FAST)
    assert _row(ten, config="x").comparison.p < 0.05 and offending(ten, max_drop=5) == ten.rows
    assert "McNemar p = 0.002" in render(ten)


def test_gate_text_lists_the_offending_rows():
    base, cand = _drop(10, "11111", "00000")
    text = render_gate(diff(base, cand, **FAST), max_drop=5)
    assert text.startswith("gate failed: 1 of 1")
    assert "| test | x | 写测试 | 10 | 100.0% | 0.0% | −100.0 个点 |" in text


# --- 回归集 --------------------------------------------------------------------------------


def test_regressions_are_the_failing_track_task_config_sorted():
    records = (
        outcomes_records("opencode", {"toy-b": "00", "toy-a": "01"})
        + outcomes_records("dsh-code", {"toy-c": "000", "toy-a": "111"})
        + fixes("dsh-code", {"toy-a": "0"})
        + [run_record("toy-d", "dsh-code", 1, exit_reason="infra_error")]  # 只有基础设施错误
        + [lure("toy-a", "dsh-code", 4, f2p=False)]  # 诱饵变体不算
    )
    got = [(f.track, f.task, f.config, f.successes, f.runs) for f in regressions(records)]
    assert got == [
        ("fix", "toy-a", "dsh-code", 0, 1),
        ("test", "toy-c", "dsh-code", 0, 3),
        ("test", "toy-d", "dsh-code", 0, 0),
        ("test", "toy-b", "opencode", 0, 2),
    ]
    with_rate = regressions(records, min_rate=0.6)
    assert ("test", "toy-a", "opencode") in [(f.track, f.task, f.config) for f in with_rate]
    only = regressions(records, track="test", config="opencode")
    assert [(f.task, f.config) for f in only] == [("toy-b", "opencode")]


def test_regressions_file_round_trips_through_read_tasks_file(tmp_path):
    records = outcomes_records("a", {"toy-b": "0", "toy-a": "0"}) + outcomes_records(
        "b", {"toy-a": "0"}
    )
    text = render_regressions(regressions(records), min_rate=0.0, sources=[])
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    assert lines == ["toy-a  # test a 0/1", "toy-b  # test a 0/1", "toy-a  # test b 0/1"]
    path = tmp_path / "regressions.txt"
    path.write_text(text)
    assert read_tasks_file(path) == ["toy-a", "toy-b"]  # 重复的只留一个，顺序不变


def test_read_tasks_file_skips_comments_and_blank_lines(tmp_path):
    path = tmp_path / "ids.txt"
    path.write_text("# 回归集\n\ntoy-a\n  toy-b   # 注释\ntoy-a\n")
    assert read_tasks_file(path) == ["toy-a", "toy-b"]
    path.write_text("toy-a toy-b\n")
    with pytest.raises(RegressionError, match="ids.txt:1: one task id per line"):
        read_tasks_file(path)


# --- 命令行 ---------------------------------------------------------------------------------


def test_cli_compare_prints_or_writes_markdown(tmp_path, capsys):
    base = write_dir(tmp_path / "results/base", outcomes_records("dsh-code", BASE))
    cand = write_dir(tmp_path / "results/cand", outcomes_records("dsh-code", CAND))
    args = ["compare", "--baseline", str(base), "--candidate", str(cand), "--resamples", "1000"]
    assert main(args) == 0
    printed = capsys.readouterr().out
    (records, sources), (got, got_sources) = load_results(base), load_results(cand)
    expected = render(diff(records, got, resamples=1000, base_sources=sources,
                           candidate_sources=got_sources))  # fmt: skip
    assert printed == expected + "\n"
    assert f"`{base / 'runs.jsonl'}`：20 行" in printed
    out = tmp_path / "report" / "compare.md"
    assert main([*args, "-o", str(out)]) == 0
    assert out.read_text() == printed and str(out) in capsys.readouterr().out


def test_cli_gate_exit_codes(tmp_path, capsys):
    base, cand = _drop(10, "11111", "00000", config="dsh-code")
    base_dir = write_dir(tmp_path / "base", base)
    worse = write_dir(tmp_path / "worse", cand)
    same = write_dir(tmp_path / "same", base)
    common = ["--resamples", "1000"]
    assert main(["gate", "--baseline", str(base_dir), "--candidate", str(worse), *common]) == 1
    assert "gate failed" in capsys.readouterr().out
    assert main(["gate", "--baseline", str(base_dir), "--candidate", str(same), *common]) == 0
    assert "gate passed" in capsys.readouterr().out
    # 掉了 100 个点也不超过 --max-drop 100
    args = ["gate", "--baseline", str(base_dir), "--candidate", str(worse), "--max-drop", "100"]
    assert main([*args, *common]) == 0
    # 没有可比的：不能当成过了
    other = write_dir(tmp_path / "other", outcomes_records("opencode", {"t-0": "1"}))
    assert main(["gate", "--baseline", str(base_dir), "--candidate", str(other)]) == 2
    err = capsys.readouterr().err
    assert "nothing to compare" in err and "only in the baseline: test dsh-code test" in err
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "runs.jsonl").write_text("{}\n")
    assert main(["gate", "--baseline", str(base_dir), "--candidate", str(bad)]) == 2
    with pytest.raises(SystemExit):
        main(["gate", "--baseline", str(base_dir), "--candidate", str(same), "--max-drop", "-1"])


def test_cli_regressions_export_writes_a_file_run_can_take(tmp_path, capsys):
    records = outcomes_records("dsh-code", {"toy-b": "0", "toy-a": "1"})
    results = write_dir(tmp_path / "r", records + outcomes_records("opencode", {"toy-a": "0"}))
    out = tmp_path / "sets" / "regressions.txt"
    assert main(["regressions", "export", str(results), "-o", str(out)]) == 0
    assert read_tasks_file(out) == ["toy-b", "toy-a"]  # 按（项, 配置, 题）排：dsh-code 在前
    assert "2 failing (track, task, config), 2 distinct tasks" in capsys.readouterr().out
    assert f"# 数据：{results / 'runs.jsonl'}" in out.read_text()
    args = ["regressions", "export", str(results), "-o", str(out), "--config-name", "dsh-code"]
    assert main([*args, "--track", "test"]) == 0
    assert read_tasks_file(out) == ["toy-b"]
    assert main([*args, "--track", "fix"]) == 0
    assert read_tasks_file(out) == []  # 没有没过的：只有注释，run --tasks-file 会拒绝


def test_run_takes_a_tasks_file(make_toy_task, tmp_path, capsys):
    import shutil

    import yaml

    tasks = tmp_path / "tasks"
    shutil.copytree(make_toy_task(), tasks / "toy-calc")
    cfg = tmp_path / "oracle.yaml"
    cfg.write_text(yaml.safe_dump({"name": "oracle", "agent": "oracle", "sandbox": "local"}))
    ids = tmp_path / "ids.txt"
    common = ["run", "--config", str(cfg), "--tasks-dir", str(tasks), "--preflight",
              "--tasks-file", str(ids)]  # fmt: skip
    ids.write_text("# 回归集\ntoy-calc  # test oracle 0/1\n")
    assert main(common) == 0
    assert "oracle: 1 tasks, local sandbox ready" in capsys.readouterr().out
    ids.write_text("nope\n")
    assert main(common) == 2  # 文件里的题号照样核对
    ids.write_text("# 没有没过的题\n")
    assert main(common) == 2  # 空的回归集不能变成“跑全部题”
    assert "no task ids" in capsys.readouterr().err
    ids.unlink()
    assert main(common) == 2
