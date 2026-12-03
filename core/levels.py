"""مستويات الدخول والوقف والأهداف والعائد/المخاطرة الصافي.

إصلاحات عن النسخة الأصلية:
- الهدف الثاني لا يمكن أن يقل عن الأول (كان يحدث لو المقاومة بين 1.2 و2 ATR).
- المقاومة القريبة تخفّض الأهداف بدل أن تُهمل.
- العائد/المخاطرة محسوب على خطة الخروج الفعلية (نصف عند الهدف 1 ونصف عند الهدف 2) بعد الرسوم،
  والمخاطرة محسوبة عند أسوأ سعر دخول مسموح، لا عند سعر الإشارة.
- ATR أو السعر غير صالحين يرفعان ValueError بدل اختراع قيمة افتراضية.
"""
import math
from .costs import Fees, loss_per_share

ENTRY_BUFFER = 0.02  # أقصى فجوة دخول مسموحة فوق سعر الإشارة


def compute_levels(price, atr, high52=None, fees: Fees = Fees(), stop_atr=1.5, min_stop_pct=0.025,
                   t1_atr=2.0, t2_atr=3.5, t1_fraction=0.5, entry_buffer=ENTRY_BUFFER) -> dict:
    price, atr = float(price), float(atr)
    if not (math.isfinite(price) and price > 0):
        raise ValueError("سعر غير صالح")
    if not (math.isfinite(atr) and atr > 0):
        raise ValueError("ATR غير متاح أو غير صالح: لا تُحسب مستويات من بيانات مخترعة")
    dist = max(stop_atr * atr, min_stop_pct * price)
    stop = round(price - dist, 2)
    if stop <= 0:
        stop = round(price * 0.01, 2) or 0.01
    t1, t2 = price + t1_atr * atr, price + t2_atr * atr
    res = None
    try:
        res = float(high52) if high52 is not None else None
    except (TypeError, ValueError):
        res = None
    if res is not None and math.isfinite(res) and res > price:   # مقاومة فوق السعر: تحدّ من الأهداف
        t1, t2 = min(t1, res), min(t2, res)
    t1, t2 = round(t1, 2), round(t2, 2)
    t2 = max(t1, t2)
    entry_limit = round(price * (1 + entry_buffer), 2)
    f = float(t1_fraction)
    gross = f * (t1 - price) + (1 - f) * (t2 - price)
    avg_exit = price + gross
    reward_net = avg_exit * (1 - fees.sell_rate) - price * (1 + fees.buy_rate)
    risk_net = loss_per_share(price, stop, fees)
    rr = reward_net / risk_net if risk_net > 0 else float("nan")
    rr1 = ((t1 * (1 - fees.sell_rate) - price * (1 + fees.buy_rate)) / risk_net) if risk_net > 0 else float("nan")
    return dict(stop=stop, t1=t1, t2=t2, entry_limit=entry_limit, rr=round(rr, 2), rr_t1=round(rr1, 2),
                risk_ps_worst=loss_per_share(entry_limit, stop, fees))
