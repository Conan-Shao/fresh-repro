"""9.4、9.6 用现在的判分器重判已有的写测试结果：选哪些重判、合并、记变化、命令（玩具题上真判）。"""

from __future__ import annotations

import asyncio
import json
import shutil

import pytest
from conftest import fix_record, run_data, run_record

from freshrepro import regrade
from freshrepro.agents.base import Context, Usage
from freshrepro.cli import main
from freshrepro.grader import Grade
from freshrepro.inspect_task import evaluate
from freshrepro.results import (
    PATCH_TOO_LARGE,
    RunRecord,
    append_patch,
    append_run,
    grader_fingerprint,
    load_results,
    read_run_info,
    write_run_info,
)
from freshrepro.task import load_task

TEST = "tests/test_ops.py"
EXTRA = "\n\ndef test_odd():\n    assert half(3) == 1.5\n"


def _record(**changes) -> RunRecord:
    data = run_data("toy-calc", "a", 1)
    data.update(changes)
    return RunRecord.model_validate_json(json.dumps(data))


# --- 选哪些重判 ---------------------------------------------------------------------------


def test_plan_regrades_graded_original_test_runs_and_keeps_the_rest():
    graded = run_record("toy-calc", "a", 1)
    infra = run_record("toy-calc", "a", 2, exit_reason="infra_error")
    uncollected = run_record("toy-calc", "a", 3, f2p=False, reason=f"{PATCH_TOO_LARGE} (9 bytes)")
    fix = fix_record("toy-calc", "a", 4)
    patches = {("toy-calc", "a", 1): "p"}
    p = regrade.plan([graded, infra, uncollected, fix], patches)
    assert p.regrade == [graded]
    assert p.keep == [infra, uncollected, fix]
    assert p.problems == []


def test_plan_refuses_variants_and_runs_without_a_patch():
    variant = _record(variant="paraphrase")
    missing = run_record("toy-calc", "a", 2)
    p = regrade.plan([variant, missing], {("toy-calc", "a", 1): "p"})
    assert p.regrade == [] and p.keep == []
    assert len(p.problems) == 2
    assert "paraphrase" in p.problems[0] and "#1" in p.problems[0]
    assert "no row in patches.jsonl" in p.problems[1] and "#2" in p.problems[1]


# --- 合并、变化 -----------------------------------------------------------------------------


def test_merge_takes_the_new_grade_but_keeps_the_out_of_scope_paths():
    old = run_record("toy-calc", "a", 1, out_of_scope=["src/calc/ops.py"], cost_usd=0.3)
    new = Grade(f2p=True, tests=["t::x"], assertions={"t::x": 2},
                mutation={"total": 3, "tested": 3, "killed": 1, "score": 1 / 3,
                          "survived": ["a", "b"], "killed_labels": ["c"], "functions": {},
                          "unloaded": [], "unparsed": []})  # fmt: skip
    merged = regrade.merge(old, new)
    assert merged.grade.out_of_scope == ["src/calc/ops.py"]
    assert merged.grade.assertions == {"t::x": 2}
    assert merged.grade.mutation.killed_labels == ["c"]
    assert merged.grade.tests == ["t::x"]
    assert merged.cost_usd == 0.3 and merged.task == "toy-calc" and merged.run == 1


def test_change_lists_only_f2p_reason_and_test_differences():
    old = run_record("toy-calc", "a", 1)
    same = regrade.merge(old, Grade(f2p=True, tests=list(old.grade.tests), assertions={"x": 5}))
    assert regrade.change(old, same) is None  # 断言数变了不算
    flipped = regrade.merge(
        old, Grade(f2p=False, reason="flaky after the fix", tests=list(old.grade.tests))
    )
    row = regrade.change(old, flipped)
    assert row == {"task": "toy-calc", "config": "a", "run": 1, "f2p": [True, False],
                   "reason": ["", "flaky after the fix"], "tests_changed": False}  # fmt: skip
    other_tests = regrade.merge(old, Grade(f2p=True, tests=["t::other"]))
    assert regrade.change(old, other_tests)["tests_changed"] is True


# --- 判 ----------------------------------------------------------------------------------


