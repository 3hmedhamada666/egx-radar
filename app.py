import streamlit as st
import requests
import pandas as pd
import numpy as np
import yfinance as yf
import plotly.graph_objects as go
import feedparser
import urllib.parse
import json
import os
from datetime import datetime

st.set_page_config(page_title="EGX AI Master Advisor", layout="wide")

st.title("المستشار الاستثماري الذكي المتكامل - البورصة المصرية (EGX)")
st.caption(f"توقيت الفحص: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | المصدر: EGX عبر TradingView (البيانات المجانية متأخرة 15 دقيقة أثناء الجلسة)")

PORT_FILE = "portfolio_data.json"
if "portfolio" not in st.session_state:
    if os.path.exists(PORT_FILE):
        try:
            with open(PORT_FILE, "r", encoding="utf-8") as f:
                st.session_state.portfolio = json.load(f)
        except Exception:
            st.session_state.portfolio = []
    else:
        st.session_state.portfolio = []

def save_port_to_disk():
    try:
        with open(PORT_FILE, "w", encoding="utf-8") as f:
            json.dump(st.session_state.portfolio, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

RECS_FILE = "recommendations_history.json"
if "recs_history" not in st.session_state:
    if os.path.exists(RECS_FILE):
        try:
            with open(RECS_FILE, "r", encoding="utf-8") as f:
                st.session_state.recs_history = json.load(f)
        except Exception:
            st.session_state.recs_history = []
    else:
        st.session_state.recs_history = []

def save_recs_to_disk():
    try:
        with open(RECS_FILE, "w", encoding="utf-8") as f:
            json.dump(st.session_state.recs_history, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

# القائمة الجانبية: إدارة المخاطر والمحفظة
st.sidebar.header("ادارة المخاطر والمحفظة")
cash_available = st.sidebar.number_input("إجمالي رأس المال / الكاش (جنيه):", min_value=1000, max_value=50000000, value=30000, step=1000)
max_risk_pct = st.sidebar.slider("أقصى مخاطرة مسموحة للصفقة (%):", 1.0, 5.0, 2.0, 0.5)
sharia_filter = st.sidebar.checkbox("فلتر الأسهم المتوافقة مع الشريعة فقط", value=True)

risk_mode = st.sidebar.select_slider(
    "أسلوب التداول:",
    options=["متحفظ", "متوازن", "مضارب"],
    value="متوازن"
)

if risk_mode == "متحفظ":
    min_liq, max_chg, min_turnover = 1.5, 4.0, 10.0
elif risk_mode == "متوازن":
    min_liq, max_chg, min_turnover = 1.5, 5.5, 4.0
else:
    min_liq, max_chg, min_turnover = 2.0, 8.0, 2.5

st.sidebar.divider()
st.sidebar.subheader("اضافة صفقة لمحفظتك")
with st.sidebar.form("add_stock_form", clear_on_submit=True):
    new_sym = st.text_input("كود السهم (مثل MFPC):").upper().strip()
    new_price = st.number_input("سعر الشراء:", min_value=0.01, value=10.0, step=0.1)
    new_qty = st.number_input("عدد الأسهم:", min_value=1, value=100, step=10)
    custom_target = st.number_input("الهدف السعري (اتركه 0 للحساب التلقائي):", min_value=0.0, value=0.0, step=0.1)
    custom_stop = st.number_input("وقف الخسارة (اتركه 0 للحساب التلقائي):", min_value=0.0, value=0.0, step=0.1)
    if st.form_submit_button("إضافة للمحفظة") and new_sym:
        st.session_state.portfolio.append({
            "الرمز": new_sym, "سعر_الشراء": new_price, "الكمية": new_qty,
            "الهدف_المخصص": custom_target, "الوقف_المخصص": custom_stop
        })
        save_port_to_disk()
        st.rerun()

if st.session_state.portfolio:
    port_json = json.dumps(st.session_state.portfolio, ensure_ascii=False)
    st.sidebar.download_button("حفظ ملف محفظتي", data=port_json, file_name="my_egx_portfolio.json", mime="application/json")
    if st.sidebar.button("مسح المحفظة الحالية"):
        st.session_state.portfolio = []
        st.rerun()

uploaded_port = st.sidebar.file_uploader("استرجاع محفظتي من ملف", type=["json"])
if uploaded_port is not None:
    if st.sidebar.button("تأكيد تحميل المحفظة"):
        st.session_state.portfolio = json.load(uploaded_port)
        st.rerun()
@st.cache_data(ttl=600)
def analyze_stock_news(company_name):
    try:
        clean_name = company_name.split("-")[0].strip()
        query = urllib.parse.quote(f"{clean_name} البورصة المصرية")
        rss_url = f"https://google.com{query}&hl=ar&gl=EG&ceid=EG:ar"
        feed = feedparser.parse(rss_url)
        if not feed.entries:
            return "محايد", "لا توجد أخبار حديثة"
        pos_words = ["أرباح", "نمو", "توزيع", "كوبون", "ارتفاع", "صعود", "استحواذ", "توسع", "إيرادات", "فائض", "تعاقد", "موافقة"]
        neg_words = ["خسائر", "تراجع", "هبوط", "شطب", "إيقاف", "مديونية", "غرامة", "انخفاض", "أزمة", "تحقيق", "عجز"]
        score = 0
        latest_title = feed.entries[0].title
        for entry in feed.entries[:3]:
            score += sum(1 for w in pos_words if w in entry.title)
            score -= sum(1 for w in neg_words if w in entry.title)
        if score > 0:
            return "إيجابي", latest_title[:65]
        elif score < 0:
            return "سلبي", latest_title[:65]
        return "محايد", latest_title[:65]
    except Exception:
        return "محايد", "غير متاح"

# الإضافة 3: محرك الاختبار التاريخي (Backtesting) لأي سهم
@st.cache_data(ttl=3600)
def run_stock_backtest(symbol):
    try:
        hist = yf.download(f"{symbol}.CA", period="1y", interval="1d", progress=False)
        if hist.empty or len(hist) < 40:
            return None
        if isinstance(hist.columns, pd.MultiIndex):
            hist.columns = hist.columns.get_level_values(0)
        hist["Vol_Avg"] = hist["Volume"].rolling(10).mean()
        hist["EMA20"] = hist["Close"].ewm(span=20).mean()
        hist["Future_5d"] = hist["Close"].shift(-5)
        
        # محاكاة استراتيجية اختراق السيولة فوق المتوسط
        signals = hist[(hist["Volume"] > 1.5 * hist["Vol_Avg"]) & (hist["Close"] > hist["EMA20"])].dropna(subset=["Future_5d"])
        if len(signals) == 0:
            return None
        returns = ((signals["Future_5d"] - signals["Close"]) / signals["Close"]) * 100
        win_rate = round((len(returns[returns > 0]) / len(returns)) * 100, 1)
        avg_ret = round(returns.mean(), 2)
        max_dd = round(returns.min(), 2)
        return {"عدد_الإشارات": len(signals), "نسبة_النجاح_%": win_rate, "متوسط_العائد_%": avg_ret, "أقصى_تراجع_%": max_dd}
    except Exception:
        return None

@st.cache_data(ttl=120)
def fetch_live_egx():
    url = "https://" + "scanner.tradingview" + ".com/egypt/scan"
    payload = {
        "filter": [
            {"left": "exchange", "operation": "equal", "right": "EGX"},
            {"left": "is_primary", "operation": "equal", "right": True},
            {"left": "volume", "operation": "greater", "right": 10000}
        ],
        "options": {"lang": "ar"},
        "columns": [
            "name", "description", "sector", "close", "open", "high", "low",
            "volume", "average_volume_10d_calc", "change", "RSI", "MACD.macd", "MACD.signal",
            "EMA50", "SMA200", "BB.lower", "BB.upper", "ATR",
            "price_earnings_ttm", "earnings_per_share_basic_ttm", "book_value_per_share_fq",
            "debt_to_equity", "dividend_yield_recent"
        ],
        "sort": {"sortBy": "volume", "sortOrder": "desc"},
        "range": [0, 300]
    }
    res = requests.post(url, json=payload, timeout=15).json()
    rows = [item["d"] for item in res.get("data", [])]
    cols = [
        "الرمز", "اسم_الشركة", "القطاع", "السعر", "الفتح", "الأعلى", "الأدنى",
        "حجم_التداول", "متوسط_الحجم_10أيام", "التغير_%", "RSI", "MACD", "MACD_Signal",
        "EMA50", "SMA200", "BB_Lower", "BB_Upper", "ATR",
        "مكرر_الربحية", "ربحية_السهم", "القيمة_الدفترية", "الديون_للملكية", "التوزيع_%"
    ]
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول"])
    df["القطاع"] = df["القطاع"].fillna("أخرى")
    df["السيولة_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = (df["حجم_التداول"] / df["متوسط_الحجم_10أيام"].replace(0, 1)).fillna(1.0)
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    df["ATR_Safe"] = df["ATR"].fillna(df["السعر"] * 0.03)
    
    # الإضافة 2: تحليل اتجاه السيولة المؤسسية (تجميع vs تصريف)
    cond_inst_buy = (df["مضاعف_السيولة"] >= 1.5) & (df["قوة_الإغلاق"] >= 0.60)
    cond_inst_sell = (df["مضاعف_السيولة"] >= 1.5) & (df["قوة_الإغلاق"] <= 0.35)
    df["اتجاه_المؤسسات"] = np.where(cond_inst_buy, "تجميع مؤسسي قوي", np.where(cond_inst_sell, "تصريف وبيع مؤسسي", "تداول طبيعي"))
    
    eps = df["ربحية_السهم"].fillna(0)
    bvps = df["القيمة_الدفترية"].fillna(0)
    graham_val = np.where((eps > 0) & (bvps > 0), np.sqrt(22.5 * eps * bvps), np.nan)
    df["القيمة_العادلة"] = np.round(graham_val, 2)
    df["خصم_التقييم_%"] = np.round(((df["القيمة_العادلة"] - df["السعر"]) / df["السعر"]) * 100, 1)
    
    s_liq = np.minimum(df["مضاعف_السيولة"] * 15, 40)
    s_close = df["قوة_الإغلاق"] * 25
    s_trend = np.where(df["السعر"] > df["EMA50"].fillna(0), 20, 5)
    s_macd = np.where(df["MACD"] > df["MACD_Signal"], 15, 0)
    df["درجة_الثقة_%"] = (s_liq + s_close + s_trend + s_macd).round(0).astype(int)
    return df

if st.button("تحديث البيانات وتشغيل المستشار الشامل", type="primary"):
    st.cache_data.clear()
try:
    market_df = fetch_live_egx()

    # مؤشر حرارة السوق والسيولة المؤسسية العامة
    up_stocks = len(market_df[market_df["التغير_%"] > 0])
    down_stocks = len(market_df[market_df["التغير_%"] < 0])
    market_ratio = round((up_stocks / max(up_stocks + down_stocks, 1)) * 100, 1)
    inst_acc_count = len(market_df[market_df["اتجاه_المؤسسات"] == "تجميع مؤسسي قوي"])
    
    st.info(
        f"حالة السوق المباشرة: نسبة الصعود {market_ratio}% ({up_stocks} سهم صاعد مقابل {down_stocks} هابط) | "
        f"رصد تجميع مؤسسي في {inst_acc_count} سهماً اليوم."
    )

    scan_df = market_df.copy()
    if sharia_filter:
        banned = ["بنك", "مصرف", "قروض", "تمويل", "تأمين", "قابضة مالية", "هيرميس", "سي آي كابيتال", "بلتون", "فوري"]
        scan_df = scan_df[(~scan_df["اسم_الشركة"].str.contains("|".join(banned), na=False)) & (~scan_df["القطاع"].str.contains("Finance|بنوك|مالية", case=False, na=False))]

    # حساب مستويات الدخول والأهداف ووقف الخسارة وإدارة المخاطر
    scan_df["سعر_الدخول"] = scan_df["السعر"]
    min_stop_dist = np.maximum(1.5 * scan_df["ATR_Safe"], scan_df["السعر"] * 0.025)
    scan_df["وقف_الخسارة"] = (scan_df["السعر"] - min_stop_dist).round(3)
    scan_df["الهدف_الأول"] = (scan_df["السعر"] + (2.0 * scan_df["ATR_Safe"])).round(2)
    scan_df["الهدف_الثاني"] = (scan_df["السعر"] + (3.5 * scan_df["ATR_Safe"])).round(2)
    scan_df["الهدف_الثالث"] = (scan_df["السعر"] + (5.0 * scan_df["ATR_Safe"])).round(2)
    scan_df["العائد_للمخاطرة"] = (((scan_df["الهدف_الثاني"] - scan_df["السعر"]) / (scan_df["السعر"] - scan_df["وقف_الخسارة"]).replace(0, 1))).round(2)

    # الفرص الذهبية الجاهزة للشراء
    short_term = scan_df[
        (scan_df["السيولة_مليون"] >= min_turnover) &
        (scan_df["مضاعف_السيولة"] >= min_liq) &
        (scan_df["التغير_%"].between(0.1, max_chg)) &
        (scan_df["RSI"].between(45, 70)) &
        (scan_df["العائد_للمخاطرة"] >= 2.0)
    ].sort_values(by="درجة_الثقة_%", ascending=False).head(5).copy()

    # تحليل الأخبار وحساب حجم الاستثمار الآمن لكل سهم مرشح
    if not short_term.empty:
        news_impacts, news_heads, rec_shares, rec_costs, reasons = [], [], [], [], []
        risk_budget = cash_available * (max_risk_pct / 100)
        for _, r in short_term.iterrows():
            imp, head = analyze_stock_news(r["اسم_الشركة"])
            news_impacts.append(imp)
            news_heads.append(head)
            
            # إدارة المخاطر: تحجيم الصفقة حسب وقف الخسارة وبحد أقصى 20% من رأس المال
            loss_per_share = max(r["سعر_الدخول"] - r["وقف_الخسارة"], 0.01)
            safe_qty = int(min(risk_budget / loss_per_share, (cash_available * 0.20) / r["سعر_الدخول"]))
            rec_shares.append(safe_qty)
            rec_costs.append(round(safe_qty * r["سعر_الدخول"], 0))
            reasons.append(f"{r['اتجاه_المؤسسات']} ({r['مضاعف_السيولة']:.1f}x) + خبر {imp}")
            
        short_term["تأثير_الأخبار"] = news_impacts
        short_term["أحدث_خبر"] = news_heads
        short_term["الكمية_الآمنة"] = rec_shares
        short_term["التكلفة_جنيه"] = rec_costs
        short_term["سبب_التوصية"] = reasons
        short_term["المدة_المتوقعة"] = "3 - 10 جلسات"
        safe_short = short_term[~short_term["تأثير_الأخبار"].str.contains("سلبي")].copy()
        safe_short["نقاط_الأخبار"] = np.where(safe_short["تأثير_الأخبار"] == "إيجابي", 10, 0)
        safe_short = safe_short.sort_values(by=["نقاط_الأخبار", "درجة_الثقة_%"], ascending=False)
    else:
        safe_short = pd.DataFrame()

    # الإضافة 1: نظام الإنذار المبكر (تجميع صامت قبل الانطلاق)
    early_warning_df = scan_df[
        (scan_df["السيولة_مليون"] >= 2.5) &
        (scan_df["مضاعف_السيولة"] >= 1.4) &
        (scan_df["التغير_%"].between(-0.5, 1.8)) &
        (scan_df["قوة_الإغلاق"] >= 0.65) &
        (scan_df["RSI"].between(40, 62))
    ].sort_values(by="مضاعف_السيولة", ascending=False).head(6).copy()

    # تحليل المحفظة الشخصية والتنبيهات التلقائية
    port_records = []
    total_invested, total_current = 0.0, 0.0
    alerts_list = []

    hold_candidates = []
    for item in st.session_state.portfolio:
        sym, buy_p, qty = item["الرمز"], item["سعر_الشراء"], item["الكمية"]
        cost = buy_p * qty
        total_invested += cost
        match = market_df[market_df["الرمز"] == sym]
        if not match.empty:
            row = match.iloc[0]
            curr_p = row["السعر"]
            val = curr_p * qty
            total_current += val
            pnl = val - cost
            pnl_pct = ((curr_p - buy_p) / buy_p) * 100
            
            stop_p = item.get("الوقف_المخصص", 0.0) if item.get("الوقف_المخصص", 0.0) > 0 else round(buy_p - (1.5 * row["ATR_Safe"]), 2)
            target_p = item.get("الهدف_المخصص", 0.0) if item.get("الهدف_المخصص", 0.0) > 0 else round(buy_p + (2.5 * row["ATR_Safe"]), 2)

            if curr_p <= stop_p:
                decision = "تنبيه بيع فوري (كسر وقف الخسارة)"
                alerts_list.append(f"🔴 بيع {sym}: السعر ({curr_p}) كسر وقف الخسارة ({stop_p})")
            elif curr_p >= target_p or row["RSI"] >= 73:
                decision = "تنبيه جني أرباح (وصل للهدف)"
                alerts_list.append(f"🟢 بيع {sym}: السعر ({curr_p}) حقق الهدف ({target_p})")
            else:
                decision = "احتفظ (في مسار الهدف)"
                hold_candidates.append((row["درجة_الثقة_%"], f"**{sym}** (عائد حالي `{pnl_pct:+.1f}%` | متبقي للهدف `{target_p}` ج.م)"))

            port_records.append({
                "الرمز": sym, "سعر_الشراء": buy_p, "السعر_الحالي": curr_p, "الكمية": qty,
                "الربح_الخسارة_جنيه": round(pnl, 1), "العائد_%": round(pnl_pct, 2),
                "وقف_الخسارة": stop_p, "الهدف": target_p, "التنبيه_والقرار": decision
            })

    hold_candidates.sort(key=lambda x: x[0], reverse=True)
    if hold_candidates:
        st.success(f"💎 **أفضل سهم للاحتفاظ به في محفظتك حالياً:** {hold_candidates[0][1]} | مصدر البيانات: EGX/TradingView ({datetime.now().strftime('%H:%M')})")
    # الإضافة 5: عرض التنبيهات التلقائية وخلاصة القرارات النهائية
    if alerts_list:
        for al in alerts_list:
            st.error(al)

    st.subheader("التقرير اليومي الموحد للمستشار الذكي (قرارات جاهزة للتنفيذ)")

    wait_list_df = scan_df[(scan_df["السيولة_مليون"] >= 2.5) & (scan_df["مضاعف_السيولة"].between(1.2, 1.5)) & (scan_df["RSI"].between(45, 60))].head(4)
    market_sell_df = market_df[(market_df["RSI"] > 75) | (market_df["اتجاه_المؤسسات"] == "تصريف وبيع مؤسسي")].head(4)

    col_buy, col_wait, col_sell = st.columns(3)
    with col_buy:
        if not safe_short.empty:
            buy_lines = [f"- **{r['الرمز']}**: دخول `{r['سعر_الدخول']}` | هدف1 `{r['الهدف_الأول']}` | هدف2 `{r['الهدف_الثاني']}` | وقف `{r['وقف_الخسارة']}` ({r['المدة_المتوقعة']})" for _, r in safe_short.head(3).iterrows()]
            st.success("**1. أفضل الأسهم للشراء الآن:**\n\n" + "\n\n".join(buy_lines))
        else:
            st.info("**1. أفضل الأسهم للشراء الآن:**\n\nلا توجد فرص مطابقة لشروط الأمان حالياً. الاحتفاظ بالكاش أفضل.")

    with col_wait:
        if not wait_list_df.empty:
            wait_lines = [f"- **{r['الرمز']}** ({r['السعر']} ج.م): سيولة `{r['مضاعف_السيولة']:.1f}x` - بانتظار اختراق المقاومة" for _, r in wait_list_df.iterrows()]
            st.warning("**2. أسهم تستحق الانتظار والمراقبة:**\n\n" + "\n\n".join(wait_lines))
        else:
            st.warning("**2. أسهم تستحق الانتظار:**\n\nلا توجد أسهم في منطقة التجميع المبكر حالياً.")

    with col_sell:
        port_sells = [a for a in alerts_list]
        mkt_sells = [f"- **{r['الرمز']}** ({r['السعر']} ج.م): {r['اتجاه_المؤسسات']} (RSI: {r['RSI']:.0f})" for _, r in market_sell_df.iterrows()]
        all_sells = port_sells + mkt_sells
        st.error("**3. أسهم للبيع أو التجنب الفوري:**\n\n" + ("\n\n".join(all_sells[:4]) if all_sells else "لا توجد إشارات بيع حادة حالياً."))

    if not safe_short.empty:
        num_picks = min(len(safe_short), 3)
        per_stock_budget = round((cash_available * 0.80) / num_picks, 0)
        st.info(
            f"**خطة توزيع رأس المال المقترحة ({cash_available:,.0f} ج.م):** "
            f"استثمر **{cash_available * 0.80:,.0f} ج.م** موزعة بالتساوي على أفضل **{num_picks}** فرص "
            f"(بواقع **{per_stock_budget:,.0f} ج.م** لكل سهم)، واحتفظ بـ **{cash_available * 0.20:,.0f} ج.م** كاش للطوارئ."
        )

        c_btn1, c_btn2 = st.columns(2)
        with c_btn1:
            if st.button("تثبيت توصيات اليوم في سجل الأداء لمتابعة نتائجها", key="save_recs_btn"):
                today_str = datetime.now().strftime("%Y-%m-%d")
                existing = {(r["التاريخ"], r["الرمز"]) for r in st.session_state.recs_history}
                for _, r in safe_short.iterrows():
                    if (today_str, r["الرمز"]) not in existing:
                        st.session_state.recs_history.append({
                            "التاريخ": today_str, "الرمز": r["الرمز"], "سعر_التوصية": float(r["سعر_الدخول"]),
                            "الهدف": float(r["الهدف_الأول"]), "وقف_الخسارة": float(r["وقف_الخسارة"])
                        })
                save_recs_to_disk()
                st.success("تم حفظ التوصيات في السجل بنجاح!")

        with c_btn2:
            report_txt = f"التقرير اليومي للمستشار الذكي - {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
            report_txt += f"رأس المال: {cash_available} ج.م | الكاش الاحتياطي: {cash_available*0.20:.0f} ج.م\n\n"
            report_txt += "أفضل فرص الشراء:\n"
            for _, r in safe_short.iterrows():
                report_txt += f"- {r['الرمز']} ({r['اسم_الشركة']}): دخول {r['سعر_الدخول']} | هدف1 {r['الهدف_الأول']} | هدف2 {r['الهدف_الثاني']} | وقف {r['وقف_الخسارة']} | الكمية الآمنة {r['الكمية_الآمنة']} سهم\n"
            st.download_button("تحميل التقرير اليومي كملف نصي", data=report_txt, file_name="EGX_Daily_Report.txt", mime="text/plain")

    st.divider()
    if not safe_short.empty:
        top = safe_short.iloc[0]
        st.success(
            f"أقوى توصية شراء الآن: **{top['الرمز']}** ({top['اسم_الشركة']}) | "
            f"درجة الثقة: **{top['درجة_الثقة_%']}%** | سعر الدخول: **{top['سعر_الدخول']}** ج.م | "
            f"الأهداف: **{top['الهدف_الأول']}** ثم **{top['الهدف_الثاني']}** | وقف الخسارة: **{top['وقف_الخسارة']}** | "
            f"الكمية الآمنة لمحفظتك: **{top['الكمية_الآمنة']} سهم** (بتكلفة {top['التكلفة_جنيه']:,.0f} ج.م)"
        )
        
        if st.button("تثبيت توصيات اليوم في سجل الأداء لمتابعة نتائجها"):
            today_str = datetime.now().strftime("%Y-%m-%d")
            existing = {(r["التاريخ"], r["الرمز"]) for r in st.session_state.recs_history}
            for _, r in safe_short.iterrows():
                if (today_str, r["الرمز"]) not in existing:
                    st.session_state.recs_history.append({
                        "التاريخ": today_str, "الرمز": r["الرمز"], "سعر_التوصية": float(r["سعر_الدخول"]),
                        "الهدف": float(r["الهدف_الأول"]), "وقف_الخسارة": float(r["وقف_الخسارة"])
                    })
            save_recs_to_disk()
            st.success("تم حفظ التوصيات في السجل بنجاح!")
    else:
        st.warning("لا توجد فرص شراء تحقق معايير الأمان والعائد إلى المخاطرة (2:1) حالياً. الاحتفاظ بالكاش أفضل.")

    st.divider()

    # التبويبات النهائية المتكاملة
    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "خلاصة التوصيات وإدارة المخاطر",
        "نظام الإنذار المبكر",
        "الاختبار التاريخي (Backtesting)",
        "سجل تقييم التوصيات",
        "محفظتي الشخصية",
        "خريطة السيولة والقطاعات"
    ])

    with tab1:
        if not safe_short.empty:
            cols_main = [
                "الرمز", "اسم_الشركة", "درجة_الثقة_%", "سعر_الدخول", "الهدف_الأول",
                "الهدف_الثاني", "الهدف_الثالث", "وقف_الخسارة", "الكمية_الآمنة",
                "التكلفة_جنيه", "المدة_المتوقعة", "سبب_التوصية"
            ]
            st.dataframe(safe_short[cols_main], use_container_width=True, hide_index=True)

        st.markdown("### فرص الاستثمار المتوسط والطويل (قيمة عادلة وتوزيعات)")
        long_df = scan_df[(scan_df["مكرر_الربحية"] > 0) & (scan_df["مكرر_الربحية"] <= 13) & (scan_df["خصم_التقييم_%"].fillna(0) >= 10) & (scan_df["السيولة_مليون"] >= 2.0)].head(5)
        if not long_df.empty:
            st.dataframe(long_df[["الرمز", "اسم_الشركة", "القطاع", "السعر", "القيمة_العادلة", "خصم_التقييم_%", "مكرر_الربحية", "التوزيع_%"]].round(2), use_container_width=True, hide_index=True)

    with tab2:
        st.subheader("رادار الإنذار المبكر (أسهم تشهد تجميعاً مؤسسياً صامتاً قبل الانطلاق)")
        st.caption("المعيار: سيولة مرتفعة (>1.4x) + إغلاق قرب القمة + السعر لم يرتفع بعد بأكثر من 1.8%")
        if not early_warning_df.empty:
            st.dataframe(early_warning_df[["الرمز", "اسم_الشركة", "القطاع", "السعر", "التغير_%", "مضاعف_السيولة", "السيولة_مليون", "اتجاه_المؤسسات", "الهدف_الأول", "وقف_الخسارة"]].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد إشارات تجميع صامت مطابقة حالياً.")

    with tab3:
        st.subheader("اختبار أداء الاستراتيجية على البيانات التاريخية (آخر 12 شهراً)")
        test_list = safe_short["الرمز"].tolist() if not safe_short.empty else scan_df.head(20)["الرمز"].tolist()
        sel_bt = st.selectbox("اختر سهماً لاختبار نسبة نجاح الاستراتيجية عليه تاريخياً:", test_list)
        bt_res = run_stock_backtest(sel_bt)
        if bt_res:
            b1, b2, b3, b4 = st.columns(4)
            b1.metric("عدد الإشارات التاريخية", f"{bt_res['عدد_الإشارات']} إشارة")
            b2.metric("نسبة النجاح التاريخية", f"{bt_res['نسبة_النجاح_%']}%")
            b3.metric("متوسط العائد خلال أسبوع", f"{bt_res['متوسط_العائد_%']}%")
            b4.metric("أقصى تراجع مسجل", f"{bt_res['أقصى_تراجع_%']}%")
        else:
            st.warning("البيانات التاريخية غير كافية لإجراء الاختبار على هذا الرمز.")

        # الرسم البياني التفاعلي
        s_row = market_df[market_df["الرمز"] == sel_bt].iloc[0]
        hist = yf.download(f"{sel_bt}.CA", period="6mo", interval="1d", progress=False)
        if not hist.empty:
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)
            fig = go.Figure()
            fig.add_trace(go.Candlestick(x=hist.index, open=hist['Open'], high=hist['High'], low=hist['Low'], close=hist['Close'], name=sel_bt))
            fig.add_hline(y=round(s_row["السعر"] + 2.0 * s_row["ATR_Safe"], 2), line_dash="dash", line_color="green", annotation_text="الهدف")
            fig.add_hline(y=round(s_row["السعر"] - 1.5 * s_row["ATR_Safe"], 2), line_dash="dash", line_color="red", annotation_text="وقف الخسارة")
            fig.update_layout(height=420, xaxis_rangeslider_visible=False, title=f"الشارت التاريخي لسهم {sel_bt}")
            st.plotly_chart(fig, use_container_width=True)

    with tab4:
        st.subheader("التقييم المستمر للتوصيات السابقة بالأرقام الحية")
        if not st.session_state.recs_history:
            st.info("لا توجد توصيات مسجلة بعد. اضغط على زر (تثبيت توصيات اليوم في سجل الأداء) لبدء التقييم.")
        else:
            eval_rows, wins, total_r = [], 0, 0
            for rec in st.session_state.recs_history:
                m_row = market_df[market_df["الرمز"] == rec["الرمز"]]
                if not m_row.empty:
                    live_p = float(m_row.iloc[0]["السعر"])
                    chg = round(((live_p - rec["سعر_التوصية"]) / rec["سعر_التوصية"]) * 100, 2)
                    total_r += 1
                    target_val = rec.get("الهدف", rec.get("الهدف_الأول", rec["سعر_التوصية"] * 1.05))
                    if live_p >= target_val:
                        wins += 1
                        st_txt = "ناجحة (حققت الهدف)"
                    elif chg > 0:
                        wins += 1
                        st_txt = "مفتوحة (رابحة حاليا)"

                    elif live_p <= rec["وقف_الخسارة"]:
                        st_txt = "ضربت وقف الخسارة"
                    else:
                        st_txt = "تحت سعر الدخول"
                    eval_rows.append({"التاريخ": rec["التاريخ"], "الرمز": rec["الرمز"], "سعر_التوصية": rec["سعر_التوصية"], "السعر_الحالي": live_p, "العائد_%": chg, "النتيجة": st_txt})
            st.metric("نسبة نجاح توصيات النظام", f"{round((wins/max(total_r,1))*100, 1)}%", f"من إجمالي {total_r} توصية")
            st.dataframe(pd.DataFrame(eval_rows), use_container_width=True, hide_index=True)

    with tab5:
        total_val = total_current + cash_available
        total_pnl = total_current - total_invested
        p1, p2, p3 = st.columns(3)
        p1.metric("إجمالي المحفظة + الكاش", f"{total_val:,.0f} ج.م")
        p2.metric("صافي الربح / الخسارة", f"{total_pnl:,.0f} ج.م")
        p3.metric("الكاش المتاح", f"{cash_available:,.0f} ج.م")
        if port_records:
            st.dataframe(pd.DataFrame(port_records), use_container_width=True, hide_index=True)
        else:
            st.info("أضف أسهمك من القائمة الجانبية لتتبع أرباحها وتلقي تنبيهات البيع التلقائية.")

    with tab6:
        sec_df = market_df.groupby("القطاع").agg(إجمالي_السيولة_مليون=("السيولة_مليون", "sum"), متوسط_التغير=("التغير_%", "mean"), عدد_الأسهم=("الرمز", "count")).sort_values(by="إجمالي_السيولة_مليون", ascending=False).reset_index()
        st.bar_chart(data=sec_df.set_index("القطاع")["إجمالي_السيولة_مليون"])
        st.dataframe(sec_df.round(2), use_container_width=True, hide_index=True)

except Exception as e:
    st.error(f"حدث خطأ تقني: {e}")
