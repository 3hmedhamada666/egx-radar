"""إدارة رأس المال والمخاطر. كل الحدود قابلة للتعديل، والافتراضي محافظ.

يطبّق: مخاطرة الصفقة، سقف المخاطر المفتوحة على المحفظة، سقف الاستثمار، سقف السهم الواحد، وحد المشاركة في السيولة،
مع احتساب الرسوم، ويوزّع الكميات تسلسليًا بحيث لا يتجاوز مجموع التوصيات الحدود (النسخة الأصلية كانت تعطي كل توصية
ميزانية مخاطرة كاملة فيتجاوز المجموع).
"""
import math
from dataclasses import dataclass

from .costs import Fees, loss_per_share


@dataclass(frozen=True)
class RiskLimits:
    risk_per_trade_pct: float = 0.5
    max_open_risk_pct: float = 2.0
    max_invested_pct: float = 80.0
    max_single_pct: float = 20.0
    cash_reserve: float = 0.0
    max_volume_participation: float = 0.05   # أقصى نسبة من متوسط حجم التداول اليومي (بالأسهم)
    size_mult: float = 1.0                    # تخفيض عام (مثلاً 0.5 لو السوق ضعيف أو غير معروف)

    def __post_init__(self):
        if not (0 < self.risk_per_trade_pct <= self.max_open_risk_pct):
            raise ValueError("مخاطرة الصفقة يجب أن تكون >0 وألا تتجاوز سقف المخاطر المفتوحة")
        if not (0 < self.max_invested_pct <= 100 and 0 < self.max_single_pct <= 100):
            raise ValueError("النسب يجب أن تكون بين 0 و100")
        if not (0 <= self.size_mult <= 1):
            raise ValueError("معامل التخفيض بين 0 و1")


def position_stop(p, atr=None):
    """الوقف المحفوظ مع المركز، وإلا تقدير (المتوسط - 1.5 ATR) كما في الأصل، وإلا None."""
    if p.get("stop"):
        return float(p["stop"]), False
    if atr and math.isfinite(atr) and atr > 0:
        return round(p["avg"] - 1.5 * atr, 2), True
    return None, True


def open_risk(positions, prices: dict, atrs: dict, fees: Fees, fallback_loss_pct=0.10) -> float:
    """المخاطرة المفتوحة الحالية بالجنيه: ما سيُخسر لو ضُربت كل الوقوف الآن (صفر لو الوقف فوق السعر الحالي).
    مركز بلا وقف ولا ATR: يُفترض خسارة fallback_loss_pct من قيمته (تحفظ)."""
    total = 0.0
    for p in positions:
        px = float(prices.get(p["sym"]) or p["avg"])
        stop, _ = position_stop(p, atrs.get(p["sym"]))
        if stop is None:
            total += p["qty"] * px * fallback_loss_pct
        else:
            total += p["qty"] * max(px - stop, 0.0) + p["qty"] * stop * fees.sell_rate
    return total


def size_position(entry_limit, stop, equity, deployable, held_value_same_sym, open_risk_now, fees: Fees,
                  limits: RiskLimits, adv_shares=None) -> dict:
    """الكمية الآمنة عند أسوأ سعر دخول مسموح. binding = القيد الذي حدّ الكمية."""
    if not (entry_limit > stop > 0):
        return dict(qty=0, binding="invalid", note="مستويات غير صالحة", cost=0.0, risk=0.0)
    lps = loss_per_share(entry_limit, stop, fees)
    per_trade = equity * limits.risk_per_trade_pct / 100.0 * limits.size_mult
    open_room = max(equity * limits.max_open_risk_pct / 100.0 - open_risk_now, 0.0)
    unit_cost = entry_limit * (1 + fees.buy_rate)
    caps = {
        "risk_trade": per_trade / lps,
        "risk_portfolio": open_room / lps,
        "single": max(equity * limits.max_single_pct / 100.0 - held_value_same_sym, 0.0) / unit_cost,
        "cash": max(deployable, 0.0) / unit_cost,
    }
    if adv_shares is not None and math.isfinite(adv_shares) and adv_shares > 0:
        caps["liquidity"] = adv_shares * limits.max_volume_participation
    binding = min(caps, key=caps.get)
    qty = int(max(math.floor(caps[binding] + 1e-9), 0))
    notes = {"risk_trade": "حد مخاطرة الصفقة", "risk_portfolio": "سقف المخاطر المفتوحة للمحفظة",
             "single": "سقف السهم الواحد", "cash": "الكاش المتاح للاستثمار", "liquidity": "سيولة السهم"}
    if qty == 0:
        note = f"لا توجد كمية مسموحة بسبب: {notes[binding]}"
    elif binding == "risk_trade":
        note = ""
    else:
        note = f"الكمية محدودة بـ: {notes[binding]}"
    return dict(qty=qty, binding=binding, note=note, cost=qty * unit_cost, risk=qty * lps)


def plan_orders(candidates, positions, summary: dict, prices: dict, atrs: dict, fees: Fees, limits: RiskLimits):
    """
    candidates: قائمة dict بالمفاتيح sym, entry_limit, stop, adv_shares(اختياري) بترتيب الأفضلية.
    summary: ناتج portfolio.account_summary. يرجع نفس القائمة مع qty/cost/risk/note، مع تخصيص تسلسلي.
    """
    held_val = {}
    for p in positions:
        px = float(prices.get(p["sym"]) or p["avg"])
        held_val[p["sym"]] = held_val.get(p["sym"], 0.0) + p["qty"] * max(px, p["avg"])  # الأعلى = تحفظ
    risk_now = open_risk(positions, prices, atrs, fees)
    deployable = summary["deployable"]
    out = []
    for c in candidates:
        r = size_position(c["entry_limit"], c["stop"], summary["equity"], deployable, held_val.get(c["sym"], 0.0),
                          risk_now, fees, limits, c.get("adv_shares"))
        deployable -= r["cost"]
        risk_now += r["risk"]
        held_val[c["sym"]] = held_val.get(c["sym"], 0.0) + r["cost"]
        out.append({**c, **r})
    return out
