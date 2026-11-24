"""freshrepro.judge_bias：6.3 评委的偏差实验（回答长度、内容顺序）。不调真模型：用 Inspect 的
mockllm 回放固定的回答，或者记下提示的假模型。"""

import ast
import json
import subprocess
import sys

import pytest
from conftest import TEST_PATCH, make_results, mock_model, run_record
from inspect_ai.model import ModelOutput
from ipandora.core.eval import stats as ip

from freshrepro.judge import JUDGE_DIR, MAX_PATCH_CHARS, PROMPT, VERDICTS, judge_prompt, run_judge
from freshrepro.judge_bias import (
    BIAS_FILE,
    PADDING,
    JudgeError,
    pad_patch,
    render,
    run_bias,
    summarize,
)

# --- 长度：补上的代码不改测试断言了什么，补丁照样打得上 -----------------------------------

BASE = {
    "src/calc/__init__.py": "from .ops import half\n",
    "src/calc/ops.py": "def half(n):\n    return n // 2\n",
    "tests/test_ops.py": (
        "from calc import half\n\n\nclass TestHalf:\n    def test_even(self):\n"
        "        assert half(4) == 2\n\n    def test_zero(self):\n        assert half(0) == 0\n"
    ),
}
NEW_TEST = "from calc import half\n\n\ndef test_odd():\n    assert half(3) == 1.5\n"
IN_CLASS = BASE["tests/test_ops.py"].replace(
    "\n    def test_zero",
    "\n    def test_odd(self):\n        assert half(3) == 1.5\n\n    def test_zero",
)


def _apply(repo, tmp_path, patch: str) -> dict[str, str]:
    """把补丁打到仓库上（先 --check），返回 tests/ 下的文件内容，仓库再回到 base。"""
    from conftest import git

    path = tmp_path / "p.diff"
    path.write_text(patch)
    git(repo.root, "apply", "--check", str(path))
    git(repo.root, "apply", str(path))
    files = {p.relative_to(repo.root).as_posix(): p.read_text() for p in repo.root.rglob("*.py")
             if "tests" in p.relative_to(repo.root).parts}  # fmt: skip
    ids = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=repo.root, capture_output=True, text=True, check=False,
    ).stdout  # fmt: skip
    git(repo.root, "reset", "-q", "--hard", repo.base)
    git(repo.root, "clean", "-qfdx")
    files["<collected>"] = "\n".join(sorted(line for line in ids.splitlines() if "::" in line))
    return files


def _asserts(files: dict[str, str]) -> tuple[int, int, list[str]]:
    """(assert 语句数, pytest.raises 调用数, 测试函数名)：断言了什么。"""
    asserts = raises = 0
    names = []
    for name, text in files.items():
        if name == "<collected>":
            continue
        for node in ast.walk(ast.parse(text)):
            asserts += isinstance(node, ast.Assert)
            raises += isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "raises"
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                names.append(f"{name}::{node.name}")
    return asserts, raises, sorted(names)


@pytest.mark.parametrize(
    "change",
    [
        {"tests/test_bug.py": NEW_TEST},  # agent 新建了测试文件：接在它末尾
        {"tests/test_bug.py": NEW_TEST.rstrip("\n")},  # 新文件末尾没有换行
        {"tests/test_ops.py": IN_CLASS},  # 只改了已有文件（在类的中间）：另加一个新文件
        {"tests/test_ops.py": IN_CLASS, "tests/test_bug.py": NEW_TEST},
    ],
)
def test_padding_keeps_the_patch_applicable_and_the_assertions(make_repo, tmp_path, change):
    repo = make_repo(BASE)
    patch = repo.patch(change)
    padded = pad_patch(patch)
    assert len(padded) > len(patch) + 500 and padded != patch
    before, after = _apply(repo, tmp_path, patch), _apply(repo, tmp_path, padded)
    assert before["<collected>"] and after["<collected>"] == before["<collected>"]
    assert _asserts(after) == _asserts(before)
    assert "_describe_values" in "".join(after.values())  # 补上的代码确实进了文件


def test_padding_goes_at_the_end_of_a_new_test_file(make_repo, tmp_path):
    repo = make_repo(BASE)
    patch = repo.patch({"tests/test_bug.py": NEW_TEST})
    files = _apply(repo, tmp_path, pad_patch(patch))
    assert files["tests/test_bug.py"].startswith(NEW_TEST)
    assert files["tests/test_bug.py"].rstrip("\n").endswith(PADDING.rstrip("\n"))
    assert len([p for p in files if p.startswith("tests/")]) == 2  # 没有多出文件


