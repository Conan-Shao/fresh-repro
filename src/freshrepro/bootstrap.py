"""和 ipandora.core.eval.stats 结果逐位相同的 bootstrap，用 numpy 成批算（5.5 演练查出来的慢）。

ipandora 的 paired_bootstrap、hierarchical_bootstrap 是纯 Python：正式规模下（40 题、10000 次）
一个区间几十毫秒，一份报告三百来个区间。这里用同一串随机数、同样的加法顺序，只是成批算：

- 随机数：random.Random(seed) 的状态（624 个字和位置）原样搬进 numpy 的 MT19937，random_raw
  成批取 32 位原始输出，和 Python 一个一个取的是同一串
- rng.choice(d)：CPython 3.12 的 _randbelow_with_getrandbits(n)。k = n.bit_length()，取一个 32 位
  输出右移 32 − k 位，不小于 n 就丢掉再取
- rng.random()：两个 32 位输出 a、b，((a >> 5) · 2^26 + (b >> 6)) · 2^−53；rng.choices 的下标是
  floor(random() · n)
- 内置 sum：CPython 3.12 对 float 用 Neumaier 补偿求和（bltinmodule.c 的 builtin_sum_impl）。
  第一项是 0 + x，后面每项更新和与补偿，最后补偿不是 0、又是有限值时才加上
- bisect_left：照 CPython 的二分查找一步步走，数组因为舍入不单调时结果也一样
- 排序用稳定排序，和 sorted 一样（-0.0 和 0.0 相等，保持原来的先后）

numpy 在 pyproject.toml 里单独写着（11.24 补上，以前只是 matplotlib 带进来的间接依赖），版本锁在
uv.lock 里。

tests/test_bootstrap.py 拿 ipandora 现算的结果逐位核对（换了 Python 版本，跑这个文件就知道还对
不对）。报告用不到的输入（int、nan、inf、0/1 以外的分数、重采样次数不是正数）直接交给 ipandora 算。
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Sequence

import numpy as np
from ipandora.core.eval import stats as ip

CHUNK = 1 << 16
"""一批最多抽多少个数（下标或随机小数）。重采样分批算，内存不跟着重采样次数涨。试过 2^16 到
2^20，正式规模下耗时差不多，2^16 占的内存最少。"""


class _Stream:
    """random.Random(seed) 的 32 位原始输出（_randommodule.c 的 genrand_uint32），按顺序成批取。"""

    def __init__(self, seed) -> None:
        _, state, _ = random.Random(seed).getstate()
        self._bits = np.random.MT19937(0)
        self._bits.state = {
            "bit_generator": "MT19937",
            "state": {"key": np.array(state[:-1], dtype=np.uint32), "pos": state[-1]},
        }
        self._buf = np.empty(0, dtype=np.uint64)
        """多取了、还没用的原始输出。"""
        self._pos = 0

    def raw(self, count: int) -> np.ndarray:
        """接着取 count 个原始输出。"""
        left = self._buf[self._pos :]
        if len(left) >= count:
            self._pos += count
            return left[:count]
        self._buf, self._pos = np.empty(0, dtype=np.uint64), 0
        return np.concatenate([left, self._bits.random_raw(count - len(left))])

    def below(self, n: int, count: int) -> np.ndarray:
        """接着取 count 个 rng._randbelow(n)（1 ≤ n < 2^32）：取 k = n.bit_length() 位，不小于 n 的
        丢掉。"""
        k = n.bit_length()
        shift = np.uint64(32 - k)
        parts, got = [], 0
        while got < count:
            need = count - got
            if self._pos == len(self._buf):
                # 留下的概率 n / 2^k 不低于一半：按期望多取一点，不够再取，多的留到下次
                expected = need * (1 << k) // n
                self._buf, self._pos = self._bits.random_raw(expected + expected // 16 + 64), 0
            r = self._buf[self._pos :] >> shift
            kept = np.flatnonzero(r < n)
            if len(kept) >= need:
                parts.append(r[kept[:need]])
                self._pos += int(kept[need - 1]) + 1
                break
            parts.append(r[kept])
            self._pos = len(self._buf)
            got += len(kept)
        return np.concatenate(parts) if parts else np.empty(0, dtype=np.uint64)

    def uniform(self, count: int) -> np.ndarray:
        """接着取 count 个 rng.random()：每个用两个原始输出拼成 53 位。"""
        raw = self.raw(2 * count).reshape(count, 2)
        a = (raw[:, 0] >> np.uint64(5)).astype(np.float64)
        b = (raw[:, 1] >> np.uint64(6)).astype(np.float64)
        return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0)


def _builtin_sum(columns: np.ndarray) -> np.ndarray:
    """每一列一个 sum(列)，和 CPython 3.12 的内置 sum 对 float 一位不差。columns：(项数, 列数)，
    项数至少 1。

    第一项是 int 的 0 加上它（-0.0 变成 0.0），后面每项：t = s + x，|s| ≥ |x| 时补偿加上
    (s − t) + x，否则加上 (x − t) + s，s = t。最后补偿不是 0、又是有限值时才加到和上。
    """
    with np.errstate(over="ignore", invalid="ignore"):
        total = 0.0 + columns[0]
        comp = np.zeros_like(total)
        for x in columns[1:]:
            t = total + x
            comp += np.where(np.abs(total) >= np.abs(x), (total - t) + x, (x - t) + total)
            total = t
        return np.where((comp != 0) & np.isfinite(comp), total + comp, total)


def _bisect_left(table: np.ndarray, lengths: np.ndarray, rows: np.ndarray, x: np.ndarray):
    """每个元素一个 bisect.bisect_left(table[rows][:lengths[rows]], x)，照 CPython 的二分查找走
    （mid = (lo + hi) // 2，table[mid] < x 时 lo = mid + 1，否则 hi = mid）。数组不单调时也和
    bisect 一样。table 每行的长度要比 lengths 多至少 1（查完的元素 mid 可能等于长度）。"""
    lo = np.zeros(x.shape, dtype=np.intp)
    hi = lengths[rows].astype(np.intp)
    while True:
        active = lo < hi
        if not active.any():
            return lo
        mid = (lo + hi) // 2
        less = active & (table[rows, mid] < x)
        lo = np.where(less, mid + 1, lo)
        hi = np.where(active & ~less, mid, hi)


def _interval(means: np.ndarray, resamples: int, level: float) -> tuple[float, float]:
    """排好序以后按 ipandora 的下标取上下界。"""
    means.sort(kind="stable")
    low = means[int((1 - level) / 2 * resamples)]
    high = means[min(resamples - 1, int((1 + level) / 2 * resamples))]
    return float(low), float(high)


def paired_bootstrap(
    differences: Iterable[float], resamples: int = 2000, seed: int = 0, level: float = 0.95
) -> tuple[float, float, float]:
    """(平均, 下限, 上限)，和 ip.paired_bootstrap 一位不差：每次重采样从 d 里有放回地抽 len(d)
    个（rng.choice），sum 以后除以 len(d)，排序后按下标取上下界。"""
    d = list(differences)
    if not d:
        return 0.0, 0.0, 0.0
    n = len(d)
    if resamples < 1 or n >= 1 << 32 or not all(type(x) is float and math.isfinite(x) for x in d):
        return ip.paired_bootstrap(d, resamples=resamples, seed=seed, level=level)
    mean = sum(d) / n
    values = np.array(d, dtype=np.float64)
    stream = _Stream(seed)
    means = np.empty(resamples)
    rows = max(1, CHUNK // n)
    for start in range(0, resamples, rows):
        stop = min(start + rows, resamples)
        picks = stream.below(n, (stop - start) * n).reshape(stop - start, n)
        # 有限值加起来不会出 nan（最多溢出成 inf），排序不用管 nan 的先后
        means[start:stop] = _builtin_sum(values[picks.T]) / n
    return (mean, *_interval(means, resamples, level))


def _binary_cdf(outcomes: Sequence[float]) -> list[float]:
    """ip._sampler 对 0/1 结果用的二项分布累积概率，算法照抄，所以逐位相同。"""
    n = len(outcomes)
    p = sum(outcomes) / n
    cdf, acc = [], 0.0
    for k in range(n + 1):
        acc += math.comb(n, k) * p**k * (1 - p) ** (n - k)
        cdf.append(acc)
    cdf[-1] = 1.0
    return cdf


def _side(table: dict[str, list[float]], tasks: list[str]):
    """一边每题的累积概率（补成一样宽，多一列给 _bisect_left）、累积概率的长度、运行次数。"""
    cdfs = [_binary_cdf(table[t]) for t in tasks]
    width = max(len(c) for c in cdfs) + 1
    padded = np.ones((len(tasks), width))
    for i, cdf in enumerate(cdfs):
        padded[i, : len(cdf)] = cdf
    lengths = np.array([len(c) for c in cdfs])
    return padded, lengths, lengths - 1.0


def hierarchical_bootstrap(
    base: dict[str, list[float]],
    now: dict[str, list[float]],
    tasks: Sequence[str],
    resamples: int = 2000,
    seed: int = 0,
    level: float = 0.95,
) -> tuple[float, float]:
    """(下限, 上限)，和 ip.hierarchical_bootstrap 一位不差。

    ipandora 每次重采样先用 rng.choices 抽 m 题（m 个 random()），再对抽到的每题先抽 now 一边、
    再抽 base 一边：结果都是 0/1 时每边一个 random()，在二项分布的累积概率里 bisect_left，
    除以运行次数。所以每次重采样正好用 3m 个 random()，可以整批取。差逐题加起来（普通的 +=），
    除以 m。有 0/1 以外的分数时 ipandora 换一种抽法，交给它算。
    """
    tasks = list(tasks)
    if not tasks:
        return 0.0, 0.0
    binary = all(
        side[t] and all(x in (0.0, 1.0) for x in side[t]) for t in tasks for side in (base, now)
    )
    if resamples < 1 or not binary:
        return ip.hierarchical_bootstrap(
            base, now, tasks, resamples=resamples, seed=seed, level=level
        )
    m = len(tasks)
    now_cdf, now_len, now_runs = _side(now, tasks)
    base_cdf, base_len, base_runs = _side(base, tasks)
    stream = _Stream(seed)
    means = np.empty(resamples)
    rows = max(1, CHUNK // (3 * m))
    for start in range(0, resamples, rows):
        k = min(rows, resamples - start)
        u = stream.uniform(3 * m * k).reshape(k, 3 * m)
        picked = np.floor(u[:, :m] * float(m)).astype(np.intp)
        draws = u[:, m:].reshape(k, m, 2)  # 抽到的第 j 题：先 now，再 base
        now_v = _bisect_left(now_cdf, now_len, picked, draws[:, :, 0]) / now_runs[picked]
        base_v = _bisect_left(base_cdf, base_len, picked, draws[:, :, 1]) / base_runs[picked]
        total = np.zeros(k)
        for j in range(m):
            total += now_v[:, j] - base_v[:, j]
        means[start : start + k] = total / m
    return _interval(means, resamples, level)


def compare(
    base: dict[str, list[float]],
    now: dict[str, list[float]],
    noise: float = 0.0,
    resamples: int = 2000,
    seed: int = 0,
    level: float = 0.95,
    continuous: bool = False,
) -> dict[str, object]:
    """ip.compare，结果一样（单测核对）：照抄 pyproject.toml 钉住的那一版，只把里面的两个
    bootstrap 换成上面的。返回的键和含义见 ip.compare。

    continuous：每题的值是连续的分数（变异分数）而不是 0/1 的成败：每题只有 1 次、值又碰巧
    都是 0 或 1 时也不当成败比较，不用 McNemar。"""
    tasks = sorted(set(base) & set(now))
    rate = {t: (sum(base[t]) / len(base[t]), sum(now[t]) / len(now[t]))
            for t in tasks if base[t] and now[t]}  # fmt: skip
    diffs = [n - b for b, n in rate.values()]
    worse = sum(1 for d in diffs if d < 0)
    better = sum(1 for d in diffs if d > 0)
    out = {"tasks": len(rate), "worse": worse, "better": better,
           "same": len(rate) - worse - better, "noise": noise, "level": level,
           "only_in_base": sorted(set(base) - set(now)),
           "only_in_now": sorted(set(now) - set(base))}  # fmt: skip
    if not rate:
        out.update({"verdict": ip.INDISTINGUISHABLE, "difference": 0.0, "low": 0.0, "high": 0.0,
                    "test": "none", "p": 1.0})  # fmt: skip
        return out
    single = all(len(base[t]) == 1 and len(now[t]) == 1 for t in rate)
    ones = single and all(base[t][0] in (0.0, 1.0) and now[t][0] in (0.0, 1.0) for t in rate)
    binary = ones and not continuous
    if binary:
        mean, low, high = paired_bootstrap(diffs, resamples=resamples, seed=seed, level=level)
        p = ip.mcnemar_exact(worse, better)
        significant = p < 1 - level
        out.update({"test": "mcnemar", "p": p})
    else:
        mean = sum(diffs) / len(diffs)
        low, high = hierarchical_bootstrap(base, now, sorted(rate), resamples=resamples, seed=seed,
                                           level=level)  # fmt: skip
        significant = low > 0 or high < 0
        out.update({"test": "paired_bootstrap", "p": None})
    out.update({"difference": mean, "low": low, "high": high})
    if significant and abs(mean) > noise:
        out["verdict"] = ip.BETTER if mean > 0 else ip.WORSE
    else:
        out["verdict"] = ip.INDISTINGUISHABLE
    return out


__all__ = ["CHUNK", "compare", "hierarchical_bootstrap", "paired_bootstrap"]
