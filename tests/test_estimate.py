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
