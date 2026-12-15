"""9.8 评委一致性的口径：标注之前定死的门槛和指标（configs/agreement-protocol.yaml），
和按口径算的数。

不导入 Inspect，出报告只导入这里和 judge_core。

- 指标：一致率、Cohen's kappa、PABAK、Gwet's AC1（三档固定是 VERDICTS，不按看到的类别数），
  每一档评委的精确率、召回率（以人标的为准）。都可以带抽样权重：分层抽样时每条代表它那一层
  的多少次运行，按权重还原到总体
- 口径（Protocol）：主指标和门槛、最少条数、抽样时每档至少几条、每档精确率和召回率的门槛、
  负样本几条和要判对多少。judge sample 抄进盲标目录的 protocol.json，judge agreement 只按那份
  算：抽完以后再改 configs/agreement-protocol.yaml 不影响这一批
- failures：按口径列出不能用的原因，没有就是能用。报告按 agreement.json 里记的数和口径
  重新判一遍（不只信 usable）
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import yaml

from freshrepro.judge_core import VERDICTS, JudgeError

DEFAULT_FILE = Path(__file__).resolve().parents[2] / "configs" / "agreement-protocol.yaml"
PROTOCOL_FILE = "protocol.json"
"""盲标目录里定死的口径（judge sample 写）。"""
NEGATIVES_FILE = "negatives.jsonl"
"""盲标目录里负样本的判定（judge negatives 写）。"""
METRICS = ("ac1", "pabak", "kappa")
METRIC_NAMES = {"ac1": "Gwet's AC1", "pabak": "PABAK", "kappa": "kappa"}


@dataclass(frozen=True)
class Protocol:
    """一致性的口径（9.8）。字段的意思见 configs/agreement-protocol.yaml。"""

    metric: str = "ac1"
    threshold: float = 0.6
    min_labels: int = 50
    min_per_verdict: int = 10
    class_min_n: int = 5
    class_min_precision: float = 0.6
    class_min_recall: float = 0.6
    negatives: int = 30
    negatives_min_off_target: float = 0.8

    def __post_init__(self) -> None:
        if self.metric not in METRICS:
            raise JudgeError(f"metric must be one of {', '.join(METRICS)}, got {self.metric!r}")
        for name in ("threshold", "class_min_precision", "class_min_recall",
                     "negatives_min_off_target"):  # fmt: skip
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or not -1 <= value <= 1:
                raise JudgeError(f"{name} must be a number from -1 to 1, got {value!r}")
        for name in ("min_labels", "min_per_verdict", "class_min_n", "negatives"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise JudgeError(f"{name} must be a whole number >= 0, got {value!r}")
        if self.min_labels < 1:
            raise JudgeError(f"min_labels must be at least 1, got {self.min_labels}")

    @classmethod
    def from_dict(cls, data: dict, where: str = "protocol") -> Protocol:
        if not isinstance(data, dict):
            raise JudgeError(f"{where}: not a mapping")
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise JudgeError(f"{where}: unknown keys {', '.join(unknown)}")
        try:
            return cls(**data)
        except JudgeError as exc:
            raise JudgeError(f"{where}: {exc}") from None

    def to_dict(self) -> dict:
        return asdict(self)

    def digest(self) -> str:
        """口径的 sha256 前 12 位：报告和 agreement.json 写它，看得出用的是不是同一份。"""
        text = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:12]


def load(path: str | Path | None = None) -> Protocol:
    """读 configs/agreement-protocol.yaml（或 path）。"""
    path = Path(path) if path is not None else DEFAULT_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        raise JudgeError(f"cannot read {path}: {exc}") from None
    return Protocol.from_dict(data, str(path))


def write_frozen(folder: Path, protocol: Protocol) -> Path:
    """把口径定死在盲标目录里（judge sample 抽样时）。"""
    path = folder / PROTOCOL_FILE
    payload = {**protocol.to_dict(), "digest": protocol.digest()}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def read_frozen(folder: Path) -> Protocol | None:
    """盲标目录里定死的口径；9.8 以前抽的没有，是 None（按旧口径：kappa ≥ 0.6）。"""
    path = folder / PROTOCOL_FILE
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    digest = data.pop("digest", None)
    protocol = Protocol.from_dict(data, str(path))
    if digest != protocol.digest():
        raise JudgeError(f"{path}: the digest does not match; it was edited after sampling")
    return protocol


# --- 指标 -----------------------------------------------------------------------------


def measures(
    human: Sequence[str],
    judge: Sequence[str],
    weights: Sequence[float] | None = None,
    categories: Sequence[str] = VERDICTS,
) -> dict:
    """人标的和评委的比，按 weights 加权（不给是每条 1）。

    返回 n（条数，不加权）、weighted（给没给权重、权重是不是不全一样）、agreement、kappa、
    pabak、ac1、per_class（每一档：人标的条数 human、评委判的条数 judge，不加权；精确率
    precision、召回率 recall，加权；分母是 0 时是 None）、confusion（“人 / 评委”: 条数，不加权）。
    没有条目时指标都是 None。
    """
    n = len(human)
    if len(judge) != n or (weights is not None and len(weights) != n):
        raise JudgeError("human, judge and weights must be the same length")
    w = [1.0] * n if weights is None else [float(x) for x in weights]
    if any(x <= 0 for x in w):
        raise JudgeError("weights must be positive")
    k = len(categories)
    out: dict = {"n": n, "weighted": len(set(w)) > 1, "agreement": None, "kappa": None,
                 "pabak": None, "ac1": None, "per_class": {}, "confusion": {}}  # fmt: skip
    raw_h, raw_j = Counter(human), Counter(judge)
    pairs = Counter(zip(human, judge, strict=True))
    out["confusion"] = {f"{h} / {j}": c for (h, j), c in sorted(pairs.items())}
    total = sum(w)
    agree = sum(x for h, j, x in zip(human, judge, w, strict=True) if h == j)
    wh = {c: sum(x for h, x in zip(human, w, strict=True) if h == c) for c in categories}
    wj = {c: sum(x for j, x in zip(judge, w, strict=True) if j == c) for c in categories}
    hit = {c: sum(x for h, j, x in zip(human, judge, w, strict=True) if h == j == c)
           for c in categories}  # fmt: skip
    out["per_class"] = {
        c: {
            "human": raw_h[c],
            "judge": raw_j[c],
            "precision": hit[c] / wj[c] if wj[c] else None,
            "recall": hit[c] / wh[c] if wh[c] else None,
        }  # fmt: skip
        for c in categories
    }
    if not n:
        return out
    p_o = agree / total
    chance = sum(wh[c] * wj[c] for c in categories) / (total * total)
    pi = {c: (wh[c] + wj[c]) / (2 * total) for c in categories}
    p_e = sum(p * (1 - p) for p in pi.values()) / (k - 1)
    out["agreement"] = p_o
    out["kappa"] = 1.0 if chance == 1 else (p_o - chance) / (1 - chance)
    out["pabak"] = (k * p_o - 1) / (k - 1)
    out["ac1"] = 1.0 if p_e == 1 else (p_o - p_e) / (1 - p_e)
    return out


def negatives_summary(rows: Sequence[dict]) -> dict:
    """负样本的判定（negatives.jsonl 的行）：n 是判出三档的条数，各档几条，unparsed 是没判出来的，
    off_target_share 是判成 off_target 的比例（n 是 0 时 None）。"""
    verdicts = Counter(r.get("verdict") for r in rows)
    n = sum(verdicts[v] for v in VERDICTS)
    return {
        "n": n,
        **{v: verdicts[v] for v in VERDICTS},
        "unparsed": sum(c for v, c in verdicts.items() if v not in VERDICTS),
        "off_target_share": verdicts["off_target"] / n if n else None,
    }


def failures(m: dict, protocol: Protocol, negatives: dict | None) -> list[str]:
    """按口径，一致性为什么不能用（每条一句）；空的就是能用。m 是 measures 的结果。"""
    out = []
    if m["n"] < protocol.min_labels:
        out.append(f"too few labels: {m['n']} < {protocol.min_labels}")
    value = m.get(protocol.metric)
    if value is not None and value < protocol.threshold:
        out.append(f"{METRIC_NAMES[protocol.metric]} {value:.2f} below {protocol.threshold}")
    for c, p in m["per_class"].items():
        if p["human"] < protocol.class_min_n:
            continue
        for name, floor in (("precision", protocol.class_min_precision),
                            ("recall", protocol.class_min_recall)):  # fmt: skip
            if p[name] is None or p[name] < floor:
                shown = "none" if p[name] is None else f"{p[name]:.2f}"
                out.append(f"{c} {name} {shown} below {floor}")
    if protocol.negatives:
        got = (negatives or {}).get("n", 0)
        share = (negatives or {}).get("off_target_share")
        if got < protocol.negatives:
            out.append(f"too few negatives judged: {got} < {protocol.negatives}")
        if share is not None and share < protocol.negatives_min_off_target:
            out.append(
                f"negatives judged off_target {share:.2f} below {protocol.negatives_min_off_target}"
            )
    return out


def recheck(a: dict) -> list[str] | None:
    """报告用：按 agreement.json 里记的口径和数重新判一遍（不只信 usable）。没记口径的是 9.8
    以前算的，返回 None（照旧按 kappa 判）。口径的 digest 对不上、字段不全时也算不能用。"""
    data = a.get("protocol")
    if data is None:
        return None
    try:
        data = dict(data)
        digest = data.pop("digest", None)
        protocol = Protocol.from_dict(data)
    except (JudgeError, TypeError) as exc:
        return [f"agreement.json: protocol unreadable ({exc})"]
    if digest != protocol.digest():
        return ["agreement.json: the protocol digest does not match"]
    try:
        m = {"n": int(a["n"]), protocol.metric: a[protocol.metric], "per_class": a["per_class"]}
        return failures(m, protocol, a.get("negatives"))
    except (KeyError, TypeError, ValueError) as exc:
        return [f"agreement.json: missing or bad field ({exc})"]


__all__ = [
    "DEFAULT_FILE",
    "METRICS",
    "METRIC_NAMES",
    "NEGATIVES_FILE",
    "PROTOCOL_FILE",
    "Protocol",
    "failures",
    "load",
    "measures",
    "negatives_summary",
    "read_frozen",
    "recheck",
    "write_frozen",
]
