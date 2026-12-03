# EGX Advisor v2 (مطوّر) - المرحلة 1: إصلاح الأخطاء الحرجة  |  تشغيل: streamlit run app.py
# pip install -r requirements.txt
import base64, json, os, re, urllib.parse, zlib
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests
import streamlit as st

from core.data_quality import check_price_divergence, check_staleness, screen
from core.costs import fees_from_pct
from core.dates import next_td
from core.evaluation import evaluate_rec_bars
from core.levels import compute_levels
from core.portfolio import (account_summary, buy, cost_basis, parse_date, sell, unrealized_net,
                            validate_positions, validate_trades)
from core.risk import RiskLimits, plan_orders
from core.storage import StorageError, load_json, save_json
from core.settings import DEFAULT_SETTINGS, validate_settings
from core.transactions import (cash_flow_totals, make_cash_transaction, net_cash_flows,
                                validate_transactions)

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

PORT_FILE, REC_FILE, LEGACY_REC_FILE, TRADES_FILE = "portfolio.json", "recs_history.json", "recs.json", "trades.json"
SETTINGS_FILE, TX_FILE = "settings.json", "transactions.json"
FILES = {"port": PORT_FILE, "recs": REC_FILE, "trades": TRADES_FILE}
MIN_LIQ_EGP = 1_000_000          # الحد الأدنى لقيمة التداول اليومية بالجنيه (السعر × الحجم)


# ---------------- التحقق من الملفات (الحفظ الآمن في core/storage.py) ----------------
def clean_recs(data):
    """يرجع (القائمة أو None لو الشكل غلط، مشاكل). الصفوف المرفوضة تُذكر ولا تُحذف بصمت."""
    if not isinstance(data, list): return None, ["سجل التوصيات ليس قائمة"]
    out, problems = [], []
    for i, x in enumerate(data):
        try:
            d = parse_date(x["date"])
            if d is None: raise ValueError("تاريخ غير صالح")
            row = dict(date=str(d), sym=str(x["sym"]).upper().strip(), entry=float(x["entry"]), stop=float(x["stop"]),
                       t1=float(x["t1"]), t2=float(x["t2"]), score=float(x["score"]))
            if not row["sym"] or not (0 < row["stop"] < row["entry"] < row["t1"]): raise ValueError("مستويات غير منطقية")
            out.append(row)
        except Exception as e:
            problems.append(f"توصية {i + 1} مرفوضة: {e}")
    return out, problems

def elig_date(it):
    """أقرب تاريخ بيع عادي T+2، أو None لو تاريخ الشراء غير معروف."""
    d = parse_date(it.get("date"))
    return next_td(d, 2) if d else None

VALIDATORS = {"port": validate_positions, "recs": clean_recs, "trades": validate_trades}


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

def _key(kind): return f"{kind}_{MODE}"

def sync_down(force=False):
    """سحب من GitHub (وضع Real فقط). لا يستبدل بيانات محلية غير فارغة بصمت: لو الاختلاف موجود يُبلَّغ، والاستبدال
    الصريح (force) يأخذ نسخة احتياطية أولًا. ملف سحابي غير صالح لا يمسح شيئًا."""
    if MODE != "real" or not _gh_cfg(): return ""
    bad = []
    for kind, fname in FILES.items():
        remote, _, err = gh_pull(fname)
        local = st.session_state.get(_key(kind), [])
        if err: bad.append(f"{fname}: {err}"); continue
        if remote is None:                                     # غير موجود سحابيًا: نرفع المحلي لو فيه بيانات
            if local:
                ok, e = gh_push(fname, local)
                if not ok: bad.append(f"{fname}: {e}")
            continue
        clean, probs = VALIDATORS[kind](remote) if isinstance(remote, list) else (None, ["صيغة غير صالحة"])
        if clean is None or (remote and not clean): bad.append(f"{fname}: الملف السحابي غير صالح (لم يُستبدل شيء)"); continue
        if clean == local: continue
        if not local or force:
            try:
                save_json(fname, clean)
            except StorageError as e: bad.append(str(e)); continue
            st.session_state[_key(kind)] = clean
        elif clean: bad.append(f"{fname}: يوجد اختلاف بين المحلي والسحابي، لم يُستبدل شيء (استخدم زر سحب لو تريد اعتماد السحابي)")
    if bad: return "⚠️ " + " | ".join(bad)
    return f"☁️ تمت المزامنة {NOW:%H:%M}"

def sync_up():
    if MODE != "real" or not _gh_cfg(): return ""
    bad = []
    for kind, fname in FILES.items():
        ok, e = gh_push(fname, st.session_state[_key(kind)])
        if not ok: bad.append(f"{fname}: {e}")
    if bad: return "⚠️ تعذر الرفع (" + " | ".join(bad) + ")"
    return f"☁️ تم الرفع {NOW:%H:%M}"

def persist(kind):
    """حفظ محلي آمن (+ GitHub لو مفعّل). بترجع (نجح الحفظ المحلي؟، رسالة). الوضع التجريبي لا يحفظ أي شيء أبدًا."""
    if MODE != "real": return True, "(وضع تجريبي: لا يُحفظ على القرص ولا يُرفع)"
    fname, data = FILES[kind], st.session_state[_key(kind)]
    if st.session_state.get(f"blocked_{kind}"):
        return False, f"⚠️ الحفظ متوقف لأن ملف {fname} الأصلي كان تالفًا. اضغط 'ابدأ ملفًا جديدًا' أو استرجع نسخة."
    try:
        save_json(fname, data)
    except StorageError as e:
        return False, f"⚠️ {e}"
    if not _gh_cfg(): return True, ""
    ok, err = gh_push(fname, data)
    msg = f"☁️ اتحفظ على GitHub {NOW:%H:%M}" if ok else f"⚠️ تعذر الرفع لـ GitHub ({err}) - محفوظ محليًا فقط"
    st.session_state.gh_msg = msg
    return True, msg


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
demo = sb.checkbox("وضع تجريبي (بيانات وهمية للتجربة فقط)", False)
MODE = "demo" if demo else "real"               # فصل كامل: بيانات Demo لا تُحفظ ولا تختلط ببيانات Real
PK, RK, TK = _key("port"), _key("recs"), _key("trades")
if demo: sb.warning("الوضع التجريبي: محفظتك الحقيقية غير ظاهرة ولا تُعدَّل، وكل ما تسجله هنا يضيع عند إغلاق الصفحة.")

