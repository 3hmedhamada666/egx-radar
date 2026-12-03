import pytest

from core.costs import Fees, fees_from_pct, loss_per_share
from core.portfolio import account_summary, buy
from core.risk import RiskLimits, open_risk, plan_orders, size_position
from datetime import date

F = fees_from_pct(0.35)
NOFEE = Fees(0, 0)


def test_default_limits_are_conservative():
    L = RiskLimits()
    assert (L.risk_per_trade_pct, L.max_open_risk_pct, L.max_invested_pct, L.max_single_pct) == (0.5, 2.0, 80.0, 20.0)


def test_limits_validation():
    with pytest.raises(ValueError):
        RiskLimits(risk_per_trade_pct=3, max_open_risk_pct=2)
    with pytest.raises(ValueError):
        RiskLimits(max_single_pct=120)


def test_risk_per_trade_binds_and_respects_fees():
    # رأس مال 100k، مخاطرة 0.5% = 500، دخول 10 ووقف 9.5
    r = size_position(10, 9.5, 100_000, 100_000, 0, 0, F, RiskLimits(), None)
    lps = loss_per_share(10, 9.5, F)
    assert r["qty"] == int(500 / lps) and r["binding"] in ("risk_trade", "single")
    assert r["risk"] <= 500 + 1e-6


def test_single_name_cap_binds():
    r = size_position(10, 9.9, 100_000, 100_000, 0, 0, NOFEE, RiskLimits(risk_per_trade_pct=1, max_open_risk_pct=5))
    assert r["binding"] == "single" and r["qty"] == 2000 and r["cost"] <= 20_000 + 1e-6


def test_existing_holding_counts_toward_single_cap():
    r = size_position(10, 9.9, 100_000, 100_000, 19_000, 0, NOFEE, RiskLimits(risk_per_trade_pct=1, max_open_risk_pct=5))
    assert r["qty"] == 100


def test_cash_cap_binds_including_buy_fee():
    r = size_position(10, 9.0, 1_000_000, 1_000, 0, 0, Fees(0.01, 0), RiskLimits())
    assert r["binding"] == "cash" and r["qty"] == int(1000 / 10.1)


def test_portfolio_open_risk_cap_binds():
    r = size_position(10, 9.0, 100_000, 100_000, 0, 1_900, NOFEE, RiskLimits())   # فاضل 100 جنيه مخاطرة
    assert r["binding"] == "risk_portfolio" and r["qty"] == 100


def test_zero_when_no_room_and_has_explanation():
    r = size_position(10, 9.0, 100_000, 100_000, 0, 2_000, NOFEE, RiskLimits())
    assert r["qty"] == 0 and "سقف المخاطر" in r["note"]


def test_liquidity_cap():
    r = size_position(10, 9.0, 10_000_000, 10_000_000, 0, 0, NOFEE, RiskLimits(), adv_shares=10_000)
    assert r["binding"] == "liquidity" and r["qty"] == 500


def test_size_mult_halves_risk():
    a = size_position(10, 9.0, 1_000_000, 1_000_000, 0, 0, NOFEE, RiskLimits(max_single_pct=100), None)
    b = size_position(10, 9.0, 1_000_000, 1_000_000, 0, 0, NOFEE, RiskLimits(max_single_pct=100, size_mult=0.5), None)
    assert b["qty"] == a["qty"] // 2


def test_invalid_levels_give_zero():
    assert size_position(10, 10, 1e5, 1e5, 0, 0, NOFEE, RiskLimits())["qty"] == 0
    assert size_position(10, 11, 1e5, 1e5, 0, 0, NOFEE, RiskLimits())["qty"] == 0


def test_plan_total_open_risk_never_exceeds_cap_even_with_many_candidates():
    """الخطأ الأصلي: كل توصية تأخذ ميزانية مخاطرة كاملة فيتجاوز المجموع."""
    L = RiskLimits(risk_per_trade_pct=1.0, max_open_risk_pct=2.0, max_single_pct=50, max_invested_pct=100)
    summary = account_summary(100_000, [], [], 0, 100)
    cands = [dict(sym=f"S{i}", entry_limit=10.2, stop=9.5) for i in range(5)]
    plan = plan_orders(cands, [], summary, {}, {}, F, L)
    assert sum(p["risk"] for p in plan) <= 100_000 * 0.02 + 1e-6
    assert sum(p["qty"] > 0 for p in plan) < 5


def test_plan_total_cost_never_exceeds_deployable():
    L = RiskLimits(risk_per_trade_pct=2.0, max_open_risk_pct=10, max_single_pct=100, max_invested_pct=100)
    summary = account_summary(10_000, [], [], 0, 80)
    cands = [dict(sym=f"S{i}", entry_limit=10.0, stop=9.5) for i in range(4)]
    plan = plan_orders(cands, [], summary, {}, {}, F, L)
    assert sum(p["cost"] for p in plan) <= summary["deployable"] + 1e-6 and summary["deployable"] == 8_000


def test_plan_counts_existing_positions_open_risk():
    pos = buy([], "OLD", 1000, 10.0, date(2026, 1, 1), NOFEE, stop=9.0)     # مخاطرة 1000
    summary = account_summary(100_000, pos, [], 0, 100)
    L = RiskLimits(risk_per_trade_pct=1.0, max_open_risk_pct=2.0, max_single_pct=100, max_invested_pct=100)
    plan = plan_orders([dict(sym="NEW", entry_limit=10, stop=9)], pos, summary, {"OLD": 10.0}, {}, NOFEE, L)
    assert plan[0]["risk"] <= 1000 + 1e-6


def test_open_risk_is_measured_from_current_price_and_stop_breached_is_zero():
    pos = [dict(sym="A", qty=100, avg=10, stop=12)]
    assert open_risk(pos, {"A": 13.0}, {}, NOFEE) == pytest.approx(100.0)       # الربح المحمي بالوقف يُحتسب كمخاطرة (تحفظ)
    assert open_risk(pos, {"A": 11.0}, {}, NOFEE) == 0                          # الوقف اخترق: لا خسارة إضافية متوقعة
    assert open_risk(pos, {"A": 11.0}, {}, Fees(0, 0.01)) == pytest.approx(100 * 12 * 0.01)


def test_open_risk_unknown_stop_uses_conservative_fallback():
    pos = [dict(sym="A", qty=100, avg=10)]
    assert open_risk(pos, {"A": 10.0}, {}, NOFEE) == pytest.approx(100 * 10 * 0.10)
    assert open_risk(pos, {"A": 10.0}, {"A": 0.4}, NOFEE) == pytest.approx(100 * (10 - (10 - 0.6)))
