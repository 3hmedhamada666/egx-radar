# EGX Advisor v2 (مطوّر)  |  تشغيل: streamlit run app.py
# pip install -r requirements.txt
import base64, json, os, re, urllib.parse, zlib
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests
import streamlit as st

# ---- كل الاستيرادات الاختيارية في الأعلى (لو مكتبة ناقصة التطبيق يكمل بدونها) ----
try:
    import yfinance as yf
except Exception:
    yf = None
try:
    import feedparser
except Exception:
    feedparser = None
try:
    import plotly.graph_objects as go
except Exception:
    go = None
try:
    from plotly.subplots import make_subplots
except Exception:
    make_subplots = None
try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:                      # tzdata مش موجودة على الخادم
    CAIRO = timezone(timedelta(hours=2))

st.set_page_config(page_title="EGX Advisor v2", layout="wide")
try:
    NOW = datetime.now(CAIRO)
except Exception:
    CAIRO = timezone(timedelta(hours=2))
    NOW = datetime.now(CAIRO)

PORT_FILE, REC_FILE, LEGACY_REC_FILE = "portfolio.json", "recs_history.json", "recs.json"
MIN_LIQ_EGP = 1_000_000          # الحد الأدنى لقيمة التداول اليومية بالجنيه (السعر × الحجم)