if PK not in st.session_state:
    for _kind in FILES: st.session_state[_key(_kind)] = []
    st.session_state[f"load_msgs_{MODE}"] = []
    if MODE == "real":
        for _kind, _fname in FILES.items():
            _path = LEGACY_REC_FILE if (_kind == "recs" and not os.path.exists(_fname) and os.path.exists(LEGACY_REC_FILE)) else _fname
            _res = load_json(_path)
            if not _res.ok:                                           # ملف تالف: لا نكتب فوقه
                st.session_state[f"blocked_{_kind}"] = True
                st.session_state[f"load_msgs_{MODE}"].append(("error", _res.error)); continue
            _clean, _probs = VALIDATORS[_kind](_res.data)
            if _clean is None:
                st.session_state[f"blocked_{_kind}"] = True
                st.session_state[f"load_msgs_{MODE}"].append(("error", f"{_fname}: صيغة غير صالحة ولم يُحمَّل. الملف الأصلي لم يُمس.")); continue
            st.session_state[_key(_kind)] = _clean
            for _p in _probs: st.session_state[f"load_msgs_{MODE}"].append(("warning", f"{_fname}: {_p}"))
        st.session_state.gh_msg = sync_down()
POS, RECS, TRADES = st.session_state[PK], st.session_state[RK], st.session_state[TK]

# إعدادات وسجل حركات مستقلان لكل وضع؛ Demo لا يقرأ أو يكتب ملفات Real.
SETK, TXK = f"settings_{MODE}", f"transactions_{MODE}"
if SETK not in st.session_state:
    _settings = dict(DEFAULT_SETTINGS)
    if MODE == "real":
        _sr = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
        if _sr.ok:
            try: _settings = validate_settings(_sr.data)
            except Exception as _e: st.session_state.setdefault(f"load_msgs_{MODE}", []).append(("warning", f"الإعدادات غير صالحة واستخدمت الافتراضي: {_e}"))
        else:
            st.session_state[f"blocked_{SETK}"] = True
            st.session_state.setdefault(f"load_msgs_{MODE}", []).append(("error", _sr.error))
    st.session_state[SETK] = _settings
if TXK not in st.session_state:
    _tx = []
    if MODE == "real":
        _tr = load_json(TX_FILE, [])
        if _tr.ok:
            _clean_tx, _tx_probs = validate_transactions(_tr.data)
            if _clean_tx is None:
                st.session_state[f"blocked_{TXK}"] = True
                st.session_state.setdefault(f"load_msgs_{MODE}", []).append(("error", "سجل العمليات غير صالح؛ لم يتم استبداله."))
            else:
                _tx = _clean_tx
                for _problem in _tx_probs: st.session_state.setdefault(f"load_msgs_{MODE}", []).append(("warning", _problem))
        else:
            st.session_state[f"blocked_{TXK}"] = True
            st.session_state.setdefault(f"load_msgs_{MODE}", []).append(("error", _tr.error))
    st.session_state[TXK] = _tx

def persist_transactions():
    if MODE != "real": return True, "(وضع تجريبي: السجل مؤقت)"
    if st.session_state.get(f"blocked_{TXK}"):
        return False, "الحفظ متوقف لأن سجل العمليات الأصلي تالف؛ استرجعه أو ابدأ سجلًا جديدًا بعد حفظ النسخة الجانبية."
    try:
        save_json(TX_FILE, st.session_state[TXK])
        return True, ""
    except StorageError as exc:
        return False, str(exc)

sb.header("إدارة المخاطر")
_settings = st.session_state[SETK]
cash = sb.number_input("رأس المال الأساسي (جنيه)", 1000, 500_000_000, float(_settings["initial_capital"]), 1000, key=f"initial_capital_{MODE}",
                       help="رأس المال عند بدء الحساب. سجّل أي إيداع أو سحب من قسم المحفظة بدل تعديل هذا الرقم.")
reserve = sb.number_input("احتياطي نقدي لا يُستثمر (جنيه)", 0, 500_000_000, float(_settings["cash_reserve"]), 1000, key=f"cash_reserve_{MODE}")
cost_pct = sb.number_input("تكلفة الاتجاه الواحد % (عمولة + رسوم + دمغة)", 0.0, 2.0, float(_settings["one_way_cost_pct"]), 0.05, key=f"one_way_cost_pct_{MODE}",
                           help="راجع شركة السمسرة. القيمة الافتراضية 0.35% تقديرية وغير موثقة؛ لا تعتبرها تعريفة مؤكدة.")
with sb.expander("حدود رأس المال والمخاطر (قابلة للتعديل)"):
    risk_pct = st.number_input("مخاطرة الصفقة % من رأس المال", 0.1, 3.0, float(_settings["risk_per_trade_pct"]), 0.1, key=f"risk_per_trade_pct_{MODE}")
    max_open_pct = st.number_input("سقف المخاطر المفتوحة للمحفظة %", 0.5, 10.0, float(_settings["max_open_risk_pct"]), 0.5, key=f"max_open_risk_pct_{MODE}")
    max_inv_pct = st.number_input("أقصى نسبة استثمار من رأس المال %", 10.0, 100.0, float(_settings["max_invested_pct"]), 5.0, key=f"max_invested_pct_{MODE}")
    max_single_pct = st.number_input("أقصى نسبة في سهم واحد %", 5.0, 100.0, float(_settings["max_single_pct"]), 5.0, key=f"max_single_pct_{MODE}")
mode = sb.select_slider("الأسلوب", ["متحفظ", "متوازن", "مضارب"], value=_settings["strategy_mode"], key=f"strategy_mode_{MODE}")
MIN_TURN, MAX_CHG, MIN_VOLX = {"متحفظ": (10, 4, 1.5), "متوازن": (4, 5.5, 1.5), "مضارب": (2.5, 8, 2.0)}[mode]
sharia = sb.checkbox("استبعاد البنوك والتمويل والخدمات المالية (تقريبي، مش فتوى)", value=_settings["sharia_filter"], key=f"sharia_filter_{MODE}",
                     help="يستبعد: البنوك، التأمين، التمويل، الخدمات المالية غير المصرفية والوساطة، الدفع الإلكتروني، "
                          "التأجير التمويلي (هيرميس، بلتون، سي آي كابيتال، فوري، إي فاينانس، راية القابضة، كاتليست...). "
                          "مبني على الاسم والرمز فقط، ولا يفحص نسب الديون والفوائد.")
verify_fresh = sb.checkbox("التحقق من حداثة السعر بمصدر ثانٍ (Yahoo) قبل أي توصية", value=_settings["verify_fresh"], key=f"verify_fresh_{MODE}",
                           help="يستبعد السهم لو آخر بيانات قديمة أو السعر يختلف كثيرًا عن المصدر الثاني. إيقافه يعني توصيات بسعر غير مؤكد.")

