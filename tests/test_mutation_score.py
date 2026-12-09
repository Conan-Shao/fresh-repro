"""9.4 变异分数按参考测试杀得掉的变异体重算：记录、清单、一次运行的分数、按题平均和配置间比较、
报告、断言太弱的判断、mutants profile。"""

from __future__ import annotations

import json

import pytest
from conftest import labeled_mutation, mutation_record, run_record

from freshrepro import attribution, stats
from freshrepro.cli import main
from freshrepro.mutation_score import (
    MIN_MUTANTS,
    ProfileError,
    TaskProfile,
    load_profile,
    profile_from_checks,
    recorded,
    restricted,
    save_profile,
    task_profile,
    thin_tasks,
)
from freshrepro.report import build, render
from freshrepro.results import MutationRecord

LABELS = [f"src/calc/ops.py:{n} m{n}" for n in range(1, 9)]  # 8 个变异体


def mut(killed: list[str], survived: list[str]) -> MutationRecord:
    return MutationRecord.model_validate(labeled_mutation(killed, survived))


def run(task="toy-a", config="dsh-code", n=1, *, killed=(), survived=(), **kw):
    mutation = labeled_mutation(list(killed), list(survived)) if kw.get("f2p", True) else None
    return run_record(task, config, n, mutation=mutation, **kw)


def profile(**tasks: list[str]) -> dict[str, TaskProfile]:
    return {t.replace("_", "-"): TaskProfile(len(k), len(k), tuple(k)) for t, k in tasks.items()}


# --- MutationRecord.killed_labels --------------------------------------------------------


def test_killed_labels_must_match_the_killed_count():
    data = labeled_mutation(LABELS[:2], LABELS[2:4])
    MutationRecord.model_validate(data)
    with pytest.raises(ValueError, match="killed_labels"):
        MutationRecord.model_validate({**data, "killed_labels": LABELS[:1]})


def test_old_records_have_no_killed_labels_and_still_load():
    m = MutationRecord.model_validate(mutation_record(3, 5))
    assert m.killed_labels == [] and not recorded(m)
    # 一个也没杀掉的旧记录：killed_labels 空着是对的，不是没记录
    assert recorded(MutationRecord.model_validate(mutation_record(0, 5)))


# --- 一次运行的分数 ----------------------------------------------------------------------


def test_restricted_score_only_counts_mutants_the_reference_kills():
    # 测了 6 个：杀掉 0 1 2，没杀掉 3 4 5；参考测试杀得掉 0 1 3 4（2 和 5 是等价变异体）
    m = mut(LABELS[0:3], LABELS[3:6])
    score = restricted(m, [LABELS[0], LABELS[1], LABELS[3], LABELS[4]])
    assert (score.killed, score.tested) == (2, 4) and score.value == 0.5
    assert m.score == 0.5  # 原始分数同样是 3/6，但分母不一样的时候会不一样
    assert restricted(m, LABELS[0:2]).value == 1.0  # 分母只剩杀掉的：1.0


def test_restricted_score_drops_mutants_that_are_not_in_the_profile():
    m = mut(LABELS[0:2], LABELS[2:4])
    score = restricted(m, [LABELS[0], LABELS[2], "other.py:1 x"])  # 清单里有一个没测到的
    assert (score.killed, score.tested) == (1, 2)
    assert restricted(m, ["other.py:1 x"]) is None  # 测到的一个都不在清单里：没有分母


def test_restricted_score_needs_recorded_labels():
    old = MutationRecord.model_validate(mutation_record(3, 5))
    assert restricted(old, LABELS) is None


# --- 清单 --------------------------------------------------------------------------------


def test_task_profile_comes_from_the_oracle_mutation():
    p = task_profile(labeled_mutation(LABELS[:5], LABELS[5:7], total=9))
    assert p == TaskProfile(total=9, tested=7, killable=tuple(sorted(LABELS[:5])))
    assert not p.thin and task_profile(labeled_mutation(LABELS[:2], [])).thin
    assert task_profile(None) is None
    assert task_profile(mutation_record(3, 5)) is None  # 旧记录：不知道杀的是哪几个
    assert task_profile(labeled_mutation([], LABELS[:3])).killable == ()  # 一个也没杀掉：空清单
    assert task_profile(labeled_mutation([], [])) is None  # 没变异过


def test_profile_roundtrip_and_errors(tmp_path):
    path = tmp_path / "mutants" / "profile.json"
    original = {"b": TaskProfile(8, 6, ("x", "y")), "a": TaskProfile(3, 3, ("z",))}
    save_profile(path, original)
    assert list(json.loads(path.read_text())["tasks"]) == ["a", "b"]  # 按题号排，diff 稳定
    assert load_profile(path) == original
    path.write_text("not json")
    with pytest.raises(ProfileError, match="not a mutant profile"):
        load_profile(path)
    path.write_text(json.dumps({"version": 99, "tasks": {}}))
    with pytest.raises(ProfileError, match="version 99"):
        load_profile(path)
    path.write_text(json.dumps({"version": 1, "tasks": {"a": {"total": 1}}}))
    with pytest.raises(ProfileError):
        load_profile(path)


