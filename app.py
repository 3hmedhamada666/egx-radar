# EGX Advisor v2  |  تشغيل: streamlit run egx_advisor_v2.py
# pip install streamlit pandas numpy requests yfinance feedparser
import json, os, urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="EGX Advisor v2", layout="wide")
CAIRO = ZoneInfo("Africa/Cairo")
NOW = datetime.now(CAIRO)
PORT_FILE, REC_FILE = "portfolio.json", "recs.json"

def load_json(p):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return []
def save_json(p, data):
    try:
        with open(p, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception: pass
if "port" not in st.session_state: st.session_state.port = load_json(PORT_FILE)
if "recs" not in st.session_state: st.session_state.recs = load_json(REC_FILE)

def next_td(d, n):
    """بعد n يوم تداول (الجمعة والسبت إجازة). الإجازات الرسمية غير محسوبة."""
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() not in (4, 5): n -= 1
    return d

# ---------------- الشريط الجانبي ----------------
sb = st.sidebar
sb.header("إدارة المخاطر")
demo = sb.checkbox("وضع تجريبي (بيانات وهمية للتجربة فقط)", False)
cash = sb.number_input("رأس المال (جنيه)", 1000, 50_000_000, 30000, 1000)
risk_pct = sb.slider("أقصى خسارة للصفقة (% من رأس المال)", 0.5, 3.0, 1.0, 0.25)
cost_pct = sb.number_input("تكلفة الاتجاه الواحد % (عمولة + رسوم + دمغة)", 0.0, 2.0, 0.35, 0.05,
                           help="راجع شركة السمسرة. التكلفة بتتحسب مرتين (شراء وبيع).")
mode = sb.select_slider("الأسلوب", ["متحفظ", "متوازن", "مضارب"], "متوازن")
MIN_TURN, MAX_CHG, MIN_VOLX = {"متحفظ": (10, 4, 1.5), "متوازن": (4, 5.5, 1.5), "مضارب": (2.5, 8, 2.0)}[mode]
sharia = sb.checkbox("استبعاد البنوك والتمويل (تقريبي، مش فتوى)", False)

# ---------------- البيانات ----------------
BASE = ["name", "description", "sector", "close", "open", "high", "low", "volume", "average_volume_10d_calc",
        "change", "RSI", "MACD.macd", "MACD.signal", "EMA50", "SMA200", "BB.lower", "BB.upper", "ATR",
        "price_earnings_ttm", "earnings_per_share_basic_ttm", "book_value_per_share_fq", "debt_to_equity",
        "dividend_yield_recent"]
EXTRA = ["Perf.1M", "Perf.3M", "price_52_week_high", "price_52_week_low", "return_on_equity",
         "total_revenue_yoy_growth_ttm", "earnings_per_share_diluted_yoy_growth_ttm"]
RN = dict(zip(BASE + EXTRA, ["sym", "name", "sector", "price", "open", "high", "low", "volume", "avgvol", "chg",
    "RSI", "macd", "macds", "EMA50", "SMA200", "bbl", "bbu", "ATR", "pe", "eps", "bvps", "de", "dy",
    "p1m", "p3m", "h52", "l52", "roe", "revg", "epsg"]))

def _scan(cols):
    pl = {"filter": [{"left": "exchange", "operation": "equal", "right": "EGX"},
                     {"left": "is_primary", "operation": "equal", "right": True},
                     {"left": "volume", "operation": "greater", "right": 10000}],
          "options": {"lang": "ar"}, "columns": cols,
          "sort": {"sortBy": "volume", "sortOrder": "desc"}, "range": [0, 300]}
    r = requests.post("https://scanner.tradingview.com/egypt/scan", json=pl, timeout=15)
    r.raise_for_status()
    return pd.DataFrame([x["d"] for x in r.json()["data"]], columns=cols)

@st.cache_data(ttl=120)
def fetch_live():
    try: df = _scan(BASE + EXTRA)
    except Exception: df = _scan(BASE)   # لو حقل إضافي مش مدعوم نرجع للأساسي
    for c in EXTRA:
        if c not in df: df[c] = np.nan
    return df.rename(columns=RN)

def fetch_demo():
    r = np.random.default_rng(int(NOW.strftime("%Y%m%d")))
    n = 80; p = r.uniform(2, 60, n); atr = p * r.uniform(.02, .06, n)
    return pd.DataFrame(dict(sym=[f"DEM{i}" for i in range(n)], name=[f"شركة تجريبية {i}" for i in range(n)],
        sector="صناعة", price=p, open=p, high=p * 1.02, low=p * .98, volume=r.integers(2e5, 5e6, n),
        avgvol=r.integers(2e5, 3e6, n), chg=r.normal(.5, 2.5, n), RSI=r.uniform(30, 80, n), macd=r.normal(0, 1, n),
        macds=r.normal(0, 1, n), EMA50=p * r.uniform(.9, 1.05, n), SMA200=p * r.uniform(.8, 1.1, n),
        bbl=p * .93, bbu=p * 1.07, ATR=atr, pe=r.uniform(3, 30, n), eps=r.uniform(-.2, 4, n), bvps=r.uniform(2, 30, n),
        de=r.uniform(0, 3, n), dy=r.uniform(0, 8, n), p1m=r.normal(3, 12, n), p3m=r.normal(8, 20, n),
        h52=p * r.uniform(1.0, 1.4, n), l52=p * .6, roe=r.uniform(-5, 30, n), revg=r.normal(15, 20, n),
        epsg=r.normal(15, 40, n)))

def enrich(d):
    d = d.dropna(subset=["price", "volume"]).copy(); d = d[d.price > 0]
    d["sector"] = d.sector.fillna("أخرى")
    d["turnover"] = d.price * d.volume / 1e6
    d["volx"] = (d.volume / d.avgvol.replace(0, np.nan)).fillna(1.0)
    d["cstr"] = ((d.price - d.low) / (d.high - d.low).replace(0, np.nan)).fillna(.5)
    d["atr"] = d.ATR.fillna(d.price * .03); d["atrp"] = d.atr / d.price * 100
    ok = (d.eps > 0) & (d.bvps > 0)
    d["fair"] = np.where(ok, np.sqrt(22.5 * d.eps.clip(lower=0) * d.bvps.clip(lower=0)), np.nan)
    d["disc"] = (d.fair - d.price) / d.price * 100
    c2 = cost_pct / 100 * 2
    dist = np.maximum(1.5 * d.atr, .025 * d.price)
    d["stop"] = (d.price - dist).round(3)
    d["t1"] = (d.price + 2 * d.atr).round(2)
    t2 = d.price + 3.5 * d.atr
    res = d.h52   # لو المقاومة (قمة 52 أسبوع) أقرب من الهدف نخفض الهدف عندها
    d["t2"] = np.where((res > d.price + 1.2 * d.atr) & (res < t2), res, t2).round(2)
    d["rr"] = (((d.t2 - d.price) - d.price * c2) / (dist + d.price * c2)).round(2)  # صافي بعد التكاليف
    return d

def lin(x, lo, hi):
    return ((pd.Series(x, dtype=float) - lo) / (hi - lo)).clip(0, 1).fillna(.5)  # ناقص = محايد

def score_pre(d):
    pe = d.pe.where(d.pe > 0)
    fin = (10 * (.5 * lin(d.revg, 0, 25) + .5 * lin(d.epsg, 0, 40)) + 7 * (1 - lin(d.de, .3, 2)) +
           8 * (.5 * lin(d.disc, -10, 40) + .5 * (1 - lin(pe, 6, 25))) + 5 * lin(d.roe, 5, 25))
    fin = fin.where(~(d.eps <= 0), fin * .3)                                   # مالي /30
    rsi_pts = pd.Series(np.select([d.RSI.between(45, 62), d.RSI.between(38, 45) | d.RSI.between(62, 70)],
                                  [1, .5], 0), index=d.index)
    dist = (d.price / d.EMA50 - 1) * 100
    ext = 6 * (1 - lin(dist, 3, 15)) * np.where(d.p1m > 30, .5, 1)             # عقاب المطاردة
    tech = (8 * (.5 * (d.price > d.EMA50) + .5 * (d.price > d.SMA200)) + 5 * (d.macd > d.macds) +
            6 * rsi_pts + ext)                                                  # فني /25
    liq = 10 * lin(np.log10(d.turnover + .01), np.log10(.5), np.log10(30)) + 10 * lin(d.volx, 1, 3)  # سيولة /20
    rsk = 5 * (1 - lin(d.atrp, 2, 7)) + 5 * lin(d.rr, 1, 3)                    # مخاطر /10
    d["s_fin"], d["s_tech"], d["s_liq"], d["s_risk"] = fin.round(1), tech.round(1), liq.round(1), rsk.round(1)
    d["pre"] = (fin + tech + liq + rsk).round(1)
    return d

@st.cache_data(ttl=900)
def news(company):
    try:
        import feedparser
        q = urllib.parse.quote(f"{company.split('-')[0].strip()} البورصة المصرية")
        f = feedparser.parse(f"https://news.google.com/rss/search?q={q}&hl=ar&gl=EG&ceid=EG:ar")
        if not f.entries: return "غير معروف", ""
        pos = ["أرباح", "نمو", "توزيع", "كوبون", "ارتفاع", "استحواذ", "توسع", "إيرادات", "تعاقد", "موافقة"]
        neg = ["خسائر", "تراجع", "هبوط", "شطب", "إيقاف", "مديونية", "غرامة", "انخفاض", "أزمة", "تحقيق", "عجز"]
        s = sum(sum(w in e.title for w in pos) - sum(w in e.title for w in neg) for e in f.entries[:4])
        return ("إيجابي" if s > 0 else "سلبي" if s < 0 else "محايد"), f.entries[0].title[:70]
    except Exception:
        return "غير معروف", ""

@st.cache_data(ttl=600)
def index_trend():
    try:
        import yfinance as yf
        h = yf.download("^CASE30", period="6mo", interval="1d", progress=False, auto_adjust=True)
        if isinstance(h.columns, pd.MultiIndex): h.columns = h.columns.get_level_values(0)
        c = h["Close"].dropna()
        return float(c.iloc[-1]), float(c.rolling(50).mean().iloc[-1])
    except Exception:
        return None

# ---------------- التشغيل ----------------
st.title("EGX Advisor v2")
st.caption(f"وقت الفحص: {NOW:%Y-%m-%d %H:%M} (القاهرة) | بيانات TradingView المجانية متأخرة ~15 دقيقة، وليست لحظية")
in_session = NOW.weekday() not in (4, 5) and 10 <= NOW.hour + NOW.minute / 60 <= 14.5
if in_session:
    st.warning("الجلسة شغالة: قوة الإغلاق وسيولة اليوم لسه ناقصة، والتوصيات ممكن تتغير. الأدق تشغّله بعد الإغلاق.")
if st.button("تحديث", type="primary"): st.cache_data.clear()

try:
    raw = fetch_demo() if demo else fetch_live()
except Exception as e:
    st.error(f"تعذر جلب البيانات: {e}"); st.stop()
if demo: st.info("وضع تجريبي: كل الأرقام وهمية.")
mkt = score_pre(enrich(raw))
scan = mkt.copy()
if sharia:
    scan = scan[~scan.name.str.contains("بنك|مصرف|تمويل|تأمين|قابضة مالية", na=False)]

up, dn = int((mkt.chg > 0).sum()), int((mkt.chg < 0).sum())
breadth = up / max(up + dn, 1) * 100
idx = index_trend()
size_mult, regime = 1.0, f"اتساع السوق {breadth:.0f}% صاعد"
if idx and idx[0] < idx[1]: size_mult, regime = .5, regime + " | EGX30 تحت متوسط 50 يوم"
elif breadth < 40: size_mult = .5
elif idx: regime += " | EGX30 فوق متوسط 50 يوم"
st.info(regime + (" ← السوق ضعيف: الكود هيقلل أحجام الصفقات للنص." if size_mult < 1 else ""))

# مرشحو الشراء
f = scan[(scan.turnover >= MIN_TURN) & (scan.volx >= MIN_VOLX) & scan.chg.between(.1, MAX_CHG) &
         scan.RSI.between(45, 68) & (scan.rr >= 1.5) & (scan.price > scan.EMA50) & ~(scan.eps <= 0) &
         ~(scan.p1m > 30)].sort_values("pre", ascending=False).head(12).copy()
if not f.empty:
    nn = [news(n) for n in f.name]
    f["news"], f["headline"] = [x[0] for x in nn], [x[1] for x in nn]
    f["s_news"] = f.news.map({"إيجابي": 15, "محايد": 8, "غير معروف": 7, "سلبي": 0})
    f["total"] = (f.pre + f.s_news).round(0)
    f = f[f.news != "سلبي"].sort_values("total", ascending=False).head(5)
    risk_budget = cash * risk_pct / 100 * size_mult
    lps = (f.price - f.stop) + f.price * cost_pct / 100 * 2
    f["qty"] = np.minimum(risk_budget / lps, cash * .2 / f.price).astype(int)
    f["cost"] = (f.qty * f.price).round(0)
    f["max_loss"] = (f.qty * lps).round(0)
early = scan[(scan.turnover >= 2.5) & (scan.volx >= 1.3) & scan.chg.between(-.5, 1.8) & (scan.cstr >= .6) &
             scan.RSI.between(40, 62) & (scan.pre >= 50)].sort_values("volx", ascending=False).head(5)
caution = mkt[(mkt.RSI > 75) | (mkt.p1m > 30) | (mkt.de > 3) | ((mkt.eps <= 0) & (mkt.volx > 2))].head(5)
sells = mkt[((mkt.volx >= 1.5) & (mkt.cstr <= .35) & (mkt.macd < mkt.macds)) | (mkt.RSI > 78)].head(5)

entry_day = next_td(NOW.date(), 1)
t_tab, p_tab, h_tab, n_tab = st.tabs(["التوصيات", "محفظتي", "سجل الأداء", "حدود النظام"])

with t_tab:
    st.subheader("أفضل 5 للشراء")
    if f.empty:
        st.success("لا توجد فرصة تستوفي الشروط الآن. الأفضل: الاحتفاظ بالكاش والانتظار.")
    else:
        for _, r in f.iterrows():
            with st.container(border=True):
                st.markdown(f"**{r.sym}** - {r['name']} | التقييم **{r.total:.0f}/100**")
                st.write(f"مالي {r.s_fin:.0f}/30 | فني {r.s_tech:.0f}/25 | سيولة {r.s_liq:.0f}/20 | أخبار {r.s_news:.0f}/15 | مخاطر {r.s_risk:.0f}/10")
                st.write(f"سعر الإشارة {r.price:.2f} (الدخول الفعلي بفتح {entry_day:%d-%m}، لا تدخل لو فتح أعلى من {r.price*1.02:.2f}) | "
                         f"الوقف {r.stop} | هدف1 {r.t1} | هدف2 {r.t2} | عائد/مخاطرة صافي {r.rr}")
                st.write(f"الكمية الآمنة {r.qty} سهم بتكلفة {r.cost:,.0f} ج | أقصى خسارة متوقعة {r.max_loss:,.0f} ج "
                         f"(شاملة التكاليف) | أقرب بيع عادي (T+2): {next_td(entry_day, 2):%d-%m}")
                st.caption(f"خبر: {r.news} {('- ' + r.headline) if r.headline else ''}")
        if st.button("تثبيت التوصيات في السجل"):
            ex = {(x["date"], x["sym"]) for x in st.session_state.recs}
            for _, r in f.iterrows():
                if (f"{NOW:%Y-%m-%d}", r.sym) not in ex:
                    st.session_state.recs.append(dict(date=f"{NOW:%Y-%m-%d}", sym=r.sym, entry=float(r.price),
                        stop=float(r.stop), t1=float(r.t1), t2=float(r.t2), score=float(r.total)))
            save_json(REC_FILE, st.session_state.recs); st.success("اتثبتت")
    c1, c2 = st.columns(2)
    cols = {"sym": "الرمز", "price": "السعر", "volx": "مضاعف السيولة", "RSI": "RSI", "pre": "التقييم (بدون أخبار /85)"}
    with c1:
        st.subheader("فرص لسه ماتحركتش (تجميع محتمل)")
        st.dataframe(early[list(cols)].rename(columns=cols).round(1), hide_index=True) if not early.empty else st.write("لا يوجد")
        st.subheader("احذر منها")
        st.dataframe(caution[list(cols)].rename(columns=cols).round(1), hide_index=True) if not caution.empty else st.write("لا يوجد")
    with c2:
        st.subheader("إشارات بيع / تصريف")
        st.dataframe(sells[list(cols)].rename(columns=cols).round(1), hide_index=True) if not sells.empty else st.write("لا يوجد")
        st.subheader("النصايح الذهبية اليوم")
        tips = [f"أقصى خسارة في الصفقة الواحدة: {cash*risk_pct/100*size_mult:,.0f} ج. لو وصل الوقف اخرج بدون تردد.",
                "لا تدخل لو السهم فتح بفجوة أعلى من سعر الإشارة، ولا تطارد سهم طلع كتير.",
                "لا تستثمر أكتر من 80% من رأس مالك، ولا أكتر من 20% في سهم واحد."]
        if size_mult < 1: tips.append("السوق ضعيف: الأحجام متخفضة للنص. الصبر أحسن.")
        if f.empty: tips.insert(0, "مفيش فرصة نظيفة اليوم: الكاش مركز.")
        for t in tips: st.write("• " + t)

with p_tab:
    with st.form("add", clear_on_submit=True):
        a, b, c, d_ = st.columns(4)
        s_ = a.text_input("الرمز").upper().strip(); pr = b.number_input("سعر الشراء", 0.01, value=10.0, step=.1)
        q_ = c.number_input("الكمية", 1, value=100, step=10); dt = d_.date_input("تاريخ الشراء", NOW.date())
        if st.form_submit_button("إضافة") and s_:
            ex = next((x for x in st.session_state.port if x["sym"] == s_), None)
            if ex:   # متوسط التكلفة
                tot = ex["qty"] + q_; ex["avg"] = round((ex["avg"] * ex["qty"] + pr * q_) / tot, 4)
                ex["qty"] = tot; ex["date"] = str(dt)
            else: st.session_state.port.append(dict(sym=s_, qty=q_, avg=pr, date=str(dt)))
            save_json(PORT_FILE, st.session_state.port); st.rerun()
    rows, alerts = [], []
    for it in st.session_state.port:
        m = mkt[mkt.sym == it["sym"]]
        if m.empty: continue
        r = m.iloc[0]; px, avg, q_ = r.price, it["avg"], it["qty"]
        stop = round(avg - 1.5 * r.atr, 2); tgt = round(avg + 2.5 * r.atr, 2)
        net = px * q_ * (1 - cost_pct / 100) - avg * q_ * (1 + cost_pct / 100)
        elig = next_td(datetime.strptime(it["date"], "%Y-%m-%d").date(), 2)
        if px <= stop: dec = "بيع: كسر الوقف"; alerts.append(f"{it['sym']} كسر الوقف {stop}")
        elif px >= tgt or r.RSI >= 73: dec = "جني أرباح"; alerts.append(f"{it['sym']} وصل الهدف/تشبع")
        else: dec = "احتفظ"
        rows.append({"الرمز": it["sym"], "الكمية": q_, "متوسط التكلفة": avg, "السعر": round(px, 2),
                     "القيمة": round(px * q_), "ربح/خسارة صافي": round(net), "%": round(net / (avg * q_) * 100, 1),
                     "الوقف": stop, "الهدف": tgt, "القرار": dec,
                     "أقرب بيع T+2": str(elig) + (" (لسه)" if elig > NOW.date() else "")})
    for a_ in alerts: st.error(a_)
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.caption("البيع قبل T+2 يتطلب آلية T+0/T+1 عند شركتك للسهم المعني. الإجازات الرسمية غير محسوبة.")
    st.download_button("تنزيل المحفظة (احفظها، التخزين المؤقت ممكن يضيع)", json.dumps(st.session_state.port, ensure_ascii=False),
                       "portfolio.json")
    up_ = st.file_uploader("استرجاع محفظة", type="json")
    if up_ and st.button("تأكيد الاسترجاع"):
        st.session_state.port = json.load(up_); save_json(PORT_FILE, st.session_state.port); st.rerun()
    if st.button("مسح المحفظة"): st.session_state.port = []; save_json(PORT_FILE, []); st.rerun()

def eval_rec(r, cp):
    """نتيجة التوصية فعليًا: دخول بفتح اليوم التالي، وقف/هدف1 بالـ High/Low خلال 10 جلسات."""
    try:
        import yfinance as yf
        h = yf.download(f"{r['sym']}.CA", start=r["date"], progress=False, auto_adjust=True)
        if isinstance(h.columns, pd.MultiIndex): h.columns = h.columns.get_level_values(0)
        h = h[h.index > pd.Timestamp(r["date"])].head(10)
        if h.empty: return "لسه", None
        e = float(h.Open.iloc[0]); res, ex = "انتهت المدة", float(h.Close.iloc[-1])
        for _, k in h.iterrows():
            if k.Open <= r["stop"] or k.Low <= r["stop"]: res, ex = "وقف", min(float(k.Open), r["stop"]); break
            if k.High >= r["t1"]: res, ex = "هدف1", max(float(k.Open), r["t1"]) if k.Open >= r["t1"] else r["t1"]; break
        if res == "انتهت المدة" and len(h) < 10: res = "مفتوحة"
        return res, round((ex / e - 1) * 100 - 2 * cp, 2)
    except Exception:
        return "تعذر", None

with h_tab:
    st.write(f"عدد التوصيات المسجلة: {len(st.session_state.recs)}")
    if st.session_state.recs and st.button("قيّم التوصيات السابقة"):
        out = []
        with st.spinner("جاري التقييم..."):
            for r in st.session_state.recs:
                s_, ret = eval_rec(r, cost_pct); out.append({**r, "النتيجة": s_, "صافي %": ret})
        df = pd.DataFrame(out); st.dataframe(df, hide_index=True)
        done = df[df["النتيجة"].isin(["وقف", "هدف1", "انتهت المدة"])]
        if len(done):
            st.metric("نسبة النجاح (صافي > 0)", f"{(done['صافي %'] > 0).mean()*100:.0f}%")
            st.metric("متوسط الصافي %", f"{done['صافي %'].mean():.2f}")
            hi = done[done.score >= 70]
            if len(hi): st.write(f"التقييم ≥ 70: {len(hi)} صفقة، متوسط {hi['صافي %'].mean():.2f}% (لو مش أحسن من الباقي، يبقى التقييم مش بيفرق)")
        if len(done) < 30: st.warning("أقل من 30 توصية منتهية: النتيجة لسه مش موثوقة.")

with n_tab:
    st.markdown("""
**مش موجود في البيانات المجانية (ومش هنوهمك بيه):**
- تعاملات الأجانب والعرب والمؤسسات والأفراد: مش متاحة. "تجميع مؤسسي" في الكود تقدير من السيولة وقوة الإغلاق فقط.
- إفصاحات البورصة والرقابة المالية: مش مربوطة. الأخبار من عناوين Google News بكلمات مفتاحية، ودقتها محدودة.
- لحظي حقيقي: يحتاج مصدر مدفوع.
- الأساسيات (نمو/ROE) ممكن تبقى ناقصة لبعض الأسهم، وبتتحسب محايدة.

**قبل أي فلوس حقيقية:** شغّل `egx_backtest.py`، وسجّل توصيات 6-8 أسابيع وقيّمها من تاب السجل.
الكود مش بينفذ أي صفقة، والقرار والتنفيذ ليك.
""")