_current_settings = validate_settings({
    "initial_capital": cash, "cash_reserve": reserve, "one_way_cost_pct": cost_pct,
    "risk_per_trade_pct": risk_pct, "max_open_risk_pct": max_open_pct,
    "max_invested_pct": max_inv_pct, "max_single_pct": max_single_pct,
    "strategy_mode": mode, "sharia_filter": sharia, "verify_fresh": verify_fresh,
})
if _current_settings != st.session_state[SETK]:
    st.session_state[SETK] = _current_settings
    if MODE == "real":
        if st.session_state.get(f"blocked_{SETK}"):
            sb.warning("ملف الإعدادات الأصلي تالف؛ لم أكتب فوقه. استخدم زر إنشاء إعدادات جديدة بعد الاحتفاظ بالنسخة الجانبية.")
        else:
            try: save_json(SETTINGS_FILE, _current_settings)
            except StorageError as _e: sb.error(str(_e))
if MODE == "real" and st.session_state.get(f"blocked_{SETK}"):
    if sb.button("إنشاء ملف إعدادات جديد (بعد حفظ النسخة التالفة)"):
        st.session_state[f"blocked_{SETK}"] = False
        try: save_json(SETTINGS_FILE, st.session_state[SETK])
        except StorageError as _e: sb.error(str(_e))

_cash_flow = cash_flow_totals(st.session_state[TXK])
capital_total = float(cash) + net_cash_flows(st.session_state[TXK])
fees = fees_from_pct(cost_pct)
try:
    RL = dict(risk_per_trade_pct=risk_pct, max_open_risk_pct=max_open_pct, max_invested_pct=max_inv_pct,
              max_single_pct=max_single_pct, cash_reserve=float(reserve))
    RiskLimits(**RL)
except ValueError as _e:
    sb.error(str(_e)); st.stop()
acct = account_summary(capital_total, POS, TRADES, reserve, max_inv_pct)
equity, invested, free_cash = acct["equity"], acct["invested"], acct["deployable"]
sb.metric("الكاش المتاح للاستثمار", f"{free_cash:,.0f} ج")
sb.caption(f"حقوق الملكية {equity:,.0f} ج (رأس مال أساسي {cash:,.0f} + صافي إيداعات/سحوبات {_cash_flow['net']:+,.0f} + محقق {acct['realized']:+,.0f}) | "
           f"مستثمر بالتكلفة شاملة الرسوم {invested:,.0f} ج | كاش {acct['cash']:,.0f} ج | احتياطي {reserve:,.0f} ج")
if acct["over_invested"]: sb.warning("تكلفة المحفظة أكبر من رأس المال المدخل: الكاش الحر صفر ولن تُقترح صفقات جديدة.")
elif acct["over_cap"]: sb.warning(f"الاستثمار تجاوز سقف {max_inv_pct:.0f}% من رأس المال: لن تُقترح صفقات جديدة.")

sb.markdown("---")
sb.subheader("المزامنة السحابية (GitHub)")
if _gh_cfg():
    sb.caption(st.session_state.get("gh_msg") or "مفعّلة")
    sb.caption("تنبيه: المزامنة الحالية تشمل المحفظة والتوصيات والصفقات المباعة فقط؛ ملف الإعدادات ودفتر العمليات الجديد محفوظان محليًا ولا يُرفعان إلى GitHub في هذه النسخة.")
    _b1, _b2 = sb.columns(2)
    if _b1.button("سحب"):
        st.session_state.gh_msg = sync_down(force=True); st.rerun()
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

LEVEL_COLS = ("stop", "t1", "t2", "entry_limit", "rr", "rr_t1", "risk_ps_worst")

def _levels_row(price, atr, h52):
    try: return compute_levels(price, atr, h52, fees)
    except (ValueError, TypeError): return {}

def enrich(d):
    d = d.dropna(subset=["price", "volume"]).copy(); d = d[d.price > 0]
    if d.empty: return d
    d["sector"] = d.sector.fillna("أخرى")                      # تصنيف للعرض فقط
    d["turnover"] = d.price * d.volume / 1e6
    d["liq_ok"] = (d.price * d.volume) >= MIN_LIQ_EGP          # فلتر السيولة بالجنيه
    d["volx"] = d.volume / d.avgvol.where(d.avgvol > 0)        # الناقص يبقى NaN (لا نخترع نسبة 1.0)
    d["cstr"] = (d.price - d.low) / (d.high - d.low).where(d.high > d.low)
    d["atr"] = d.ATR.where(d.ATR > 0); d["atrp"] = d.atr / d.price * 100   # ATR الناقص يبقى NaN (لا نخترع 3%)
    ok = (d.eps > 0) & (d.bvps > 0)
    d["fair"] = np.where(ok, np.sqrt(22.5 * d.eps.clip(lower=0) * d.bvps.clip(lower=0)), np.nan)
    d["disc"] = (d.fair - d.price) / d.price * 100
    lv = pd.DataFrame([_levels_row(p, a, h) for p, a, h in zip(d.price, d.atr, d.h52)], index=d.index)
    for c in LEVEL_COLS: d[c] = lv[c] if c in lv else np.nan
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

def eval_rec(r):
    """تقييم توصية سابقة بشموع Yahoo الفعلية (المنطق في core/evaluation.py)."""
    try:
        if yf is None: return dict(status="تعذر", net_pct=None)
        h = _flat(yf.download(f"{r['sym']}.CA", start=r["date"], progress=False, auto_adjust=True))
        if h.empty: return dict(status="لسه", net_pct=None)
        h.index = pd.to_datetime(h.index).tz_localize(None)
        return evaluate_rec_bars(r, h[h.index > pd.Timestamp(r["date"])], fees)
    except Exception:
        return dict(status="تعذر", net_pct=None)


# ---------------- التشغيل ----------------
st.title("EGX Advisor v2")
st.caption(f"وقت الفحص: {NOW:%Y-%m-%d %H:%M} (القاهرة) | بيانات TradingView المجانية متأخرة ~15 دقيقة، وليست لحظية")
in_session = NOW.weekday() not in (4, 5) and 10 <= NOW.hour + NOW.minute / 60 <= 14.5
if in_session:
    st.warning("الجلسة شغالة: قوة الإغلاق وسيولة اليوم لسه ناقصة، والتوصيات ممكن تتغير. الأدق تشغّله بعد الإغلاق.")
