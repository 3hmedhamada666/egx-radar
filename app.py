"""
اختبار تاريخي (Walk-Forward) لاستراتيجية EGX
تشغيل:  pip install yfinance pandas numpy   ثم   python egx_backtest.py
(اختياري) python egx_backtest.py COMI TMGH EAST ...

القواعد الواقعية:
- الإشارة تظهر عند إغلاق اليوم t، والدخول بسعر فتح اليوم t+1 (مش سعر الإغلاق)
- الوقف والهدف يتفحصوا بالـ High/Low، ولو الاتنين اتلمسوا في نفس اليوم: الوقف الأول (تحفظ)
- لو السهم فتح بفجوة تحت الوقف، الخروج بسعر الفتح مش بسعر الوقف
- عمولات + انزلاق سعري على الدخول والخروج
- لا صفقتين متداخلتين على نفس السهم
- اختيار أفضل إعدادات من أول 60% من الزمن، وتجربتها على آخر 40% (ماشافهاش قبل كده)
"""
import sys, itertools
import numpy as np
import pandas as pd

# ===== إعدادات (عدّلها براحتك) =====
TICKERS = ["COMI", "TMGH", "EAST", "ORWE", "SWDY", "ABUK", "EFIH", "HRHO", "ESRS", "PHDC",
           "MFPC", "SKPC", "AMOC", "EKHO", "ORAS", "JUFO", "CLHO", "OCDI", "ELEC", "EGCH",
           "SCTS", "SMFR", "IRON", "MOED", "AREH", "GGRN", "MEPA", "KABO", "GGCC", "ISPH"]
YEARS = 3
HOLD_DAYS = 10            # أقصى مدة احتفاظ (جلسات)
COST_SIDE = 0.0025        # عمولات ورسوم لكل اتجاه (0.25%) - راجع سمسارك
SLIPPAGE = 0.002          # انزلاق سعري لكل اتجاه (0.2%)
MIN_TURNOVER = 2_000_000  # أقل قيمة تداول يومية بالجنيه (فلتر السيولة)
TRAIN_FRAC = 0.6
MIN_TRAIN_TRADES = 30
POSITION_FRAC = 0.20      # نسبة رأس المال في كل صفقة (لحساب منحنى الأداء التقريبي)

GRID = dict(vol=[1.2, 1.5, 2.0], cs=[0.5, 0.6, 0.7], rsi_hi=[65, 70],
            stop=[1.5, 2.0], tgt=[2.0, 3.5])


def load(sym):
    import yfinance as yf
    df = yf.download(f"{sym}.CA", period=f"{YEARS}y", interval="1d",
                     progress=False, auto_adjust=True)
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df = df[df["Volume"] > 0]
    return df if len(df) > 250 else None


def add_indicators(df):
    c, h, l = df["Close"], df["High"], df["Low"]
    df["VolRatio"] = df["Volume"] / df["Volume"].rolling(10).mean().shift(1)
    rng = (h - l).replace(0, np.nan)
    df["CloseStr"] = ((c - l) / rng).fillna(0.5)
    d = c.diff()
    g = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    ls = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    df["RSI"] = 100 - 100 / (1 + g / ls.replace(0, np.nan))
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["EMA50"] = c.ewm(span=50, adjust=False).mean()
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    df["MACD_OK"] = macd > macd.ewm(span=9, adjust=False).mean()
    df["Chg"] = c.pct_change() * 100
    df["Turnover"] = c * df["Volume"]
    return df


def signal_mask(df, p):
    if p is None:  # خط أساس: أي يوم سيولته كافية
        return df["Turnover"] >= MIN_TURNOVER
    return ((df["Turnover"] >= MIN_TURNOVER) & (df["VolRatio"] >= p["vol"]) &
            df["Chg"].between(0.1, 5.5) & df["RSI"].between(45, p["rsi_hi"]) &
            (df["CloseStr"] >= p["cs"]) & (df["Close"] > df["EMA50"]) & df["MACD_OK"])


def simulate(sym, df, mask, stop_m, tgt_m):
    o, h, l, c = (df[k].values for k in ["Open", "High", "Low", "Close"])
    atr, idx = df["ATR"].values, df.index
    n, trades, free = len(df), [], 0
    for i in np.where(mask.values)[0]:
        if i < free or i + 1 >= n or np.isnan(atr[i]):
            continue
        entry = o[i + 1] * (1 + SLIPPAGE)
        stop = entry - max(stop_m * atr[i], 0.025 * entry)
        target = entry + tgt_m * atr[i]
        last = min(i + HOLD_DAYS, n - 1)
        exit_p, reason, j = c[last], "مدة", last
        for j in range(i + 1, last + 1):
            if o[j] <= stop:
                exit_p, reason = o[j], "وقف"; break
            if l[j] <= stop:
                exit_p, reason = stop, "وقف"; break
            if o[j] >= target:
                exit_p, reason = o[j], "هدف"; break
            if h[j] >= target:
                exit_p, reason = target, "هدف"; break
        else:
            j = last
        exit_p *= (1 - SLIPPAGE)
        ret = exit_p / entry - 1 - 2 * COST_SIDE
        trades.append((sym, idx[i + 1], idx[j], ret * 100, reason))
        free = j + 1
    return trades


