import streamlit as st
import requests
import pandas as pd
import numpy as np
import yfinance as yf
import plotly.graph_objects as go
from datetime import datetime

# 1. إعدادات الصفحة والتصميم
st.set_page_config(page_title="مدير المحفظة والمستشار الذكي - EGX", page_icon="🦅", layout="wide")

st.markdown("""
<style>
    .big-card {
        background-color: #1E293B;
        padding: 20px;
        border-radius: 12px;
        border-right: 6px solid #10B981;
        color: white;
        margin-bottom: 20px;
    }
</style>
""", unsafe_allow_html=True)

st.title("🦅 مدير الاستثمار والمحفظة الذكي - البورصة المصرية (EGX)")
st.caption(f"توقيت الفحص المباشر: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | نظام التحليل الكمي وإدارة المحافظ")

# 2. تهيئة ذاكرة المحفظة الشخصية
if "portfolio" not in st.session_state:
    st.session_state.portfolio = []

# 3. القائمة الجانبية (إدارة المحفظة + الفلاتر الذكية)
st.sidebar.header("💼 إدارة محفظتك ورأس المال")
cash_available = st.sidebar.number_input("الكاش المتاح للاستثمار (جنيه):", min_value=0, max_value=50000000, value=20000, step=1000)
sharia_filter = st.sidebar.checkbox("🕌 أسهم متوافقة مع الشريعة فقط", value=True)

risk_mode = st.sidebar.select_slider(
    "أسلوب التداول والاستراتيجية:",
    options=["متحفظ (أمان عالي)", "متوازن (الأفضل)", "مضارب (زخم سريع)"],
    value="متوازن (الأفضل)"
)

if risk_mode == "متحفظ (أمان عالي)":
    min_liq, max_chg, min_turnover = 1.5, 4.0, 10.0
elif risk_mode == "متوازن (الأفضل)":
    min_liq, max_chg, min_turnover = 1.5, 5.5, 4.0
else:
    min_liq, max_chg, min_turnover = 2.0, 8.0, 2.5

st.sidebar.divider()
st.sidebar.subheader("➕ أضف سهماً اشتريته لمحفظتك")
with st.sidebar.form("add_stock_form", clear_on_submit=True):
    new_sym = st.text_input("كود السهم (مثلاً: MFPC أو SWDY):").upper().strip()
    new_price = st.number_input("سعر الشراء للسهم:", min_value=0.01, value=10.0, step=0.1)
    new_qty = st.number_input("عدد الأسهم:", min_value=1, value=100, step=10)
    if st.form_submit_button("إضافة للمحفظة") and new_sym:
        st.session_state.portfolio.append({"الرمز": new_sym, "سعر_الشراء": new_price, "الكمية": new_qty})
        st.rerun()

if st.session_state.portfolio:
    if st.sidebar.button("🗑️ مسح جميع الأسهم من المحفظة"):
        st.session_state.portfolio = []
        st.rerun()