if st.button("تحديث", type="primary"): st.cache_data.clear()
for _lvl, _msg in st.session_state.get(f"load_msgs_{MODE}", []): getattr(st, _lvl)(_msg)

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
idx = None if demo else index_trend()
size_mult, regime = 1.0, f"اتساع السوق {breadth:.0f}% صاعد"
if demo: regime += " | وضع تجريبي"
elif idx is None: size_mult, regime = .5, regime + " | تعذر قراءة EGX30: حالة السوق غير معروفة"
elif idx[0] < idx[1]: size_mult, regime = .5, regime + " | EGX30 تحت متوسط 50 يوم"
elif breadth < 40: size_mult = .5
else: regime += " | EGX30 فوق متوسط 50 يوم"
st.info(regime + (" ← تحفظ: الكود هيقلل أحجام الصفقات للنص." if size_mult < 1 else ""))

# ---- بوابة جودة البيانات: أي سهم ببيانات حرجة ناقصة/غير منطقية يُستبعد مع السبب ----
scan_ok, excluded = screen(scan)

def verify_candidate(sym, price):
    """تحقق من حداثة السعر وصحة الرمز بمقارنة آخر شمعة من Yahoo (مصدر ثانٍ)."""
    h = demo_hist(sym, price) if demo else fetch_hist(sym)
    if h is None or h.empty: return False, "تعذر التحقق من حداثة السعر (لا بيانات تاريخية من المصدر الثاني)"
    ok1, w1 = check_staleness(h.index[-1].date(), NOW.date())
    if not ok1: return False, w1
    return check_price_divergence(price, float(h.Close.iloc[-1]))

# مرشحو الشراء
f = scan_ok[(scan_ok.turnover >= MIN_TURN) & (scan_ok.volx >= MIN_VOLX) & scan_ok.chg.between(.1, MAX_CHG) &
            scan_ok.RSI.between(45, 68) & (scan_ok.rr >= 1.5) & (scan_ok.price > scan_ok.EMA50) & (scan_ok.eps > 0) &
            ~(scan_ok.p1m > 30) & scan_ok.stop.notna()].sort_values("pre", ascending=False).head(12).copy()
excl_extra = []                                    # (الرمز، الاسم، السبب) لما يُستبعد بعد الفحوص اللاحقة
if not f.empty and verify_fresh:
    _keep = []
    for _i, _r in f.iterrows():
        _ok, _why = verify_candidate(_r.sym, float(_r.price))
        if _ok: _keep.append(_i)
        else: excl_extra.append((_r.sym, _r["name"], _why))
    f = f.loc[_keep].copy()
if not f.empty:
    nn = [news(n) for n in f["name"]]
    f["news"], f["headline"] = [x[0] for x in nn], [x[1] for x in nn]
    f["s_news"] = f.news.map({"إيجابي": 15, "محايد": 8, "غير معروف": 7, "سلبي": 0})
    f["total"] = (f.pre + f.s_news).round(0)
    for _, _r in f[f.news == "سلبي"].iterrows(): excl_extra.append((_r.sym, _r["name"], "أخبار سلبية"))
    f = f[f.news != "سلبي"].sort_values("total", ascending=False).head(5).copy()
f["coupon_unchecked"] = False
if not f.empty:
    _keep = []
    for _i, _r in f.iterrows():
        _flag, _hl = coupon_alert(_r["name"])
        if _flag: excl_extra.append((_r.sym, _r["name"], "نهاية حق كوبون خلال آخر يومين: قد يهبط السعر عند الفتح"))
        else:
            _keep.append(_i)
            if _flag is None: f.at[_i, "coupon_unchecked"] = True
    f = f.loc[_keep].copy()

# ---- حجم الصفقات: تخصيص تسلسلي يحترم كل الحدود معًا (مخاطرة الصفقة، سقف المخاطر الكلي، الاستثمار، السهم الواحد، السيولة) ----
limits = RiskLimits(**RL, size_mult=size_mult)
prices = {r_.sym: float(r_.price) for r_ in mkt_all.itertuples()}
atrs = {r_.sym: float(r_.atr) for r_ in mkt_all.itertuples()}
free_after = free_cash
f["qty"], f["note"], f["cost"], f["max_loss"] = 0, "", 0.0, 0.0
if not f.empty:
    _cands = [dict(sym=r_.sym, entry_limit=float(r_.entry_limit), stop=float(r_.stop), adv_shares=float(r_.avgvol))
              for r_ in f.itertuples()]
    _plan = plan_orders(_cands, POS, acct, prices, atrs, fees, limits)
    f["qty"] = [p_["qty"] for p_ in _plan]; f["note"] = [p_["note"] for p_ in _plan]
    f["cost"] = [round(p_["cost"]) for p_ in _plan]; f["max_loss"] = [round(p_["risk"]) for p_ in _plan]
    free_after = max(free_cash - sum(p_["cost"] for p_ in _plan), 0.0)
excl_all = pd.concat([excluded, pd.DataFrame(excl_extra, columns=["sym", "name", "reason"])], ignore_index=True)
early = scan_ok[(scan_ok.turnover >= 2.5) & (scan_ok.volx >= 1.3) & scan_ok.chg.between(-.5, 1.8) & (scan_ok.cstr >= .6) &
                scan_ok.RSI.between(40, 62) & (scan_ok.pre >= 50)].sort_values("volx", ascending=False).head(5)
caution = mkt[(mkt.RSI > 75) | (mkt.p1m > 30) | (mkt.de > 3) | ((mkt.eps <= 0) & (mkt.volx > 2))].head(5)
sells = mkt[((mkt.volx >= 1.5) & (mkt.cstr <= .35) & (mkt.macd < mkt.macds)) | (mkt.RSI > 78)].head(5)

entry_day = next_td(NOW.date(), 1)

excl_all["reason"] = excl_all["reason"].astype(str)

# ---------------- رسالة المستشار المالي (فوق التبويبات) ----------------
def pos_levels(it, r):
    """وقف/هدف المركز: المحفوظان عند الدخول، وإلا مشتقان من ATR الحالي (مع علامة). None لو لا ATR."""
    atr = float(r.atr) if pd.notna(r.atr) else None
    stop, tgt, derived = it.get("stop"), it.get("t1"), False
    if not stop and atr: stop, derived = round(it["avg"] - 1.5 * atr, 2), True
    if not tgt and atr: tgt, derived = round(it["avg"] + 2.5 * atr, 2), True
    return stop, tgt, derived

