"""بوابة جودة البيانات: أي سهم ببيانات حرجة ناقصة أو غير منطقية أو قديمة يُستبعد مع ذكر السبب.

النسخة الأصلية كانت تعوّض النقص بقيم محايدة أو مخترعة (ATR=3% من السعر، نسبة سيولة=1، أرباح مفقودة تعدّي الفلتر)،
فتظهر توصيات مبنية على بيانات غير موجودة.
"""
import math
from datetime import date

from .dates import trading_days_between

PRICE_FIELDS = ("price", "high", "low", "volume", "avgvol", "ATR", "EMA50", "SMA200", "RSI", "macd", "macds")
FUND_REQUIRED = ("eps", "bvps", "de", "roe")
FUND_ANY_OF = ("revg", "epsg")        # يكفي توفر واحد منهما
AR = dict(price="السعر", high="أعلى سعر", low="أقل سعر", volume="الحجم", avgvol="متوسط الحجم", ATR="ATR",
          EMA50="EMA50", SMA200="SMA200", RSI="RSI", macd="MACD", macds="إشارة MACD", eps="ربحية السهم",
          bvps="القيمة الدفترية", de="الدين/حقوق الملكية", roe="العائد على حقوق الملكية",
          revg="نمو الإيرادات", epsg="نمو الأرباح")


def _ok(v) -> bool:
    try:
        return v is not None and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def assess_row(r) -> list:
    """قائمة أسباب الاستبعاد (فارغة = البيانات سليمة). r: أي كائن يدعم r[field] (dict/Series)."""
    g = lambda k: r.get(k) if hasattr(r, "get") else r[k]  # noqa: E731
    why = []
    miss = [AR[k] for k in PRICE_FIELDS if not _ok(g(k))]
    if miss:
        why.append("بيانات فنية/سعرية ناقصة: " + "، ".join(miss))
    miss = [AR[k] for k in FUND_REQUIRED if not _ok(g(k))]
    if not any(_ok(g(k)) for k in FUND_ANY_OF):
        miss.append("نمو الإيرادات/الأرباح")
    if miss:
        why.append("بيانات مالية ناقصة: " + "، ".join(miss))
    if not why:   # فحوص المنطقية تحتاج بيانات موجودة
        p, hi, lo, atr, rsi, vol = (float(g(k)) for k in ("price", "high", "low", "ATR", "RSI", "volume"))
        if p <= 0 or vol <= 0:
            why.append("سعر أو حجم غير موجب")
        if hi < lo or not (lo * 0.999 <= p <= hi * 1.001):
            why.append("السعر خارج مدى اليوم (بيانات غير متسقة)")
        if atr <= 0 or atr / p > 0.25:
            why.append("ATR غير منطقي")
        if not (0 <= rsi <= 100):
            why.append("RSI خارج 0-100")
    return why


def screen(df):
    """يرجع (الأسهم السليمة، جدول المستبعدة بأسبابها)."""
    reasons = [assess_row(r) for _, r in df.iterrows()]
    bad = [bool(x) for x in reasons]
    ok = df[[not b for b in bad]].copy()
    ex = df[bad][[c for c in ("sym", "name") if c in df]].copy()
    ex["reason"] = ["؛ ".join(x) for x in reasons if x]
    return ok, ex.reset_index(drop=True)


def check_staleness(last_bar: date, today: date, max_lag_trading_days: int = 3):
    """(سليم؟، سبب). آخر شمعة قديمة بأكثر من max_lag أيام تداول = بيانات قديمة. لا يحسب الإجازات الرسمية."""
    if last_bar is None:
        return False, "تعذر التحقق من حداثة السعر"
    lag = trading_days_between(last_bar, today)
    if lag > max_lag_trading_days:
        return False, f"آخر بيانات تاريخية قديمة ({last_bar}، متأخرة {lag} أيام تداول)"
    return True, ""


def check_price_divergence(tv_price: float, ref_close: float, tol: float = 0.08):
    """مقارنة سعر TradingView بآخر إغلاق من مصدر ثانٍ؛ فرق كبير = رمز خاطئ أو بيانات قديمة أو تجزئة غير معدّلة."""
    if not (_ok(tv_price) and _ok(ref_close)) or ref_close <= 0:
        return False, "تعذر مطابقة السعر مع مصدر ثانٍ"
    d = abs(tv_price / ref_close - 1)
    if d > tol:
        return False, f"السعر يختلف {d * 100:.1f}% عن آخر إغلاق في المصدر الثاني (تحقق من الرمز/التجزئة)"
    return True, ""
