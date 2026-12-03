"""نموذج التكاليف. كل النسب كسور عشرية (0.0035 = 0.35%)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Fees:
    buy_rate: float = 0.0035
    sell_rate: float = 0.0035

    def __post_init__(self):
        if not (0 <= self.buy_rate < 0.2 and 0 <= self.sell_rate < 0.2):
            raise ValueError("نسبة الرسوم خارج النطاق المعقول")


def fees_from_pct(one_way_pct: float) -> Fees:
    """رسوم متماثلة للشراء والبيع من نسبة مئوية للاتجاه الواحد."""
    r = float(one_way_pct) / 100.0
    return Fees(r, r)


def buy_cost(price: float, qty: int, fees: Fees) -> float:
    """المبلغ الكلي المدفوع للشراء شامل الرسوم."""
    return price * qty * (1 + fees.buy_rate)


def sell_proceeds(price: float, qty: int, fees: Fees) -> float:
    """الصافي المستلم من البيع بعد الرسوم."""
    return price * qty * (1 - fees.sell_rate)


def loss_per_share(entry: float, stop: float, fees: Fees) -> float:
    """أقصى خسارة للسهم لو تنفذ الوقف: فرق السعر + رسوم الشراء عند الدخول + رسوم البيع عند الوقف."""
    return (entry - stop) + entry * fees.buy_rate + stop * fees.sell_rate


def breakeven_price(entry: float, fees: Fees) -> float:
    """السعر الذي يغطي رسوم الشراء والبيع."""
    return entry * (1 + fees.buy_rate) / (1 - fees.sell_rate)


def net_return_pct(entry: float, exit_: float, fees: Fees) -> float:
    """العائد الصافي % بعد رسوم الاتجاهين."""
    return (exit_ * (1 - fees.sell_rate) / (entry * (1 + fees.buy_rate)) - 1) * 100