adv_sells, adv_holds, adv_miss = [], [], []
for _it in POS:
    _m = mkt_all[mkt_all.sym == _it["sym"]]
    if _m.empty: adv_miss.append(_it["sym"]); continue
    _r = _m.iloc[0]; _px, _avg, _q = float(_r.price), float(_it["avg"]), int(_it["qty"])
    _stop, _tgt, _der = pos_levels(_it, _r)
    if not _stop or not _tgt: adv_miss.append(f"{_it['sym']} (ATR غير متاح لحساب الوقف)"); continue
    _info = dict(sym=_it["sym"], px=_px, stop=_stop, tgt=_tgt, net=unrealized_net(_it, _px, fees), elig=elig_date(_it),
                 prog=((_px - _avg) / (_tgt - _avg) * 100) if _tgt > _avg else 0.0)
    if _px <= _stop: _info["why"] = "stop"; adv_sells.append(_info)
    elif _px >= _tgt or _r.RSI >= 73: _info["why"] = "target" if _px >= _tgt else "hot"; adv_sells.append(_info)
    else: adv_holds.append(_info)

adv_pick, adv_q = None, 0
_held_syms = {x["sym"] for x in POS}
for _, _cand in f.iterrows():                      # f مرتبة بالتقييم، والكميات محسوبة من نفس خطة المخاطر
    if _cand.sym in _held_syms or int(_cand.qty) < 1: continue
    adv_pick, adv_q = _cand, int(_cand.qty); break

with st.container(border=True):
    st.subheader("🎙️ رسالة مستشارك المالي لك الآن")
    _flash = st.session_state.pop("adv_msg", None)
    if _flash:
        st.success(_flash)

    st.markdown("**أولاً: بخصوص الأسهم التي تملكها حالياً**")
    if not POS:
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
                   if _s["elig"] and _s["elig"] > NOW.date() else "")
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
        st.info("لا توجد بيانات سوق كافية لأسهم محفظتك، راجعها من تاب المحفظة.")
    if adv_miss: st.caption("أسهم بدون بيانات كافية الآن: " + "، ".join(adv_miss))

    st.markdown("**ثانياً: أفضل فرصة شراء جديدة لك الآن**")
    if adv_pick is None:
        if f.empty:
            st.info("لا توجد فرصة شراء حالياً تستوفي شروط الأمان وجودة البيانات. القرار: احتفظ بالكاش وانتظر، الصبر أحسن من صفقة ضعيفة.")
        else:
            st.info("لا توجد فرصة مناسبة لك الآن: الحدود (الكاش المتاح أو سقف المخاطر أو سقف السهم) لا تسمح بشراء سهم واحد، أو الأسهم المرشحة عندك بالفعل.")
    else:
        _ca, _cb = st.columns([3, 1])
        with _ca:
            st.success(f"أنصحك بدراسة شراء {adv_q} سهم من شركة ({adv_pick['name']} - {adv_pick.sym}) بسعر لا يزيد عن "
                       f"({adv_pick.entry_limit:.2f}) جنيه. هدفك الأول للبيع هو ({adv_pick.t1}) جنيه، "
                       f"وخط الأمان (وقف الخسارة) هو ({adv_pick.stop}) جنيه.")
            st.caption(f"اخترته لأنه الأعلى تقييماً ({adv_pick.total:.0f}/100) بين الفرص التي اجتازت فحص جودة البيانات. "
                       f"أقصى تكلفة {adv_pick.cost:,.0f} ج شاملة الرسوم، وأقصى خسارة متوقعة {adv_pick.max_loss:,.0f} ج شاملة التكاليف.")
            if adv_pick.note: st.caption(f"تنبيه الحجم: {adv_pick.note}")
        with _cb:
            st.markdown("**ثالثاً: سجّل ما نفّذته فعلاً**")
            with st.form(f"adv_buy_{adv_pick.sym}"):
                _ep = st.number_input("سعر التنفيذ الفعلي", 0.01, value=float(adv_pick.price), step=0.01)
                _eq = st.number_input("الكمية المنفذة", 1, adv_q, adv_q, 1)
                if st.form_submit_button("سجّلت التنفيذ ✅", type="primary"):
                    st.session_state[PK] = buy(POS, adv_pick.sym, int(_eq), float(_ep), NOW.date(), fees,
                                               adv_pick.stop, adv_pick.t1, adv_pick.t2)
                    _ok, _pm = persist("port")
                    if _ok:
                        st.session_state[TXK].append({"date": str(NOW.date()), "kind": "BUY", "amount": round(float(_ep) * int(_eq) * (1 + fees.buy_rate), 4), "sym": adv_pick.sym, "qty": int(_eq), "price": float(_ep), "description": "شراء مسجل من التوصية"})
                        _tok, _tm = persist_transactions()
                        if not _tok:
                            st.session_state[TXK].pop()
                            _pm = f"{_pm} | تنبيه: تعذر حفظ سجل العملية: {_tm}"
                    _warn = " ⚠️ سعر التنفيذ أعلى من حد الدخول، فالمخاطرة الفعلية أعلى من المحسوبة." if _ep > adv_pick.entry_limit else ""
                    st.session_state.adv_msg = (f"تم تسجيل {int(_eq)} سهم من {adv_pick.sym} بسعر {float(_ep):.2f} جنيه. " + _pm + _warn
                                                if _ok else _pm)
                    st.rerun()
            st.caption("يسجل تنفيذك الفعلي (سعر وكمية) مع الوقف والأهداف المحسوبة وقت التوصية.")
    for _, _x in excl_all[excl_all.reason.str.contains("كوبون", na=False)].iterrows():
        st.caption(f"تم استبعاد {_x.sym} ({_x['name']}) لأن في أخباره آخر يومين نهاية حق كوبون، وممكن يهبط السعر عند الفتح.")
    if adv_pick is not None and adv_pick.coupon_unchecked:
        st.caption("تعذر فحص أخبار الكوبون (مكتبة feedparser غير متاحة)، راجع إفصاحات الشركة قبل الشراء.")
    st.caption("رأي استرشادي مبني على قواعد النظام وليس نصيحة مالية. القرار والتنفيذ ليك.")
t_tab, p_tab, c_tab, y_tab, h_tab, n_tab = st.tabs(["التوصيات", "محفظتي", "الشارت",
                                                    "تحليل السهم عبر السنين (TradingView Style)", "سجل الأداء", "حدود النظام"])