def test_thin_tasks():
    p = {"a": TaskProfile(9, 9, tuple(LABELS[:MIN_MUTANTS])), "b": TaskProfile(3, 3, ("x",))}
    assert thin_tasks(p, ["a", "b", "c"]) == ["b"]  # c 不在清单里：不算


class _Check:
    def __init__(self, task_id, *, ok=True, skipped="", grade=None, name="oracle"):
        self.task_id, self.ok, self.skipped = task_id, ok, skipped
        control = type("C", (), {"name": name, "grade": grade})
        self.controls = [control] if name else []


def test_profile_from_checks_explains_every_task_it_leaves_out():
    good = _Check("good", grade={"mutation": labeled_mutation(LABELS[:5], LABELS[5:7])})
    checks = [
        good,
        _Check("skip", skipped="no local workspace"),
        _Check("bad", ok=False),
        _Check("fast", grade={"mutation": None}),
        _Check("empty", name=""),
    ]
    built, problems = profile_from_checks(checks)
    assert list(built) == ["good"] and len(built["good"].killable) == 5
    text = "\n".join(problems)
    for task in ("skip", "bad", "fast", "empty"):
        assert f"{task}:" in text
    assert "no local workspace" in text and "--fast" in text


# --- 按题平均 ----------------------------------------------------------------------------

PROFILE = profile(toy_a=LABELS[:6], toy_b=LABELS[:6], toy_c=LABELS[:3])
# toy-a、toy-b 杀得掉 6 个，toy-c 只有 3 个（< MIN_MUTANTS：单独列）


def test_scores_are_per_task_means_over_f2p_runs():
    rows = [
        run("toy-a", n=1, killed=LABELS[:6], survived=LABELS[6:8]),  # 6/6，另外 2 个不在清单里
        run("toy-a", n=2, killed=LABELS[:3], survived=LABELS[3:8]),  # 3/6
        run("toy-b", n=1, killed=LABELS[:3], survived=LABELS[3:6]),  # 3/6
        run("toy-a", n=3, f2p=False),  # F→P 没成：不算
    ]
    scores, _ = stats.mutation_outcomes(rows, PROFILE)
    assert scores == {"toy-a": [1.0, 0.5], "toy-b": [0.5]}
    s = stats.mutation_scores(rows, PROFILE, resamples=200)
    assert (s.tasks, s.runs) == (2, 3)
    assert s.rate == pytest.approx((0.75 + 0.5) / 2)  # 每题先取平均再对题平均，不是按运行平均
    assert s.low is not None and s.low <= s.rate <= s.high


def test_thin_tasks_are_listed_not_averaged():
    rows = [
        run("toy-a", killed=LABELS[:3], survived=LABELS[3:6]),
        run("toy-c", killed=LABELS[:3], survived=[]),  # 杀得掉的只有 3 个
    ]
    s = stats.mutation_scores(rows, PROFILE, resamples=200)
    assert s.thin == ["toy-c"] and s.tasks == 1 and s.rate == 0.5


def test_runs_that_cannot_be_recomputed_are_counted_apart():
    rows = [
        run("toy-a", killed=LABELS[:3], survived=LABELS[3:6]),
        run_record("toy-a", "dsh-code", 2, mutation=mutation_record(3, 6)),  # 旧结果
        run_record("toy-a", "dsh-code", 3),  # F→P 成功但没算变异分数
        run("toy-x", killed=LABELS[:3], survived=LABELS[3:6]),  # 题不在清单里
        run("toy-a", n=4, killed=["z.py:1 q"], survived=["z.py:2 q"]),  # 测到的都不在清单里
    ]
    s = stats.mutation_scores(rows, PROFILE, resamples=200)
    assert (s.runs, s.unrecorded, s.unprofiled, s.unmatched) == (1, 2, 1, 1)


def test_infra_errors_and_uncollected_runs_are_ignored():
    rows = [
        run("toy-a", killed=LABELS[:3], survived=LABELS[3:6]),
        run_record("toy-a", "dsh-code", 2, exit_reason="infra_error", error="API 503"),
    ]
    assert stats.mutation_scores(rows, PROFILE, resamples=200).runs == 1


def test_no_runs_gives_an_empty_score():
    s = stats.mutation_scores([], PROFILE, resamples=200)
    assert (s.tasks, s.runs, s.rate, s.low, s.high, s.thin) == (0, 0, None, None, None, [])


# --- 配置之间 ----------------------------------------------------------------------------


def test_continuous_comparison_never_uses_mcnemar():
    # 每题 1 次、分数碰巧都是 0 或 1：当成败比较会走 McNemar，分数不该
    a = {"t1": [1.0], "t2": [0.0], "t3": [1.0]}
    b = {"t1": [0.0], "t2": [0.0], "t3": [0.0]}
    assert stats.compare("a", a, "b", b, resamples=200).test == "mcnemar"
    assert stats.compare("a", a, "b", b, resamples=200, continuous=True).test == "paired_bootstrap"


# --- 报告 --------------------------------------------------------------------------------


