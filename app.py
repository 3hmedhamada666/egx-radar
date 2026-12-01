import streamlit as st
import requests
import pandas as pd
import numpy as np

# إعدادات الصفحة
st.set_page_config(page_title="مستشار البورصة الذكي", page_icon="🚀", layout="wide")

st.title("🚀 مستشار البورصة المصرية الشامل (النسخة الاحترافية)")
st.markdown("تحليل السيولة الذكية، خريطة القطاعات، والأسهم الاستثمارية بضغطة زر")

# القائمة الجانبية
st.sidebar.header("💰 إعدادات محفظتك")
capital = st.sidebar.number_input("رأس المال المتاح للاستثمار (بالجنيه):", min_value=1000, max_value=10000000, value=20000, step=1000)

st.sidebar.divider()
st.sidebar.header("⚙️ فلاتر الرادار اللحظي")
min_liq = st.sidebar.slider("مضاعف السيولة (أضعاف المتوسط):", 1.0, 5.0, 1.8, 0.1)
max_change = st.sidebar.slider("أقصى صعود اليوم % (لتجنب الأسهم اللي طارت):", 1.0, 15.0, 5.0, 0.5)
min_turnover = st.sidebar.number_input("أقل سيولة يومية (بالمليون جنيه):", 1.0, 50.0, 5.0, 1.0)