with t_tab:
    st.subheader("أفضل 5 للشراء")
    st.caption(f"الكاش المتاح للصفقات الجديدة: {free_cash:,.0f} ج (حقوق الملكية {equity:,.0f} - مستثمر {invested:,.0f} - احتياطي {reserve:,.0f}، وبسقف استثمار {max_inv_pct:.0f}%)")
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
                    st.write(f"الحد الأقصى للدخول: {r.entry_limit:.2f} ج")
                    st.caption(f"الدخول الفعلي بفتح {entry_day:%d-%m}، لا تدخل لو فتح أعلى من هذا الحد.")
                with k2:
                    st.markdown("**📦 الكمية الآمنة والتكلفة**")
                    st.write(f"الكمية: {r.qty} سهم")
                    st.write(f"أقصى تكلفة شاملة الرسوم: {r.cost:,.0f} ج")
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
            ex = {(x["date"], x["sym"]) for x in st.session_state[RK]}
            for _, r in f.iterrows():
                if (f"{NOW:%Y-%m-%d}", r.sym) not in ex:
                    st.session_state[RK].append(dict(date=f"{NOW:%Y-%m-%d}", sym=r.sym, entry=float(r.price),
                        stop=float(r.stop), t1=float(r.t1), t2=float(r.t2), score=float(r.total)))
            st.session_state[RK] = RECS
            _ok, _m = persist("recs"); (st.success if _ok else st.error)(("اتثبتت " if _ok else "") + _m)
    with st.expander(f"الأسهم المستبعدة وأسباب الاستبعاد ({len(excl_all)})"):
        if excl_all.empty: st.write("لا يوجد.")
        else:
            st.dataframe(excl_all.rename(columns={"sym": "الرمز", "name": "الاسم", "reason": "سبب الاستبعاد"}), hide_index=True)
        st.caption(f"يشمل الأسهم التي اجتازت السيولة (>= {MIN_LIQ_EGP:,} ج يوميًا) وفلتر الشريعة لو مفعّل. الأسهم الأقل سيولة لا تُعرض.")
        if not verify_fresh: st.warning("التحقق من حداثة السعر بمصدر ثانٍ متوقف: أسعار التوصيات غير مؤكدة.")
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
        tips = [f"أقصى خسارة في الصفقة الواحدة: {equity*risk_pct/100*size_mult:,.0f} ج (وسقف المخاطر المفتوحة للمحفظة {equity*max_open_pct/100:,.0f} ج). لو وصل الوقف اخرج بدون تردد.",
                "لا تدخل لو السهم فتح بفجوة أعلى من سعر الإشارة، ولا تطارد سهم طلع كتير.",
                f"لا تستثمر أكتر من {max_inv_pct:.0f}% من رأس مالك، ولا أكتر من {max_single_pct:.0f}% في سهم واحد.",
                f"الكاش المتاح فعليًا {free_cash:,.0f} ج: الكميات المقترحة محسوبة منه مش من رأس المال الكلي."]
        if acct["over_cap"]: tips.append(f"تحذير: الأسهم المفتوحة تجاوزت {max_inv_pct:.0f}% من رأس المال. الأفضل عدم زيادة المخاطرة.")
        if size_mult < 1: tips.append("السوق ضعيف: الأحجام متخفضة للنص. الصبر أحسن.")
        if f.empty: tips.insert(0, "مفيش فرصة نظيفة اليوم: الكاش مركز.")
        for t in tips: st.write("• " + t)

    # ------------- بناء خطة واستراتيجية الاستثمار اليومية -------------
    st.markdown("---")
    st.subheader("بناء خطة واستراتيجية الاستثمار اليومية")
    st.caption(f"مبنية على الكاش المتاح ({free_cash:,.0f} ج) وأسلوب التداول المختار ({mode}) وأفضل 3 أسهم اليوم.")
    if f.empty:
        st.info("لا توجد فرصة تستوفي الشروط اليوم، فلا توجد خطة شراء. الأفضل الاحتفاظ بالكاش والانتظار.")
    else:
        plan = f[f.qty > 0].head(3)
        if plan.empty:
            st.warning("الكاش الحر أو حدود المخاطرة لا تسمح بشراء سهم واحد من التوصيات الحالية. زد رأس المال أو قلل الأسهم المفتوحة.")
        else:
            plan_cash_left = free_cash - float(plan.cost.sum())
            for k_, (_, p_) in enumerate(plan.iterrows(), 1):
                q_p = int(p_.qty); amt = q_p * float(p_.price); half = q_p // 2; rest = q_p - half
                with st.container(border=True):
                    st.markdown(f"### الخطة {k_}: {p_.sym} - {p_['name']}")
                    st.markdown(f"**اليوم يمكنك استثمار مبلغ ({amt:,.0f} جنيه) لشراء ({q_p} سهم) في شركة ({p_['name']})**")
                    st.markdown("**خطة التنفيذ خطوة بخطوة:**")
                    st.write(f"1) الشراء: ادخل بفتح جلسة {entry_day:%d-%m} بسعر قريب من {p_.price:.2f} جنيه، "
                             f"ولا تشتري لو فتح السهم أعلى من {p_.entry_limit:.2f} جنيه.")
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
    for _lvl, _msg in st.session_state.get(f"load_msgs_{MODE}", []): getattr(st, _lvl)(_msg)
    for _kind, _fname in FILES.items():
        if st.session_state.get(f"blocked_{_kind}") and st.button(f"ابدأ ملفًا جديدًا لـ {_fname} (النسخة التالفة محفوظة جانبًا)", key=f"unblock_{_kind}"):
            st.session_state[f"blocked_{_kind}"] = False; st.rerun()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("حقوق الملكية", f"{equity:,.0f} ج"); m2.metric("المستثمر (تكلفة شاملة الرسوم)", f"{invested:,.0f} ج")
    m3.metric("الكاش المتاح للاستثمار", f"{free_cash:,.0f} ج"); m4.metric("صافي الربح/الخسارة المحقق", f"{acct['realized']:+,.0f} ج")
    with st.form("add", clear_on_submit=True):
        a, b, c, d_ = st.columns(4)
        s_ = a.text_input("الرمز").upper().strip(); pr = b.number_input("سعر الشراء", 0.01, value=10.0, step=.1)
        q_ = c.number_input("الكمية", 1, value=100, step=10); dt = d_.date_input("تاريخ الشراء", NOW.date())
        if st.form_submit_button("إضافة شراء") and s_:
            _mr = mkt_all[mkt_all.sym == s_]
            st_, t1_, t2_ = None, None, None
            if not _mr.empty and pd.notna(_mr.iloc[0].atr):    # الوقف والأهداف تُحسب وتُحفظ مرة واحدة عند الدخول
                try:
                    _lv = compute_levels(float(pr), float(_mr.iloc[0].atr), _mr.iloc[0].h52, fees)
                    st_, t1_, t2_ = _lv["stop"], _lv["t1"], _lv["t2"]
                except ValueError: pass
            st.session_state[PK] = buy(POS, s_, int(q_), float(pr), dt, fees, st_, t1_, t2_)
            _ok, _m = persist("port")
            if _ok:
                st.session_state[TXK].append({"date": str(dt), "kind": "BUY", "amount": round(float(pr) * int(q_) * (1 + fees.buy_rate), 4), "sym": s_, "qty": int(q_), "price": float(pr), "description": "شراء يدوي"})
                _tok, _tm = persist_transactions()
                if not _tok:
                    st.session_state[TXK].pop()
                    st.warning(f"تم تحديث المحفظة لكن تعذر حفظ سجل العملية: {_tm}")
                st.rerun()
            else: st.error(_m)
    if POS:
        with st.form("sell", clear_on_submit=True):
            sa, sb_, sc, sd = st.columns(4)
            ssym = sa.selectbox("السهم المباع", [p_["sym"] for p_ in POS])
            sq = sb_.number_input("الكمية المباعة", 1, value=1, step=10)
            spx = sc.number_input("سعر البيع الفعلي", 0.01, value=10.0, step=.1); sdt = sd.date_input("تاريخ البيع", NOW.date())
            if st.form_submit_button("تسجيل بيع"):
                try:
                    _newp, _tr = sell(POS, ssym, int(sq), float(spx), sdt, fees)
                except ValueError as _e:
                    st.error(str(_e))
                else:
                    st.session_state[TK] = TRADES + [_tr]; _okt, _mt = persist("trades")
                    st.session_state[PK] = _newp; _okp, _mp = persist("port")
                    if _okt and _okp:
                        st.session_state[TXK].append({"date": str(sdt), "kind": "SELL", "amount": float(_tr["proceeds"]), "sym": _tr["sym"], "qty": int(_tr["qty"]), "price": float(_tr["price"]), "description": f"بيع؛ صافي الربح/الخسارة {_tr['net_pnl']:+,.2f} جنيه"})
                        _tok, _tm = persist_transactions()
                        if not _tok: st.session_state[TXK].pop()
                        st.session_state.adv_msg = f"تم تسجيل بيع {_tr['qty']} من {_tr['sym']}: صافي {_tr['net_pnl']:+,.0f} ج" + (f" | تعذر حفظ سجل العمليات: {_tm}" if not _tok else "")
                        st.rerun()
                    else: st.error(f"{_mt} {_mp} — لم يكتمل الحفظ. سجّل هذه الصفقة يدويًا: {json.dumps(_tr, ensure_ascii=False)}")
    if MODE == "real" and st.session_state.get(f"blocked_{TXK}"):
        st.warning("سجل العمليات الأصلي تالف؛ تم الاحتفاظ بنسخة جانبية، والحفظ متوقف لحمايته.")
        if st.button("إنشاء دفتر عمليات جديد (بعد حفظ النسخة التالفة)"):
            st.session_state[f"blocked_{TXK}"] = False
            _ok_new, _msg_new = persist_transactions()
            if _ok_new: st.rerun()
            else: st.error(_msg_new)
    st.markdown("#### الإيداعات والسحوبات")
    st.caption(f"إجمالي الإيداعات: {_cash_flow['deposits']:,.2f} ج | إجمالي السحوبات: {_cash_flow['withdrawals']:,.2f} ج | صافي الحركة: {_cash_flow['net']:+,.2f} ج")
    with st.form("cash_movement", clear_on_submit=True):
        _ca, _cb, _cc = st.columns([1, 1, 2])
        _kind_label = _ca.selectbox("نوع الحركة", ["إيداع", "سحب"])
        _amount = _cb.number_input("المبلغ بالجنيه", min_value=0.01, value=1000.0, step=100.0)
        _desc = _cc.text_input("ملاحظات (اختياري)")
        if st.form_submit_button("تسجيل الحركة النقدية"):
            _kind = "DEPOSIT" if _kind_label == "إيداع" else "WITHDRAWAL"
            _available_cash = account_summary(capital_total, POS, TRADES, reserve, max_inv_pct)["cash"]
            if _kind == "WITHDRAWAL" and _amount > _available_cash:
                st.error(f"السحب أكبر من الكاش الحالي ({_available_cash:,.2f} ج). لا يمكن سحب قيمة مستثمرة في الأسهم.")
            else:
                try: _movement = make_cash_transaction(_kind, _amount, NOW.date(), _desc)
                except ValueError as _e: st.error(str(_e))
                else:
                    st.session_state[TXK].append(_movement)
                    _ok_tx, _msg_tx = persist_transactions()
                    if _ok_tx: st.success("تم تسجيل الحركة النقدية."); st.rerun()
                    else:
                        st.session_state[TXK].pop()
                        st.error(_msg_tx)
    if st.session_state[TXK]:
        with st.expander(f"دفتر العمليات الموحد ({len(st.session_state[TXK])})"):
            _ledger_view = pd.DataFrame(st.session_state[TXK]).copy()
            _ledger_view["نوع العملية"] = _ledger_view["kind"].map({"DEPOSIT": "إيداع", "WITHDRAWAL": "سحب", "BUY": "شراء", "SELL": "بيع"})
            st.dataframe(_ledger_view.rename(columns={"date": "التاريخ", "amount": "القيمة بالجنيه", "sym": "السهم", "qty": "الكمية", "price": "السعر", "description": "البيان"}).drop(columns=["kind"], errors="ignore"), hide_index=True)
    st.download_button("تنزيل دفتر العمليات الموحد", json.dumps(st.session_state[TXK], ensure_ascii=False, indent=2), "transactions.json")
    st.download_button("تنزيل إعدادات الحساب", json.dumps(st.session_state[SETK], ensure_ascii=False, indent=2), "settings.json")
    rows, alerts, missing = [], [], []
    for it in POS:
        m = mkt_all[mkt_all.sym == it["sym"]]
        if m.empty: missing.append(it["sym"]); continue
        r = m.iloc[0]; px, avg, q_ = float(r.price), it["avg"], it["qty"]
        stop, tgt, derived = pos_levels(it, r)
        net, basis = unrealized_net(it, px, fees), cost_basis(it)
        if not stop or not tgt:
            dec = "بيانات ناقصة (لا وقف محفوظ ولا ATR)"
        elif px <= stop: dec = "بيع: كسر الوقف"; alerts.append(f"{it['sym']} كسر الوقف {stop}")
        elif px >= tgt or r.RSI >= 73: dec = "جني أرباح"; alerts.append(f"{it['sym']} وصل الهدف/تشبع")
        else: dec = "احتفظ"
        elig = elig_date(it)
        rows.append({"الرمز": it["sym"], "الكمية": q_, "متوسط التكلفة": avg, "السعر": round(px, 2),
                     "القيمة": round(px * q_), "ربح/خسارة صافي": round(net), "%": round(net / basis * 100, 1),
                     "الوقف": stop, "الهدف": tgt, "مصدر المستويات": "مشتق من ATR الحالي" if derived else "محفوظ عند الدخول",
                     "القرار": dec, "أقرب بيع T+2": (str(elig) + (" (لسه)" if elig > NOW.date() else "")) if elig else "تاريخ شراء غير معروف"})
    for a_ in alerts: st.error(a_)
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.caption("البيع قبل T+2 يتطلب آلية T+0/T+1 عند شركتك للسهم المعني. الإجازات الرسمية غير محسوبة.")
    if missing: st.caption("أسهم في محفظتك بدون بيانات سوق حاليًا (تتحسب في الكاش المستثمر): " + "، ".join(missing))
    if TRADES:
        with st.expander(f"سجل الصفقات المباعة ({len(TRADES)})"): st.dataframe(pd.DataFrame(TRADES), hide_index=True)
    st.download_button("تنزيل المحفظة (احفظها، التخزين المؤقت ممكن يضيع)", json.dumps(POS, ensure_ascii=False), "portfolio.json")
    st.download_button("تنزيل سجل الصفقات المباعة", json.dumps(TRADES, ensure_ascii=False), "trades.json")
    up_ = st.file_uploader("استرجاع محفظة", type="json")
    if up_ and st.button("تأكيد الاسترجاع"):
        try: new_port, _probs = validate_positions(json.load(up_))
        except Exception: new_port, _probs = None, []
        if new_port is None: st.error("الملف غير صالح: لازم يكون ملف محفظة بصيغة JSON.")
        elif not new_port and POS: st.error("الملف المستورد فارغ أو كل صفوفه مرفوضة: لم أستبدل محفظتك حتى لا تُمسح. " + " | ".join(_probs))
        else:
            st.session_state[PK] = new_port; _ok, _m = persist("port")
            if _probs: st.warning(" | ".join(_probs))
            if _ok: st.rerun()
            else: st.error(_m)
    _conf = st.checkbox("أؤكد مسح كل مراكز المحفظة (تُحفظ نسخة احتياطية تلقائيًا)")
    if st.button("مسح المحفظة", disabled=not _conf):
        st.session_state[PK] = []; _ok, _m = persist("port")
        if _ok: st.rerun()
        else: st.error(_m)

