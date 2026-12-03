from datetime import date

import pandas as pd
import pytest

from core.costs import Fees, fees_from_pct
from core.data_quality import assess_row, check_price_divergence, check_staleness, screen
from core.evaluation import evaluate_rec_bars

GOOD = dict(price=10, high=10.2, low=9.8, volume=1e6, avgvol=8e5, ATR=0.4, EMA50=9.5, SMA200=9, RSI=55, macd=0.1,
            macds=0.05, eps=1.2, bvps=8, de=0.5, roe=15, revg=10, epsg=None)


def test_good_row_passes():
    assert assess_row(GOOD) == []


@pytest.mark.parametrize("field", ["price", "ATR", "EMA50", "SMA200", "RSI", "avgvol", "volume", "macd"])
def test_missing_technical_excludes(field):
    r = {**GOOD, field: float("nan")}
    assert any("ناقصة" in w for w in assess_row(r))


def test_missing_eps_excluded_regression():
    """الأصل: ~(eps <= 0) يعدّي الأرباح المفقودة (NaN) كأنها سليمة."""
    assert assess_row({**GOOD, "eps": float("nan")})


@pytest.mark.parametrize("field", ["bvps", "de", "roe"])
def test_missing_fundamentals_excludes(field):
    assert assess_row({**GOOD, field: None})


def test_growth_needs_at_least_one():
    assert assess_row({**GOOD, "revg": None, "epsg": None})
    assert assess_row({**GOOD, "revg": None, "epsg": 20}) == []


def test_inconsistent_values_excluded():
    assert assess_row({**GOOD, "price": 11})                 # خارج مدى اليوم
    assert assess_row({**GOOD, "ATR": 5})                    # ATR 50% من السعر
    assert assess_row({**GOOD, "RSI": 130})
    assert assess_row({**GOOD, "high": 9, "low": 10})


def test_screen_returns_reasons():
    df = pd.DataFrame([{**GOOD, "sym": "OK", "name": "a"}, {**GOOD, "sym": "BAD", "name": "b", "ATR": None}])
    ok, ex = screen(df)
    assert list(ok.sym) == ["OK"] and list(ex.sym) == ["BAD"] and "ATR" in ex.reason.iloc[0]


def test_screen_all_good_gives_empty_exclusions():
    ok, ex = screen(pd.DataFrame([{**GOOD, "sym": "OK", "name": "a"}]))
    assert len(ok) == 1 and ex.empty


def test_staleness():
    assert check_staleness(date(2026, 12, 2), date(2026, 12, 3))[0]
    assert not check_staleness(date(2026, 11, 20), date(2026, 12, 3))[0]
    assert not check_staleness(None, date(2026, 12, 3))[0]


def test_price_divergence():
    assert check_price_divergence(10, 10.3)[0]
    assert not check_price_divergence(10, 20)[0]
    assert not check_price_divergence(10, float("nan"))[0]


def _bars(rows):
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"])


REC = dict(entry=10.0, stop=9.0, t1=11.0, t2=12.0)
NOFEE = Fees(0, 0)


def test_eval_gap_above_limit_not_executed():
    r = evaluate_rec_bars(REC, _bars([[10.5, 10.8, 10.4, 10.6]]), NOFEE)
    assert r["status"].startswith("لم تُنفذ") and r["net_pct"] is None


def test_eval_stop_first_when_both_hit_same_bar():
    r = evaluate_rec_bars(REC, _bars([[10.0, 11.5, 8.5, 10.0]]), NOFEE)
    assert r["status"] == "وقف" and r["net_pct"] == pytest.approx(-10.0)


def test_eval_gap_down_through_stop_exits_at_open():
    r = evaluate_rec_bars(REC, _bars([[10.0, 10.1, 9.9, 10.0], [8.0, 8.5, 7.9, 8.2]]), NOFEE)
    assert r["status"] == "وقف" and r["net_pct"] == pytest.approx(-20.0)


def test_eval_target_and_fees():
    r = evaluate_rec_bars(REC, _bars([[10.0, 10.5, 9.9, 10.4], [10.6, 11.2, 10.5, 11.0]]), fees_from_pct(0.5))
    assert r["status"] == "هدف1"
    assert r["net_pct"] == pytest.approx((11 * 0.995 / (10 * 1.005) - 1) * 100, abs=0.01)


def test_eval_gap_up_over_target_exits_at_open():
    r = evaluate_rec_bars(REC, _bars([[10.0, 10.2, 9.9, 10.0], [11.5, 11.8, 11.4, 11.6]]), NOFEE)
    assert r["net_pct"] == pytest.approx(15.0)


def test_eval_timeout_and_still_open():
    flat = [[10.0, 10.3, 9.8, 10.1]] * 10
    assert evaluate_rec_bars(REC, _bars(flat), NOFEE)["status"] == "انتهت المدة"
    assert evaluate_rec_bars(REC, _bars(flat[:4]), NOFEE)["status"] == "مفتوحة"
    assert evaluate_rec_bars(REC, _bars([]), NOFEE)["status"] == "لسه"
