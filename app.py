import streamlit as st
import requests
import pandas as pd
import numpy as np
import yfinance as yf
import plotly.graph_objects as go
from datetime import datetime

# إعدادات الصفحة الاحترافية
st.set_page_config(page_title="رادار البورصة الذكي Pro", page_icon="🦅", layout="wide")

# تنسيق جمالي للواجهة العربية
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
    .stMetric {
        background-color: #F8FAFC;
        padding: 10px;
        border-radius: 8px;
        border: 1px solid #E2E8F0;
    }
</style>
""", unsafe_allow_html=True)

st.title("🦅 مستشار البورصة المصرية الذكي (Pro Edition)")
st.caption(f"آخر تحديث للبيانات: {datetime.now().strftime('%Y-%m-%d %H:%M')} | نظام التحليل الكمي واقتناص السيولة")

# --- القائمة الجانبية للتحكم الذكي ---
st.sidebar.header("🎛️ مركز التحكم وإدارة المحفظة")
capital = st.sidebar.number_input("رأس مالك المتاح (جنيه مصري):", min_value=1000, max_value=50000000, value=25000, step=1000)
sharia_only = st.sidebar.checkbox("🕌 فلتر الأسهم المتوافقة مع الشريعة فقط", value=True)
risk_mode = st.sidebar.select_slider(
    "أسلوب التداول المفضل:",
    options=["متحفظ (أمان عالي)", "متوازن (الأفضل)", "مضارب (زخم سريع)"],
    value="متوازن (الأفضل)"
)

# ضبط المعادلات حسب أسلوبك
if risk_mode == "متحفظ (أمان عالي)":
    min_liq, max_chg, min_turnover = 1.5, 4.0, 10.0
elif risk_mode == "متوازن (الأفضل)":
    min_liq, max_chg, min_turnover = 1.6, 5.5, 5.0
else:
    min_liq, max_chg, min_turnover = 2.0, 8.0, 3.0

# --- دالة جلب وتحليل بيانات السوق بالكامل ---
@st.cache_data(ttl=180)
def analyze_egx_market():
    url = "https://" + "scanner.tradingview" + ".com/egypt/scan"
    payload = {
        "filter": [
            {"left": "exchange", "operation": "equal", "right": "EGX"},
            {"left": "is_primary", "operation": "equal", "right": True},
            {"left": "volume", "operation": "greater", "right": 5000}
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
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول", "متوسط_الحجم_10أيام"])
    df["القطاع"] = df["القطاع"].fillna("أخرى")
    df["السيولة_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = df["حجم_التداول"] / df["متوسط_الحجم_10أيام"]
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    df["ATR_Safe"] = df["ATR"].fillna(df["السعر"] * 0.03)
    return df

if st.button("🔄 تحديث البيانات وفحص السوق الآن", type="primary"):
    st.cache_data.clear()

try:
    df = analyze_egx_market()

    # 1. مؤشر حرارة السوق العام (Market Mood)
    up_stocks = len(df[df["التغير_%"] > 0])
    down_stocks = len(df[df["التغير_%"] < 0])
    market_ratio = round((up_stocks / max(up_stocks + down_stocks, 1)) * 100, 1)
    
    if market_ratio >= 60:
        mood_text = f"🟢 سوق صاعد وقوي ({market_ratio}% من الأسهم خضراء) - بيئة ممتازة للشراء"
    elif market_ratio >= 40:
        mood_text = f"🟡 سوق متذبذب ({market_ratio}% صاعد) - انتقِ الأسهم عالية السيولة فقط"
    else:
        mood_text = f"🔴 سوق هابط ({market_ratio}% فقط صاعد) - احذر وقلل حجم صفقاتك"

    st.info(f"**مؤشر حرارة البورصة المصرية اليوم:** {mood_text}")

    # تطبيق فلتر الشريعة الإسلامية (استبعاد قطاع البنوك والخدمات المالية التقليدية)
    filtered_df = df.copy()
    if sharia_only:
        non_sharia_keywords = ["بنك", "مصرف", "قروض", "تمويل", "تأمين", "قابضة مالية", "هيرميس", "سي آي كابيتال", "بلتون", "فوري"]
        pattern = "|".join(non_sharia_keywords)
        filtered_df = filtered_df[
            (~filtered_df["اسم_الشركة"].str.contains(pattern, na=False)) &
            (~filtered_df["القطاع"].str.contains("Finance|بنوك|مالية", case=False, na=False))
        ]

    # فلترة الفرص الذكية
    opps = filtered_df[
        (filtered_df["السيولة_مليون"] >= min_turnover) &
        (filtered_df["مضاعف_السيولة"] >= min_liq) &
        (filtered_df["التغير_%"].between(0.1, max_chg)) &
        (filtered_df["قوة_الإغلاق"] >= 0.55) &
        (filtered_df["RSI"].between(42, 70))
    ].copy()

    if not opps.empty:
        # حساب الأهداف ووقف الخسارة
        opps["وقف_الخسارة"] = (opps["السعر"] - (1.5 * opps["ATR_Safe"])).round(2)
        opps["الهدف_الأول"] = (opps["السعر"] + (2.5 * opps["ATR_Safe"])).round(2)
        opps["الهدف_الثاني"] = (opps["السعر"] + (4.0 * opps["ATR_Safe"])).round(2)
        opps["ربح_متوقع_%"] = (((opps["الهدف_الأول"] - opps["السعر"]) / opps["السعر"]) * 100).round(1)
        opps["خسارة_محتملة_%"] = (((opps["السعر"] - opps["وقف_الخسارة"]) / opps["السعر"]) * 100).round(1)
        opps["العائد_للمخاطرة"] = (opps["ربح_متوقع_%"] / opps["خسارة_محتملة_%"].replace(0, 1)).round(2)
        
        # حساب "درجة الثقة من 100"
        score_liq = np.minimum(opps["مضاعف_السيولة"] * 15, 40)
        score_close = opps["قوة_الإغلاق"] * 30
        score_trend = np.where(opps["السعر"] > opps["EMA50"].fillna(0), 20, 5)
        score_macd = np.where(opps["MACD"] > opps["MACD_Signal"], 10, 0)
        opps["درجة_الثقة_%"] = (score_liq + score_close + score_trend + score_macd).round(0).astype(int)
        
        opps = opps.sort_values(by="درجة_الثقة_%", ascending=False)

        # --- 2. بطاقة صفقة اليوم الذهبية (Top Pick) ---
        top = opps.iloc[0]
        shares = int((capital * 0.25) / top["السعر"])
        est_gain = round(shares * (top["الهدف_الأول"] - top["السعر"]), 0)
        
        st.markdown(f"""
        <div class="big-card">
            <h3>🏆 ترشيح اليوم الأقوى (أعلى درجة ثقة: {top['درجة_الثقة_%']}%)</h3>
            <h2>{top['الرمز']} - {top['اسم_الشركة']} ({top['القطاع']})</h2>
            <p style="font-size:18px;">
                💵 <b>السعر الحالي:</b> {top['السعر']} ج.م (صعود هادئ +{top['التغير_%']}%) &nbsp;|&nbsp;
                🔥 <b>السيولة الداخلة:</b> {top['مضاعف_السيولة']:.1f} ضعف المتوسط ({top['السيولة_مليون']:.1f} مليون ج.م)<br>
                🎯 <b>الهدف الأول:</b> {top['الهدف_الأول']} ج.م (+{top['ربح_متوقع_%']}%) &nbsp;|&nbsp;
                🛑 <b>وقف الخسارة:</b> {top['وقف_الخسارة']} ج.م (-{top['خسارة_محتملة_%']}%)<br>
                🧮 <b>الكمية المقترحة لمحفظتك (ربع رأس المال):</b> {shares} سهم (ربح متوقع: +{est_gain:,.0f} جنيه)
            </p>
        </div>
        """, unsafe_allow_html=True)

        # --- 3. التبويبات المنظمة ---
        t1, t2, t3 = st.tabs(["📋 قائمة أفضل الفرص", "📈 الفحص البصري والشارت الحي", "💎 أسهم الاستثمار طويل الأجل"])

        with t1:
            cols_show = ["الرمز", "اسم_الشركة", "درجة_الثقة_%", "السعر", "التغير_%", "مضاعف_السيولة", "السيولة_مليون", "وقف_الخسارة", "الهدف_الأول", "الهدف_الثاني", "العائد_للمخاطرة"]
            st.dataframe(opps[cols_show].round(2), use_container_width=True, hide_index=True)

        with t2:
            sel = st.selectbox("اختر سهماً لرؤية الرسم البياني وخطوط الربح والخسارة:", opps["الرمز"].tolist())
            s_row = opps[opps["الرمز"] == sel].iloc[0]
            hist = yf.download(f"{sel}.CA", period="6mo", interval="1d", progress=False)
            if not hist.empty:
                if isinstance(hist.columns, pd.MultiIndex):
                    hist.columns = hist.columns.get_level_values(0)
                fig = go.Figure()
                fig.add_trace(go.Candlestick(x=hist.index, open=hist['Open'], high=hist['High'], low=hist['Low'], close=hist['Close'], name=sel))
                fig.add_hline(y=s_row["الهدف_الأول"], line_dash="dash", line_color="green", annotation_text=f"الهدف: {s_row['الهدف_الأول']}")
                fig.add_hline(y=s_row["السعر"], line_dash="dot", line_color="blue", annotation_text=f"الحالي: {s_row['السعر']}")
                fig.add_hline(y=s_row["وقف_الخسارة"], line_dash="dash", line_color="red", annotation_text=f"وقف الخسارة: {s_row['وقف_الخسارة']}")
                fig.update_layout(height=480, xaxis_rangeslider_visible=False, title=f"تحليل حركة سهم {sel} لآخر 6 أشهر")
                st.plotly_chart(fig, use_container_width=True)
            else:
                st.warning("الشارت التاريخي غير متوفر لهذا الرمز حالياً.")

        with t3:
            invest = filtered_df[(filtered_df["مكرر_الربحية"] > 0) & (filtered_df["مكرر_الربحية"] <= 13) & (filtered_df["السعر"] > filtered_df["SMA200"].fillna(0)) & (filtered_df["السيولة_مليون"] >= 3.0)]
            st.dataframe(invest[["الرمز", "اسم_الشركة", "القطاع", "السعر", "مكرر_الربحية", "التوزيع_%", "السيولة_مليون"]].fillna(0).round(2), use_container_width=True, hide_index=True)
    else:
        st.warning("⚠️ لا توجد أسهم تطابق شروط الأمان حالياً. جرب تغيير (أسلوب التداول) من القائمة الجانبية أو انتظر جلسة الغد.")

except Exception as e:
    st.error(f"حدث خطأ تقني: {e}")
