from datetime import date

import pytest

from core.costs import Fees, breakeven_price, buy_cost, fees_from_pct, loss_per_share, net_return_pct, sell_proceeds
from core.dates import next_td, prev_td, trading_days_between
from core.levels import compute_levels


def test_next_td_skips_friday_saturday():
    assert next_td(date(2026, 12, 3), 1) == date(2026, 12, 6)   # الخميس -> الأحد
    assert next_td(date(2026, 12, 2), 2) == date(2026, 12, 6)   # الأربعاء + 2 = الأحد


def test_prev_td_and_between():
    assert prev_td(date(2026, 12, 6), 1) == date(2026, 12, 3)
    assert trading_days_between(date(2026, 12, 3), date(2026, 12, 6)) == 1
    assert trading_days_between(date(2026, 12, 6), date(2026, 12, 6)) == 0


def test_fees_math():
    f = fees_from_pct(0.35)
    assert buy_cost(10, 100, f) == pytest.approx(1003.5)
    assert sell_proceeds(10, 100, f) == pytest.approx(996.5)
    assert breakeven_price(10, f) > 10.07
    assert net_return_pct(10, 10, f) < 0       # بدون حركة سعر = خسارة الرسوم


def test_fees_reject_nonsense():
    with pytest.raises(ValueError):
        Fees(0.5, 0.0)


def test_loss_per_share_includes_both_fees():
    f = Fees(0.01, 0.01)
    assert loss_per_share(10, 9, f) == pytest.approx(1 + 0.1 + 0.09)


def test_levels_basic_and_net_rr_below_gross():
    f = fees_from_pct(0.35)
    lv = compute_levels(10, 0.4, high52=None, fees=f)
    assert lv["stop"] < 10 < lv["t1"] <= lv["t2"]
    assert lv["entry_limit"] == pytest.approx(10.2)
    gross_rr = (0.5 * (lv["t1"] - 10) + 0.5 * (lv["t2"] - 10)) / (10 - lv["stop"])
    assert lv["rr"] < gross_rr


def test_levels_t2_never_below_t1_when_resistance_close():
    # الأصل كان يعطي t2 < t1 لو المقاومة بين 1.2 و2 ATR
    lv = compute_levels(10, 1.0, high52=11.5, fees=Fees(0, 0))
    assert lv["t2"] >= lv["t1"]
    assert lv["t1"] <= 11.5 and lv["t2"] <= 11.5


def test_levels_resistance_just_above_price_kills_rr():
    lv = compute_levels(10, 0.5, high52=10.2, fees=fees_from_pct(0.35))
    assert lv["rr"] < 1.0


def test_levels_ignore_resistance_below_price():
    a = compute_levels(10, 0.5, high52=9.0, fees=Fees(0, 0))
    b = compute_levels(10, 0.5, high52=None, fees=Fees(0, 0))
    assert a["t1"] == b["t1"] and a["t2"] == b["t2"]


def test_levels_min_stop_distance():
    lv = compute_levels(100, 0.1, fees=Fees(0, 0))     # ATR صغير: الحد الأدنى 2.5%
    assert lv["stop"] == pytest.approx(97.5)


@pytest.mark.parametrize("atr", [None, float("nan"), 0, -1])
def test_levels_refuse_missing_atr(atr):
    with pytest.raises((ValueError, TypeError)):
        compute_levels(10, atr)
