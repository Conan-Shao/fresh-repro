"""freshrepro.estimate：从试跑结果估正式跑要花多少钱、多久（runbook 第 7 阶段，PLAN 5.2）。"""

import pytest
from conftest import fix_record, run_record

from freshrepro import pricing
from freshrepro.estimate import estimate, render, units

# 每次运行 1M 命中、0.2M 未命中、0.05M 输出
TOKENS = (1_000_000, 200_000, 50_000)


def trial():
    return [
        run_record("aa-1", "dsh-code", 1, cost_usd=0.10, tokens=TOKENS, seconds=600.0),
        run_record("bb-2", "dsh-code", 1, cost_usd=0.30, tokens=TOKENS, seconds=1200.0),
        run_record("cc-3", "dsh-code", 1, exit_reason="infra_error", cost_usd=0.05),  # 不算
        fix_record("aa-1", "dsh-code", 1, cost_usd=0.40),
    ]


def test_units_average_valid_runs_per_config_and_track():
    by = {(u.config, u.track): u for u in units(trial())}
    test = by[("dsh-code", "test")]
    assert test.runs == 2 and test.cost == pytest.approx(0.20)
    assert test.seconds == pytest.approx(900.0)
    assert (test.cache_hit, test.cache_miss, test.output) == TOKENS
    assert by[("dsh-code", "fix")].cost == pytest.approx(0.40)


def test_peak_and_off_peak_bounds_come_from_the_token_prices():
    (test, _) = sorted(units(trial()), key=lambda u: u.track, reverse=True)
    peak = pricing.PRICES["deepseek-flash"]["peak"]
    want = 1 * peak.cache_hit + 0.2 * peak.cache_miss + 0.05 * peak.output
    assert test.peak == pytest.approx(want)
    assert test.off_peak == pytest.approx(want / 2)  # 非高峰半价


def test_estimate_multiplies_tasks_runs_and_margin():
    rows = estimate(units(trial()), tasks={"test": 10, "fix": 8}, runs=[3, 5], margin=0.2,
                    concurrency=4)  # fmt: skip
    three, five = rows
    assert (three.n, three.runs) == (3, 10 * 3 + 8 * 3)
    assert five.cost == pytest.approx((0.20 * 10 * 5 + 0.40 * 8 * 5) * 1.2)
    # 耗时：每次运行的平均秒数 × 运行数 / 并发（修 bug 那次是 run_data 默认的 60 秒）
    assert five.hours == pytest.approx((900 * 10 * 5 + 60 * 8 * 5) / 4 / 3600)


def test_lure_variants_add_test_track_runs():
    plain = estimate(units(trial()), tasks={"test": 10, "fix": 0}, runs=[5], margin=0.0,
                     concurrency=1)[0]  # fmt: skip
    lured = estimate(units(trial()), tasks={"test": 10, "fix": 0}, runs=[5], margin=0.0,
                     concurrency=1, lure_variants=15)[0]  # fmt: skip
    assert lured.runs - plain.runs == 15 * 5
    assert lured.cost - plain.cost == pytest.approx(0.20 * 15 * 5)


def test_missing_trial_tracks_are_listed():
    only_test = [r for r in trial() if r.track == "test"]
    rows = estimate(units(only_test), tasks={"test": 10, "fix": 8}, runs=[5], margin=0.2,
                    concurrency=4)  # fmt: skip
    assert rows[0].missing == ["dsh-code fix"]
    text = render(units(only_test), rows, tasks={"test": 10, "fix": 8}, margin=0.2, concurrency=4)
    assert "dsh-code fix" in text and "没有试跑结果" in text


def test_render_shows_units_and_totals():
    us = units(trial())
    rows = estimate(us, tasks={"test": 10, "fix": 8}, runs=[3, 5], margin=0.2, concurrency=4)
    text = render(us, rows, tasks={"test": 10, "fix": 8}, margin=0.2, concurrency=4)
    assert "| dsh-code | 写测试 | 2 | $0.200 |" in text
    assert "| 5 | 90 | $" in text  # 10×5 + 8×5 次
    assert "余量 20%" in text and "并发 4" in text


