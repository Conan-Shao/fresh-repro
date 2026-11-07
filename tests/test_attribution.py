"""freshrepro.attribution：PLAN 6.4 的规则归因。每次运行归到一个主要原因。"""

import pytest
from conftest import mutation_record, run_record

from freshrepro.attribution import CATEGORIES, attribute, distribution, examples, final_runs
from freshrepro.grader import NO_TESTS

NODE = "tests/test_toy_a.py::test_bug"


def _fail(reason: str, **kwargs):
    return run_record(f2p=False, reason=reason, **kwargs)


@pytest.mark.parametrize(
    "record, expected",
    [
        (run_record(exit_reason="infra_error"), "env"),
        (_fail("agent patch does not apply: error: corrupt patch"), "env"),
        (_fail("fix.patch does not apply on top of the agent's tests: x"), "env"),
        (_fail("grader error: cannot revert fix.patch after collecting: x"), "env"),
        (_fail(NO_TESTS, exit_reason="timeout", tests=[]), "timeout"),
        (_fail(NO_TESTS, exit_reason="agent_error", tests=[]), "agent_error"),
        (_fail("no test fails before the fix", out_of_scope=["src/calc/ops.py"]), "edited_source"),
        # 最常见的“改了源码”：只修了 bug、没写测试
        (_fail(NO_TESTS, tests=[], out_of_scope=["src/calc/ops.py"]), "edited_source"),
        (_fail(NO_TESTS, tests=[]), "no_tests"),
        (_fail("only weak reproductions before the fix", weak=True), "weak"),
        (_fail("no test fails before the fix"), "passes_before"),
        (_fail("not every test passes after the fix"), "fails_after"),
        (_fail("flaky after the fix", flaky=[NODE]), "fails_after"),
        (_fail("something new"), "other"),
        (run_record(no_assertions=[NODE], mutation=mutation_record(1, 5)), "f2p_no_assertions"),
        (run_record(mutation=mutation_record(1, 5)), "f2p_weak_assertions"),
        (run_record(mutation=mutation_record(5, 10)), "f2p"),  # 0.5 不算低
        (run_record(mutation=mutation_record(1, 4)), "f2p"),  # 变异体太少，不判
        (run_record(mutation=mutation_record(0, 0)), "f2p"),  # 没算出分数
        (run_record(), "f2p"),
        (run_record(exit_reason="timeout"), "f2p"),  # 超时前已经写对了
    ],
)
def test_rules(record, expected):
    assert attribute(record) == expected


def test_order_puts_the_environment_first():
    # 超时 + 补丁打不上：先算环境问题
    r = _fail("agent patch does not apply: x", exit_reason="timeout")
    assert attribute(r) == "env"


def test_weak_assertion_threshold_is_a_parameter():
    r = run_record(mutation=mutation_record(3, 5))  # 0.6
    assert attribute(r) == "f2p"
    assert attribute(r, weak_score=0.7) == "f2p_weak_assertions"


def test_every_category_has_a_label():
    assert list(CATEGORIES)[0] == "env" and list(CATEGORIES)[-1] == "f2p"
    assert all(isinstance(label, str) and label for label in CATEGORIES.values())


def test_distribution_has_every_category_in_order():
    records = [run_record("toy-a", run=i) for i in (1, 2)] + [_fail(NO_TESTS, tests=[], run=3)]
    d = distribution(records)
    assert list(d) == list(CATEGORIES)
    assert d["f2p"] == 2 and d["no_tests"] == 1 and sum(d.values()) == 3


def test_examples_are_seeded_capped_and_skip_plain_successes():
    records = [
        run_record(f"toy-{i}", config=c, f2p=False, reason="no test fails before the fix")
        for i in range(6)
        for c in ("a", "b")
    ] + [run_record("toy-z"), _fail(NO_TESTS, tests=[])]
    ex = examples(records, per_category=3, seed=1)
    assert set(ex) == {"passes_before", "no_tests"}
    assert len(ex["passes_before"]) == 3 and len(ex["no_tests"]) == 1
    assert ex == examples(list(reversed(records)), per_category=3, seed=1)  # 和顺序无关
    assert ex["passes_before"] != examples(records, per_category=3, seed=2)["passes_before"]
    assert set(ex["passes_before"][0]) == {"config", "task", "run"}
    assert {e["config"] for e in ex["passes_before"]} == {"a", "b"}  # 各配置轮流抽


def test_examples_are_stratified_by_config():
    many = [
        run_record(f"toy-{i}", config="opencode", f2p=False, reason=NO_TESTS, tests=[])
        for i in range(40)
    ]
    few = [run_record("toy-x", config="dsh-code", f2p=False, reason=NO_TESTS, tests=[])]
    picked = examples(many + few, per_category=3)["no_tests"]
    assert [e["config"] for e in picked].count("dsh-code") == 1


def test_a_retried_run_counts_once():
    retried = [
        run_record("toy-a", run=1, exit_reason="infra_error"),
        run_record("toy-a", run=1),  # 重试成功
        run_record("toy-a", run=2, exit_reason="infra_error"),
        run_record("toy-a", run=2, exit_reason="infra_error"),  # 一直没成功
    ]
    assert [(r.run, r.infra) for r in final_runs(retried)] == [(1, False), (2, True)]
    d = distribution(retried)
    assert d["f2p"] == 1 and d["env"] == 1 and sum(d.values()) == 2
    assert examples(retried)["env"] == [{"config": "dsh-code", "task": "toy-a", "run": 2}]