def test_run_jobs_reports_environment_errors_and_exceptions_and_writes_the_rest(tmp_path):
    recs = [run_record("ok", "a", 1), run_record("env", "a", 1), run_record("boom", "a", 1)]
    jobs = [regrade.Job(r, "patch", {"after_runs": 1}, tmp_path) for r in recs]
    seen_options = []

    async def grade_fn(task, patch, options):
        seen_options.append(options)
        if task == "boom":
            raise RuntimeError("container did not start")
        if task == "env":
            return Grade(reason="fix.patch does not apply: hunk failed")
        return Grade(f2p=True, tests=["t::x"])

    done = []
    errors = asyncio.run(
        regrade.run_jobs(jobs, grade_fn, workers=2, on_done=lambda j, r: done.append(r))
    )
    assert [r.task for r in done] == ["ok"] and done[0].grade.tests == ["t::x"]
    assert {(j.record.task, why.split(":")[0]) for j, why in errors} == {
        ("env", "fix.patch does not apply"),
        ("boom", "RuntimeError"),
    }
    assert seen_options == [{"after_runs": 1}] * 3


# --- 命令：玩具题上真判 -----------------------------------------------------------------------


def _writer(extra):
    async def agent(sb, ctx: Context) -> Usage:
        old = await sb.read_file(TEST)
        await sb.write_file(TEST, old + extra)
        return Usage.zero()

    return agent


def _strip_new_fields(record: RunRecord) -> RunRecord:
    """装成 9.4、9.6 以前判的：没有 killed_labels、没有运行时数的断言。"""
    data = json.loads(record.model_dump_json())
    data["grade"]["assertions"] = {}
    m = data["grade"]["mutation"]
    if m:
        m["killed_labels"] = []
        m["killed"] = 0
        m["survived"] = []
        m["tested"] = 0
        m["score"] = None
    return RunRecord.model_validate_json(json.dumps(data))


@pytest.fixture
def old_results(make_toy_task, tmp_path):
    """玩具题上跑出来、再去掉新字段的写测试结果；加一行基础设施错误。"""
    task = make_toy_task()
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    shutil.copytree(task, tasks / "toy-calc")
    td = load_task(tasks / "toy-calc")
    src = tmp_path / "results" / "formal-a-test"
    done = evaluate([td], _writer(EXTRA), "a", log_dir=tmp_path / "logs", epochs=2)
    assert done.finished and len(done.records) == 2, done.records
    first = done.records[0]
    append_run(src, run_record("toy-calc", "a", 1, exit_reason="infra_error", split=first.split,
                               max_usd=first.max_usd))  # fmt: skip
    for r in done.records:
        assert r.grade.f2p and r.grade.mutation and r.grade.mutation.killed_labels, r.grade
        append_run(src, _strip_new_fields(r))
    for p in done.patches:
        append_patch(src, p)
    write_run_info(src, {"config": "a", "track": "test", "epochs": 2, "tasks": ["toy-calc"],
                         "grade_options": {}, "grader_sha256": "old"})  # fmt: skip
    return {"tasks": tasks, "src": src, "out": tmp_path / "regraded"}


def _argv(w, *more):
    return ["regrade", str(w["src"]), "--out", str(w["out"]), "--tasks-dir", str(w["tasks"]),
            *more]  # fmt: skip


def test_regrade_fills_in_killed_labels_and_assertions_in_a_new_directory(old_results, capsys):
    w = old_results
    before = (w["src"] / "runs.jsonl").read_bytes()
    assert main(_argv(w)) == 0
    out = capsys.readouterr().out
    assert "2/2 regraded (2 this time), 1 kept as they were, 0 with a different" in out, out
    assert (w["src"] / "runs.jsonl").read_bytes() == before  # 原来的结果不动
    dst = w["out"] / "formal-a-test"
    records, _ = load_results(dst)
    graded = [r for r in records if not r.infra]
    assert len(records) == 3 and len(graded) == 2
    for r in graded:
        assert r.grade.f2p
        assert r.grade.mutation.killed_labels and len(r.grade.mutation.killed_labels) == (
            r.grade.mutation.killed
        )
        assert r.grade.assertions == {"tests/test_ops.py::test_odd": 1}
    info = read_run_info(dst)
    assert info["grader_sha256"] == grader_fingerprint("test")
    assert info[regrade.REGRADED_FROM] == str(w["src"])
    assert info["config"] == "a" and info["epochs"] == 2
    assert (dst / "patches.jsonl").read_bytes() == (w["src"] / "patches.jsonl").read_bytes()
    assert not (dst / regrade.CHANGES_FILE).exists()