# 4. دالة سحب البيانات الحية لجميع أسهم البورصة المصرية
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
            "EMA50", "SMA200", "ATR", "price_earnings_ttm", "dividend_yield_recent"
        ],
        "sort": {"sortBy": "volume", "sortOrder": "desc"},
        "range": [0, 300]
    }
    res = requests.post(url, json=payload, timeout=15).json()
    rows = [item["d"] for item in res.get("data", [])]
    cols = [
        "الرمز", "اسم_الشركة", "القطاع", "السعر", "الفتح", "الأعلى", "الأدنى",
        "حجم_التداول", "متوسط_الحجم_10أيام", "التغير_%", "RSI", "MACD", "MACD_Signal",
        "EMA50", "SMA200", "ATR", "مكرر_الربحية", "التوزيع_%"
    ]
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول"])
    df["القطاع"] = df["القطاع"].fillna("أخرى")
    df["السيولة_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = (df["حجم_التداول"] / df["متوسط_الحجم_10أيام"].replace(0, 1)).fillna(1.0)
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    df["ATR_Safe"] = df["ATR"].fillna(df["السعر"] * 0.03)
    
    # حساب درجة القوة والثقة من 100
    s_liq = np.minimum(df["مضاعف_السيولة"] * 15, 40)
    s_close = df["قوة_الإغلاق"] * 30
    s_trend = np.where(df["السعر"] > df["EMA50"].fillna(0), 20, 5)
    s_macd = np.where(df["MACD"] > df["MACD_Signal"], 10, 0)
    df["درجة_الثقة_%"] = (s_liq + s_close + s_trend + s_macd).round(0).astype(int)
    return df

if st.button("🔄 تحديث البيانات وإصدار التقرير اليومي الشامل", type="primary"):
    st.cache_data.clear()

try:
    market_df = fetch_live_egx()

    # مؤشر حرارة السوق العام
    up_stocks = len(market_df[market_df["التغير_%"] > 0])
    down_stocks = len(market_df[market_df["التغير_%"] < 0])
    market_ratio = round((up_stocks / max(up_stocks + down_stocks, 1)) * 100, 1)
    if market_ratio >= 60:
        mood_text = f"🟢 سوق صاعد وقوي ({market_ratio}% من الأسهم خضراء) - بيئة ممتازة للشراء"
    elif market_ratio >= 40:
        mood_text = f"🟡 سوق متذبذب ({market_ratio}% صاعد) - انتقِ الأسهم عالية السيولة فقط"
    else:
        mood_text = f"🔴 سوق هابط ({market_ratio}% فقط صاعد) - احذر وقلل حجم صفقاتك"
    st.info(f"**مؤشر حرارة البورصة المصرية اليوم:** {mood_text}")

    # تطبيق فلتر الشريعة
    scan_df = market_df.copy()
    if sharia_filter:
        banned = ["بنك", "مصرف", "قروض", "تمويل", "تأمين", "قابضة مالية", "هيرميس", "سي آي كابيتال", "بلتون", "فوري"]
        scan_df = scan_df[(~scan_df["اسم_الشركة"].str.contains("|".join(banned), na=False)) & (~scan_df["القطاع"].str.contains("Finance|بنوك|مالية", case=False, na=False))]

    # استخراج أفضل 5 فرص جديدة تحقق شروط الأمان وعائد للمخاطرة >= 2:1
    candidates = scan_df[
        (scan_df["السيولة_مليون"] >= min_turnover) &
        (scan_df["مضاعف_السيولة"] >= min_liq) &
        (scan_df["التغير_%"].between(0.1, max_chg)) &
        (scan_df["RSI"].between(42, 70)) &
        (scan_df["قوة_الإغلاق"] >= 0.55)
    ].copy()

    if not candidates.empty:
        candidates["وقف_الخسارة"] = (candidates["السعر"] - (1.5 * candidates["ATR_Safe"])).round(2)
        candidates["الهدف_الأول"] = (candidates["السعر"] + (2.0 * candidates["ATR_Safe"])).round(2)
        candidates["الهدف_الثاني"] = (candidates["السعر"] + (3.5 * candidates["ATR_Safe"])).round(2)
        candidates["الهدف_الثالث"] = (candidates["السعر"] + (5.0 * candidates["ATR_Safe"])).round(2)
        candidates["ربح_متوقع_%"] = (((candidates["الهدف_الثاني"] - candidates["السعر"]) / candidates["السعر"]) * 100).round(1)
        candidates["خسارة_محتملة_%"] = (((candidates["السعر"] - candidates["وقف_الخسارة"]) / candidates["السعر"]) * 100).round(1)
        candidates["العائد_للمخاطرة"] = (candidates["ربح_متوقع_%"] / candidates["خسارة_محتملة_%"].replace(0, 1)).round(2)
        top5 = candidates[candidates["العائد_للمخاطرة"] >= 2.0].sort_values(by="درجة_الثقة_%", ascending=False).head(5).copy()
    else:
        top5 = pd.DataFrame()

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
                decision = "🔴 بيع فوراً (وقف خسارة)"
                reason = f"كسر مستوى الأمان ({stop_p}) لحماية رأس المال"
                sell_list.append(sym)
            elif curr_p >= target_p or row["RSI"] >= 73:
                decision = "🟢 بيع لجني الأرباح"
                reason = f"وصل للهدف ({target_p}) أو تشبع شرائي (RSI {row['RSI']:.0f})"
                sell_list.append(sym)
            elif not top5.empty and (top5.iloc[0]["درجة_الثقة_%"] - row["درجة_الثقة_%"] >= 25) and pnl_pct < 2.0:
                best_alt = top5.iloc[0]["الرمز"]
                decision = f"🔄 استبدل بـ ({best_alt})"
                reason = f"سهمك راكد ({row['درجة_الثقة_%']}%) بينما {best_alt} يشهد تجميعاً قوياً ({top5.iloc[0]['درجة_الثقة_%']}%)"
                swap_list.append(f"{sym} ⬅️ {best_alt}")
            else:
                decision = "🟡 احتفظ (Hold)"
                reason = f"في مسار آمن نحو الهدف ({target_p})"
                hold_list.append(sym)

            port_records.append({
                "الرمز": sym, "سعر_الشراء": buy_p, "السعر_الحالي": curr_p, "الكمية": qty,
                "الربح_الخسارة_جنيه": round(pnl, 1), "العائد_%": round(pnl_pct, 2),
                "وقف_الخسارة": stop_p, "الهدف": target_p, "القرار_الذكي": decision, "السبب": reason
            })

    total_portfolio_value = total_current + cash_available
    total_pnl = total_current - total_invested

    # بطاقة ترشيح اليوم الأقوى
    if not top5.empty:
        top = top5.iloc[0]
        alloc = min(cash_available, total_portfolio_value * 0.25)
        shares = int(alloc / top["السعر"])
        est_gain = round(shares * (top["الهدف_الأول"] - top["السعر"]), 0)
        st.markdown(f"""
        <div class="big-card">
            <h3>🏆 ترشيح اليوم الأقوى (درجة الثقة: {top['درجة_الثقة_%']}% | العائد للمخاطرة: {top['العائد_للمخاطرة']}:1)</h3>
            <h2>{top['الرمز']} - {top['اسم_الشركة']} ({top['القطاع']})</h2>
            <p style="font-size:17px;">
                💵 <b>السعر الحالي:</b> {top['السعر']} ج.م (+{top['التغير_%']}%) &nbsp;|&nbsp;
                🔥 <b>السيولة:</b> {top['مضاعف_السيولة']:.1f} ضعف المتوسط ({top['السيولة_مليون']:.1f} مليون ج.م)<br>
                🎯 <b>الأهداف:</b> الأول {top['الهدف_الأول']} | الثاني {top['الهدف_الثاني']} | الثالث {top['الهدف_الثالث']} &nbsp;|&nbsp;