with c_tab:
    if go is None:
        st.warning("مكتبة plotly غير مثبتة. أضف plotly في requirements.txt ثم أعد التشغيل.")
    else:
        held = [x["sym"] for x in st.session_state[PK]]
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
                avg_ = next((x["avg"] for x in st.session_state[PK] if x["sym"] == sel), None)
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
        y_held = [x["sym"] for x in st.session_state[PK]]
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
    st.write(f"عدد التوصيات المسجلة: {len(RECS)}")
    if RECS and demo: st.info("تقييم التوصيات غير متاح في الوضع التجريبي (رموز وهمية).")
    elif RECS and st.button("قيّم التوصيات السابقة"):
        out = []
        with st.spinner("جاري التقييم..."):
            for r in RECS:
                _e = eval_rec(r); out.append({**r, "النتيجة": _e["status"], "صافي %": _e["net_pct"]})
        df = pd.DataFrame(out); st.dataframe(df, hide_index=True)
        done = df[df["النتيجة"].isin(["وقف", "هدف1", "انتهت المدة"])]
        if len(done):
            st.metric("نسبة النجاح (صافي > 0)", f"{(done['صافي %'] > 0).mean()*100:.0f}%")
            st.metric("متوسط الصافي %", f"{done['صافي %'].mean():.2f}")
            hi = done[done["score"] >= 70]
            if len(hi): st.write(f"التقييم ≥ 70: {len(hi)} صفقة، متوسط {hi['صافي %'].mean():.2f}% (لو مش أحسن من الباقي، يبقى التقييم مش بيفرق)")
        if len(done) < 30: st.warning("أقل من 30 توصية منتهية: النتيجة لسه مش موثوقة.")
    st.download_button("تنزيل سجل التوصيات (recs_history.json)", json.dumps(RECS, ensure_ascii=False),
                       "recs_history.json")
    up_r = st.file_uploader("استرجاع سجل التوصيات", type="json", key="up_recs")
    if up_r and st.button("تأكيد استرجاع السجل"):
        try: new_recs, _rp = clean_recs(json.load(up_r))
        except Exception: new_recs, _rp = None, []
        if new_recs is None: st.error("الملف غير صالح: لازم يكون ملف سجل توصيات بصيغة JSON.")
        elif not new_recs and RECS: st.error("الملف المستورد فارغ أو كل صفوفه مرفوضة: لم أستبدل السجل. " + " | ".join(_rp))
        else:
            st.session_state[RK] = new_recs; _ok, _m = persist("recs")
            if _rp: st.warning(" | ".join(_rp))
            if _ok: st.rerun()
            else: st.error(_m)

