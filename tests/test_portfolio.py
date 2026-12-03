from datetime import date

import pytest

from core.costs import Fees, fees_from_pct
from core.portfolio import (account_summary, buy, invested_cost, realized_total, sell, unrealized_net,
                            validate_positions)

F = fees_from_pct(0.5)
D = date(2026, 12, 2)


def test_buy_new_includes_fees_in_basis():
    pos = buy([], "comi", 100, 10.0, D, F, stop=9.0)
    assert pos[0]["sym"] == "COMI" and pos[0]["fees"] == pytest.approx(5.0)
    assert invested_cost(pos) == pytest.approx(1005.0)
    assert pos[0]["stop"] == 9.0


def test_buy_average_cost_and_fee_accumulation():
    pos = buy([], "X", 100, 10.0, D, F)
    pos = buy(pos, "X", 100, 12.0, D, F)
    assert pos[0]["qty"] == 200 and pos[0]["avg"] == pytest.approx(11.0)
    assert pos[0]["fees"] == pytest.approx(5.0 + 6.0)


def test_buy_does_not_mutate_input():
    a = buy([], "X", 10, 5.0, D, F)
    b = buy(a, "X", 10, 5.0, D, F)
    assert a[0]["qty"] == 10 and b[0]["qty"] == 20


def test_sell_realized_pnl_after_all_fees():
    pos = buy([], "X", 100, 10.0, D, F)                     # تكلفة 1005
    pos, tr = sell(pos, "X", 100, 12.0, D, F)               # متحصل 1194
    assert pos == []
    assert tr["net_pnl"] == pytest.approx(1194 - 1005)


def test_partial_sell_splits_fees_proportionally():
    pos = buy([], "X", 100, 10.0, D, F)
    pos, tr = sell(pos, "X", 40, 10.0, D, F)
    assert pos[0]["qty"] == 60 and pos[0]["fees"] == pytest.approx(3.0)
    assert tr["cost_basis"] == pytest.approx(400 + 2.0)
    assert tr["net_pnl"] == pytest.approx(398 - 402)        # خسارة الرسوم فقط


def test_sell_more_than_held_or_unknown_raises():
    pos = buy([], "X", 10, 10.0, D, F)
    with pytest.raises(ValueError):
        sell(pos, "X", 11, 10.0, D, F)
    with pytest.raises(ValueError):
        sell(pos, "Y", 1, 10.0, D, F)


def test_unrealized_net():
    pos = buy([], "X", 100, 10.0, D, F)
    assert unrealized_net(pos[0], 10.0, F) == pytest.approx(995 - 1005)


def test_account_summary_cash_equity_reserve_and_cap():
    pos = buy([], "X", 100, 100.0, D, Fees(0, 0))           # مستثمر 10,000
    s = account_summary(100_000, pos, [], cash_reserve=5_000, max_invested_pct=80)
    assert s["cash"] == 90_000 and s["room"] == 70_000
    assert s["deployable"] == 70_000                        # السقف أضيق من الكاش - الاحتياطي
    s2 = account_summary(100_000, pos, [], cash_reserve=40_000, max_invested_pct=80)
    assert s2["deployable"] == 50_000                       # الاحتياطي أضيق


def test_account_summary_realized_pnl_flows_into_equity():
    pos = buy([], "X", 100, 10.0, D, Fees(0, 0))
    pos, tr = sell(pos, "X", 100, 15.0, D, Fees(0, 0))
    s = account_summary(10_000, pos, [tr])
    assert realized_total([tr]) == 500 and s["equity"] == 10_500 and s["cash"] == 10_500


def test_over_invested_flags_and_zero_deployable():
    pos = buy([], "X", 1000, 100.0, D, Fees(0, 0))          # 100k
    s = account_summary(50_000, pos, [])
    assert s["over_invested"] and s["over_cap"] and s["deployable"] == 0


def test_validate_reports_bad_rows_instead_of_silent_drop():
    good, problems = validate_positions([
        {"sym": "a", "qty": 10, "avg": 5, "date": "2026-01-02"},
        {"sym": "b", "qty": 0, "avg": 5},
        {"sym": "c", "qty": 10, "avg": -1},
        {"qty": 3, "avg": 1},
    ])
    assert [p["sym"] for p in good] == ["A"] and len(problems) == 3


def test_validate_bad_date_not_replaced_by_today():
    good, problems = validate_positions([{"sym": "a", "qty": 1, "avg": 2, "date": "garbage"}])
    assert good[0]["date"] == "" and problems


def test_validate_rejects_fractional_qty_and_non_list():
    good, problems = validate_positions([{"sym": "a", "qty": 1.5, "avg": 2}])
    assert good == [] and problems
    assert validate_positions({"a": 1})[0] is None
