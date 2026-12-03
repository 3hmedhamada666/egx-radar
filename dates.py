"""أيام التداول في البورصة المصرية (الأحد-الخميس). الإجازات الرسمية غير محسوبة (حد معروف)."""
from datetime import date, timedelta

WEEKEND = (4, 5)  # الجمعة والسبت


def is_trading_day(d: date) -> bool:
    return d.weekday() not in WEEKEND


def next_td(d: date, n: int) -> date:
    """التاريخ بعد n يوم تداول من d."""
    while n > 0:
        d += timedelta(days=1)
        if is_trading_day(d):
            n -= 1
    return d


def prev_td(d: date, n: int = 1) -> date:
    """التاريخ قبل n يوم تداول من d."""
    while n > 0:
        d -= timedelta(days=1)
        if is_trading_day(d):
            n -= 1
    return d


def trading_days_between(a: date, b: date) -> int:
    """عدد أيام التداول بعد a وحتى b شاملًا b (صفر لو b <= a)."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if is_trading_day(d):
            n += 1
    return n