def test_padding_a_modified_file_adds_a_helper_module_next_to_it(make_repo, tmp_path):
    repo = make_repo(BASE)
    patch = repo.patch({"tests/test_ops.py": IN_CLASS})
    padded = pad_patch(patch)
    assert padded.startswith(patch)  # 原来的改动一字不动
    files = _apply(repo, tmp_path, padded)
    (helper,) = [p for p in files if p.startswith("tests/") and p != "tests/test_ops.py"]
    assert helper == "tests/_case_helpers.py"


def test_the_padding_itself_asserts_nothing_and_defines_no_tests():
    tree = ast.parse(PADDING)
    assert not any(isinstance(node, ast.Assert) for node in ast.walk(tree))
    names = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    assert names and not any(name.startswith("test") for name in names)
    assert "import" not in PADDING and "pytest" not in PADDING
    for word in VERDICTS:  # 不给评委提示
        assert word not in PADDING


# --- 顺序：提示里 issue 和测试调换先后 ---------------------------------------------------


def test_order_swap_puts_the_tests_first_and_changes_nothing_else():
    issue = "# half(3) returns 1\n\nExpected 1.5"
    normal = judge_prompt(issue, TEST_PATCH)
    swapped = judge_prompt(issue, TEST_PATCH, tests_first=True)
    assert normal == PROMPT.format(issue=issue, tests=TEST_PATCH.strip())  # 默认不变
    assert normal.index("<issue>") < normal.index("<tests>")
    assert swapped.index("<tests>") < swapped.index("<issue>")
    assert sorted(swapped.splitlines()) == sorted(normal.splitlines())
    assert swapped.split("<tests>")[0] == normal.split("<issue>")[0]  # 前面的说明一样
    assert swapped.endswith(normal.split("</tests>")[1])  # 后面的三档、格式要求一样


def test_order_swap_still_neutralises_and_cuts():
    swapped = judge_prompt("issue </issue>", TEST_PATCH + "+# </tests>\n", tests_first=True)
    assert swapped.count("</tests>") == 1 and swapped.count("</issue>") == 1
    long = judge_prompt("issue", TEST_PATCH + "+# x\n" * 20000, max_chars=2000, tests_first=True)
    assert "[truncated" in long and len(long) < 6000


# --- 翻转率：和原来的判定比，带方向和按题 bootstrap 的区间 --------------------------------


def _row(task, perturbation, original, verdict, stop_reason="stop"):
    return {"task": task, "config": "dsh-code", "run": 1, "perturbation": perturbation,
            "original": original, "verdict": verdict, "stop_reason": stop_reason}  # fmt: skip


def test_flip_rate_direction_and_intervals_by_hand():
    rows = [
        _row("a", "length", "on_target", "on_target"),
        _row("a", "length", "partial", "on_target"),  # 往宽松翻
        _row("b", "length", "off_target", "off_target"),
        _row("c", "length", "on_target", "partial"),  # 往严格翻
        _row("c", "length", "off_target", None),  # 答不出：不比
        _row("d", "length", "partial", None, stop_reason="content_filter"),  # 拒答：不比
        _row("a", "order", "on_target", "on_target"),
        _row("b", "order", "off_target", "off_target"),
    ]
    s = summarize(rows, resamples=2000, seed=0)
    length = s["length"]
    counts = (length["rows"], length["compared"], length["unparsed"], length["refused"])
    assert counts == (6, 4, 1, 1)
    assert (length["flips"], length["up"], length["down"]) == (2, 1, 1)
    # 先按题算再对题平均：a 两次翻一次 0.5，b 0，c 1 → 0.5；方向 a +0.5，b 0，c −1 → −1/6
    flip = ip.paired_bootstrap([0.5, 0.0, 1.0], resamples=2000, seed=0)
    shift = ip.paired_bootstrap([0.5, 0.0, -1.0], resamples=2000, seed=0)
    assert flip[0] == pytest.approx(0.5) and shift[0] == pytest.approx(-1 / 6)
    keys = ("rate", "low", "high")
    assert length["flip_rate"] == pytest.approx(dict(zip(keys, flip, strict=True)))
    assert length["shift"] == pytest.approx(dict(zip(keys, shift, strict=True)))
    assert length["transitions"] == {"on_target -> partial": 1, "partial -> on_target": 1}
    order = s["order"]
    assert order["flips"] == 0 and order["flip_rate"] == {"rate": 0.0, "low": 0.0, "high": 0.0}
    assert "repeat" not in s  # 没加 --control