def test_cli(tmp_path, capsys):
    from conftest import make_results

    from freshrepro.cli import main

    make_results(tmp_path, trial(), run_id="trial-dsh-code")
    args = ["estimate", str(tmp_path / "results" / "trial-dsh-code"), "--tasks", "10",
            "--fix-tasks", "8", "--runs", "3", "5"]  # fmt: skip
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "| 5 | 90 | $" in out
    assert main([*args[:4], "--fix-tasks", "0", "--runs", "5"]) == 0  # 0 是不跑修 bug
    assert "| 5 | 50 | $" in capsys.readouterr().out
    assert main(["estimate", str(tmp_path / "nope")]) == 1


# --- 磁盘清理（第三步，D.4）：另估、另列，不并进前两项的合计 ------------------------------


def _cleanup(task, config, run, *, cost=0.1, seconds=300.0, infra=False):
    from cleanup_helpers import cleanup_row

    from freshrepro.results import Tokens

    row = cleanup_row(task, config, run, cost=cost, infra=infra)
    tokens = Tokens(input_cache_hit=TOKENS[0], input_cache_miss=TOKENS[1], output=TOKENS[2])
    return row.model_copy(update={"seconds": seconds, "tokens": tokens})


def cleanup_trial():
    return [
        _cleanup("cleanup-01", "dsh-code", 1, cost=0.20, seconds=300.0),
        _cleanup("cleanup-02", "dsh-code", 1, cost=0.40, seconds=900.0),
        _cleanup("cleanup-03", "dsh-code", 1, cost=0.05, infra=True),  # 不算
        _cleanup("cleanup-01", "opencode", 1, cost=0.10, seconds=120.0),
    ]


def test_cleanup_units_average_valid_cleanup_runs_per_config():
    from freshrepro.estimate import cleanup_units

    found = cleanup_units(trial() + cleanup_trial())
    assert [(u.config, u.track, u.runs) for u in found] == [
        ("dsh-code", "cleanup", 2),
        ("opencode", "cleanup", 1),
    ]
    dsh = found[0]
    assert dsh.cost == pytest.approx(0.30) and dsh.seconds == pytest.approx(600.0)
    assert (dsh.cache_hit, dsh.cache_miss, dsh.output) == TOKENS
    # 前两项的单价照旧不算磁盘清理
    assert [(u.config, u.track) for u in units(trial() + cleanup_trial())] == [
        ("dsh-code", "test"),
        ("dsh-code", "fix"),
    ]
    assert cleanup_units(trial()) == []


def test_cleanup_estimate_is_scenarios_times_configs_times_runs():
    from freshrepro.estimate import cleanup_units

    found = cleanup_units(cleanup_trial())
    three, five = estimate(found, tasks={"cleanup": 10}, runs=[3, 5], margin=0.2, concurrency=4)
    assert (three.n, three.runs) == (3, 10 * 2 * 3)  # 10 个场景 × 2 个配置 × 3 次
    assert five.runs == 10 * 2 * 5
    assert five.cost == pytest.approx((0.30 + 0.10) * 10 * 5 * 1.2)
    peak = sum(u.peak for u in found) * 10 * 5 * 1.2
    assert five.peak == pytest.approx(peak) and five.off_peak == pytest.approx(peak / 2)
    assert five.hours == pytest.approx((600 + 120) * 10 * 5 / 4 / 3600)
    assert five.missing == []
    # 不给场景数时什么都不估：前两项的估算不会因为单价里混进清理而多算
    (plain,) = estimate(found, tasks={"test": 10, "fix": 8}, runs=[5], margin=0.2, concurrency=4)
    assert plain.runs == 0 and plain.cost == 0
    mixed = units(trial() + cleanup_trial()) + found
    (both,) = estimate(mixed, tasks={"test": 10, "fix": 8}, runs=[5], margin=0.2, concurrency=4)
    (main,) = estimate(units(trial()), tasks={"test": 10, "fix": 8}, runs=[5], margin=0.2,
                       concurrency=4)  # fmt: skip
    assert both.cost == pytest.approx(main.cost) and both.runs == main.runs


