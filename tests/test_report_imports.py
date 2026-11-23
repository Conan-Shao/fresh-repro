"""出报告不导入 Inspect（5.5 演练：fresh-repro report 顺带拉上 inspect_ai，多一秒多、几十 MB）。

评委（6.3）和失败轨迹标签（6.4）的“评委判定”“失败轨迹标签”两节要读判定、算一致性，这些在
judge_core、trajectory_core 里，不导入 inspect_ai。在子进程里跑，看跑完以后 sys.modules 里有没有。
"""

import json
import subprocess
import sys

from conftest import run_record

from freshrepro.results import append_run

JUDGE_VERSION = "aaaaaaaaaaaa"
LABEL_VERSION = "cccccccccccc"


def _jsonl(path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def results_with_labels(tmp_path):
    """一个结果目录（带评委的判定和轨迹标签），一个盲标目录：两节的一致性都能用。"""
    run_dir = tmp_path / "results" / "r1"
    runs = [("toy-a", "dsh-code", 1, True), ("toy-a", "dsh-code", 2, False),
            ("toy-b", "dsh-code", 1, False), ("toy-a", "opencode", 1, True),
            ("toy-b", "opencode", 1, False)]  # fmt: skip
    for task, config, run, f2p in runs:
        append_run(run_dir, run_record(task, config, run, f2p=f2p))
    verdicts = ["on_target", "partial", "off_target", "on_target", "partial"]
    _jsonl(run_dir / "judge" / "judge.jsonl", [
        {"task": t, "config": c, "run": n, "verdict": v, "version": JUDGE_VERSION,
         "model": "anthropic/claude-opus-5-5", "reason": "", "raw": "", "stop_reason": "stop"}
        for (t, c, n, _), v in zip(runs, verdicts, strict=True)
    ])  # fmt: skip
    failed = [(t, c, n) for t, c, n, f2p in runs if not f2p]
    _jsonl(run_dir / "judge" / "trajectories.jsonl", [
        {"track": "test", "task": t, "config": c, "run": n, "primary": "loop", "secondary": None,
         "version": LABEL_VERSION, "prompt_version": "traj-1"}
        for t, c, n in failed
    ])  # fmt: skip
    labels = tmp_path / "labels"
    labels.mkdir()
    (labels / "agreement.json").write_text(json.dumps({
        "n": 50, "kappa": 0.8, "threshold": 0.6, "min_labels": 50, "usable": True,
        "reason": None, "judge_version": JUDGE_VERSION, "judge_model": "anthropic/claude-opus-5-5",
    }))  # fmt: skip
    (labels / "trajectory-agreement.json").write_text(json.dumps({"min_labels": 1}))
    key = ["sample\ttrack\ttask\tconfig\trun\tversion\tresults\tprompt_version"]
    key += [f"L{i}\ttest\t{t}\t{c}\t{n}\t{LABEL_VERSION}\t../results/r1\ttraj-1"
            for i, (t, c, n) in enumerate(failed, 1)]  # fmt: skip
    (labels / "trajectory-labels-key.tsv").write_text("\n".join(key) + "\n")
    sheet = ["sample\thuman\tnote"] + [f"L{i}\tloop\t" for i in range(1, len(failed) + 1)]
    (labels / "trajectory-labels.tsv").write_text("\n".join(sheet) + "\n")
    return run_dir, labels


HEAVY = ("inspect_ai", "freshrepro.judge", "freshrepro.trajectory_labels")
"""子进程跑完以后不该在 sys.modules 里的：Inspect，和导入 Inspect 的两个评委模块。"""
LOADED = f"[m for m in {HEAVY!r} if m in sys.modules]"
"""子进程里算 HEAVY 里哪些导入了。"""

BUILD = """
import json, sys
from freshrepro import judge_core, trajectory_core
from freshrepro.report import build, render
from freshrepro.results import load_results

run_dir, labels = sys.argv[1:]
records, sources = load_results(run_dir)
built = build(records, sources=sources, resamples=50,
              judge=judge_core.report_input([run_dir], labels),
              trajectory_labels=trajectory_core.report_input([run_dir], labels))
text = render(built)
test = built["splits"]["test"]
print(json.dumps({"judge": test["judge"]["usable"],
                  "trajectories": test["trajectory_labels"]["usable"],
                  "sections": ["### 评委判定" in text, "### 失败轨迹标签" in text],
                  "loaded": LOADED}))
""".replace("LOADED", LOADED)


def test_build_and_render_do_not_import_inspect(tmp_path):
    run_dir, labels = results_with_labels(tmp_path)
    done = subprocess.run([sys.executable, "-c", BUILD, str(run_dir), str(labels)],
                          capture_output=True, text=True, check=True)  # fmt: skip
    out = json.loads(done.stdout)
    # 两节都真的出数了（一致性能用），不是走了不读判定的那条路
    assert out["judge"] is True and out["trajectories"] is True
    assert out["sections"] == [True, True]
    assert out["loaded"] == []


CLI = """
import sys
from freshrepro.cli import main

code = main(sys.argv[1:])
print("loaded:", LOADED, file=sys.stderr)
sys.exit(code)
""".replace("LOADED", LOADED)


def test_the_report_command_does_not_import_inspect(tmp_path):
    run_dir, labels = results_with_labels(tmp_path)
    args = ["report", str(run_dir), "--labels", str(labels), "--trajectory-labels", str(labels),
            "--resamples", "50"]  # fmt: skip
    # 在 tmp_path 里跑：没有 tasks/，不读难度标签
    done = subprocess.run([sys.executable, "-c", CLI, *args], cwd=tmp_path, capture_output=True,
                          text=True, check=True)  # fmt: skip
    assert "### 评委判定" in done.stdout and "### 失败轨迹标签" in done.stdout
    assert "loaded: []" in done.stderr