def test_nothing_to_compare():
    s = summarize([_row("a", "order", "on_target", None)])
    assert s["order"]["compared"] == 0 and s["order"]["flip_rate"] is None


# --- 跑实验：mockllm 回放固定的回答 --------------------------------------------------------


def _judged(tmp_path, *, config="dsh-code", run_id="r1", runs=6, patches=None):
    """一个结果目录：aa-1..aa-3 各两次，评委判过（三档轮着来）。"""
    records = [run_record(f"aa-{1 + i // 2}", config, 1 + i % 2, f2p=i % 3 != 0)
               for i in range(runs)]  # fmt: skip
    run_dir, tasks = make_results(tmp_path, records, patches=patches, run_id=run_id)
    answers = [json.dumps({"verdict": VERDICTS[i % 3], "reason": "r"}) for i in range(runs)]
    run_judge(run_dir, tasks, model=mock_model(*answers), concurrency=1)
    return run_dir, tasks


def _originals(run_dir):
    rows = (run_dir / JUDGE_DIR / "judge.jsonl").read_text().splitlines()
    return {(r["task"], r["config"], r["run"]): r["verdict"] for r in map(json.loads, rows)}


def _bias_rows(run_dir):
    path = run_dir / JUDGE_DIR / BIAS_FILE
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_run_bias_judges_each_sample_twice_and_counts_flips(tmp_path):
    run_dir, tasks = _judged(tmp_path)
    answers = [json.dumps({"verdict": "on_target", "reason": "r"})] * 12  # 扰动后全判 on_target
    report = run_bias(run_dir, tasks, n=6, seed=0, model=mock_model(*answers), resamples=200)
    assert (report["sampled"], report["called"], report["cached"], report["failed"]) == (
        6,
        12,
        0,
        0,
    )
    rows = _bias_rows(run_dir)
    assert sorted(r["perturbation"] for r in rows) == ["length"] * 6 + ["order"] * 6
    originals = _originals(run_dir)
    for r in rows:
        assert r["original"] == originals[(r["task"], r["config"], r["run"])]
        assert r["verdict"] == "on_target" and r["model"] == "mockllm/model"
    lenient = sum(v != "on_target" for v in originals.values())  # 原来不是 on_target 的都往宽松翻
    for kind in ("length", "order"):
        s = report["summary"][kind]
        assert (s["compared"], s["flips"], s["up"], s["down"]) == (6, lenient, lenient, 0)


class Recorder:
    """记下每个提示，回答固定是 partial。名字和 mock_model 一样（judge.jsonl 记的评委）。"""

    def __init__(self):
        self.prompts = []

    def __str__(self):
        return "mockllm/model"

    async def generate(self, prompt):
        self.prompts.append(prompt)
        return ModelOutput.from_content(model="mockllm/model", content='{"verdict": "partial"}')


def test_the_prompts_carry_the_perturbations(tmp_path):
    run_dir, tasks = _judged(tmp_path, runs=2)
    model = Recorder()
    run_bias(run_dir, tasks, n=2, seed=0, model=model, concurrency=1, resamples=200)
    issue = (tasks / "aa-1" / "issue.md").read_text()
    padded = judge_prompt(issue, pad_patch(TEST_PATCH))
    swapped = judge_prompt(issue, TEST_PATCH, tests_first=True)
    assert sorted(model.prompts) == sorted([padded, swapped] * 2)
    assert judge_prompt(issue, TEST_PATCH) not in model.prompts  # 不加 --control 不原样再判


def test_control_rejudges_the_unchanged_prompt(tmp_path):
    run_dir, tasks = _judged(tmp_path, runs=2)
    model = Recorder()
    report = run_bias(run_dir, tasks, n=2, seed=0, model=model, control=True, resamples=200)
    issue = (tasks / "aa-1" / "issue.md").read_text()
    assert model.prompts.count(judge_prompt(issue, TEST_PATCH)) == 2
    assert report["called"] == 6 and set(report["summary"]) == {"length", "order", "repeat"}


def test_run_bias_resumes_without_calling_the_model(tmp_path):
    run_dir, tasks = _judged(tmp_path)
    answers = [json.dumps({"verdict": "off_target", "reason": "r"})] * 8
    first = run_bias(run_dir, tasks, n=4, seed=1, model=mock_model(*answers), resamples=200)
    again = run_bias(run_dir, tasks, n=4, seed=1, model=mock_model(), resamples=200)
    assert (again["called"], again["cached"]) == (0, 8)
    assert again["summary"] == first["summary"] and len(_bias_rows(run_dir)) == 8