# ---------------- الحفظ المحلي ----------------
def load_json(p):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return []
def save_json(p, data):
    try:
        with open(p, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception: pass

def safe_date(s):
    try: return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except Exception: return NOW.date()

def clean_port(data):
    """تنظيف/فحص المحفظة المستوردة. بيرجع None لو الشكل غلط."""
    if not isinstance(data, list): return None
    out = []
    for x in data:
        try:
            out.append(dict(sym=str(x["sym"]).upper().strip(), qty=int(x["qty"]), avg=float(x["avg"]),
                            date=str(safe_date(x.get("date")))))
        except Exception: continue
    return out

def clean_recs(data):
    if not isinstance(data, list): return None
    out = []
    for x in data:
        try:
            out.append(dict(date=str(safe_date(x["date"])), sym=str(x["sym"]).upper().strip(), entry=float(x["entry"]),
                            stop=float(x["stop"]), t1=float(x["t1"]), t2=float(x["t2"]), score=float(x["score"])))
        except Exception: continue
    return out


# ---------------- المزامنة السحابية عبر GitHub (اختيارية) ----------------
def _gh_cfg():
    """بترجع الإعدادات لو GITHUB_TOKEN و GITHUB_REPO موجودين في st.secrets، غير كده None (بدون أي خطأ)."""
    try:
        tok = str(st.secrets.get("GITHUB_TOKEN", "") or "").strip()
        repo = str(st.secrets.get("GITHUB_REPO", "") or "").strip()
        repo = repo.replace("https://github.com/", "").replace("http://github.com/", "").strip("/")
        if repo.endswith(".git"): repo = repo[:-4]
        if not tok or repo.count("/") != 1: return None
        return dict(tok=tok, repo=repo,
                    branch=str(st.secrets.get("GITHUB_BRANCH", "") or "").strip(),
                    folder=str(st.secrets.get("GITHUB_FOLDER", "") or "").strip().strip("/"))
    except Exception:
        return None

def _gh_url(cfg, fname):
    path = f"{cfg['folder']}/{fname}" if cfg["folder"] else fname
    return f"https://api.github.com/repos/{cfg['repo']}/contents/{urllib.parse.quote(path)}"

def _gh_hdr(cfg):
    return {"Authorization": f"Bearer {cfg['tok']}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}

def gh_pull(fname):
    """بترجع (البيانات أو None، sha أو None، رسالة خطأ أو None). الملف غير الموجود مش خطأ."""
    cfg = _gh_cfg()
    if not cfg: return None, None, "off"
    try:
        r = requests.get(_gh_url(cfg, fname), headers=_gh_hdr(cfg),
                         params=({"ref": cfg["branch"]} if cfg["branch"] else None), timeout=10)
        if r.status_code == 404: return None, None, None
        if r.status_code != 200: return None, None, f"HTTP {r.status_code}"
        j = r.json()
        data = json.loads(base64.b64decode(j.get("content", "")).decode("utf-8"))
        return data, j.get("sha"), None
    except Exception as e:
        return None, None, type(e).__name__

def gh_push(fname, data):
    cfg = _gh_cfg()
    if not cfg: return False, "off"
    try:
        for attempt in range(2):
            _, sha, err = gh_pull(fname)
            if err: return False, err
            body = {"message": f"EGX Advisor: update {fname} {NOW:%Y-%m-%d %H:%M}",
                    "content": base64.b64encode(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")).decode("ascii")}
            if sha: body["sha"] = sha
            if cfg["branch"]: body["branch"] = cfg["branch"]
            r = requests.put(_gh_url(cfg, fname), headers=_gh_hdr(cfg), json=body, timeout=15)
            if r.status_code in (200, 201): return True, None
            if r.status_code in (409, 422) and attempt == 0: continue   # تعارض sha: نعيد المحاولة مرة
            return False, f"HTTP {r.status_code}"
        return False, "conflict"
    except Exception as e:
        return False, type(e).__name__

def sync_down():
    """سحب من GitHub: لو الملف السحابي فيه بيانات يعتمد عليه. لو فاضي والمحلي فيه بيانات يرفع المحلي."""
    if not _gh_cfg(): return ""
    bad = []
    for key, fname, cleaner in (("port", PORT_FILE, clean_port), ("recs", REC_FILE, clean_recs)):
        remote, _, err = gh_pull(fname)
        local = st.session_state.get(key, [])
        if err: bad.append(f"{fname}: {err}"); continue
        if isinstance(remote, list) and (remote or not local):
            remote = cleaner(remote) or []
            st.session_state[key] = remote; save_json(fname, remote)
        elif local:
            ok, e = gh_push(fname, local)
            if not ok: bad.append(f"{fname}: {e}")
    if bad: return "⚠️ تعذرت المزامنة (" + " | ".join(bad) + ") - الشغل بالحفظ المحلي"
    return f"☁️ تمت المزامنة {NOW:%H:%M}"

def sync_up():
    if not _gh_cfg(): return ""
    bad = []
    for fname, data in ((PORT_FILE, st.session_state.port), (REC_FILE, st.session_state.recs)):
        ok, e = gh_push(fname, data)
        if not ok: bad.append(f"{fname}: {e}")
    if bad: return "⚠️ تعذر الرفع (" + " | ".join(bad) + ")"
    return f"☁️ تم الرفع {NOW:%H:%M}"

def persist(kind):
    """حفظ محلي دايمًا + رفع لـ GitHub لو مفعّل. بترجع رسالة حالة (فاضية لو GitHub مش مفعّل)."""
    fname, data = (PORT_FILE, st.session_state.port) if kind == "port" else (REC_FILE, st.session_state.recs)
    save_json(fname, data)
    if not _gh_cfg(): return ""
    ok, err = gh_push(fname, data)
    msg = f"☁️ اتحفظ على GitHub {NOW:%H:%M}" if ok else f"⚠️ تعذر الرفع لـ GitHub ({err}) - محفوظ محليًا فقط"
    st.session_state.gh_msg = msg
    return msg

if "port" not in st.session_state:
    st.session_state.port = clean_port(load_json(PORT_FILE)) or []
    _rc = load_json(REC_FILE) if os.path.exists(REC_FILE) else load_json(LEGACY_REC_FILE)
    st.session_state.recs = clean_recs(_rc) or []
    st.session_state.gh_msg = sync_down()

def port_cost():
    t = 0.0
    for x in st.session_state.port:
        try: t += float(x["qty"]) * float(x["avg"])
        except Exception: pass
    return t

def add_to_port(sym, qty, price):
    """إضافة سهم للمحفظة بنفس منطق نموذج الإضافة اليدوي (متوسط التكلفة لو السهم موجود) + حفظ."""
    ex = next((x for x in st.session_state.port if x["sym"] == sym), None)
    if ex:
        tot = ex["qty"] + int(qty); ex["avg"] = round((ex["avg"] * ex["qty"] + price * int(qty)) / tot, 4)
        ex["qty"] = tot; ex["date"] = str(NOW.date())
    else:
        st.session_state.port.append(dict(sym=sym, qty=int(qty), avg=float(price), date=str(NOW.date())))
    return persist("port")

def next_td(d, n):
    """بعد n يوم تداول (الجمعة والسبت إجازة). الإجازات الرسمية غير محسوبة."""
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() not in (4, 5): n -= 1
    return d

def _flat(h):
    if h is None or len(h) == 0: return pd.DataFrame()
    if isinstance(h.columns, pd.MultiIndex): h.columns = h.columns.get_level_values(0)
    return h


# ---------------- فلتر الشريعة (تقريبي) ----------------
def _norm(s):
    return (str(s).lower().replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
            .replace("ى", "ي").replace("ة", "ه"))
SHARIA_KW = ("بنك|مصرف|تمويل|تأمين|قابضة مالية|المالية القابضة|للاستثمارات المالية|الأوراق المالية|الخدمات المالية|"
             "الاستشارات المالية|المجموعة المالية|سمسرة|وساطة|كابيتال|فاينانس|مدفوعات|المدفوعات|تأجير|التأجير|ليزينج|"
             "التخصيم|هيرميس|بلتون|فوري|راية القابضة|كاتليست|كاتاليست|"
             "bank|insurance|finance|financial|capital|leasing|securities|brokerage|payment|hermes|beltone|fawry|"
             "e-finance|raya holding|catalyst")
SHARIA_PAT = _norm(SHARIA_KW)
# هيرميس، بلتون، سي آي كابيتال، فوري، إي فاينانس، راية القابضة، كاتليست، كونتاكت، القلعة
SHARIA_TICKERS = {"HRHO", "BTFH", "CICH", "FWRY", "EFIH", "RAYA", "CPME", "CNFN", "CCAP"}

def sharia_mask(df):
    by_name = df["name"].fillna("").map(_norm).str.contains(SHARIA_PAT, regex=True)
    by_sym = df["sym"].astype(str).str.upper().str.replace(".CA", "", regex=False).isin(SHARIA_TICKERS)
    return by_name | by_sym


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
sharia = sb.checkbox("استبعاد البنوك والتمويل والخدمات المالية (تقريبي، مش فتوى)", False,
                     help="يستبعد: البنوك، التأمين، التمويل، الخدمات المالية غير المصرفية والوساطة، الدفع الإلكتروني، "
                          "التأجير التمويلي (هيرميس، بلتون، سي آي كابيتال، فوري، إي فاينانس، راية القابضة، كاتليست...). "
                          "مبني على الاسم والرمز فقط، ولا يفحص نسب الديون والفوائد.")

invested = port_cost()                         # إجمالي تكلفة الأسهم المفتوحة
free_cash = max(cash - invested, 0.0)          # الكاش الحر المتاح
sb.metric("الكاش الحر المتاح", f"{free_cash:,.0f} ج")
sb.caption(f"إجمالي تكلفة الأسهم المفتوحة: {invested:,.0f} ج من رأس مال {cash:,.0f} ج")
if invested > cash: sb.warning("تكلفة المحفظة أكبر من رأس المال المدخل: الكاش الحر صفر ولن تُقترح صفقات جديدة.")

sb.markdown("---")
sb.subheader("المزامنة السحابية (GitHub)")
if _gh_cfg():
    sb.caption(st.session_state.get("gh_msg") or "مفعّلة")
    _b1, _b2 = sb.columns(2)
    if _b1.button("سحب"):
        st.session_state.gh_msg = sync_down(); st.rerun()
    if _b2.button("رفع"):
        st.session_state.gh_msg = sync_up(); st.rerun()
else:
    sb.caption("غير مفعّلة (اختياري). الحفظ المحلي والتصدير/الاستيراد اليدوي شغالين. "
               "للتفعيل أضف GITHUB_TOKEN و GITHUB_REPO (مثال: user/repo) في st.secrets، "
               "واختياريًا GITHUB_BRANCH و GITHUB_FOLDER.")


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
    # السيولة بقيمة التداول (السعر × الحجم >= 1 مليون جنيه) بتتفلتر بعد الجلب في enrich/liq_ok
    pl = {"filter": [{"left": "exchange", "operation": "equal", "right": "EGX"},
                     {"left": "is_primary", "operation": "equal", "right": True},
                     {"left": "volume", "operation": "greater", "right": 0}],
          "options": {"lang": "ar"}, "columns": cols,
          "sort": {"sortBy": "volume", "sortOrder": "desc"}, "range": [0, 400]}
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
    if d.empty: return d
    d["sector"] = d.sector.fillna("أخرى")
    d["turnover"] = d.price * d.volume / 1e6
    d["liq_ok"] = (d.price * d.volume) >= MIN_LIQ_EGP          # فلتر السيولة بالجنيه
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
        if feedparser is None: return "غير معروف", ""
        q = urllib.parse.quote(f"{str(company).split('-')[0].strip()} البورصة المصرية")
        f = feedparser.parse(f"https://news.google.com/rss/search?q={q}&hl=ar&gl=EG&ceid=EG:ar")
        if not f.entries: return "غير معروف", ""
        pos = ["أرباح", "نمو", "توزيع", "كوبون", "ارتفاع", "استحواذ", "توسع", "إيرادات", "تعاقد", "موافقة"]
        neg = ["خسائر", "تراجع", "هبوط", "شطب", "إيقاف", "مديونية", "غرامة", "انخفاض", "أزمة", "تحقيق", "عجز"]
        s = sum(sum(w in e.title for w in pos) - sum(w in e.title for w in neg) for e in f.entries[:4])
        return ("إيجابي" if s > 0 else "سلبي" if s < 0 else "محايد"), f.entries[0].title[:70]
    except Exception:
        return "غير معروف", ""

COUPON_PHRASES = tuple(_norm(x) for x in (
    "نهاية حق كوبون", "نهاية حق الكوبون", "آخر يوم لاستحقاق", "آخر يوم لحق", "حق الكوبون",
    "استحقاق الكوبون", "أحقية الكوبون", "ex-dividend", "ex dividend"))

@st.cache_data(ttl=900, show_spinner=False)
def coupon_alert(company):
    """هل في أخبار آخر يومين نهاية حق كوبون؟ بترجع (True/False/None لو تعذر الفحص، عنوان الخبر)."""
    try:
        if feedparser is None: return None, ""
        q = urllib.parse.quote(f"{str(company).split('-')[0].strip()} كوبون البورصة المصرية")
        fd = feedparser.parse(f"https://news.google.com/rss/search?q={q}&hl=ar&gl=EG&ceid=EG:ar")
        for e in fd.entries[:10]:
            pp = getattr(e, "published_parsed", None)
            if not pp: continue
            d = datetime(*pp[:6], tzinfo=timezone.utc).astimezone(CAIRO).date()
            if (NOW.date() - d).days > 2: continue
            t = _norm(e.title)
            if any(k in t for k in COUPON_PHRASES) or (
                    any(w in t for w in ("كوبون", "توزيع")) and any(w in t for w in ("استحقاق", "احقيه", "اخر يوم", "نهايه"))):
                return True, e.title[:90]
        return False, ""
    except Exception:
        return None, ""

@st.cache_data(ttl=600)
def index_trend():
    try:
        if yf is None: return None
        h = _flat(yf.download("^CASE30", period="6mo", interval="1d", progress=False, auto_adjust=True))
        c = h["Close"].dropna()
        return float(c.iloc[-1]), float(c.rolling(50).mean().iloc[-1])
    except Exception:
        return None

@st.cache_data(ttl=900, show_spinner=False)
def fetch_hist(sym):
    """شارت يومي لآخر 6 شهور من Yahoo (رمز .CA). بيرجع None لو تعذر."""
    try:
        if yf is None: return None
        h = _flat(yf.download(f"{sym}.CA", period="6mo", interval="1d", progress=False, auto_adjust=True))
        if h.empty: return None
        h = h.dropna(subset=["Open", "High", "Low", "Close"])
        h.index = pd.to_datetime(h.index).tz_localize(None)
        return h[["Open", "High", "Low", "Close"]] if not h.empty else None
    except Exception:
        return None

def demo_hist(sym, price):
    r = np.random.default_rng(zlib.crc32(sym.encode()) + int(NOW.strftime("%Y%m%d")))
    idx = pd.bdate_range(end=pd.Timestamp(NOW.date()), periods=125, freq="C", weekmask="Sun Mon Tue Wed Thu")
    n = len(idx)
    walk = np.cumsum(r.normal(0, .018, n)); c = price * np.exp(walk - walk[-1])
    o = np.concatenate([[c[0]], c[:-1]]) * (1 + r.normal(0, .004, n))
    hi = np.maximum(o, c) * (1 + np.abs(r.normal(0, .007, n)))
    lo = np.minimum(o, c) * (1 - np.abs(r.normal(0, .007, n)))
    return pd.DataFrame({"Open": o, "High": hi, "Low": lo, "Close": c}, index=idx)

@st.cache_data(ttl=3600, show_spinner=False)
def fetch_full(sym):
    """أقصى تاريخ يومي متاح (OHLCV) من Yahoo لرمز .CA. بيرجع None لو تعذر."""
    try:
        if yf is None: return None
        h = _flat(yf.download(f"{sym}.CA", period="max", interval="1d", progress=False, auto_adjust=True))
        if h.empty: return None
        h = h.dropna(subset=["Open", "High", "Low", "Close"]).copy()
        if "Volume" not in h: h["Volume"] = 0
        h.index = pd.to_datetime(h.index).tz_localize(None)
        h = h[~h.index.duplicated(keep="last")].sort_index()
        return h[["Open", "High", "Low", "Close", "Volume"]] if not h.empty else None
    except Exception:
        return None

def demo_full(sym, price, n=1500):
    """تاريخ تجريبي طويل (حوالي 6 سنين) مع حجم تداول، للوضع التجريبي فقط."""
    r = np.random.default_rng(zlib.crc32(sym.encode()) + 7)
    idx = pd.bdate_range(end=pd.Timestamp(NOW.date()), periods=n, freq="C", weekmask="Sun Mon Tue Wed Thu")
    n = len(idx)
    walk = np.cumsum(r.normal(0.0004, .017, n)); c = price * np.exp(walk - walk[-1])
    o = np.concatenate([[c[0]], c[:-1]]) * (1 + r.normal(0, .004, n))
    hi = np.maximum(o, c) * (1 + np.abs(r.normal(0, .007, n)))
    lo = np.minimum(o, c) * (1 - np.abs(r.normal(0, .007, n)))
    v = r.integers(2e5, 5e6, n).astype(float)
    return pd.DataFrame({"Open": o, "High": hi, "Low": lo, "Close": c, "Volume": v}, index=idx)

def long_trend(h):
    """الاتجاه العام طويل الأجل: صاعد / هابط / عرضي (من SMA50 و SMA200 والسعر، أو التغير الكلي لو التاريخ قصير)."""
    c = h["Close"]; last = float(c.iloc[-1])
    s50, s200 = h["SMA50"].iloc[-1], h["SMA200"].iloc[-1]
    if pd.notna(s200) and pd.notna(s50):
        prev = h["SMA200"].dropna()
        slope = (float(prev.iloc[-1]) / float(prev.iloc[-21]) - 1) * 100 if len(prev) > 21 else 0.0
        if last > s200 and s50 > s200 and slope > 0: return "صاعد"
        if last < s200 and s50 < s200 and slope < 0: return "هابط"
        return "عرضي"
    chg = (last / float(c.iloc[0]) - 1) * 100
    if pd.notna(s50):
        if last > s50 and chg > 10: return "صاعد"
        if last < s50 and chg < -10: return "هابط"
    return "عرضي"

def eval_rec(r, cp):
    """نتيجة التوصية فعليًا: دخول بفتح اليوم التالي، وقف/هدف1 بالـ High/Low خلال 10 جلسات."""
    try:
        if yf is None: return "تعذر", None
        h = _flat(yf.download(f"{r['sym']}.CA", start=r["date"], progress=False, auto_adjust=True))
        if h.empty: return "لسه", None
        h.index = pd.to_datetime(h.index).tz_localize(None)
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
base_df = enrich(raw)
if base_df.empty:
    st.error("لا توجد بيانات صالحة من المصدر الآن. جرّب التحديث بعد قليل."); st.stop()
mkt_all = score_pre(base_df)                       # كل الأسهم (للمحفظة والشارت)
mkt = mkt_all[mkt_all.liq_ok].copy()               # الأسهم اللي قيمة تداولها >= 1 مليون جنيه (للإشارات)
scan = mkt.copy()
if sharia and not scan.empty:
    scan = scan[~sharia_mask(scan)]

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
free_after = free_cash
if not f.empty:
    nn = [news(n) for n in f["name"]]
    f["news"], f["headline"] = [x[0] for x in nn], [x[1] for x in nn]
    f["s_news"] = f.news.map({"إيجابي": 15, "محايد": 8, "غير معروف": 7, "سلبي": 0})
    f["total"] = (f.pre + f.s_news).round(0)
    f = f[f.news != "سلبي"].sort_values("total", ascending=False).head(5).copy()
if not f.empty:
    risk_budget = cash * risk_pct / 100 * size_mult
    c1 = cost_pct / 100
    held_cost = {}
    for x in st.session_state.port:
        try: held_cost[x["sym"]] = held_cost.get(x["sym"], 0.0) + float(x["qty"]) * float(x["avg"])
        except Exception: pass
    f["lps"] = (f.price - f.stop) + f.price * c1 * 2
    remaining = free_cash                          # الكاش الحر يتوزع بالترتيب على التوصيات
    qs, notes = [], []
    for _, r_ in f.iterrows():
        q_risk = risk_budget / r_.lps if r_.lps > 0 else 0.0
        q_cap = max(cash * .2 - held_cost.get(r_.sym, 0.0), 0.0) / r_.price      # حد 20% للسهم الواحد
        q_cash = max(remaining, 0.0) / (r_.price * (1 + c1))                      # الكاش الحر شامل عمولة الشراء
        lim = min(q_risk, q_cap, q_cash)
        q = int(max(lim, 0))
        remaining -= q * r_.price * (1 + c1)
        if q == 0:
            nt = ("لا يكفي الكاش الحر لشراء سهم" if q_cash < 1 else
                  "تجاوز حد 20% للسهم الواحد" if q_cap < 1 else "حجم المخاطرة المسموح أقل من سهم واحد")
        elif lim == q_cash and q_cash < min(q_risk, q_cap): nt = "الكمية محدودة بالكاش الحر المتاح"
        elif lim == q_cap and q_cap < q_risk: nt = "الكمية محدودة بحد 20% للسهم"
        else: nt = ""
        qs.append(q); notes.append(nt)
    f["qty"], f["note"] = qs, notes
    f["cost"] = (f.qty * f.price).round(0)
    f["max_loss"] = (f.qty * f.lps).round(0)
    free_after = max(remaining, 0.0)
early = scan[(scan.turnover >= 2.5) & (scan.volx >= 1.3) & scan.chg.between(-.5, 1.8) & (scan.cstr >= .6) &
             scan.RSI.between(40, 62) & (scan.pre >= 50)].sort_values("volx", ascending=False).head(5)
caution = mkt[(mkt.RSI > 75) | (mkt.p1m > 30) | (mkt.de > 3) | ((mkt.eps <= 0) & (mkt.volx > 2))].head(5)
sells = mkt[((mkt.volx >= 1.5) & (mkt.cstr <= .35) & (mkt.macd < mkt.macds)) | (mkt.RSI > 78)].head(5)

entry_day = next_td(NOW.date(), 1)

# ---------------- رسالة المستشار المالي (فوق التبويبات) ----------------
adv_sells, adv_holds, adv_miss = [], [], []
for _it in st.session_state.port:                     # نفس معادلات تاب المحفظة بالظبط
    _m = mkt_all[mkt_all.sym == _it["sym"]]
    if _m.empty: adv_miss.append(_it["sym"]); continue
    _r = _m.iloc[0]; _px, _avg, _q = float(_r.price), float(_it["avg"]), int(_it["qty"])
    _stop = round(_avg - 1.5 * _r.atr, 2); _tgt = round(_avg + 2.5 * _r.atr, 2)
    _net = _px * _q * (1 - cost_pct / 100) - _avg * _q * (1 + cost_pct / 100)
    _info = dict(sym=_it["sym"], px=_px, stop=_stop, tgt=_tgt, net=_net, elig=next_td(safe_date(_it["date"]), 2),
                 prog=((_px - _avg) / (_tgt - _avg) * 100) if _tgt > _avg else 0.0)
    if _px <= _stop: _info["why"] = "stop"; adv_sells.append(_info)
    elif _px >= _tgt or _r.RSI >= 73: _info["why"] = "target" if _px >= _tgt else "hot"; adv_sells.append(_info)
    else: adv_holds.append(_info)

adv_pick, adv_skipped, adv_unchecked, adv_q = None, [], False, 0
if not f.empty:
    _held_syms = {x["sym"] for x in st.session_state.port}
    for _, _cand in f.iterrows():                      # f مرتبة بالتقييم الكلي من الأعلى
        if _cand.sym in _held_syms: continue
        _qr = (cash * risk_pct / 100 * size_mult) / _cand.lps if _cand.lps > 0 else 0.0
        _qc = max(cash * .2 - held_cost.get(_cand.sym, 0.0), 0.0) / _cand.price
        _qk = free_cash / (_cand.price * (1 + cost_pct / 100))
        _qq = int(max(min(_qr, _qc, _qk), 0))
        if _qq < 1: continue
        _flag, _hl = coupon_alert(_cand["name"])
        if _flag: adv_skipped.append((_cand.sym, _cand["name"])); continue
        if _flag is None: adv_unchecked = True
        adv_pick, adv_q = _cand, _qq
        break

with st.container(border=True):
    st.subheader("🎙️ رسالة مستشارك المالي لك الآن")
    _flash = st.session_state.pop("adv_msg", None)
    if _flash:
        st.success(_flash)

    st.markdown("**أولاً: بخصوص الأسهم التي تملكها حالياً**")
    if not st.session_state.port:
        st.write("ليس عندك أسهم مفتوحة حالياً، فلا يوجد ما تبيعه الآن.")
    elif adv_sells:
        for _s in adv_sells:
            if _s["why"] == "stop":
                _why = f"السعر نزل وكسر خط الأمان ({_s['stop']} جنيه)، والأفضل تخرج بخسارة صغيرة قبل ما تكبر"
            elif _s["why"] == "target":
                _why = f"السهم وصل للهدف ({_s['tgt']} جنيه)، والأفضل تأمّن مكسبك ولا تطمع"
            else:
                _why = "السهم ارتفع كتير وبقى متشبع شراء وممكن يتراجع، والأفضل تأمّن مكسبك"
            _t2 = (f" (أقرب بيع عادي T+2 يوم {_s['elig']:%d-%m}، ولو شركتك لا توفر بيع أسرع استنى لهذا اليوم)"
                   if _s["elig"] > NOW.date() else "")
            st.error(f"تحرك فوراً: بع سهم ({_s['sym']}) الآن عند سعر ({_s['px']:.2f}) جنيه لأن {_why}. "
                     f"النتيجة الصافية تقريباً {_s['net']:+,.0f} جنيه.{_t2}")
        if adv_holds: st.caption("باقي أسهمك آمنة حالياً: احتفظ بها.")
    elif adv_holds:
        _best = max(adv_holds, key=lambda z: z["prog"])
        if _best["prog"] > 0:
            st.success(f"اطمئن: احتفظ بأسهمك الحالية، أقواها سهم ({_best['sym']}) وفي طريقه للهدف "
                       f"({_best['tgt']} جنيه)، قطع حوالي {_best['prog']:.0f}% من الطريق.")
        else:
            st.success(f"اطمئن: احتفظ بأسهمك الحالية، كلها فوق خط الأمان. أقواها سهم ({_best['sym']}) وهدفه ({_best['tgt']} جنيه).")
    else:
        st.info("لا توجد بيانات سوق حالية لأسهم محفظتك، راجعها من تاب المحفظة.")
    if adv_miss: st.caption("أسهم بدون بيانات سوق الآن: " + "، ".join(adv_miss))

    st.markdown("**ثانياً: أفضل فرصة شراء جديدة لك الآن**")
    if adv_pick is None:
        if f.empty:
            st.info("لا توجد فرصة تستوفي شروط الأمان اليوم. نصيحتي: احتفظ بالكاش وانتظر، الصبر أحسن من صفقة ضعيفة.")
        else:
            st.info("لا توجد فرصة مناسبة لك الآن: إما الكاش الحر لا يكفي، أو الأسهم المرشحة عندك بالفعل، أو عليها كوبون قريب.")
    else:
        _ca, _cb = st.columns([3, 1])
        with _ca:
            st.success(f"أنصحك بشراء {adv_q} سهم من شركة ({adv_pick['name']} - {adv_pick.sym}) بسعر لا يزيد عن "
                       f"({adv_pick.price * 1.02:.2f}) جنيه. هدفك الأول للبيع هو ({adv_pick.t1}) جنيه، "
                       f"وخط الأمان (وقف الخسارة) هو ({adv_pick.stop}) جنيه.")
            st.caption(f"اخترته لأنه الأعلى تقييماً ({adv_pick.total:.0f}/100) بين الفرص الآمنة. التكلفة التقريبية "
                       f"{adv_q * adv_pick.price:,.0f} ج، وأقصى خسارة متوقعة {adv_q * adv_pick.lps:,.0f} ج شاملة التكاليف.")
        with _cb:
            st.markdown("**ثالثاً: تنفيذ فوري**")
            if st.button("اشتريت السهم ده ✅", key=f"adv_buy_{adv_pick.sym}", type="primary"):
                _pm = add_to_port(adv_pick.sym, adv_q, float(adv_pick.price))
                st.session_state.adv_msg = (f"تمت إضافة {adv_q} سهم من {adv_pick.sym} إلى محفظتك بسعر دخول "
                                            f"{float(adv_pick.price):.2f} جنيه. " + (_pm or ""))
                st.rerun()
            st.caption("يضيف السهم لمحفظتك بالكمية وسعر الدخول المقترحين.")
    for _sy, _nm in adv_skipped:
        st.caption(f"تم استبعاد {_sy} ({_nm}) لأن في أخباره آخر يومين نهاية حق كوبون، وممكن يهبط السعر عند الفتح.")
    if adv_pick is not None and adv_unchecked:
        st.caption("تعذر فحص أخبار الكوبون (مكتبة feedparser غير متاحة)، راجع إفصاحات الشركة قبل الشراء.")
    st.caption("رأي استرشادي مبني على قواعد النظام وليس نصيحة مالية. القرار والتنفيذ ليك.")
t_tab, p_tab, c_tab, y_tab, h_tab, n_tab = st.tabs(["التوصيات", "محفظتي", "الشارت",
                                                    "تحليل السهم عبر السنين (TradingView Style)", "سجل الأداء", "حدود النظام"])

with t_tab:
    st.subheader("أفضل 5 للشراء")
    st.caption(f"الكاش الحر المتاح للصفقات الجديدة: {free_cash:,.0f} ج (رأس المال {cash:,.0f} - تكلفة الأسهم المفتوحة {invested:,.0f})")
    if f.empty:
        st.success("لا توجد فرصة تستوفي الشروط الآن. الأفضل: الاحتفاظ بالكاش والانتظار.")
    else:
        for _, r in f.iterrows():
            with st.container(border=True):
                st.markdown(f"**{r.sym}** - {r['name']} | التقييم **{r.total:.0f}/100**")
                st.write(f"مالي {r.s_fin:.0f}/30 | فني {r.s_tech:.0f}/25 | سيولة {r.s_liq:.0f}/20 | أخبار {r.s_news:.0f}/15 | مخاطر {r.s_risk:.0f}/10")
                k1, k2, k3, k4 = st.columns(4)
                with k1:
                    st.markdown("**💰 سعر الشراء والحد الأقصى**")
                    st.write(f"سعر الإشارة: {r.price:.2f} ج")
                    st.write(f"الحد الأقصى للدخول: {r.price*1.02:.2f} ج")
                    st.caption(f"الدخول الفعلي بفتح {entry_day:%d-%m}، لا تدخل لو فتح أعلى من هذا الحد.")
                with k2:
                    st.markdown("**📦 الكمية الآمنة والتكلفة**")
                    st.write(f"الكمية: {r.qty} سهم")
                    st.write(f"التكلفة: {r.cost:,.0f} ج")
                with k3:
                    st.markdown("**🎯 الهدف الأول والثاني (المكسب)**")
                    st.write(f"الهدف الأول: {r.t1} ج (+{(r.t1 / r.price - 1) * 100:.1f}%)")
                    st.write(f"الهدف الثاني: {r.t2} ج (+{(r.t2 / r.price - 1) * 100:.1f}%)")
                    st.caption(f"عائد/مخاطرة صافي {r.rr}")
                with k4:
                    st.markdown("**🛡️ وقف الخسارة (خط الأمان)**")
                    st.write(f"الوقف: {r.stop} ج")
                    st.write(f"أقصى خسارة متوقعة: {r.max_loss:,.0f} ج")
                    st.caption("شاملة التكاليف")
                st.caption(f"أقرب بيع عادي (T+2): {next_td(entry_day, 2):%d-%m}")
                if r.note: st.caption(f"تنبيه الحجم: {r.note}")
                st.caption(f"خبر: {r.news} {('- ' + r.headline) if r.headline else ''}")
        st.caption(f"الكاش الحر المتبقي لو نفّذت الكميات المقترحة: {free_after:,.0f} ج")
        if st.button("تثبيت التوصيات في السجل"):
            ex = {(x["date"], x["sym"]) for x in st.session_state.recs}
            for _, r in f.iterrows():
                if (f"{NOW:%Y-%m-%d}", r.sym) not in ex:
                    st.session_state.recs.append(dict(date=f"{NOW:%Y-%m-%d}", sym=r.sym, entry=float(r.price),
                        stop=float(r.stop), t1=float(r.t1), t2=float(r.t2), score=float(r.total)))
            _m = persist("recs"); st.success("اتثبتت " + _m)
    c1_, c2_ = st.columns(2)
    cols = {"sym": "الرمز", "price": "السعر", "volx": "مضاعف السيولة", "RSI": "RSI", "pre": "التقييم (بدون أخبار /85)"}
    with c1_:
        st.subheader("فرص لسه ماتحركتش (تجميع محتمل)")
        if not early.empty:
            st.dataframe(early[list(cols)].rename(columns=cols).round(1), hide_index=True)
        else:
            st.write("لا يوجد")
        st.subheader("احذر منها")
        if not caution.empty:
            st.dataframe(caution[list(cols)].rename(columns=cols).round(1), hide_index=True)
        else:
            st.write("لا يوجد")
    with c2_:
        st.subheader("إشارات بيع / تصريف")
        if not sells.empty:
            st.dataframe(sells[list(cols)].rename(columns=cols).round(1), hide_index=True)
        else:
            st.write("لا يوجد")
        st.subheader("النصايح الذهبية اليوم")
        tips = [f"أقصى خسارة في الصفقة الواحدة: {cash*risk_pct/100*size_mult:,.0f} ج. لو وصل الوقف اخرج بدون تردد.",
                "لا تدخل لو السهم فتح بفجوة أعلى من سعر الإشارة، ولا تطارد سهم طلع كتير.",
                "لا تستثمر أكتر من 80% من رأس مالك، ولا أكتر من 20% في سهم واحد.",
                f"الكاش الحر الفعلي {free_cash:,.0f} ج: الكميات المقترحة محسوبة منه مش من رأس المال الكلي."]
        if invested > cash * .8: tips.append("تحذير: الأسهم المفتوحة تجاوزت 80% من رأس المال. الأفضل عدم زيادة المخاطرة.")
        if size_mult < 1: tips.append("السوق ضعيف: الأحجام متخفضة للنص. الصبر أحسن.")
        if f.empty: tips.insert(0, "مفيش فرصة نظيفة اليوم: الكاش مركز.")
        for t in tips: st.write("• " + t)

    # ------------- بناء خطة واستراتيجية الاستثمار اليومية -------------
    st.markdown("---")
    st.subheader("بناء خطة واستراتيجية الاستثمار اليومية")
    st.caption(f"مبنية على الكاش الحر ({free_cash:,.0f} ج) وأسلوب التداول المختار ({mode}) وأفضل 3 أسهم اليوم.")
    if f.empty:
        st.info("لا توجد فرصة تستوفي الشروط اليوم، فلا توجد خطة شراء. الأفضل الاحتفاظ بالكاش والانتظار.")
    else:
        plan = f[f.qty > 0].head(3)
        if plan.empty:
            st.warning("الكاش الحر أو حدود المخاطرة لا تسمح بشراء سهم واحد من التوصيات الحالية. زد رأس المال أو قلل الأسهم المفتوحة.")
        else:
            plan_cash_left = free_cash - float((plan.qty * plan.price * (1 + cost_pct / 100)).sum())
            for k_, (_, p_) in enumerate(plan.iterrows(), 1):
                q_p = int(p_.qty); amt = q_p * float(p_.price); half = q_p // 2; rest = q_p - half
                with st.container(border=True):
                    st.markdown(f"### الخطة {k_}: {p_.sym} - {p_['name']}")
                    st.markdown(f"**اليوم يمكنك استثمار مبلغ ({amt:,.0f} جنيه) لشراء ({q_p} سهم) في شركة ({p_['name']})**")
                    st.markdown("**خطة التنفيذ خطوة بخطوة:**")
                    st.write(f"1) الشراء: ادخل بفتح جلسة {entry_day:%d-%m} بسعر قريب من {p_.price:.2f} جنيه، "
                             f"ولا تشتري لو فتح السهم أعلى من {p_.price*1.02:.2f} جنيه.")
                    st.write(f"2) وقف الخسارة المبدئي: {p_.stop} جنيه. لو كسره السهم اخرج من كامل الكمية بدون تردد "
                             f"(أقصى خسارة متوقعة {p_.max_loss:,.0f} جنيه شاملة التكاليف).")
                    if half >= 1:
                        gain1 = half * (float(p_.t1) - float(p_.price))
                        st.write(f"3) الهدف الأول {p_.t1} جنيه: بع نصف الكمية ({half} سهم) لتأمين ربح تقريبي {gain1:,.0f} جنيه قبل التكاليف.")
                        st.write(f"4) بعد تحقق الهدف الأول: ارفع وقف الخسارة إلى سعر الدخول ({p_.price:.2f} جنيه) "
                                 f"لحماية رأس المال، فلا تتحول الصفقة الرابحة إلى خسارة.")
                        st.write(f"5) الهدف الثاني {p_.t2} جنيه: بع الباقي ({rest} سهم). لو رجع السعر إلى وقفك المرفوع قبل الهدف الثاني اخرج بالباقي بدون خسارة تقريبًا.")
                    else:
                        st.write(f"3) الكمية سهم واحد فلا يمكن تقسيمها: بعه كله عند الهدف الأول {p_.t1} جنيه، "
                                 f"أو عند الهدف الثاني {p_.t2} جنيه لو تريد المخاطرة بأرباح أكبر.")
                    st.caption(f"أقرب بيع عادي (T+2): {next_td(entry_day, 2):%d-%m} | التقييم {p_.total:.0f}/100")
            st.caption(f"إجمالي الاستثمار في الخطط أعلاه: {float((plan.qty * plan.price).sum()):,.0f} ج | "
                       f"الكاش الحر المتبقي بعد تنفيذها: {max(plan_cash_left, 0):,.0f} ج")
            st.caption("الخطة استرشادية مبنية على قواعد النظام (ATR والسيولة) وليست نصيحة مالية. القرار والتنفيذ ليك.")

with p_tab:
    m1, m2, m3 = st.columns(3)
    m1.metric("رأس المال", f"{cash:,.0f} ج"); m2.metric("المستثمر (تكلفة)", f"{invested:,.0f} ج")
    m3.metric("الكاش الحر", f"{free_cash:,.0f} ج")
    with st.form("add", clear_on_submit=True):
        a, b, c, d_ = st.columns(4)
        s_ = a.text_input("الرمز").upper().strip(); pr = b.number_input("سعر الشراء", 0.01, value=10.0, step=.1)
        q_ = c.number_input("الكمية", 1, value=100, step=10); dt = d_.date_input("تاريخ الشراء", NOW.date())
        if st.form_submit_button("إضافة") and s_:
            ex = next((x for x in st.session_state.port if x["sym"] == s_), None)
            if ex:   # متوسط التكلفة
                tot = ex["qty"] + q_; ex["avg"] = round((ex["avg"] * ex["qty"] + pr * q_) / tot, 4)
                ex["qty"] = tot; ex["date"] = str(dt)
            else: st.session_state.port.append(dict(sym=s_, qty=int(q_), avg=float(pr), date=str(dt)))
            persist("port"); st.rerun()
    rows, alerts, missing = [], [], []
    for it in st.session_state.port:
        m = mkt_all[mkt_all.sym == it["sym"]]
        if m.empty: missing.append(it["sym"]); continue
        r = m.iloc[0]; px, avg, q_ = r.price, it["avg"], it["qty"]
        stop = round(avg - 1.5 * r.atr, 2); tgt = round(avg + 2.5 * r.atr, 2)
        net = px * q_ * (1 - cost_pct / 100) - avg * q_ * (1 + cost_pct / 100)
        elig = next_td(safe_date(it["date"]), 2)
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
    if missing: st.caption("أسهم في محفظتك بدون بيانات سوق حاليًا (تتحسب في الكاش المستثمر): " + "، ".join(missing))
    st.download_button("تنزيل المحفظة (احفظها، التخزين المؤقت ممكن يضيع)", json.dumps(st.session_state.port, ensure_ascii=False),
                       "portfolio.json")
    up_ = st.file_uploader("استرجاع محفظة", type="json")
    if up_ and st.button("تأكيد الاسترجاع"):
        try: new_port = clean_port(json.load(up_))
        except Exception: new_port = None
        if new_port is None: st.error("الملف غير صالح: لازم يكون ملف محفظة بصيغة JSON.")
        else:
            st.session_state.port = new_port; persist("port"); st.rerun()
    if st.button("مسح المحفظة"):
        st.session_state.port = []; persist("port"); st.rerun()

with c_tab:
    if go is None:
        st.warning("مكتبة plotly غير مثبتة. أضف plotly في requirements.txt ثم أعد التشغيل.")
    else:
        held = [x["sym"] for x in st.session_state.port]
        opts = list(dict.fromkeys(list(f.sym) + held + sorted(mkt_all.sym.dropna().astype(str).unique())))
        nm = dict(zip(mkt_all.sym, mkt_all["name"]))
        sel = st.selectbox("اختر السهم (التوصيات ثم المحفظة ثم السوق)", opts,
                           format_func=lambda s: f"{s} - {nm.get(s, '')}" if nm.get(s) else s)
        show = st.checkbox("عرض الشارت (آخر 6 شهور)", value=False)
        if show and sel:
            row = mkt_all[mkt_all.sym == sel]
            lv = []
            if not row.empty:
                r_ = row.iloc[0]
                lv = [("سعر الدخول المقترح", float(r_.price), "#1f77b4", "solid"),
                      ("الهدف الأول", float(r_.t1), "#2ca02c", "dash"),
                      ("الهدف الثاني", float(r_.t2), "#0b6e0b", "dash"),
                      ("وقف الخسارة", float(r_.stop), "#d62728", "solid")]
            h = demo_hist(sel, float(row.iloc[0].price)) if (demo and not row.empty) else fetch_hist(sel)
            if h is None or h.empty:
                st.warning("تعذر تحميل بيانات الشارت لهذا السهم من Yahoo (ممكن الرمز مختلف أو الخدمة مشغولة). جرب لاحقًا.")
            else:
                fig = go.Figure(go.Candlestick(x=h.index, open=h.Open, high=h.High, low=h.Low, close=h.Close,
                                               increasing_line_color="#2ca02c", decreasing_line_color="#d62728"))
                for lab, val, col, dash in lv:
                    fig.add_hline(y=val, line_color=col, line_dash=dash, line_width=1.5,
                                  annotation_text=f"{lab} {val:.2f}", annotation_position="top left")
                avg_ = next((x["avg"] for x in st.session_state.port if x["sym"] == sel), None)
                if avg_:
                    fig.add_hline(y=float(avg_), line_color="#ff7f0e", line_dash="dot", line_width=1.5,
                                  annotation_text=f"متوسط تكلفتي {float(avg_):.2f}", annotation_position="bottom left")
                ys = [float(h.Low.min()), float(h.High.max())] + [v for _, v, _, _ in lv] + ([float(avg_)] if avg_ else [])
                fig.update_yaxes(range=[min(ys) * .97, max(ys) * 1.03])
                fig.update_xaxes(rangebreaks=[dict(bounds=["fri", "sun"])])    # إخفاء الجمعة والسبت
                fig.update_layout(height=540, xaxis_rangeslider_visible=False, showlegend=False,
                                  margin=dict(l=10, r=10, t=30, b=10))
                st.plotly_chart(fig, use_container_width=True)
                if demo: st.caption("شارت تجريبي مولّد عشوائيًا (وضع تجريبي).")
                if sel in set(f.sym): st.caption("هذا السهم ضمن توصيات اليوم، والمستويات هي نفسها اللي في تاب التوصيات.")
                elif lv: st.caption("المستويات استرشادية بنفس قواعد النظام (ATR) وليست توصية شراء لهذا السهم.")
                else: st.caption("لا توجد بيانات سوق حالية لحساب مستويات الدخول والأهداف لهذا السهم.")

with y_tab:
    if go is None or make_subplots is None:
        st.warning("مكتبة plotly غير مثبتة. أضف plotly في requirements.txt ثم أعد التشغيل.")
    else:
        y_held = [x["sym"] for x in st.session_state.port]
        y_opts = list(dict.fromkeys(list(f.sym) + y_held + sorted(mkt_all.sym.dropna().astype(str).unique())))
        y_nm = dict(zip(mkt_all.sym, mkt_all["name"]))
        ya, yb, yc = st.columns([3, 2, 2])
        y_sel = ya.selectbox("اختر السهم", y_opts, key="y_sel",
                             format_func=lambda s: f"{s} - {y_nm.get(s, '')}" if y_nm.get(s) else s)
        y_tf = yb.selectbox("الإطار الزمني", ["سنة", "3 سنوات", "5 سنوات", "أقصى مدة متاحة (max)"], key="y_tf")
        y_kind = yc.radio("نوع الشارت", ["شموع يابانية", "خط السعر"], horizontal=True, key="y_kind")
        if y_sel:
            y_row = mkt_all[mkt_all.sym == y_sel]
            if demo and not y_row.empty:
                yh = demo_full(y_sel, float(y_row.iloc[0].price))
            else:
                with st.spinner("جاري تحميل التاريخ الكامل..."):
                    yh = fetch_full(y_sel)
            if yh is None or yh.empty:
                st.warning("تعذر تحميل البيانات التاريخية لهذا السهم من Yahoo (ممكن الرمز مختلف أو الخدمة مشغولة). جرب لاحقًا.")
            else:
                yh = yh.copy()
                yh["SMA50"] = yh["Close"].rolling(50).mean()
                yh["SMA200"] = yh["Close"].rolling(200).mean()     # بتتحسب على التاريخ الكامل قبل القص
                n_years = {"سنة": 1, "3 سنوات": 3, "5 سنوات": 5}.get(y_tf)
                if n_years:
                    yv = yh[yh.index >= yh.index[-1] - pd.DateOffset(years=n_years)]
                else:
                    yv = yh
                if len(yv) < 2:
                    st.warning("البيانات المتاحة قليلة جدًا لهذا الإطار الزمني.")
                else:
                    fig_y = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.03,
                                          row_heights=[0.75, 0.25])
                    if y_kind == "شموع يابانية":
                        fig_y.add_trace(go.Candlestick(x=yv.index, open=yv.Open, high=yv.High, low=yv.Low, close=yv.Close,
                                                       increasing_line_color="#2ca02c", decreasing_line_color="#d62728",
                                                       name="السعر"), row=1, col=1)
                    else:
                        fig_y.add_trace(go.Scatter(x=yv.index, y=yv.Close, mode="lines", line=dict(color="#1f77b4", width=2),
                                                   name="سعر الإغلاق"), row=1, col=1)
                    fig_y.add_trace(go.Scatter(x=yv.index, y=yv.SMA50, mode="lines", line=dict(color="#ff7f0e", width=1.5),
                                               name="SMA 50"), row=1, col=1)
                    fig_y.add_trace(go.Scatter(x=yv.index, y=yv.SMA200, mode="lines", line=dict(color="#9467bd", width=1.5),
                                               name="SMA 200"), row=1, col=1)
                    vcol = np.where(yv.Close >= yv.Open, "#2ca02c", "#d62728")
                    fig_y.add_trace(go.Bar(x=yv.index, y=yv.Volume, marker_color=vcol, name="حجم التداول", opacity=.7),
                                    row=2, col=1)
                    fig_y.update_xaxes(rangebreaks=[dict(bounds=["fri", "sun"])])      # إخفاء الجمعة والسبت
                    fig_y.update_layout(height=640, xaxis_rangeslider_visible=False, xaxis2_rangeslider_visible=False,
                                        hovermode="x unified", legend=dict(orientation="h", y=1.04, x=0),
                                        margin=dict(l=10, r=10, t=30, b=10))
                    fig_y.update_yaxes(title_text="السعر (ج)", row=1, col=1)
                    fig_y.update_yaxes(title_text="الحجم", row=2, col=1)
                    st.plotly_chart(fig_y, use_container_width=True)
                    if demo: st.caption("شارت تجريبي مولّد عشوائيًا (وضع تجريبي).")
                    if len(yh) < 200: st.caption("التاريخ المتاح أقل من 200 جلسة: متوسط SMA 200 غير متاح لهذا السهم.")

                    # ---------- ملخص تاريخ السهم بالأرقام ----------
                    hi_px, hi_dt = float(yv.High.max()), yv.High.idxmax()
                    lo_px, lo_dt = float(yv.Low.min()), yv.Low.idxmin()
                    p_first, p_last = float(yv.Close.iloc[0]), float(yv.Close.iloc[-1])
                    tot_chg = (p_last / p_first - 1) * 100
                    below_top = (p_last / hi_px - 1) * 100
                    above_bot = (p_last / lo_px - 1) * 100
                    trend = long_trend(yh)
                    st.subheader("ملخص تاريخ السهم بالأرقام")
                    st.caption(f"{y_sel} | الفترة: {yv.index[0]:%Y-%m-%d} إلى {yv.index[-1]:%Y-%m-%d} ({len(yv)} جلسة) | الإطار: {y_tf}")
                    s1, s2, s3 = st.columns(3)
                    s1.metric("أعلى سعر وصل له", f"{hi_px:,.2f} ج", f"بتاريخ {hi_dt:%Y-%m-%d}", delta_color="off")
                    s2.metric("أقل سعر وصل له", f"{lo_px:,.2f} ج", f"بتاريخ {lo_dt:%Y-%m-%d}", delta_color="off")
                    s3.metric("نسبة التغير الإجمالية", f"{tot_chg:+.1f}%", f"من {p_first:,.2f} إلى {p_last:,.2f} ج")
                    s4, s5, s6 = st.columns(3)
                    s4.metric("آخر سعر إغلاق", f"{p_last:,.2f} ج")
                    s5.metric("البعد عن القمة", f"{below_top:.1f}%")
                    s6.metric("البعد عن القاع", f"+{above_bot:.1f}%")
                    msg = {"صاعد": "الاتجاه العام طويل الأجل: صاعد (السعر فوق SMA 200 وSMA 50 فوق SMA 200 والمتوسط الطويل في صعود).",
                           "هابط": "الاتجاه العام طويل الأجل: هابط (السعر تحت SMA 200 وSMA 50 تحت SMA 200 والمتوسط الطويل في هبوط).",
                           "عرضي": "الاتجاه العام طويل الأجل: عرضي (لا توجد إشارة واضحة من المتوسطات المتحركة)."}[trend]
                    if trend == "صاعد":
                        st.success(msg)
                    elif trend == "هابط":
                        st.error(msg)
                    else:
                        st.info(msg)
                    st.caption("تحليل تاريخي استرشادي من بيانات Yahoo المجانية (معدّلة للتوزيعات والتجزئة) وليس توصية شراء أو بيع.")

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
            hi = done[done["score"] >= 70]
            if len(hi): st.write(f"التقييم ≥ 70: {len(hi)} صفقة، متوسط {hi['صافي %'].mean():.2f}% (لو مش أحسن من الباقي، يبقى التقييم مش بيفرق)")
        if len(done) < 30: st.warning("أقل من 30 توصية منتهية: النتيجة لسه مش موثوقة.")
    st.download_button("تنزيل سجل التوصيات (recs_history.json)", json.dumps(st.session_state.recs, ensure_ascii=False),
                       "recs_history.json")
    up_r = st.file_uploader("استرجاع سجل التوصيات", type="json", key="up_recs")
    if up_r and st.button("تأكيد استرجاع السجل"):
        try: new_recs = clean_recs(json.load(up_r))
        except Exception: new_recs = None
        if new_recs is None: st.error("الملف غير صالح: لازم يكون ملف سجل توصيات بصيغة JSON.")
        else:
            st.session_state.recs = new_recs; persist("recs"); st.rerun()

with n_tab:
    st.markdown("""
**مش موجود في البيانات المجانية (ومش هنوهمك بيه):**
- تعاملات الأجانب والعرب والمؤسسات والأفراد: مش متاحة. "تجميع مؤسسي" في الكود تقدير من السيولة وقوة الإغلاق فقط.
- إفصاحات البورصة والرقابة المالية: مش مربوطة. الأخبار من عناوين Google News بكلمات مفتاحية، ودقتها محدودة.
- لحظي حقيقي: يحتاج مصدر مدفوع.
- الأساسيات (نمو/ROE) ممكن تبقى ناقصة لبعض الأسهم، وبتتحسب محايدة.
- فلتر الشريعة تقريبي ومبني على اسم الشركة والرمز فقط، ولا يفحص نسب الديون أو الإيرادات المحرمة. مش فتوى.
- السيولة المقبولة: قيمة تداول يومية (السعر × الحجم) لا تقل عن 1,000,000 جنيه.
- المنطقة الزمنية لو tzdata غير متاحة بتتحول لتوقيت ثابت UTC+2 (ممكن يفرق ساعة صيفًا).

**قبل أي فلوس حقيقية:** شغّل `egx_backtest.py`، وسجّل توصيات 6-8 أسابيع وقيّمها من تاب السجل.
الكود مش بينفذ أي صفقة، والقرار والتنفيذ ليك.
""")
