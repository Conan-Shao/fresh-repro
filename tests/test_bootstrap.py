"""freshrepro.bootstrap：numpy 算的 bootstrap，结果要和 ipandora.core.eval.stats 一位不差。

每条都拿 ipandora 现算的结果比，比的是浮点数的二进制位（-0.0 和 0.0 也分开），返回值还得是
Python 的 float。输入是随机造的：不同长度（含 1、2）、0/1、一般小数、重复值、正负零、量级差很多的
数，不同的 seed、重采样次数、置信水平。
"""

import bisect
import math
import random
import struct

import pytest
from ipandora.core.eval import stats as ip

from freshrepro import bootstrap

LENGTHS = (1, 2, 3, 4, 5, 7, 8, 9, 16, 17, 31, 33, 40, 64, 100, 129)
SEEDS = (0, 1, 2, 7, 12345, 2**32 + 5, 2**70 + 3, -3)
RESAMPLES = (1, 2, 3, 10, 99, 500, 2000)
LEVELS = (0.0, 0.5, 0.8, 0.9, 0.95, 0.99, 1 - 0.05 / 6, 1.0)
KINDS = ("binary", "rates", "decimals", "repeated", "constant", "wide", "zeros")
CASES = 150
"""每种输入随机造几组。"""


def bits(values) -> tuple[str, ...]:
    return tuple(struct.pack("<d", v).hex() for v in values)


def same(got, expected) -> None:
    """一位不差：值相等、二进制位相同、都是 Python 的 float。"""
    assert all(type(x) is float for x in got), [type(x) for x in got]
    assert got == expected
    assert bits(got) == bits(expected)


def values(kind: str, n: int, rng: random.Random) -> list[float]:
    if kind == "binary":
        return [float(rng.random() < 0.5) for _ in range(n)]
    if kind == "rates":  # 报告里的样子：每题 5 次的成功比例，或者两个配置的差
        return [rng.randrange(6) / 5 - rng.choice((0, rng.randrange(6) / 5)) for _ in range(n)]
    if kind == "decimals":
        return [rng.uniform(-1, 1) for _ in range(n)]
    if kind == "repeated":
        pool = [rng.uniform(-1, 1) for _ in range(rng.randint(1, 3))]
        return [rng.choice(pool) for _ in range(n)]
    if kind == "constant":
        return [rng.choice((0.0, 0.3, 1.0, -0.1))] * n
    if kind == "wide":  # 量级差很多：补偿求和的那一项才有用
        scale = (1e-300, 1e-17, 1e-3, 1.0, 1e16, 1e200)
        return [rng.choice((-1, 1)) * rng.random() * rng.choice(scale) for _ in range(n)]
    if kind == "zeros":  # 正负零、次正规数
        return [rng.choice((0.0, -0.0, 5e-324, -5e-324, 1e-310, -1e-310)) for _ in range(n)]
    raise ValueError(kind)


def paired_cases(kind: str, count: int = CASES):
    rng = random.Random(f"paired-{kind}")
    for _ in range(count):
        n = rng.choice(LENGTHS)
        # 重采样次数 × 长度设个上限，ipandora 那边一组不超过零点几秒
        resamples = rng.choice([r for r in RESAMPLES if r * n <= 200_000])
        yield values(kind, n, rng), rng.choice(SEEDS), resamples, rng.choice(LEVELS)


@pytest.mark.parametrize("kind", KINDS)
def test_paired_bootstrap_matches_ipandora(kind):
    for d, seed, resamples, level in paired_cases(kind):
        boot = {"resamples": resamples, "seed": seed, "level": level}
        same(bootstrap.paired_bootstrap(d, **boot), ip.paired_bootstrap(d, **boot))