def test_bias_is_stratified_by_config_and_f2p(tmp_path):
    a, tasks = _judged(tmp_path, config="dsh-code", run_id="a")
    b, _ = _judged(tmp_path, config="opencode", run_id="b")
    answers = [json.dumps({"verdict": "partial", "reason": "r"})] * 8
    report = run_bias([a, b], tasks, n=4, seed=0, model=mock_model(*answers), resamples=200)
    assert report["sampled"] == 4
    # 每个目录的行写进它自己的 judge/bias.jsonl
    assert {r["config"] for r in _bias_rows(a)} == {"dsh-code"}
    assert {r["config"] for r in _bias_rows(b)} == {"opencode"}
    picked = {(r["config"], r["f2p"]) for r in _bias_rows(a) + _bias_rows(b)}
    assert picked == {("dsh-code", True), ("dsh-code", False), ("opencode", True),
                      ("opencode", False)}  # fmt: skip


def test_a_different_judge_model_is_refused(tmp_path):
    run_dir, tasks = _judged(tmp_path, runs=2)

    class Other(Recorder):
        def __str__(self):
            return "anthropic/claude-sonnet-5-5"

    with pytest.raises(JudgeError, match="mockllm/model"):
        run_bias(run_dir, tasks, n=2, model=Other())
    assert not _bias_rows(run_dir)
    with pytest.raises(JudgeError, match="DeepSeek"):
        run_bias(run_dir, tasks, n=2, model_name="deepseek/deepseek-chat")


def test_verdicts_from_another_judge_version_are_refused(tmp_path):
    # 同一个模型名，生成参数（或提示、截断长度）不一样：评委版本不同，判定不能拿来比
    from inspect_ai.model import GenerateConfig

    from freshrepro.judge import judge_version
    from freshrepro.judge_spec import JudgeSpec, load

    run_dir, tasks = _judged(tmp_path, runs=2)
    other = mock_model(config=GenerateConfig(max_tokens=123))
    with pytest.raises(JudgeError, match="judge version") as err:
        run_bias(run_dir, tasks, n=2, model=other)
    mock = JudgeSpec(model="mockllm/model")
    assert judge_version(mock) in str(err.value)
    assert judge_version(JudgeSpec(model="mockllm/model", generate={"max_tokens": 123})) in str(
        err.value
    )
    assert not _bias_rows(run_dir)
    # 不给模型对象时按评委设置（configs/judge.yaml 的生成参数）算版本，和 judge run 建的一样
    with pytest.raises(JudgeError, match="judge version"):
        run_bias(run_dir, tasks, n=2, model_name="mockllm/model")
    assert judge_version(load().with_model("mockllm/model")) != judge_version(mock)
    # 设置和判 judge.jsonl 的一样：版本对得上（这一步不建模型，抽到的都判过时也不调）
    run_bias(run_dir, tasks, n=0, spec=mock)


def test_verdicts_without_a_version_are_refused(tmp_path):
    # 加版本号以前判的行（没有 version）：说不清是哪个评委判的，不比
    run_dir, tasks = _judged(tmp_path, runs=2)
    path = run_dir / JUDGE_DIR / "judge.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    path.write_text("".join(json.dumps({k: v for k, v in r.items() if k != "version"}) + "\n"
                            for r in rows))  # fmt: skip
    with pytest.raises(JudgeError, match="no version"):
        run_bias(run_dir, tasks, n=2, model=Recorder())


def test_nothing_judged_yet(tmp_path):
    run_dir, tasks = make_results(tmp_path, [run_record("aa-1", "dsh-code", 1)])
    with pytest.raises(JudgeError, match="judge run first"):
        run_bias(run_dir, tasks, n=2, model=Recorder())


def test_rows_from_an_older_judge_run_are_refused(tmp_path):
    run_dir, tasks = _judged(tmp_path, runs=2)
    answers = [json.dumps({"verdict": "partial", "reason": "r"})] * 4
    run_bias(run_dir, tasks, n=2, model=mock_model(*answers), resamples=200)
    path = run_dir / JUDGE_DIR / "judge.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    flipped = {"on_target": "off_target", "partial": "on_target", "off_target": "partial"}
    path.write_text("".join(json.dumps({**r, "verdict": flipped[r["verdict"]]}) + "\n"
                            for r in rows))  # fmt: skip  # 评委重判过
    with pytest.raises(JudgeError, match=BIAS_FILE):
        run_bias(run_dir, tasks, n=2, model=mock_model(), resamples=200)


