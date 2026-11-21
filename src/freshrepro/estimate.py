"""从试跑结果估正式跑要花多少钱、多久（PLAN 5.2，docs/cloud-runbook.md 第 7 阶段）。

    fresh-repro estimate results/trial-* --runs 3 5

- 单次运行：试跑里每个配置、每一项的平均费用、平均 token、平均耗时（不含基础设施错误）
- 总费用 = 每个配置每一项的平均费用 × 题数 × 每题次数 n，加上诱饵变体（只跑写测试）× n，
  再乘 1 + 余量（默认 20%，算上基础设施错误重试和题目之间的差别）
- 三个数：按试跑的时段（试跑碰到的高峰、非高峰比例）；全在高峰、全在非高峰（用平均 token
  按两档价格算，是上下界）
- 耗时：每个配置依次跑、配置内并发 --max-samples 的估计，不含建镜像、判分和评委
- 评委（Claude，Anthropic API）的钱不在里面，runbook 第 10 阶段另估

只用 results/ 里的数，和报告一样不手填。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from freshrepro.pricing import band_cost
from freshrepro.results import RunRecord
from freshrepro.stats import costs

TRACK_NAMES = {"test": "写测试", "fix": "修 bug"}


@dataclass(frozen=True)
class Unit:
    """一个配置在一项任务上的单次运行平均。"""

    config: str
    track: str
    runs: int
    cost: float
    cache_hit: float
    cache_miss: float
    output: float
    seconds: float

    @property
    def peak(self) -> float:
        return band_cost(self.cache_hit, self.cache_miss, self.output, "peak")

    @property
    def off_peak(self) -> float:
        return band_cost(self.cache_hit, self.cache_miss, self.output, "off_peak")


def units(records: Iterable[RunRecord]) -> list[Unit]:
    """每个（配置, 项）一条，诱饵变体、改写变体的运行不算（它们的单价按写测试那一项估）。
    磁盘清理（第三步）的运行也不算：不在前两项的正式跑里，D.4 另估。"""
    groups: dict[tuple[str, str], list[RunRecord]] = {}
    for r in records:
        if r.original and r.track != "cleanup":
            groups.setdefault((r.config, r.track), []).append(r)
    out = []
    for (config, track), rows in sorted(
        groups.items(), key=lambda kv: (kv[0][0], kv[0][1] != "test")
    ):
        c = costs(rows)
        if not c.runs:
            continue
        out.append(Unit(config, track, c.runs, c.cost_usd, c.input_cache_hit,
                        c.input_cache_miss, c.output, c.seconds))  # fmt: skip
    return out


@dataclass(frozen=True)
class Row:
    n: int
    runs: int
    cost: float
    """按试跑的时段，乘过余量。"""
    peak: float
    off_peak: float
    hours: float
    missing: list[str] = field(default_factory=list)
    """该估却没有试跑结果的（配置 项），不在上面的数里。"""


def estimate(
    found: list[Unit],
    *,
    tasks: dict[str, int],
    runs: list[int],
    margin: float = 0.2,
    concurrency: int = 8,
    lure_variants: int = 0,
) -> list[Row]:
    """每个 n 一行。tasks：{项: 题数}；lure_variants：诱饵变体的个数（只跑写测试）。"""
    by = {(u.config, u.track): u for u in found}
    configs = sorted({u.config for u in found})
    plan: list[tuple[Unit, int]] = []  # (单价, 每个 n 跑几题)
    missing = []
    for config in configs:
        for track in ("test", "fix"):
            count = tasks.get(track, 0) + (lure_variants if track == "test" else 0)
            if not count:
                continue
            if (config, track) in by:
                plan.append((by[(config, track)], count))
            else:
                missing.append(f"{config} {track}")
    rows = []
    for n in runs:
        scale = n * (1 + margin)
        rows.append(
            Row(
                n=n,
                runs=sum(count * n for _, count in plan),
                cost=sum(u.cost * count for u, count in plan) * scale,
                peak=sum(u.peak * count for u, count in plan) * scale,
                off_peak=sum(u.off_peak * count for u, count in plan) * scale,
                hours=sum(u.seconds * count * n for u, count in plan) / concurrency / 3600,
                missing=missing,
            )
        )
    return rows


def _usd(x: float) -> str:
    return f"${x:,.3f}" if x < 10 else f"${x:,.0f}"


def render(
    found: list[Unit],
    rows: list[Row],
    *,
    tasks: dict[str, int],
    margin: float,
    concurrency: int,
    lure_variants: int = 0,
) -> str:
    out = ["单次运行的平均（来自试跑，不含基础设施错误）：", ""]
    out += ["| 配置 | 哪一项 | 运行数 | 平均费用 | 平均 token（命中 / 未命中 / 输出） | 平均耗时 |",
            "| --- | --- | ---: | ---: | ---: | ---: |"]  # fmt: skip
    for u in found:
        tokens = f"{u.cache_hit:,.0f} / {u.cache_miss:,.0f} / {u.output:,.0f}"
        out.append(f"| {u.config} | {TRACK_NAMES[u.track]} | {u.runs} | {_usd(u.cost)} | "
                   f"{tokens} | {u.seconds / 60:.1f} 分 |")  # fmt: skip
    configs = len({u.config for u in found})
    lures = f"，加诱饵变体 {lure_variants} 个（写测试）" if lure_variants else ""
    out += [
        "",
        f"正式跑的估算：写测试 {tasks.get('test', 0)} 题、修 bug {tasks.get('fix', 0)} 题{lures}，"
        f"× {configs} 个配置 × 每题 n 次；余量 {margin:.0%}；并发 {concurrency}。",
        "",
        "| 每题次数 n | 运行数 | 按试跑的时段 | 全在高峰 | 全在非高峰 | 预计耗时 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        out.append(f"| {r.n} | {r.runs} | {_usd(r.cost)} | {_usd(r.peak)} | {_usd(r.off_peak)} | "
                   f"{r.hours:.1f} 小时 |")  # fmt: skip
    out += [
        "",
        "按试跑的时段：用试跑每次运行的实际费用（试跑碰到的高峰、非高峰比例）；全在高峰、全在非高峰："
        "用平均 token 按两档价格算，是上下界。费用都乘了余量。耗时按每个配置依次跑、配置内并发"
        f" {concurrency} 估，不含建镜像、判分和评委。评委（Anthropic API）的钱另算。",
    ]
    if rows and rows[0].missing:
        out += ["", f"没有试跑结果、没算进去的：{'、'.join(rows[0].missing)}。"]
    return "\n".join(out) + "\n"


__all__ = ["Row", "Unit", "estimate", "render", "units"]