def test_paired_bootstrap_matches_ipandora_at_report_scale():
    """正式报告的规模：40 题、bootstrap 10000 次，Bonferroni 校正过的水平也试一下。"""
    rng = random.Random("report-scale")
    for kind, level in (("rates", 0.95), ("binary", 0.95), ("decimals", 1 - 0.05 / 6)):
        d = values(kind, 40, rng)
        boot = {"resamples": 10_000, "seed": 0, "level": level}
        same(bootstrap.paired_bootstrap(d, **boot), ip.paired_bootstrap(d, **boot))


def test_paired_bootstrap_in_several_batches(monkeypatch):
    """一批放不下时分几批抽：随机流接着往下走，结果不变。"""
    rng = random.Random("batches")
    d = values("decimals", 17, rng)
    boot = {"resamples": 300, "seed": 9, "level": 0.9}
    expected = ip.paired_bootstrap(d, **boot)
    for chunk in (1, 16, 17, 18, 1000):
        monkeypatch.setattr(bootstrap, "CHUNK", chunk)
        same(bootstrap.paired_bootstrap(d, **boot), expected)


def test_paired_bootstrap_edge_cases():
    assert bootstrap.paired_bootstrap([]) == ip.paired_bootstrap([]) == (0.0, 0.0, 0.0)
    for d in ([0.25], [1.0, 0.0], [-0.0], [-0.0, 0.0]):
        same(bootstrap.paired_bootstrap(d, resamples=50), ip.paired_bootstrap(d, resamples=50))
    # 不是列表也行：ipandora 先 list(...)
    same(bootstrap.paired_bootstrap(iter((0.5, 0.25, 1.0))), ip.paired_bootstrap([0.5, 0.25, 1.0]))
    # 会溢出的大数：补偿项是 nan，不加上（CPython 的 sum 也这样）
    big = [1.7e308, 1.7e308, -1.7e308, 1e292]
    same(bootstrap.paired_bootstrap(big, resamples=200), ip.paired_bootstrap(big, resamples=200))


def test_paired_bootstrap_hands_unusual_inputs_to_ipandora(monkeypatch):
    """int、bool、nan、inf、重采样次数不是正数：报告用不到，交给 ipandora 算（报错也一样）。"""
    calls = []
    monkeypatch.setattr(bootstrap.ip, "paired_bootstrap", lambda d, **kw: calls.append(d))
    for d in ([1, 0, 1], [True, 0.5], [0.5, math.inf], [math.nan, 0.5]):
        bootstrap.paired_bootstrap(d, resamples=20)
    assert len(calls) == 4
    monkeypatch.undo()
    same(bootstrap.paired_bootstrap([1, 0, 1], resamples=20), ip.paired_bootstrap([1, 0, 1], 20))
    with pytest.raises(IndexError):
        bootstrap.paired_bootstrap([0.5, 0.25], resamples=0)


# --- 分层 bootstrap（配置之间） ------------------------------------------------------------


def outcome_table(rng: random.Random, tasks: list[str], kind: str) -> dict[str, list]:
    out = {}
    for task in tasks:
        n = rng.choice((1, 2, 3, 4, 5, 6, 7, 15, 20, 23))
        p = rng.choice((0.0, 1.0, rng.random()))
        if kind == "partial":  # 0/1 以外的分数：ipandora 换一种抽法，这里交给它
            out[task] = [rng.choice((0.0, 0.5, 1.0)) for _ in range(n)]
        elif kind == "ints":
            out[task] = [int(rng.random() < p) for _ in range(n)]
        else:
            out[task] = [float(rng.random() < p) for _ in range(n)]
    return out


def hierarchical_cases(kind: str, count: int):
    rng = random.Random(f"hierarchical-{kind}")
    for _ in range(count):
        m = rng.choice((1, 2, 3, 5, 10, 40))
        tasks = [f"t{i}" for i in range(m)]
        base, now = outcome_table(rng, tasks, kind), outcome_table(rng, tasks, kind)
        resamples = rng.choice([r for r in RESAMPLES if r * m <= 20_000])
        picked = rng.sample(tasks, rng.randint(1, m)) if rng.random() < 0.3 else tasks
        yield base, now, picked, rng.choice(SEEDS), resamples, rng.choice(LEVELS)