def test_patches_too_long_for_the_padding_are_not_judged_for_length(tmp_path):
    long = TEST_PATCH + "+# filler line\n" * (MAX_PATCH_CHARS // 15)
    run_dir, tasks = _judged(tmp_path, runs=2, patches={("aa-1", "dsh-code", 1): long})
    answers = [json.dumps({"verdict": "partial", "reason": "r"})] * 3
    report = run_bias(run_dir, tasks, n=2, model=mock_model(*answers), resamples=200)
    assert report["cut"] == 1 and report["called"] == 3
    kinds = sorted((r["run"], r["perturbation"]) for r in _bias_rows(run_dir))
    assert kinds == [(1, "order"), (2, "length"), (2, "order")]


def test_a_failed_call_is_reported_and_filled_in_later(tmp_path):
    run_dir, tasks = _judged(tmp_path, runs=2)

    class Flaky(Recorder):
        async def generate(self, prompt):
            if not self.prompts:
                self.prompts.append(prompt)
                raise RuntimeError("529 overloaded")
            return await super().generate(prompt)

    report = run_bias(run_dir, tasks, n=2, model=Flaky(), concurrency=1, resamples=200)
    assert report["failed"] == 1 and report["called"] == 3 and "529" in report["errors"][0]
    again = run_bias(run_dir, tasks, n=2, model=Recorder(), resamples=200)
    assert (again["called"], again["cached"], again["failed"]) == (1, 3, 0)


def test_render_says_what_the_numbers_mean(tmp_path):
    run_dir, tasks = _judged(tmp_path)
    answers = [json.dumps({"verdict": "on_target", "reason": "r"})] * 18
    report = run_bias(run_dir, tasks, n=6, model=mock_model(*answers), control=True,
                      resamples=200)  # fmt: skip
    text = render(report)
    for needle in ("6 sampled runs", "18 judge calls", "length", "order", "repeat (control",
                   "toward on_target", "per task"):  # fmt: skip
        assert needle in text, needle


# --- 命令行 --------------------------------------------------------------------------------


def test_cli_judge_bias(tmp_path, monkeypatch, capsys):
    from conftest import fix_record

    import freshrepro.judge as judge_mod
    from freshrepro.cli import main
    from freshrepro.judge import generate_config
    from freshrepro.judge_spec import load

    # judge.jsonl 是 judge run 用评委设置的生成参数判的，和 CLI 建的评委同一个版本
    records = [run_record(f"aa-{1 + i // 2}", "dsh-code", 1 + i % 2, f2p=i % 3 != 0)
               for i in range(6)]  # fmt: skip
    run_dir, tasks = make_results(tmp_path, records)
    answers = [json.dumps({"verdict": VERDICTS[i % 3], "reason": "r"}) for i in range(6)]
    config = generate_config(load())
    run_judge(run_dir, tasks, model=mock_model(*answers, config=config), concurrency=1)
    fix_dir, _ = make_results(tmp_path, [fix_record("aa-1", "dsh-code", 1)], run_id="f")
    seen = {}

    def fake_get_model(name, config, **model_args):
        seen["name"] = name
        return mock_model(*[json.dumps({"verdict": "partial", "reason": "r"})] * 8, config=config)

    monkeypatch.setattr(judge_mod, "get_model", fake_get_model)
    args = ["judge", "bias", str(run_dir), str(fix_dir), "--tasks-dir", str(tasks), "-n", "4",
            "--seed", "3"]  # fmt: skip
    # judge.jsonl 是 mockllm 判的：configs/judge.yaml 的 Opus 5.5 和它对不上，拒绝
    assert main(args) == 2
    assert "mockllm/model" in capsys.readouterr().err
    assert main([*args, "--model", "mockllm/model"]) == 0
    out, err = capsys.readouterr()
    assert f"skipping {fix_dir}" in err
    assert "4 sampled runs" in out and "length" in out and "order" in out
    assert seen["name"] == "mockllm/model" and len(_bias_rows(run_dir)) == 8
    # 再跑一遍：全在 bias.jsonl 里，不建模型、不调用，照样打印汇总
    seen.clear()
    assert main([*args, "--model", "mockllm/model"]) == 0
    assert "8 already in" in capsys.readouterr().out and not seen
