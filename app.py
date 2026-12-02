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

st.set_page_config(page_title="EGX AI Investment Advisor", layout="wide")

st.title("المستشار الاستثماري الذكي وإدارة المحافظ - البورصة المصرية")
st.caption(f"توقيت الفحص المباشر: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | بيانات حية وتحليل مالي وفني وإخباري")

# تهيئة ذاكرة المحفظة وسجل التوصيات
if "portfolio" not in st.session_state:
    st.session_state.portfolio = []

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

# القائمة الجانبية (إدارة المحفظة والحفظ الدائم)
st.sidebar.header("ادارة المحفظة والحفظ الدائم")
cash_available = st.sidebar.number_input("الكاش المتاح (جنيه):", min_value=0, max_value=50000000, value=25000, step=1000)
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
st.sidebar.subheader("اضافة صفقة جديدة لمحفظتك")
with st.sidebar.form("add_stock_form", clear_on_submit=True):
    new_sym = st.text_input("كود السهم (مثل MFPC):").upper().strip()
    new_price = st.number_input("سعر الشراء:", min_value=0.01, value=10.0, step=0.1)
    new_qty = st.number_input("عدد الأسهم:", min_value=1, value=100, step=10)
    if st.form_submit_button("إضافة للمحفظة") and new_sym:
        st.session_state.portfolio.append({"الرمز": new_sym, "سعر_الشراء": new_price, "الكمية": new_qty})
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
# الإضافة 1: محرك تحليل الأخبار وتأثيرها الحقيقي على كل سهم
@st.cache_data(ttl=600)
def analyze_stock_news(company_name, symbol):
    try:
        clean_name = company_name.split("-")[0].strip()
        query = urllib.parse.quote(f"{clean_name} البورصة المصرية")
        rss_url = f"https://google.com{query}&hl=ar&gl=EG&ceid=EG:ar"
        feed = feedparser.parse(rss_url)
        if not feed.entries:
            return "محايد (لا توجد أخبار حديثة)", "لم ترصد إفصاحات مؤثرة اليوم"
        
        pos_words = ["أرباح", "نمو", "توزيع", "كوبون", "ارتفاع", "صعود", "استحواذ", "توسع", "إيرادات", "فائض", "تعاقد", "موافقة"]
        neg_words = ["خسائر", "تراجع", "هبوط", "شطب", "إيقاف", "مديونية", "غرامة", "انخفاض", "أزمة", "تحقيق", "عجز"]
        
        score = 0
        latest_title = feed.entries[0].title
        for entry in feed.entries[:3]:
            title = entry.title
            score += sum(1 for w in pos_words if w in title)
            score -= sum(1 for w in neg_words if w in title)
            
        if score > 0:
            return "إيجابي (داعم للصعود)", latest_title[:75]
        elif score < 0:
            return "سلبي (تحذير مخاطر)", latest_title[:75]
        else:
            return "محايد (تأثير محدود)", latest_title[:75]
    except Exception:
        return "محايد (تعذر جلب الخبر)", "غير متاح"