@pytest.mark.parametrize(("kind", "count"), [("binary", 200), ("ints", 30), ("partial", 20)])
def test_hierarchical_bootstrap_matches_ipandora(kind, count):
    for base, now, tasks, seed, resamples, level in hierarchical_cases(kind, count):
        boot = {"resamples": resamples, "seed": seed, "level": level}
        same(
            bootstrap.hierarchical_bootstrap(base, now, tasks, **boot),
            ip.hierarchical_bootstrap(base, now, tasks, **boot),
        )


def test_hierarchical_bootstrap_matches_ipandora_at_report_scale(monkeypatch):
    """40 题、每题 5 次、bootstrap 10000 次；分几批抽也一样。"""
    rng = random.Random("hierarchical-report")
    tasks = [f"t{i}" for i in range(40)]
    base = {t: [float(rng.random() < 0.6) for _ in range(5)] for t in tasks}
    now = {t: [float(rng.random() < 0.4) for _ in range(5)] for t in tasks}
    boot = {"resamples": 10_000, "seed": 0, "level": 1 - 0.05 / 6}
    expected = ip.hierarchical_bootstrap(base, now, tasks, **boot)
    same(bootstrap.hierarchical_bootstrap(base, now, tasks, **boot), expected)
    monkeypatch.setattr(bootstrap, "CHUNK", 1000)
    same(bootstrap.hierarchical_bootstrap(base, now, tasks, **boot), expected)


def test_hierarchical_bootstrap_when_the_cdf_is_not_monotone():
    """15 次里成 1 次：二项分布的累积概率加到倒数第二项就超过 1 了，最后一项又改成 1.0，数组
    不单调（每题 15 次以上才有）。结果照样和 ipandora 一样。"""
    tasks = ["a", "b", "c"]
    base = {"a": [1.0] + [0.0] * 14, "b": [1.0, 1.0] + [0.0] * 18, "c": [1.0, 0.0]}
    now = {"a": [1.0] * 3 + [0.0] * 20, "b": [0.0] * 24 + [1.0], "c": [1.0] * 15}
    for seed in range(5):
        boot = {"resamples": 3000, "seed": seed, "level": 0.95}
        same(
            bootstrap.hierarchical_bootstrap(base, now, tasks, **boot),
            ip.hierarchical_bootstrap(base, now, tasks, **boot),
        )


def test_hierarchical_bootstrap_edge_cases(monkeypatch):
    assert bootstrap.hierarchical_bootstrap({}, {}, []) == (0.0, 0.0)
    one = ({"a": [1.0]}, {"a": [0.0]}, ["a"])
    same(bootstrap.hierarchical_bootstrap(*one, resamples=30), ip.hierarchical_bootstrap(*one, 30))
    # 同一题列了两次：ipandora 两次都算进去
    twice = ({"a": [1.0, 0.0], "b": [1.0]}, {"a": [0.0], "b": [1.0, 1.0, 0.0]}, ["a", "b", "a"])
    same(
        bootstrap.hierarchical_bootstrap(*twice, resamples=40, seed=3),
        ip.hierarchical_bootstrap(*twice, resamples=40, seed=3),
    )
    calls = []
    monkeypatch.setattr(bootstrap.ip, "hierarchical_bootstrap", lambda *a, **k: calls.append(a))
    bootstrap.hierarchical_bootstrap({"a": [0.5]}, {"a": [1.0]}, ["a"])
    bootstrap.hierarchical_bootstrap({"a": []}, {"a": [1.0]}, ["a"])  # 空的：ipandora 照样报错
    assert len(calls) == 2


# --- 配置间比较 ----------------------------------------------------------------------------