def _rows():
    out = []
    for config, shift in (("dsh-code", 0), ("opencode", 2)):
        for task in ("toy-a", "toy-b", "toy-c"):
            out.append(
                run(task, config, killed=LABELS[: 6 - shift], survived=LABELS[6 - shift : 6])
            )
    return out


def test_report_has_a_main_mutation_section_with_comparisons():
    built = build(_rows(), resamples=200, mutant_profile=PROFILE)
    m = built["splits"]["test"]["mutation"]
    assert m["configs"] == ["dsh-code", "opencode"] and m["thin"] == ["toy-c"]
    assert m["summary"]["dsh-code"]["rate"] == 1.0
    assert m["summary"]["opencode"]["rate"] == pytest.approx(4 / 6)
    (cmp,) = m["comparisons"]
    assert cmp["test"] == "paired_bootstrap" and cmp["difference"] == pytest.approx(4 / 6 - 1)
    text = render(built)
    assert "### 变异分数（主）" in text
    assert "杀得掉的变异体不到 5 个的题不进平均，单独列出：toy-c" in text
    assert "阈值（断言太弱）沿用 0.5，正式跑前定死" in text
    assert "配置间比较（变异分数之差" in text and "分层 bootstrap" in text


def test_report_without_a_profile_has_no_main_mutation_section():
    built = build(_rows(), resamples=200)
    assert "mutation" not in built["splits"]["test"]
    assert "变异分数（主）" not in render(built)


def test_report_says_how_many_runs_could_not_be_recomputed():
    rows = [*_rows(), run_record("toy-a", "dsh-code", 2, mutation=mutation_record(3, 6))]
    text = render(build(rows, resamples=200, mutant_profile=PROFILE))
    assert "没法重算的运行不进上面的分数" in text and "没记杀掉的是哪几个 1 次" in text


def test_report_mutation_is_json_serialisable():
    json.dumps(build(_rows(), resamples=200, mutant_profile=PROFILE))


# --- 断言太弱按杀得掉的变异体算 ------------------------------------------------------------


def test_weak_assertions_use_the_restricted_score_when_a_profile_is_given():
    # 测了 8 个，杀掉 3 个：原始分数 0.375 < 0.5，算断言太弱；
    # 但其中 4 个是等价变异体（不在清单里），清单里 4 个杀了 3 个 = 0.75：不弱
    r = run("toy-a", killed=LABELS[:3], survived=LABELS[3:8])
    killable = profile(toy_a=[*LABELS[:3], LABELS[3]] + ["pad1", "pad2"])  # 杀得掉 6 个
    assert attribution.attribute(r) == "f2p_weak_assertions"
    assert attribution.attribute(r, profile=killable) == "f2p"
    assert attribution.distribution([r], profile=killable)["f2p"] == 1
    # 清单里测到的不到 MIN_MUTANTS 个：不判弱
    small = profile(toy_a=LABELS[:3])
    assert attribution.attribute(r, profile=small) == "f2p"


def test_weak_assertions_fall_back_to_the_raw_score_for_unrecorded_runs():
    old = run_record("toy-a", "dsh-code", 1, mutation=mutation_record(1, 8))
    assert attribution.attribute(old, profile=PROFILE) == "f2p_weak_assertions"


# --- fresh-repro mutants profile / report --mutants -------------------------------------


def test_mutants_profile_writes_the_oracle_kills(make_toy_task, tmp_path, capsys):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    import shutil

    shutil.copytree(make_toy_task(), tasks / "toy-calc")
    out = tmp_path / "mutants" / "profile.json"
    code = main(["mutants", "profile", "--tasks-dir", str(tasks), "--out", str(out)])
    text = capsys.readouterr()
    loaded = load_profile(out)
    assert "toy-calc" in loaded and loaded["toy-calc"].killable, text
    assert code == 0 and "toy-calc" in text.out and "profile.json" in text.out


def test_mutants_profile_without_tasks(tmp_path, capsys):
    assert main(["mutants", "profile", "--tasks-dir", str(tmp_path)]) == 2


def test_report_command_takes_the_profile(make_toy_task, tmp_path, capsys):
    import shutil

    tasks = tmp_path / "tasks"
    tasks.mkdir()
    shutil.copytree(make_toy_task(), tasks / "toy-calc")
    results = tmp_path / "results"
    cfg = tmp_path / "oracle.yaml"
    cfg.write_text("name: oracle\nagent: oracle\nsandbox: local\n")
    common = ["--tasks-dir", str(tasks), "--results-dir", str(results), "--log-dir",
              str(tmp_path / "logs"), "--display", "none"]  # fmt: skip
    assert main(["run", "--config", str(cfg), "--run-id", "r1", *common]) == 0
    capsys.readouterr()
    profile_file = tmp_path / "profile.json"
    assert main(["mutants", "profile", "--tasks-dir", str(tasks), "--out", str(profile_file)]) == 0
    capsys.readouterr()
    assert main(["report", str(results / "r1"), "--mutants", str(profile_file),
                 "--resamples", "50"]) == 0  # fmt: skip
    out = capsys.readouterr().out
    assert "### 变异分数（主）" in out
    assert main(["report", str(results / "r1"), "--mutants", str(tmp_path / "nope.json")]) == 1