@st.cache_data(ttl=120)
def fetch_live_egx():
    url = "https://" + "scanner.tradingview" + ".com/egypt/scan"
    payload = {
        "filter": [
            {"left": "exchange", "operation": "equal", "right": "EGX"},
            {"left": "is_primary", "operation": "equal", "right": True},
            {"left": "volume", "operation": "greater", "right": 1000}
        ],
        "options": {"lang": "ar"},
        "columns": [
            "name", "description", "sector", "close", "open", "high", "low",
            "volume", "average_volume_10d_calc", "change", "RSI", "MACD.macd", "MACD.signal",
            "EMA50", "SMA200", "BB.lower", "BB.upper", "ATR",
            "price_earnings_ttm", "earnings_per_share_basic_ttm", "book_value_per_share_fq",
            "debt_to_equity", "net_margin", "dividend_yield_recent"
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
        "مكرر_الربحية", "ربحية_السهم", "القيمة_الدفترية", "الديون_للملكية", "هامش_الربح_%", "التوزيع_%"
    ]
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول"])
    df["القطاع"] = df["القطاع"].fillna("أخرى")
    df["السيولة_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = (df["حجم_التداول"] / df["متوسط_الحجم_10أيام"].replace(0, 1)).fillna(1.0)
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    df["ATR_Safe"] = df["ATR"].fillna(df["السعر"] * 0.03)
    
    # حساب القيمة العادلة (معادلة جراهام)
    eps = df["ربحية_السهم"].fillna(0)
    bvps = df["القيمة_الدفترية"].fillna(0)
    graham_val = np.where((eps > 0) & (bvps > 0), np.sqrt(22.5 * eps * bvps), np.nan)
    df["القيمة_العادلة"] = np.round(graham_val, 2)
    df["خصم_التقييم_%"] = np.round(((df["القيمة_العادلة"] - df["السعر"]) / df["السعر"]) * 100, 1)
    
    # الإضافة 2: التقييم الكمي الفعلي والمقارنة القطاعية (Peer Comparison)
    s_liq = np.minimum(df["مضاعف_السيولة"] * 15, 40)
    s_close = df["قوة_الإغلاق"] * 25
    s_trend = np.where(df["السعر"] > df["EMA50"].fillna(0), 20, 5)
    s_macd = np.where(df["MACD"] > df["MACD_Signal"], 15, 0)
    df["التقييم_الفني_%"] = (s_liq + s_close + s_trend + s_macd).round(0).astype(int)
    
    # ترتيب الشركة مقارنة بمنافسيها في نفس القطاع
    df["ترتيب_القطاع"] = df.groupby("القطاع")["التقييم_الفني_%"].rank(ascending=False, method="min").astype(int)
    df["إجمالي_القطاع"] = df.groupby("القطاع")["الرمز"].transform("count")
    df["المقارنة_القطاعية"] = df["ترتيب_القطاع"].astype(str) + " من " + df["إجمالي_القطاع"].astype(str)
    return df

if st.button("تحديث البيانات وتشغيل المستشار الذكي", type="primary"):
    st.cache_data.clear()
try:
    market_df = fetch_live_egx()

    # مؤشر حرارة السوق
    up_stocks = len(market_df[market_df["التغير_%"] > 0])
    down_stocks = len(market_df[market_df["التغير_%"] < 0])
    market_ratio = round((up_stocks / max(up_stocks + down_stocks, 1)) * 100, 1)
    if market_ratio >= 60:
        mood_text = f"صاعد وقوي ({market_ratio}% خضراء) - بيئة ممتازة للشراء"
    elif market_ratio >= 40:
        mood_text = f"متذبذب ({market_ratio}% صاعد) - انتق الأسهم عالية السيولة فقط"
    else:
        mood_text = f"هابط ({market_ratio}% فقط صاعد) - احذر وقلل حجم صفقاتك"
    st.info(f"مؤشر حرارة البورصة المصرية اليوم: {mood_text}")

    scan_df = market_df.copy()
    if sharia_filter:
        banned = ["بنك", "مصرف", "قروض", "تمويل", "تأمين", "قابضة مالية", "هيرميس", "سي آي كابيتال", "بلتون", "فوري"]
        scan_df = scan_df[(~scan_df["اسم_الشركة"].str.contains("|".join(banned), na=False)) & (~scan_df["القطاع"].str.contains("Finance|بنوك|مالية", case=False, na=False))]

    # إضافة مستويات الدخول والأهداف ووقف الخسارة لجميع الأسهم النشطة
    scan_df["سعر_الدخول"] = scan_df["السعر"]
    scan_df["وقف_الخسارة"] = (scan_df["السعر"] - (1.5 * scan_df["ATR_Safe"])).round(2)
    scan_df["الهدف_الأول"] = (scan_df["السعر"] + (2.0 * scan_df["ATR_Safe"])).round(2)
    scan_df["الهدف_الثاني"] = (scan_df["السعر"] + (3.5 * scan_df["ATR_Safe"])).round(2)
    scan_df["الهدف_الثالث"] = (scan_df["السعر"] + (5.0 * scan_df["ATR_Safe"])).round(2)
    scan_df["العائد_للمخاطرة"] = (((scan_df["الهدف_الثاني"] - scan_df["السعر"]) / (scan_df["السعر"] - scan_df["وقف_الخسارة"]).replace(0, 1))).round(2)

    # التصنيف الثلاثي المبني على معايير حقيقية
    short_term = scan_df[
        (scan_df["السيولة_مليون"] >= min_turnover) &
        (scan_df["مضاعف_السيولة"] >= min_liq) &
        (scan_df["التغير_%"].between(0.1, max_chg)) &
        (scan_df["RSI"].between(45, 70)) &
        (scan_df["العائد_للمخاطرة"] >= 2.0)
    ].sort_values(by="التقييم_الفني_%", ascending=False).head(5).copy()

    med_term = scan_df[
        (scan_df["السيولة_مليون"] >= 3.0) &
        (scan_df["السعر"] > scan_df["EMA50"].fillna(0)) &
        (scan_df["EMA50"].fillna(0) > scan_df["SMA200"].fillna(0)) &
        (scan_df["مكرر_الربحية"] > 0) &
        (scan_df["العائد_للمخاطرة"] >= 2.0)
    ].sort_values(by="مضاعف_السيولة", ascending=False).head(5).copy()

    long_term = scan_df[
        (scan_df["السيولة_مليون"] >= 2.0) &
        (scan_df["مكرر_الربحية"] > 0) &
        (scan_df["مكرر_الربحية"] <= 13) &
        (scan_df["الديون_للملكية"].fillna(0.5) < 1.5) &
        (scan_df["خصم_التقييم_%"].fillna(0) >= 10)
    ].sort_values(by="خصم_التقييم_%", ascending=False).head(5).copy()

    # تحليل الأخبار لأفضل الفرص قصيرة الأجل تلقائياً
    if not short_term.empty:
        news_impacts, news_headlines = [], []
        for _, r in short_term.iterrows():
            imp, head = analyze_stock_news(r["اسم_الشركة"], r["الرمز"])
            news_impacts.append(imp)
            news_headlines.append(head)
        short_term["تأثير_الأخبار"] = news_impacts
        short_term["أحدث_خبر"] = news_headlines
        # استبعاد أي سهم عليه أخبار سلبية مؤكدة
        safe_short = short_term[~short_term["تأثير_الأخبار"].str.contains("سلبي")].copy()
    else:
        safe_short = pd.DataFrame()

    # تحليل محفظتك الحالية
    port_records = []
    total_invested, total_current = 0.0, 0.0
    sell_list, hold_list, swap_list = [], [], []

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
            stop_p = round(buy_p - (1.5 * row["ATR_Safe"]), 2)
            target_p = round(buy_p + (2.5 * row["ATR_Safe"]), 2)

            if curr_p <= stop_p or pnl_pct <= -5.0:
                decision, reason = "بيع فورا (وقف خسارة)", f"كسر مستوى الأمان ({stop_p})"
                sell_list.append(sym)
            elif curr_p >= target_p or row["RSI"] >= 73:
                decision, reason = "بيع لجني الأرباح", f"وصل للهدف ({target_p})"
                sell_list.append(sym)
            elif not safe_short.empty and (safe_short.iloc[0]["التقييم_الفني_%"] - row["التقييم_الفني_%"] >= 25) and pnl_pct < 2.0:
                best_alt = safe_short.iloc[0]["الرمز"]
                decision, reason = f"استبدل بـ ({best_alt})", f"سهمك راكد بينما {best_alt} يتفوق فنيا وإخباريا"
                swap_list.append(f"{sym} -> {best_alt}")
            else:
                decision, reason = "احتفظ (Hold)", f"في مسار آمن نحو الهدف ({target_p})"
                hold_list.append(sym)

            port_records.append({
                "الرمز": sym, "سعر_الشراء": buy_p, "السعر_الحالي": curr_p, "الكمية": qty,
                "الربح_الخسارة_جنيه": round(pnl, 1), "العائد_%": round(pnl_pct, 2),
                "وقف_الخسارة": stop_p, "الهدف": target_p, "القرار_الذكي": decision, "السبب": reason
            })

    total_portfolio_value = total_current + cash_available
    total_pnl = total_current - total_invested
    # الإضافة 4: التقرير اليومي التلقائي والقرارات النهائية
    st.subheader("التقرير اليومي التلقائي للمستشار الذكي")
    
    watch_df = scan_df[(scan_df["السيولة_مليون"] >= 3.0) & (scan_df["مضاعف_السيولة"].between(1.2, 1.5)) & (scan_df["RSI"].between(45, 60))].head(5)
    avoid_df = market_df[(market_df["RSI"] > 75) | ((market_df["RSI"] < 30) & (market_df["مكرر_الربحية"] < 0))].head(5)

    c_buy, c_wait, c_avoid = st.columns(3)
    with c_buy:
        if not safe_short.empty:
            top = safe_short.iloc[0]
            st.success(f"أفضل فرص الشراء اليوم:\n\n1. **{top['الرمز']}** (دخول: {top['سعر_الدخول']} | هدف: {top['الهدف_الأول']} | وقف: {top['وقف_الخسارة']})\n\nتأثير الأخبار: {top['تأثير_الأخبار']}")
        else:
            st.info("أفضل فرص الشراء اليوم:\n\nلا توجد فرصة مطابقة لجميع شروط الأمان حاليا.")
    with c_wait:
        wait_syms = ", ".join(watch_df["الرمز"].tolist()) if not watch_df.empty else "لا يوجد"
        st.warning(f"أسهم تستحق الانتظار والمراقبة:\n\n{wait_syms}\n\n(تجمع سيولة وتقترب من نقطة الاختراق)")
    with c_avoid:
        avoid_syms = ", ".join(avoid_df["الرمز"].tolist()) if not avoid_df.empty else "لا يوجد"
        st.error(f"أسهم يجب تجنبها اليوم:\n\n{avoid_syms}\n\n(تشبع شرائي خطير أو تدهور مالي)")

    # زر تسجيل توصيات اليوم في سجل التقييم التاريخي
    if not safe_short.empty:
        if st.button("تسجيل توصيات اليوم في سجل التقييم لمتابعة نتائجها مستقبلا"):
            today_str = datetime.now().strftime("%Y-%m-%d")
            existing_keys = {(r["التاريخ"], r["الرمز"]) for r in st.session_state.recs_history}
            added_count = 0
            for _, r in safe_short.iterrows():
                if (today_str, r["الرمز"]) not in existing_keys:
                    st.session_state.recs_history.append({
                        "التاريخ": today_str,
                        "الرمز": r["الرمز"],
                        "اسم_الشركة": r["اسم_الشركة"],
                        "سعر_التوصية": float(r["سعر_الدخول"]),
                        "الهدف_الأول": float(r["الهدف_الأول"]),
                        "وقف_الخسارة": float(r["وقف_الخسارة"])
                    })
                    added_count += 1
            save_recs_to_disk()
            st.success(f"تم تسجيل {added_count} توصية جديدة بنجاح في سجل المتابعة!")

    st.divider()

    # التبويبات الشاملة (تحافظ على كل الوظائف القديمة + الجديدة)
    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "فرص الاستثمار (قصير/متوسط/طويل)",
        "سجل وتقييم التوصيات السابقة",
        "محفظتي الشخصية",
        "القيمة العادلة والارتداد",
        "الفحص البصري (الشارت)",
        "خريطة القطاعات"
    ])

    with tab1:
        st.markdown("### 1. استثمار قصير الأجل (مضاربة وزخم مدعوم بالأخبار والسيولة)")
        if not safe_short.empty:
            cols_s = ["الرمز", "اسم_الشركة", "المقارنة_القطاعية", "سعر_الدخول", "الهدف_الأول", "الهدف_الثاني", "الهدف_الثالث", "وقف_الخسارة", "العائد_للمخاطرة", "تأثير_الأخبار", "أحدث_خبر"]
            st.dataframe(safe_short[cols_s], use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد فرص قصيرة الأجل آمنة حاليا.")

        st.markdown("### 2. استثمار متوسط الأجل (1 - 3 أشهر | اتجاه صاعد مؤكد)")
        if not med_term.empty:
            cols_m = ["الرمز", "اسم_الشركة", "القطاع", "المقارنة_القطاعية", "سعر_الدخول", "الهدف_الأول", "الهدف_الثاني", "وقف_الخسارة", "مكرر_الربحية"]
            st.dataframe(med_term[cols_m].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد فرص متوسطة الأجل مطابقة حاليا.")

        st.markdown("### 3. استثمار طويل الأجل (6+ أشهر | قيمة عادلة وتوزيعات نقدية)")
        if not long_term.empty:
            cols_l = ["الرمز", "اسم_الشركة", "القطاع", "السعر", "القيمة_العادلة", "خصم_التقييم_%", "مكرر_الربحية", "التوزيع_%", "الديون_للملكية"]
            st.dataframe(long_term[cols_l].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد فرص طويلة الأجل مطابقة حاليا.")

    with tab2:
        st.subheader("تقييم أداء التوصيات السابقة بالأرقام الحية")
        if not st.session_state.recs_history:
            st.info("السجل فارغ حاليا. اضغط على زر (تسجيل توصيات اليوم في سجل التقييم) بالأعلى لبدء تتبع دقة النظام.")
        else:
            eval_rows = []
            wins, closed_trades = 0, 0
            for rec in st.session_state.recs_history:
                m_row = market_df[market_df["الرمز"] == rec["الرمز"]]
                if not m_row.empty:
                    live_p = float(m_row.iloc[0]["السعر"])
                    chg_pct = round(((live_p - rec["سعر_التوصية"]) / rec["سعر_التوصية"]) * 100, 2)
                    if live_p >= rec["الهدف_الأول"]:
                        status = "ناجحة (حققت الهدف)"
                        wins += 1
                        closed_trades += 1
                    elif live_p <= rec["وقف_الخسارة"]:
                        status = "خاسرة (ضربت الوقف)"
                        closed_trades += 1
                    elif chg_pct > 0:
                        status = "مفتوحة (رابحة حاليا)"
                        wins += 1
                        closed_trades += 1
                    else:
                        status = "مفتوحة (تحت سعر الدخول)"
                        closed_trades += 1
                    eval_rows.append({
                        "التاريخ": rec["التاريخ"], "الرمز": rec["الرمز"], "سعر_التوصية": rec["سعر_التوصية"],
                        "السعر_الحالي": live_p, "الهدف": rec["الهدف_الأول"], "وقف_الخسارة": rec["وقف_الخسارة"],
                        "العائد_الفعلي_%": chg_pct, "الحالة": status
                    })
            win_rate = round((wins / max(closed_trades, 1)) * 100, 1)
            st.metric("نسبة نجاح توصيات النظام حتى الآن", f"{win_rate}%", f"من إجمالي {len(eval_rows)} توصية مسجلة")
            st.dataframe(pd.DataFrame(eval_rows), use_container_width=True, hide_index=True)

    with tab3:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("إجمالي المحفظة + الكاش", f"{total_portfolio_value:,.0f} ج.م")
        m2.metric("صافي الربح / الخسارة", f"{total_pnl:,.0f} ج.م", f"{round((total_pnl/max(total_invested,1))*100, 2)}%")
        m3.metric("قيمة الأسهم الحالية", f"{total_current:,.0f} ج.م")
        m4.metric("الكاش المتاح", f"{cash_available:,.0f} ج.م")
        if port_records:
            st.dataframe(pd.DataFrame(port_records), use_container_width=True, hide_index=True)
        else:
            st.info("أضف أسهمك من القائمة الجانبية لمتابعتها وتحديد موعد بيعها.")

    with tab4:
        st.subheader("أسهم القيمة العادلة والارتداد من القيعان")
        rebound_df = scan_df[(scan_df["RSI"] <= 38) & (scan_df["مكرر_الربحية"] > 0) & (scan_df["السيولة_مليون"] >= 2.0)]
        if not rebound_df.empty:
            st.dataframe(rebound_df[["الرمز", "اسم_الشركة", "السعر", "RSI", "القيمة_العادلة", "مكرر_الربحية", "السيولة_مليون"]].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد أسهم في تشبع بيعي متطرف حاليا.")

    with tab5:
        chart_options = safe_short["الرمز"].tolist() if not safe_short.empty else scan_df.head(25)["الرمز"].tolist()
        sel = st.selectbox("اختر سهما لعرض الرسم البياني:", chart_options)
        s_row = market_df[market_df["الرمز"] == sel].iloc[0]
        s_stop = round(s_row["السعر"] - (1.5 * s_row["ATR_Safe"]), 2)
        s_targ = round(s_row["السعر"] + (2.5 * s_row["ATR_Safe"]), 2)
        hist = yf.download(f"{sel}.CA", period="6mo", interval="1d", progress=False)
        if not hist.empty:
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)
            fig = go.Figure()
            fig.add_trace(go.Candlestick(x=hist.index, open=hist['Open'], high=hist['High'], low=hist['Low'], close=hist['Close'], name=sel))
            fig.add_hline(y=s_targ, line_dash="dash", line_color="green", annotation_text=f"الهدف: {s_targ}")
            fig.add_hline(y=s_row["السعر"], line_dash="dot", line_color="blue", annotation_text=f"الحالي: {s_row['السعر']}")
            fig.add_hline(y=s_stop, line_dash="dash", line_color="red", annotation_text=f"وقف الخسارة: {s_stop}")
            fig.update_layout(height=480, xaxis_rangeslider_visible=False, title=f"حركة سهم {sel} لآخر 6 أشهر")
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.warning("البيانات التاريخية للرسم البياني غير متوفرة لهذا الرمز.")

    with tab6:
        sec_df = market_df.groupby("القطاع").agg(إجمالي_السيولة_مليون=("السيولة_مليون", "sum"), متوسط_التغير=("التغير_%", "mean"), عدد_الأسهم=("الرمز", "count")).sort_values(by="إجمالي_السيولة_مليون", ascending=False).reset_index()
        st.bar_chart(data=sec_df.set_index("القطاع")["إجمالي_السيولة_مليون"])
        st.dataframe(sec_df.round(2), use_container_width=True, hide_index=True)

except Exception as e:
    st.error(f"حدث خطأ في جلب البيانات: {e}")
