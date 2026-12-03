"""المحفظة: مراكز بمتوسط التكلفة + رسوم الشراء، بيع مع ربح/خسارة محققة، وملخص الحساب (الكاش الحر).

التغييرات عن الأصل:
- تكلفة المركز تشمل رسوم الشراء (كان الكاش الحر يُحسب بدونها).
- يوجد الآن بيع فعلي يسجّل الربح/الخسارة المحققة ويعيد الكاش (كان الخيار الوحيد "مسح المحفظة").
- الوقف والأهداف تُحفظ مع المركز عند الدخول بدل إعادة اشتقاقها يوميًا من ATR الحالي.
- التحقق من الصفوف يُبلغ عن الصفوف المرفوضة بدل حذفها بصمت، ولا يخترع تاريخ اليوم لتاريخ غير صالح.
"""
import math
from datetime import date, datetime

from .costs import Fees

OPTIONAL_NUM = ("fees", "stop", "t1", "t2")


def parse_date(s):
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except Exception:  # noqa: BLE001
        return None


def _pos_num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) and v > 0 else None
    except (TypeError, ValueError):
        return None


def validate_positions(data):
    """يرجع (positions أو None لو الشكل ليس قائمة، problems). الصفوف المرفوضة تُذكر في problems ولا تُحذف بصمت."""
    if not isinstance(data, list):
        return None, ["البيانات ليست قائمة مراكز"]
    out, problems = [], []
    for i, x in enumerate(data):
        try:
            sym = str(x["sym"]).upper().strip()
            qty = int(x["qty"])
            avg = _pos_num(x["avg"])
            if not sym or qty <= 0 or avg is None or float(x["qty"]) != qty:
                raise ValueError("رمز/كمية/متوسط غير صالح")
        except Exception as e:  # noqa: BLE001
            problems.append(f"الصف {i + 1} مرفوض: {e}")
            continue
        d = parse_date(x.get("date"))
        row = dict(sym=sym, qty=qty, avg=avg, date=str(d) if d else "")
        if not d:
            problems.append(f"{sym}: تاريخ الشراء غير صالح (تُرك فارغًا ولم يُستبدل بتاريخ اليوم)")
        for k in OPTIONAL_NUM:
            v = _pos_num(x.get(k)) if isinstance(x, dict) else None
            if v is not None:
                row[k] = v
        out.append(row)
    return out, problems


def validate_trades(data):
    if not isinstance(data, list):
        return None, ["سجل الصفقات ليس قائمة"]
    out, problems = [], []
    for i, x in enumerate(data):
        try:
            out.append(dict(date=str(parse_date(x["date"]) or ""), sym=str(x["sym"]).upper().strip(), qty=int(x["qty"]),
                            price=float(x["price"]), net_pnl=float(x["net_pnl"]), proceeds=float(x["proceeds"]),
                            cost_basis=float(x["cost_basis"])))
        except Exception as e:  # noqa: BLE001
            problems.append(f"صفقة {i + 1} مرفوضة: {e}")
    return out, problems


def cost_basis(p) -> float:
    """تكلفة المركز الكلية = الكمية × المتوسط + رسوم الشراء المسجلة."""
    return p["qty"] * p["avg"] + float(p.get("fees", 0.0))


def invested_cost(positions) -> float:
    return sum(cost_basis(p) for p in positions)


def buy(positions, sym, qty, price, when: date, fees: Fees, stop=None, t1=None, t2=None):
    """يرجع قائمة مراكز جديدة (لا يعدّل المدخلة). متوسط التكلفة بدون رسوم، والرسوم تُجمع في fees."""
    sym = sym.upper().strip()
    qty = int(qty)
    if qty <= 0 or not (_pos_num(price)):
        raise ValueError("كمية أو سعر غير صالح")
    new_fee = qty * price * fees.buy_rate
    out = [dict(p) for p in positions]
    ex = next((p for p in out if p["sym"] == sym), None)
    if ex:
        tot = ex["qty"] + qty
        ex["avg"] = round((ex["avg"] * ex["qty"] + price * qty) / tot, 4)
        ex["fees"] = round(float(ex.get("fees", 0.0)) + new_fee, 4)
        ex["qty"], ex["date"] = tot, str(when)
        for k, v in (("stop", stop), ("t1", t1), ("t2", t2)):
            if _pos_num(v):
                ex[k] = float(v)
    else:
        row = dict(sym=sym, qty=qty, avg=float(price), date=str(when), fees=round(new_fee, 4))
        for k, v in (("stop", stop), ("t1", t1), ("t2", t2)):
            if _pos_num(v):
                row[k] = float(v)
        out.append(row)
    return out


def sell(positions, sym, qty, price, when: date, fees: Fees):
    """يرجع (positions جديدة, سجل الصفقة). الربح المحقق = المتحصل بعد رسوم البيع - حصة التكلفة (بما فيها رسوم الشراء)."""
    sym = sym.upper().strip()
    qty = int(qty)
    out = [dict(p) for p in positions]
    p = next((x for x in out if x["sym"] == sym), None)
    if p is None:
        raise ValueError(f"لا يوجد مركز في {sym}")
    if qty <= 0 or qty > p["qty"]:
        raise ValueError(f"الكمية المباعة ({qty}) غير صالحة؛ المتاح {p['qty']}")
    if not _pos_num(price):
        raise ValueError("سعر البيع غير صالح")
    share = qty / p["qty"]
    fee_share = float(p.get("fees", 0.0)) * share
    basis = qty * p["avg"] + fee_share
    proceeds = price * qty * (1 - fees.sell_rate)
    trade = dict(date=str(when), sym=sym, qty=qty, price=float(price), proceeds=round(proceeds, 4),
                 cost_basis=round(basis, 4), net_pnl=round(proceeds - basis, 4))
    if qty == p["qty"]:
        out.remove(p)
    else:
        p["fees"] = round(float(p.get("fees", 0.0)) - fee_share, 4)
        p["qty"] -= qty
    return out, trade


def realized_total(trades) -> float:
    return sum(float(t["net_pnl"]) for t in trades)


def unrealized_net(p, price, fees: Fees) -> float:
    return price * p["qty"] * (1 - fees.sell_rate) - cost_basis(p)


def account_summary(capital, positions, trades, cash_reserve=0.0, max_invested_pct=80.0) -> dict:
    """
    capital: إجمالي الأموال المودعة (يُعدَّل يدويًا عند الإيداع/السحب).
    equity = capital + صافي المحقق. invested = تكلفة المراكز شاملة الرسوم.
    deployable = ما يمكن توجيهه لصفقات جديدة = min(الكاش - الاحتياطي، المتاح تحت سقف الاستثمار).
    """
    equity = float(capital) + realized_total(trades)
    invested = invested_cost(positions)
    cash = equity - invested
    room = max(equity * max_invested_pct / 100.0 - invested, 0.0)
    deployable = max(min(cash - float(cash_reserve), room), 0.0)
    return dict(equity=equity, invested=invested, cash=cash, room=room, deployable=deployable,
                over_invested=cash < 0, over_cap=invested > equity * max_invested_pct / 100.0,
                realized=realized_total(trades))
