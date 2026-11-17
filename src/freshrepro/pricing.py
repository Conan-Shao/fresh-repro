"""DeepSeek 的价格：按每次模型调用的 token 和时间算费用（PLAN“token 和费用从哪来”、1.6）。

    cost = call_cost(Tokens(input_cache_hit=..., input_cache_miss=..., output=...), at)

- 价格是 2026-11-08 查的 DeepSeek API 文档 Models & Pricing（docs/1.4-model.md），每百万 token，
  美元。非高峰半价：高峰是 UTC 周一到周五 01:00–04:00、06:00–10:00，其余时间（含周末）都是非高峰。
- 每次调用按它自己的时间算高峰还是非高峰：一次运行可能跨过边界。时间取 harness 日志里那次调用
  落盘的时刻（DSH 的 assistant/message、OpenCode 的 step-finish），和请求发出时差几十秒到几分钟，
  正好跨过整点边界的那次调用可能差一档。1.6 拿 DeepSeek 后台的用量对账。
- 两个 harness 自己算的费用（OpenCode 的 cost）不用：价格表跟着 harness 版本走，不一定是现价。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from freshrepro.results import Tokens

PRICES_CHECKED = date(2026, 11, 8)
"""价格查到的日期。正式评测前（5.4 冻结时）再查一次。"""

PEAK_HOURS_UTC = ((1, 4), (6, 10))
"""高峰时段（UTC，周一到周五），左闭右开。"""


@dataclass(frozen=True)
class Price:
    """每百万 token 的美元价。"""

    cache_hit: float
    cache_miss: float
    output: float


PRICES: dict[str, dict[str, Price]] = {
    "deepseek-flash": {
        "off_peak": Price(cache_hit=0.003, cache_miss=0.15, output=0.60),
        "peak": Price(cache_hit=0.006, cache_miss=0.30, output=1.20),
    },
}


class PricingError(ValueError):
    pass


def is_peak(at: datetime) -> bool:
    if at.tzinfo is None:
        raise PricingError(f"{at} has no time zone; the peak hours are in UTC")
    at = at.astimezone(UTC)
    return at.weekday() < 5 and any(start <= at.hour < end for start, end in PEAK_HOURS_UTC)


def band_cost(
    cache_hit: float, cache_miss: float, output: float, band: str, model: str = "deepseek-flash"
) -> float:
    """按某一档价格（peak 或 off_peak）算的费用（美元）。token 数可以是平均数。"""
    if model not in PRICES:
        raise PricingError(f"no price for model {model!r}; known: {', '.join(sorted(PRICES))}")
    price = PRICES[model][band]
    return (
        cache_hit * price.cache_hit + cache_miss * price.cache_miss + output * price.output
    ) / 1_000_000


def call_cost(tokens: Tokens, at: datetime, model: str = "deepseek-flash") -> float:
    """一次调用的费用（美元）。"""
    band = "peak" if is_peak(at) else "off_peak"
    return band_cost(tokens.input_cache_hit, tokens.input_cache_miss, tokens.output, band, model)


@dataclass(frozen=True)
class Call:
    """一次模型调用：DeepSeek 口径的用量，和日志里记的时间。"""

    tokens: Tokens
    at: datetime


def add(a: Tokens, b: Tokens) -> Tokens:
    return Tokens(
        input_cache_hit=a.input_cache_hit + b.input_cache_hit,
        input_cache_miss=a.input_cache_miss + b.input_cache_miss,
        output=a.output + b.output,
    )


ZERO = Tokens(input_cache_hit=0, input_cache_miss=0, output=0)


def totals(calls: Iterable[Call], model: str = "deepseek-flash") -> tuple[Tokens, float]:
    """一次运行的总用量和总费用。"""
    tokens, cost = ZERO, 0.0
    for call in calls:
        tokens = add(tokens, call.tokens)
        cost += call_cost(call.tokens, call.at, model)
    return tokens, cost


def from_millis(ms: int | float) -> datetime:
    """日志里的毫秒时间戳。"""
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


__all__ = [
    "PEAK_HOURS_UTC",
    "PRICES",
    "PRICES_CHECKED",
    "band_cost",
    "ZERO",
    "Call",
    "Price",
    "PricingError",
    "add",
    "call_cost",
    "from_millis",
    "is_peak",
    "totals",
]
