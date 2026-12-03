"""تقييم توصية سابقة على شموع فعلية (بدون شبكة، قابل للاختبار).

الافتراضات: الدخول بفتح أول جلسة بعد التوصية، ولا تُنفّذ لو فتح فوق حد الدخول. الوقف والهدف بالـ High/Low،
وعند تحقق الاثنين في نفس الشمعة يُفترض الوقف أولًا (تحفظ). الخروج على الفجوات بسعر الفتح.
"""
from .costs import Fees, net_return_pct
from .levels import ENTRY_BUFFER


def evaluate_rec_bars(rec: dict, bars, fees: Fees, horizon: int = 10, entry_buffer: float = ENTRY_BUFFER) -> dict:
    """bars: DataFrame بأعمدة Open/High/Low/Close مرتب زمنيًا وأول صف = أول جلسة بعد التوصية."""
    h = bars.head(horizon)
    if len(h) == 0:
        return dict(status="لسه", net_pct=None)
    entry = float(h.Open.iloc[0])
    if entry > rec["entry"] * (1 + entry_buffer):
        return dict(status="لم تُنفذ (فتح فوق حد الدخول)", net_pct=None)
    status, exit_px = "انتهت المدة", float(h.Close.iloc[-1])
    for _, k in h.iterrows():
        if float(k.Open) <= rec["stop"] or float(k.Low) <= rec["stop"]:
            status, exit_px = "وقف", min(float(k.Open), rec["stop"])
            break
        if float(k.High) >= rec["t1"]:
            status, exit_px = "هدف1", max(float(k.Open), rec["t1"])
            break
    if status == "انتهت المدة" and len(h) < horizon:
        status = "مفتوحة"
    return dict(status=status, net_pct=round(net_return_pct(entry, exit_px, fees), 2))
