from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from freshrepro.frozen import load_frozen
from freshrepro.pricing import (
    PRICES,
    Call,
    PricingError,
    call_cost,
    from_millis,
    is_peak,
    totals,
)
from freshrepro.results import Tokens

ROOT = Path(__file__).resolve().parents[1]
MONDAY = datetime(2026, 11, 9, tzinfo=UTC)
SATURDAY = datetime(2026, 11, 7, tzinfo=UTC)


def tokens(hit=0, miss=0, out=0) -> Tokens:
    return Tokens(input_cache_hit=hit, input_cache_miss=miss, output=out)


@pytest.mark.parametrize(
    ("hour", "minute", "peak"),
    [
        (0, 59, False),
        (1, 0, True),
        (3, 59, True),
        (4, 0, False),
        (5, 30, False),
        (6, 0, True),
        (9, 59, True),
        (10, 0, False),
        (23, 0, False),
    ],
)
def test_peak_hours_on_a_weekday(hour, minute, peak):
    assert is_peak(MONDAY.replace(hour=hour, minute=minute)) is peak


def test_weekends_are_off_peak():
    assert not is_peak(SATURDAY.replace(hour=2))
    assert not is_peak((SATURDAY + timedelta(days=1)).replace(hour=7))


def test_peak_is_judged_in_utc():
    beijing = timezone(timedelta(hours=8))
    # 周一北京时间 09:30 是 UTC 01:30，高峰
    assert is_peak(datetime(2026, 11, 9, 9, 30, tzinfo=beijing))
    # 周一北京时间 08:30 是 UTC 00:30，非高峰
    assert not is_peak(datetime(2026, 11, 9, 8, 30, tzinfo=beijing))


def test_naive_times_are_refused():
    with pytest.raises(PricingError, match="time zone"):
        is_peak(datetime(2026, 11, 9, 2))


def test_call_cost_uses_the_price_of_its_hour():
    million = tokens(miss=1_000_000)
    assert call_cost(million, MONDAY.replace(hour=2)) == pytest.approx(0.30)
    assert call_cost(million, MONDAY.replace(hour=12)) == pytest.approx(0.15)
    mixed = tokens(hit=2_000_000, miss=100_000, out=50_000)
    # 非高峰：2 × 0.003 + 0.1 × 0.15 + 0.05 × 0.60
    assert call_cost(mixed, SATURDAY) == pytest.approx(0.006 + 0.015 + 0.03)


def test_unknown_model_is_refused():
    with pytest.raises(PricingError, match="no price"):
        call_cost(tokens(out=1), MONDAY, model="deepseek-v4-pro")


def test_totals_add_tokens_and_price_each_call_by_its_own_time():
    calls = [
        Call(tokens(miss=1_000_000), MONDAY.replace(hour=3, minute=59)),  # 高峰
        Call(tokens(miss=1_000_000, out=10), MONDAY.replace(hour=4)),  # 非高峰
    ]
    total, cost = totals(calls)
    assert total == tokens(miss=2_000_000, out=10)
    assert cost == pytest.approx(0.30 + 0.15 + 10 * 0.60 / 1_000_000)
    assert totals([]) == (tokens(), 0.0)


def test_from_millis_is_utc():
    assert from_millis(1794111520038) == datetime(2026, 11, 8, 4, 18, 40, 38000, tzinfo=UTC)


def test_the_frozen_model_has_a_price():
    assert load_frozen(ROOT / "configs" / "frozen.yaml").model.id in PRICES