# دالة سحب البيانات الشاملة من البورصة المصرية
@st.cache_data(ttl=300)
def fetch_egx_data():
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
            "volume", "average_volume_10d_calc", "change", "RSI", "EMA50", "SMA200",
            "ATR", "price_earnings_ttm", "dividend_yield_recent"
        ],
        "sort": {"sortBy": "volume", "sortOrder": "desc"},
        "range": [0, 300]
    }
    res = requests.post(url, json=payload, timeout=15).json()
    rows = [item["d"] for item in res.get("data", [])]
    cols = [
        "الرمز", "اسم_الشركة", "القطاع", "السعر", "الفتح", "الأعلى", "الأدنى",
        "حجم_التداول", "متوسط_الحجم_10أيام", "التغير_%", "RSI", "EMA50", "SMA200",
        "ATR", "مكرر_الربحية", "توزيع_الأرباح_%"
    ]
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول", "متوسط_الحجم_10أيام"])
    df["القطاع"] = df["القطاع"].fillna("أخرى")
    df["قيمة_التداول_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = df["حجم_التداول"] / df["متوسط_الحجم_10أيام"]
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    return df

if st.button("🔄 تحديث وتحليل السوق بالكامل الآن", type="primary"):
    st.cache_data.clear()

try:
    df = fetch_egx_data()

    # إنشاء 4 تبويبات احترافية
    tab1, tab2, tab3, tab4 = st.tabs([
        "⚡ رادار اقتناص الفرص (مضاربة)",
        "💎 أسهم الاستثمار (تشتري وتصبر)",
        "📊 خريطة القطاعات الرابحة",
        "🧮 حاسبة تقسيم محفظتك"
    ])

    # --- التبويب الأول: رادار الفرص السريعة ---
    with tab1:
        st.subheader("🎯 أفضل الأسهم الجاهزة للانطلاق (سيولة عالية + سعر لسه مطارش)")
        radar = df[
            (df["قيمة_التداول_مليون"] >= min_turnover) &
            (df["مضاعف_السيولة"] >= min_liq) &
            (df["التغير_%"] <= max_change) &
            (df["التغير_%"] > 0) &
            (df["قوة_الإغلاق"] >= 0.55)
        ].copy()

        radar["وقف_الخسارة"] = (radar["السعر"] - (1.5 * radar["ATR"].fillna(radar["السعر"]*0.03))).round(2)
        radar["الهدف_الأول"] = (radar["السعر"] + (2.5 * radar["ATR"].fillna(radar["السعر"]*0.05))).round(2)
        radar["تقييم_القوة"] = (radar["مضاعف_السيولة"] * radar["قوة_الإغلاق"] * 10).round(1)
        radar = radar.sort_values(by="تقييم_القوة", ascending=False)

        if radar.empty:
            st.warning("مفيش أسهم مطابقة للشروط الصارمة دي دلوقتي. جرب تقلل مضاعف السيولة أو تزود أقصى صعود من القائمة الجانبية.")
        else:
            c1, c2, c3 = st.columns(3)
            c1.metric("عدد الفرص الذهبية", f"{len(radar)} سهم")
            c2.metric("أقوى فرصة سيولة", radar.iloc[0]["الرمز"], f"سيولة {radar.iloc[0]['مضاعف_السيولة']:.1f} ضعف")
            c3.metric("أعلى تداول بالمليون", f"{radar['قيمة_التداول_مليون'].max():.1f} مليون")
            
            cols_t1 = ["الرمز", "اسم_الشركة", "القطاع", "السعر", "التغير_%", "مضاعف_السيولة", "قيمة_التداول_مليون", "وقف_الخسارة", "الهدف_الأول"]
            st.dataframe(radar[cols_t1].round(2), use_container_width=True, hide_index=True)

    # --- التبويب الثاني: الاستثمار طويل الأجل ---
    with tab2:
        st.subheader("💎 شركات قوية مالياً وسعرها رخيص (للاستثمار والصبر عليها)")
        st.caption("الشروط: مكرر ربحية رخيص (أقل من 14) + السهم في اتجاه صاعد طويل الأجل (فوق متوسط 200 يوم) + سيولة نشطة")
        
        invest = df[
            (df["مكرر_الربحية"] > 0) &
            (df["مكرر_الربحية"] <= 14) &
            (df["السعر"] > df["SMA200"].fillna(0)) &
            (df["قيمة_التداول_مليون"] >= 2.0)
        ].copy()
        
        invest = invest.sort_values(by="توزيع_الأرباح_%", ascending=False)
        
        if invest.empty:
            st.info("لا توجد شركات تطابق جميع المعايير المالية حالياً.")
        else:
            cols_t2 = ["الرمز", "اسم_الشركة", "القطاع", "السعر", "مكرر_الربحية", "توزيع_الأرباح_%", "قيمة_التداول_مليون"]
            st.dataframe(invest[cols_t2].fillna(0).round(2), use_container_width=True, hide_index=True)

    # --- التبويب الثالث: خريطة القطاعات ---
    with tab3:
        st.subheader("📊 أين تتجه سيولة السوق اليوم؟ (ترتيب القطاعات)")
        sector_df = df.groupby("القطاع").agg(
            إجمالي_السيولة_بالمليون=("قيمة_التداول_مليون", "sum"),
            متوسط_تغير_القطاع=("التغير_%", "mean"),
            عدد_الأسهم=("الرمز", "count")
        ).sort_values(by="إجمالي_السيولة_بالمليون", ascending=False).reset_index()

        st.bar_chart(data=sector_df.set_index("القطاع")["إجمالي_السيولة_بالمليون"])
        st.dataframe(sector_df.round(2), use_container_width=True, hide_index=True)

    # --- التبويب الرابع: حاسبة تقسيم المحفظة ---
    with tab4:
        st.subheader(f"🧮 خطة توزيع رأس مالك ({capital:,.0f} جنيه مصري)")
        if not radar.empty:
            top3 = radar.head(3).copy()
            alloc_per_stock = (capital * 0.80) / len(top3) # استثمار 80% وترك 20% كاش
            top3["المبلغ_المخصص"] = alloc_per_stock
            top3["عدد_الأسهم_للشراء"] = (alloc_per_stock / top3["السعر"]).astype(int)
            top3["الربح_المتوقع_عند_الهدف"] = ((top3["الهدف_الأول"] - top3["السعر"]) * top3["عدد_الأسهم_للشراء"]).round(0)
            
            st.success(f"💡 النصيحة الذهبية: استثمر {capital*0.8:,.0f} جنيه في أقوى {len(top3)} أسهم بالأسفل، واترك {capital*0.2:,.0f} جنيه كاش للطوارئ.")
            cols_t4 = ["الرمز", "اسم_الشركة", "السعر", "عدد_الأسهم_للشراء", "المبلغ_المخصص", "وقف_الخسارة", "الهدف_الأول", "الربح_المتوقع_عند_الهدف"]
            st.dataframe(top3[cols_t4].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("اضبط فلاتر الرادار في التبويب الأول لتظهر لك خطة توزيع المحفظة تلقائياً.")

except Exception as e:
    st.error(f"حدث خطأ في جلب البيانات: {e}")