def test_render_cleanup_is_its_own_section():
    from freshrepro.estimate import cleanup_units, render_cleanup

    found = cleanup_units(cleanup_trial())
    rows = estimate(found, tasks={"cleanup": 10}, runs=[3, 5], margin=0.2, concurrency=4)
    text = render_cleanup(found, rows, scenarios=10, margin=0.2, concurrency=4)
    assert text.startswith("## 磁盘清理")
    assert "不算进前两项的合计" in text
    assert "| dsh-code | 磁盘清理 | 2 | $0.300 |" in text
    assert "| opencode | 磁盘清理 | 1 | $0.100 |" in text
    assert "10 个场景 × 2 个配置 × 每个场景 n 次" in text and "余量 20%" in text
    assert "| 每个场景次数 n | 运行数 |" in text
    assert "| 5 | 100 | $" in text and "| 3 | 60 | $" in text
    assert "写测试" not in text


def test_cleanup_configs_without_a_trial_are_listed():
    from freshrepro.estimate import cleanup_units, render_cleanup

    found = cleanup_units(cleanup_trial())
    rows = estimate(found, tasks={"cleanup": 10}, runs=[5], margin=0.0, concurrency=1,
                    configs=["dsh-code", "dsh-minimal", "opencode"])  # fmt: skip
    assert rows[0].missing == ["dsh-minimal cleanup"]
    text = render_cleanup(found, rows, scenarios=10, margin=0.0, concurrency=1)
    assert "没有试跑结果、没算进去的：dsh-minimal cleanup。" in text


def test_cli_lists_cleanup_apart_from_the_two_tracks(tmp_path, capsys):
    from conftest import make_results

    from freshrepro.cli import main
    from freshrepro.results import append_run

    make_results(tmp_path, trial(), run_id="trial-dsh-code")
    for r in cleanup_trial():
        append_run(tmp_path / "results" / f"trial-{r.config}-cleanup", r)
    base = ["estimate", str(tmp_path / "results" / "trial-dsh-code"), "--tasks", "10",
            "--fix-tasks", "8", "--runs", "3", "5"]  # fmt: skip
    assert main(base) == 0
    before = capsys.readouterr().out
    assert "磁盘清理" not in before  # 没有清理的试跑行时照旧
    cleanup = [str(tmp_path / "results" / f"trial-{c}-cleanup") for c in ("dsh-code", "opencode")]
    assert main([*base[:2], *cleanup, *base[2:], "--cleanup-scenarios", "10"]) == 0
    out = capsys.readouterr().out
    head, _, tail = out.partition("## 磁盘清理")
    assert head.rstrip("\n") == before.rstrip("\n")  # 前两项的单价和合计一个字都没变
    assert "| 5 | 100 | $" in tail and "| 3 | 60 | $" in tail
    # 只给清理的试跑：只出清理那一节；场景数默认是 --scenarios-dir 下的场景个数
    from pathlib import Path

    scenarios = Path(__file__).resolve().parent.parent / "cleanup"
    assert main(["estimate", *cleanup, "--scenarios-dir", str(scenarios), "--runs", "5"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("## 磁盘清理") and "写测试" not in out
    assert "| 5 | 100 | $" in out  # 10 个场景 × 2 × 5
    assert main(["estimate", *cleanup, "--cleanup-scenarios", "4", "--cleanup-runs", "2"]) == 0
    assert "| 2 | 16 | $" in capsys.readouterr().out  # 4 × 2 × 2：清理的 n 可以另给
    assert main(["estimate", *cleanup, "--scenarios-dir", str(tmp_path / "nope")]) == 1
    with pytest.raises(SystemExit):
        main(["estimate", *cleanup, "--cleanup-scenarios", "0"])