with n_tab:
    st.markdown("""
**مش موجود في البيانات المجانية (ومش هنوهمك بيه):**
- تعاملات الأجانب والعرب والمؤسسات والأفراد: مش متاحة. "تجميع مؤسسي" في الكود تقدير من السيولة وقوة الإغلاق فقط.
- إفصاحات البورصة والرقابة المالية: مش مربوطة. الأخبار من عناوين Google News بكلمات مفتاحية، ودقتها محدودة.
- لحظي حقيقي: يحتاج مصدر مدفوع.
- الأسهم ذات البيانات الفنية أو المالية الحرجة الناقصة أو غير المنطقية تُستبعد من التوصيات وتظهر في قائمة "المستبعدة" بأسبابها (لا تُعوَّض بقيم محايدة).
- حداثة السعر تُتحقق بمقارنته بآخر شمعة من Yahoo؛ الإجازات الرسمية غير محسوبة في هذا الفحص.
- فلتر الشريعة تقريبي ومبني على اسم الشركة والرمز فقط، ولا يفحص نسب الديون أو الإيرادات المحرمة. مش فتوى.
- السيولة المقبولة: قيمة تداول يومية (السعر × الحجم) لا تقل عن 1,000,000 جنيه.
- المنطقة الزمنية لو tzdata غير متاحة بتتحول لتوقيت ثابت UTC+2 (ممكن يفرق ساعة صيفًا).

**قبل أي فلوس حقيقية:** لا يوجد اختبار تاريخي (Backtest) معتمد حتى الآن (سيُبنى في المرحلة الرابعة). لا تعتبر الاستراتيجية مربحة قبل اختبارها؛ سجّل توصيات 6-8 أسابيع وقيّمها من تاب السجل.
الكود مش بينفذ أي صفقة، والقرار والتنفيذ ليك.
""")