def compare_cases(count: int):
    rng = random.Random("compare")
    for i in range(count):
        tasks = [f"t{j}" for j in range(rng.choice((1, 2, 4, 9, 20)))]
        single = i % 3 == 0  # 每题只跑 1 次、0/1：ipandora 用 McNemar 和按题重采样
        base, now = {}, {}
        for side in (base, now):
            for task in tasks:
                if rng.random() < 0.15:
                    continue  # 只有一边有的题
                n = 1 if single else rng.choice((0, 1, 3, 5))
                side[task] = [float(rng.random() < 0.5) for _ in range(n)]
        boot = {"resamples": rng.choice((1, 10, 200, 1000)), "seed": rng.choice(SEEDS),
                "level": rng.choice(LEVELS[1:]), "noise": rng.choice((0.0, 0.02, 0.5))}  # fmt: skip
        yield base, now, boot


def test_compare_matches_ipandora():
    tests = set()
    for base, now, boot in compare_cases(200):
        got, expected = bootstrap.compare(base, now, **boot), ip.compare(base, now, **boot)
        assert got == expected
        same([got["difference"], got["low"], got["high"]],
             [expected["difference"], expected["low"], expected["high"]])  # fmt: skip
        tests.add(got["test"])
    assert tests == {"mcnemar", "paired_bootstrap", "none"}


# --- 拼起来的几块 --------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_the_stream_is_python_random(seed):
    """MT19937 的状态搬进 numpy：原始输出、_randbelow、random() 都和 random.Random 一个个取的一样，
    中途换 n、换着取也接得上。"""
    stream, rng = bootstrap._Stream(seed), random.Random(seed)
    assert stream.raw(700).tolist() == [rng.getrandbits(32) for _ in range(700)]
    for n in (1, 2, 3, 5, 40, 64, 65, 1000, 2**31 + 1, 2**32 - 1):
        assert stream.below(n, 300).tolist() == [rng._randbelow(n) for _ in range(300)]
    assert stream.uniform(500).tolist() == [rng.random() for _ in range(500)]
    assert stream.raw(3).tolist() == [rng.getrandbits(32) for _ in range(3)]
    assert stream.below(7, 0).tolist() == []


def test_column_sums_are_python_sum():
    rng = random.Random("sums")
    rows = [
        [1e16, 1.0, -1e16],
        [0.1] * 10,
        [-0.0],
        [-0.0, -0.0],
        [0.0, -0.0],
        [1e308, 1e308, -1e308],
        [1e308, 1e308],
        [-1e308, -1e308, 1e308, 5.0],
        [math.inf, 1.0],
        [math.inf, -math.inf],
        [math.nan, 1.0],
        [5e-324, -5e-324, 1e-310],
        [1.0, 1e100, 1.0, -1e100],
    ]
    rows += [values(rng.choice(KINDS), 6, rng) for _ in range(200)]
    for row in rows:
        (got,) = bootstrap._builtin_sum(bootstrap.np.array([row]).T).tolist()
        expected = sum(row)
        assert (math.isnan(got) and math.isnan(expected)) or bits([got]) == bits([expected]), row


def test_bisect_is_python_bisect_even_on_unsorted_lists():
    """0/1 结果的累积分布可能因为舍入不是单调的：二分查找要和 bisect_left 走同样的路。"""
    rng = random.Random("bisect")
    tables, probes = [], []
    for _ in range(300):
        size = rng.randint(1, 9)
        row = sorted(rng.random() for _ in range(size))
        if rng.random() < 0.5:
            rng.shuffle(row)
        if rng.random() < 0.3:
            row[rng.randrange(size)] = row[0]  # 重复值
        tables.append(row)
        probes.append(rng.choice((rng.random(), rng.choice(row))))
    width = max(len(r) for r in tables) + 1
    padded = bootstrap.np.ones((len(tables), width))
    for i, row in enumerate(tables):
        padded[i, : len(row)] = row
    lengths = bootstrap.np.array([len(r) for r in tables])
    rows = bootstrap.np.arange(len(tables))
    got = bootstrap._bisect_left(padded, lengths, rows, bootstrap.np.array(probes)).tolist()
    assert got == [bisect.bisect_left(r, x) for r, x in zip(tables, probes, strict=True)]