def stats(tr):
    if tr.empty:
        return None
    r = tr["ret"]
    wins, losses = r[r > 0].sum(), -r[r <= 0].sum()
    eq = (1 + POSITION_FRAC * tr.sort_values("exit")["ret"] / 100).cumprod()
    dd = ((eq / eq.cummax()) - 1).min() * 100
    return dict(صفقات=int(len(r)), نجاح_pct=round(float((r > 0).mean() * 100), 1),
                متوسط_صافي_pct=round(float(r.mean()), 2), وسيط_pct=round(float(r.median()), 2),
                معامل_الربح=round(float(wins / losses), 2) if losses > 0 else float('inf'),
                أسوأ_صفقة_pct=round(float(r.min()), 2), أقصى_تراجع_pct=round(float(dd), 1))


def run_all(data, p, stop_m, tgt_m):
    out = []
    for sym, df in data.items():
        out += simulate(sym, df, signal_mask(df, p), stop_m, tgt_m)
    return pd.DataFrame(out, columns=["sym", "entry", "exit", "ret", "reason"])


def main(tickers):
    data = {}
    for s in tickers:
        try:
            df = load(s)
            if df is not None:
                data[s] = add_indicators(df)
        except Exception:
            pass
    print(f"تم تحميل {len(data)} سهم من {len(tickers)}")
    if len(data) < 5:
        print("بيانات غير كافية. yfinance تغطيته للأسهم المصرية ناقصة، جرب أكواد تانية أو مصدر بيانات مدفوع.")
        return
    all_dates = pd.DatetimeIndex(sorted(set().union(*[d.index for d in data.values()])))
    cut = all_dates[int(len(all_dates) * TRAIN_FRAC)]
    print(f"التدريب: حتى {cut.date()} | الاختبار الحقيقي (غير مرئي): بعد كده\n")

    best, best_score = None, -1e9
    keys = list(GRID)
    for combo in itertools.product(*GRID.values()):
        p = dict(zip(keys, combo))
        tr = run_all(data, p, p["stop"], p["tgt"])
        tr = tr[tr["entry"] <= cut]
        if len(tr) < MIN_TRAIN_TRADES:
            continue
        score = tr["ret"].mean()
        if score > best_score:
            best, best_score = p, score
    if best is None:
        print("مفيش إعدادات طلّعت صفقات كفاية في فترة التدريب.")
        return
    print("أفضل إعدادات في فترة التدريب:", best)

    full = run_all(data, best, best["stop"], best["tgt"])
    train, test = full[full["entry"] <= cut], full[full["entry"] > cut]
    base = run_all(data, None, best["stop"], best["tgt"])
    base = base[base["entry"] > cut]

    print("\n=== فترة التدريب (متفصّلة عليها - ماتعتمدش عليها) ===")
    print(stats(train))
    print("\n=== فترة الاختبار (النتيجة اللي تهمك) ===")
    st = stats(test)
    print(st)
    print("\n=== خط الأساس: الدخول في أي يوم عشوائي بنفس الوقف والهدف ===")
    print(stats(base))

    if test.empty:
        print("\nالحكم: مفيش صفقات في فترة الاختبار.")
        return
    print("\nالخروج حسب السبب (الاختبار):")
    print(test.groupby("reason")["ret"].agg(["count", "mean"]).round(2))
    per = test.groupby("sym")["ret"].agg(["count", "mean"]).round(2)
    print("\nأسوأ وأفضل أسهم (الاختبار):")
    print(pd.concat([per.sort_values("mean").head(3), per.sort_values("mean").tail(3)]))

    bs = stats(base)
    print("\n=== الحكم ===")
    if st["صفقات"] < 30:
        print("عدد الصفقات قليل جدًا، النتيجة مش موثوقة إحصائيًا.")
    elif st["متوسط_صافي_pct"] <= 0:
        print("الاستراتيجية خسرانة بعد التكاليف على بيانات ماشافهاش. ماتستخدمهاش بفلوس حقيقية.")
    elif bs and st["متوسط_صافي_pct"] <= bs["متوسط_صافي_pct"]:
        print("مفيش أفضلية على الدخول العشوائي. الفلاتر مش بتضيف قيمة.")
    else:
        print("فيها أفضلية مبدئية على بيانات ماشافهاش. اعمل Paper trading شهرين قبل أي فلوس حقيقية.")
    test.to_csv("egx_test_trades.csv", index=False, encoding="utf-8-sig")
    print("\nاتحفظت صفقات الاختبار في egx_test_trades.csv")


if __name__ == "__main__":
    main([a.upper() for a in sys.argv[1:]] or TICKERS)