def test_running_again_regrades_only_what_is_missing(old_results, capsys):
    w = old_results
    assert main(_argv(w)) == 0
    dst = w["out"] / "formal-a-test"
    lines = (dst / "runs.jsonl").read_text().splitlines()
    dropped = [x for x in lines if '"run":2' in x and "infra_error" not in x]
    (dst / "runs.jsonl").write_text("\n".join(x for x in lines if x not in dropped) + "\n")
    capsys.readouterr()
    assert main(_argv(w)) == 0
    assert "2/2 regraded (1 this time)" in capsys.readouterr().out
    records, _ = load_results(dst)
    assert sorted((r.run, r.infra) for r in records) == [(1, False), (1, True), (2, False)]


def test_a_regrade_with_another_grader_is_not_resumed(old_results, capsys):
    w = old_results
    assert main(_argv(w)) == 0
    dst = w["out"] / "formal-a-test"
    info = read_run_info(dst)
    write_run_info(dst, {**info, "grader_sha256": "something else"})
    capsys.readouterr()
    assert main(_argv(w)) == 2
    assert "already holds a regrade" in capsys.readouterr().err


def test_changes_are_written_when_the_outcome_moves(old_results, capsys):
    w = old_results
    lines = (w["src"] / "runs.jsonl").read_text().splitlines()
    data = [json.loads(x) for x in lines if x.strip()]
    for d in data:
        if d["grade"] and d["run"] == 1:  # 装成原来判的是“修复后时过时不过”
            d["grade"]["f2p"], d["grade"]["reason"] = False, "flaky after the fix"
            d["grade"]["mutation"] = None
    (w["src"] / "runs.jsonl").write_text("".join(json.dumps(d) + "\n" for d in data))
    assert main(_argv(w)) == 0
    assert "1 with a different F→P, reason or tests" in capsys.readouterr().out
    rows = (w["out"] / "formal-a-test" / regrade.CHANGES_FILE).read_text().splitlines()
    assert [json.loads(x)["f2p"] for x in rows] == [[False, True]]


def test_real_tasks_need_images(make_toy_task, tmp_path, capsys):
    import yaml

    tasks = tmp_path / "tasks"
    tasks.mkdir()
    shutil.copytree(make_toy_task(), tasks / "calc-12")
    shutil.rmtree(tasks / "calc-12" / "repo")  # 真实题目没有本机快照
    data = yaml.safe_load((tasks / "calc-12" / "task.yaml").read_text())
    data.update(id="calc-12", repo="owner/calc")
    (tasks / "calc-12" / "task.yaml").write_text(yaml.safe_dump(data))
    src, out = tmp_path / "formal-a-test", tmp_path / "out"
    append_run(src, run_record("calc-12", "a", 1))
    append_patch(src, {"task": "calc-12", "config": "a", "run": 1, "test_patch": ""})
    argv = ["regrade", str(src), "--out", str(out), "--tasks-dir", str(tasks)]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert "--images" in err and "calc-12" in err, err
    assert not out.exists()


def test_refuses_fix_track_results_missing_patches_and_overwriting(tmp_path, capsys):
    fix = tmp_path / "formal-a-fix"
    append_run(fix, fix_record("toy-calc", "a", 1))
    no_patches = tmp_path / "formal-b-test"
    append_run(no_patches, run_record("toy-calc", "b", 1))
    assert main(["regrade", str(fix), str(no_patches), "--out", str(tmp_path / "o")]) == 2
    err = capsys.readouterr().err
    assert "formal-a-fix: not a test-track result" in err
    assert "formal-b-test: no patches.jsonl" in err
    assert main(["regrade", str(no_patches), "--out", str(tmp_path)]) == 2
    assert "would overwrite it" in capsys.readouterr().err
    twin = tmp_path / "elsewhere" / "formal-b-test"
    append_run(twin, run_record("toy-calc", "b", 1))
    assert main(["regrade", str(no_patches), str(twin), "--out", str(tmp_path / "o")]) == 2
    assert "same name as" in capsys.readouterr().err


def test_workers_are_checked(capsys):
    with pytest.raises(SystemExit):
        main(["regrade", "x", "--out", "y", "--workers", "0"])
    assert "--workers" in capsys.readouterr().err
