"""6.4 失败轨迹标签不调模型的那一半：标签、盲标文件名、读评委的标签、一致性、出报告要的东西。

不导入 Inspect：fresh-repro report --trajectory-labels 只导入这里，不导入
freshrepro.trajectory_labels。trajectory_labels.py 从这里导入这些名字，照旧导出。评委怎么打标签、
怎么抽样盲标见 freshrepro.trajectory_labels。
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from freshrepro.judge_core import (
    JUDGE_DIR,
    KAPPA_THRESHOLD,
    MIN_LABELS,
    JudgeError,
    _read_tsv,
    check_annotator,
    cohen_kappa,
    unusable_reason,
)
from freshrepro.results import jsonl_lines, runs_file

LABELS: dict[str, str] = {
    "wrong_plan": "规划错误",
    "wrong_tool": "调错工具",
    "hallucination": "幻觉",
    "loop": "死循环",
    "early_stop": "过早结束",
    "environment": "环境问题",
    "other": "其他",
}
"""标签 -> 报告里的名字，按报告的列序。"""

LABELS_FILE = "trajectories.jsonl"
"""results/<run_id>/judge/ 下评委的标签，一次运行一行。"""
SHEET = "trajectory-labels.md"
SHEET_TSV = "trajectory-labels.tsv"
KEY_TSV = "trajectory-labels-key.tsv"
AGREEMENT_FILE = "trajectory-agreement.json"
"""盲标的文件：和评委判定（6.3）的 labels.*、agreement.json 不重名，可以放在同一个目录。"""

Key = tuple[str, str, str, int]
"""(track, task, config, run)：一次运行。两项各自从第 1 次数起，所以要带上 track。"""


# --- 评委的标签 ---------------------------------------------------------------------------


def _row_key(row: dict) -> Key:
    return row["track"], row["task"], row["config"], row["run"]


def read_rows(run_dir: str | Path) -> list[dict]:
    """results/<run_id>/judge/trajectories.jsonl 的每一行，按写进去的顺序（重标过的有好几行）。"""
    path = Path(run_dir) / JUDGE_DIR / LABELS_FILE
    if not path.exists():
        return []
    lines = jsonl_lines(path.read_text(encoding="utf-8"))
    return [json.loads(line) for line in lines if line.strip()]


def load_rows(run_dir: str | Path) -> dict[Key, dict]:
    """results/<run_id>/judge/trajectories.jsonl：每次运行最后一行（重标过的以新的为准）。"""
    return {_row_key(r): r for r in read_rows(run_dir)}


# --- 一致性 ---------------------------------------------------------------------------


def agreement(
    labels_dir: str | Path,
    *,
    min_labels: int = MIN_LABELS,
    write: bool = True,
    annotator: str | None = None,
) -> dict:
    """人标的和评委的主要标签比：n、没标的条数、一致率、kappa、混淆矩阵、能不能用、提示版本和
    标签版本。write 时写 trajectory-agreement.json（出报告时只读，不写）。

    评委的标签去 trajectory-labels-key.tsv 记的结果目录里找（相对盲标目录）。能用（usable）要
    kappa ≥ KAPPA_THRESHOLD，并且至少 min_labels 条人标了、评委也标了；不能用时 reason 写原因。

    抽样以后评委的标签变了（换了版本重标，最后一行不再是抽样时那个 version）：write 时抛
    JudgeError；出报告时（write=False）不抛，usable 是 False、reason 写哪几条变了，报告照常出。

    annotator 是谁标的：None 是本人；模型代标时给名字，记进 annotator，报告写明不是人工验证。
    """
    if min_labels < 1:
        raise JudgeError(f"min_labels must be at least 1, got {min_labels}")
    annotator = check_annotator(annotator)
    folder = Path(labels_dir)
    key: dict[str, tuple[Key, str | None, Path]] = {}
    prompts: set[str] = set()
    for r in _read_tsv(folder / KEY_TSV):
        k = (r["track"], r["task"], r["config"], int(r["run"]))
        key[r["sample"]] = (k, r.get("version") or None, folder / r["results"])
        prompts.add(r["prompt_version"])
    labeled = {source: load_rows(source) for source in {s for _, _, s in key.values()}}
    human, judge, unlabeled, bad, stale = [], [], 0, [], []
    versions = set()
    for row in _read_tsv(folder / SHEET_TSV):
        label = row["human"].strip()
        if not label:
            unlabeled += 1
            continue
        if label not in LABELS:
            bad.append(f"{row['sample']}: {label!r}")
            continue
        if row["sample"] not in key:
            bad.append(f"{row['sample']}: not in {KEY_TSV}")
            continue
        k, version, source = key[row["sample"]]
        mine = labeled[source].get(k)
        if mine is None:
            bad.append(f"{row['sample']}: no label from the judge in {source}")
            continue
        if mine.get("version") != version or mine["primary"] not in LABELS:
            now = mine.get("version") or "no version"
            stale.append(f"{row['sample']} (sampled at {version or 'no version'}, now {now})")
            continue
        human.append(label)
        judge.append(mine["primary"])
        versions.add(version)
    if bad:
        raise JudgeError(
            f"{SHEET_TSV}: each label must be one of {', '.join(LABELS)} for a sample the judge "
            "labeled: " + "; ".join(bad)
        )
    changed = None
    if stale:
        changed = (
            "the judge's labels changed after the blind sample was drawn (labeled again with "
            f"another version?): {'; '.join(stale)}; draw a new sample"
        )
        if write:
            raise JudgeError(f"{SHEET_TSV}: {changed}")
    result: dict = {"n": len(human), "unlabeled": unlabeled, "agreement": None, "kappa": None,
                    "threshold": KAPPA_THRESHOLD, "min_labels": min_labels, "usable": False,
                    "reason": None, "confusion": {},
                    "prompt_version": ", ".join(sorted(prompts)) or None,
                    "version": ", ".join(sorted(versions)) or None,
                    "annotator": annotator}  # fmt: skip
    if human:
        result["agreement"] = sum(h == j for h, j in zip(human, judge, strict=True)) / len(human)
        result["kappa"] = cohen_kappa(human, judge)
        pairs = Counter(zip(human, judge, strict=True))
        result["confusion"] = {f"{h} / {j}": c for (h, j), c in sorted(pairs.items())}
    result["reason"] = unusable_reason(result["n"], result["kappa"], min_labels)
    if len(versions) > 1:
        several = "labels from several label versions"
        result["reason"] = "; ".join(filter(None, [result["reason"], several]))
    if changed:
        result["reason"] = "; ".join(filter(None, [changed, result["reason"]]))
    result["usable"] = result["reason"] is None
    if write:
        (folder / AGREEMENT_FILE).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def report_input(run_dirs: Sequence[str | Path], labels_dir: str | Path) -> dict:
    """出报告用：几个结果目录里评委的标签，加上盲标目录里现算的一致性（只读，不写文件）。

    一致性按盲标文件现算（标签后来又填了的也算上）；至少几条用上次 --agreement 记在
    trajectory-agreement.json 里的 min_labels（--min-labels 改过的照用，报告里写着）和
    annotator（谁标的），没有这个文件时用 MIN_LABELS、本人。
    """
    rows: dict[Key, dict] = {}
    for path in run_dirs:  # 结果目录或 runs.jsonl，和 report 的参数一样
        rows |= load_rows(runs_file(path).parent)
    saved = Path(labels_dir) / AGREEMENT_FILE
    last = json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else {}
    measured = agreement(labels_dir, min_labels=last.get("min_labels", MIN_LABELS), write=False,
                         annotator=last.get("annotator"))  # fmt: skip
    return {"agreement": measured, "rows": rows}


__all__ = [
    "AGREEMENT_FILE",
    "KEY_TSV",
    "LABELS",
    "LABELS_FILE",
    "SHEET",
    "SHEET_TSV",
    "agreement",
    "load_rows",
    "read_rows",
    "report_input",
]
