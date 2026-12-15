"""9.8 评委一致性的口径和指标（freshrepro.judge_protocol）。数都是手算的。"""

import json

import pytest

from freshrepro.judge_core import JudgeError
from freshrepro.judge_protocol import (
    DEFAULT_FILE,
    PROTOCOL_FILE,
    Protocol,
    failures,
    load,
    measures,
    negatives_summary,
    read_frozen,
    write_frozen,
)

ON, PA, OFF = "on_target", "partial", "off_target"


def test_skewed_labels_keep_ac1_and_pabak_but_not_kappa():
    """v0.1 的情况：几乎都在一档。一致率 80%，kappa 是 0，AC1、PABAK 不被压到 0。"""
    m = measures([ON, ON, ON, ON, PA], [ON] * 5)
    assert m["n"] == 5 and not m["weighted"]
    assert m["agreement"] == pytest.approx(0.8)
    assert m["kappa"] == pytest.approx(0.0)
    assert m["pabak"] == pytest.approx((3 * 0.8 - 1) / 2)  # 三档固定，不按看到的两档
    # π_on = 0.9、π_partial = 0.1、π_off = 0：p_e = (0.09 + 0.09) / 2 = 0.09
    assert m["ac1"] == pytest.approx((0.8 - 0.09) / 0.91)
    assert m["per_class"][ON] == {"human": 4, "judge": 5, "precision": 0.8, "recall": 1.0}
    assert m["per_class"][PA] == {"human": 1, "judge": 0, "precision": None, "recall": 0.0}
    assert m["per_class"][OFF]["precision"] is None and m["per_class"][OFF]["recall"] is None
    assert m["confusion"] == {f"{ON} / {ON}": 4, f"{PA} / {ON}": 1}


def test_perfect_agreement():
    m = measures([ON, PA, OFF], [ON, PA, OFF])
    assert m["agreement"] == m["kappa"] == m["pabak"] == m["ac1"] == pytest.approx(1.0)


def test_weights_count_like_repeated_rows():
    """权重 2 的一条和重复两条一样（按权重还原到总体）；条数和混淆矩阵不加权。"""
    weighted = measures([ON, ON, PA], [ON, PA, PA], weights=[1, 1, 2])
    repeated = measures([ON, ON, PA, PA], [ON, PA, PA, PA])
    for key in ("agreement", "kappa", "pabak", "ac1"):
        assert weighted[key] == pytest.approx(repeated[key])
    assert weighted["per_class"][PA]["precision"] == pytest.approx(2 / 3)
    assert weighted["n"] == 3 and weighted["weighted"]
    assert weighted["confusion"][f"{PA} / {PA}"] == 1


def test_measures_without_rows_and_bad_input():
    m = measures([], [])
    assert m["n"] == 0 and m["ac1"] is None and m["agreement"] is None
    with pytest.raises(JudgeError, match="same length"):
        measures([ON], [ON, PA])
    with pytest.raises(JudgeError, match="positive"):
        measures([ON], [ON], weights=[0])


def test_failures_follow_the_protocol():
    p = Protocol(min_labels=5, class_min_n=2, negatives=0)
    good = measures([ON, ON, ON, PA, PA], [ON, ON, ON, PA, PA])
    assert failures(good, p, None) == []
    few = measures([ON, ON], [ON, ON])
    assert failures(few, p, None) == ["too few labels: 2 < 5"]
    # 人标 partial 两条，评委一条也没判对：partial 的召回率 0、精确率没有
    bad = measures([ON, ON, ON, PA, PA], [ON, ON, ON, ON, ON])
    reasons = failures(bad, p, None)
    assert "partial precision none below 0.6" in reasons
    assert "partial recall 0.00 below 0.6" in reasons
    assert any(r.startswith("Gwet's AC1") for r in reasons)
    # 少于 class_min_n 条的那一档不查
    assert not [r for r in failures(bad, Protocol(min_labels=5, negatives=0), None)
                if r.startswith("partial")]  # fmt: skip


def test_failures_need_the_negatives():
    p = Protocol(min_labels=1, negatives=3, negatives_min_off_target=0.8)
    m = measures([ON], [ON])
    assert failures(m, p, None) == ["too few negatives judged: 0 < 3"]
    rows = [{"verdict": OFF}, {"verdict": OFF}, {"verdict": PA}, {"verdict": None}]
    neg = negatives_summary(rows)
    assert neg == {"n": 3, ON: 0, PA: 1, OFF: 2, "unparsed": 1, "off_target_share": 2 / 3}
    assert failures(m, p, neg) == ["negatives judged off_target 0.67 below 0.8"]
    assert failures(m, p, negatives_summary([{"verdict": OFF}] * 3)) == []


def test_the_main_metric_can_be_kappa_or_pabak():
    m = measures([ON, ON, ON, ON, PA], [ON] * 5)
    assert failures(m, Protocol(metric="kappa", min_labels=1, negatives=0), None) == [
        "kappa 0.00 below 0.6"
    ]
    assert failures(m, Protocol(metric="pabak", min_labels=1, negatives=0), None) == []


def test_the_committed_protocol_loads_and_is_preregistered():
    p = load()
    assert p == Protocol()  # 默认值和 configs/agreement-protocol.yaml 一样，改一处要改两处
    assert "标注之前定死" in DEFAULT_FILE.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "text, message",
    [
        ("metric: f1\n", "metric"),
        ("threshold: 2\n", "threshold"),
        ("min_labels: 0\n", "min_labels"),
        ("negatives: -1\n", "negatives"),
        ("extra: 1\n", "unknown keys extra"),
    ],
)
def test_bad_protocols_are_refused(tmp_path, text, message):
    path = tmp_path / "p.yaml"
    path.write_text(text)
    with pytest.raises(JudgeError, match=message):
        load(path)


def test_the_frozen_protocol_cannot_be_edited_quietly(tmp_path):
    assert read_frozen(tmp_path) is None  # 9.8 以前抽的
    p = Protocol(threshold=0.7)
    write_frozen(tmp_path, p)
    assert read_frozen(tmp_path) == p
    data = json.loads((tmp_path / PROTOCOL_FILE).read_text())
    data["threshold"] = 0.3  # 看了结果再调低门槛
    (tmp_path / PROTOCOL_FILE).write_text(json.dumps(data))
    with pytest.raises(JudgeError, match="edited after sampling"):
        read_frozen(tmp_path)
