import streamlit as st
import requests
import pandas as pd
import numpy as np
from datetime import datetime

# إعدادات الصفحة
st.set_page_config(page_title="نظام الاستخبارات المالية - EGX", page_icon="🏛️", layout="wide")

st.title("🏛️ النظام الكمي الشامل لتحليل البورصة المصرية (EGX)")
st.caption(f"توقيت الفحص: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | البيانات من خوادم السوق المباشرة")

# القائمة الجانبية لإدارة رأس المال والاستراتيجية
st.sidebar.header("🛡️ إدارة المخاطر ورأس المال")
capital = st.sidebar.number_input("إجمالي رأس المال (جنيه مصري):", min_value=1000, max_value=50000000, value=50000, step=1000)
max_risk_per_trade = st.sidebar.slider("أقصى مخاطرة مسموحة للصفقة (% من المحفظة):", 1.0, 5.0, 2.0, 0.5)
strategy_type = st.sidebar.radio(
    "اختر الإطار الزمني للاستراتيجية:",
    ["⚡ المضاربة اليومية والأسبوعية (Momentum)", "💎 الاستثمار الشهري والقيمة العادلة (Value)", "📉 اقتناص الارتداد من القيعان (Oversold Rebound)"]
)

@st.cache_data(ttl=180)
def scan_entire_market():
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
            "EMA50", "SMA200", "BB.lower", "BB.upper", "ATR", "price_earnings_ttm",
            "dividend_yield_recent", "debt_to_equity"
        ],
        "sort": {"sortBy": "volume", "sortOrder": "desc"},
        "range": [0, 300]
    }
    res = requests.post(url, json=payload, timeout=15).json()
    rows = [item["d"] for item in res.get("data", [])]
    cols = [
        "الرمز", "اسم_الشركة", "القطاع", "السعر", "الفتح", "الأعلى", "الأدنى",
        "حجم_التداول", "متوسط_الحجم_10أيام", "التغير_%", "RSI", "MACD", "MACD_Signal",
        "EMA50", "SMA200", "BB_Lower", "BB_Upper", "ATR", "مكرر_الربحية",
        "التوزيع_النقدي_%", "الديون_للملكية"
    ]
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول", "متوسط_الحجم_10أيام"])
    df["القطاع"] = df["القطاع"].fillna("غير مصنف")
    df["السيولة_بالمليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = df["حجم_التداول"] / df["متوسط_الحجم_10أيام"]
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    df["ATR_Safe"] = df["ATR"].fillna(df["السعر"] * 0.03)
    return df

if st.button("🔄 تشغيل الفحص الشامل وتوليد التقرير اليومي", type="primary"):
    st.cache_data.clear()

try:
    df = scan_entire_market()
    
    # تصفية الأسهم الميتة لحماية رأس المال (أقل من 3 مليون جنيه تداول يومي)
    active_df = df[df["السيولة_بالمليون"] >= 3.0].copy()

    # تطبيق منطق كل استراتيجية
    if "المضاربة" in strategy_type:
        candidates = active_df[
            (active_df["مضاعف_السيولة"] >= 1.6) &
            (active_df["السعر"] > active_df["EMA50"].fillna(0)) &
            (active_df["MACD"] > active_df["MACD_Signal"]) &
            (active_df["RSI"].between(48, 68)) &
            (active_df["التغير_%"].between(0.2, 5.5)) &
            (active_df["قوة_الإغلاق"] >= 0.55)
        ].copy()
        timeframe_text = "من 3 إلى 10 جلسات"
        reason_tag = "تجميع سيولة مؤسسية + تقاطع MACD إيجابي + اختراق زخم آمن"

    elif "الاستثمار الشهري" in strategy_type:
        candidates = active_df[
            (active_df["مكرر_الربحية"] > 0) &
            (active_df["مكرر_الربحية"] <= 13) &
            (active_df["السعر"] > active_df["SMA200"].fillna(0)) &
            (active_df["الديون_للملكية"].fillna(0.5) < 1.5) &
            (active_df["مضاعف_السيولة"] >= 1.1)
        ].copy()
        timeframe_text = "من 1 إلى 3 أشهر"
        reason_tag = "تقييم مالي رخيص (مكرر ربحية منخفض) + ديون منضبطة + اتجاه صاعد طويل الأجل"

    else: # اقتناص الارتداد من القيعان
        candidates = active_df[
            (active_df["RSI"] <= 38) &
            (active_df["السعر"] <= active_df["BB_Lower"].fillna(active_df["السعر"]) * 1.02) &
            (active_df["مكرر_الربحية"] > 0) & # شركة رابحة وليست متدهورة مالياً
            (active_df["قوة_الإغلاق"] >= 0.50)
        ].copy()
        timeframe_text = "من 5 إلى 15 جلسة"
        reason_tag = "تشبع بيعي عند الحد السفلي لبولينجر باند مع سلامة الربحية وبدء ارتداد سعري"

    # حساب الأهداف ووقف الخسارة ونسبة العائد للمخاطرة (القاعدة الصارمة 2:1)
    if not candidates.empty:
        candidates["منطقة_الشراء"] = candidates.apply(lambda r: f"{round(r['السعر']*0.99, 2)} - {round(r['السعر'], 2)}", axis=1)
        candidates["وقف_الخسارة"] = (candidates["السعر"] - (1.5 * candidates["ATR_Safe"])).round(2)
        candidates["الهدف_الأول"] = (candidates["السعر"] + (1.8 * candidates["ATR_Safe"])).round(2)
        candidates["الهدف_الثاني"] = (candidates["السعر"] + (3.2 * candidates["ATR_Safe"])).round(2)
        candidates["الهدف_الثالث"] = (candidates["السعر"] + (4.8 * candidates["ATR_Safe"])).round(2)
        
        candidates["نسبة_الخسارة_%"] = (((candidates["السعر"] - candidates["وقف_الخسارة"]) / candidates["السعر"]) * 100).round(2)
        candidates["نسبة_الربح_المتوقعة_%"] = (((candidates["الهدف_الثاني"] - candidates["السعر"]) / candidates["السعر"]) * 100).round(2)
        candidates["العائد_للمخاطرة"] = (candidates["نسبة_الربح_المتوقعة_%"] / candidates["نسبة_الخسارة_%"].replace(0, 1)).round(2)
        
        # تطبيق الشرط الصارم: استبعاد أي فرصة يقل فيها العائد للمخاطرة عن 2.0
        valid_opps = candidates[candidates["العائد_للمخاطرة"] >= 2.0].copy()
        valid_opps["قوة_الإشارة"] = (valid_opps["مضاعف_السيولة"] * valid_opps["العائد_للمخاطرة"] * 10).round(1)
        valid_opps = valid_opps.sort_values(by="قوة_الإشارة", ascending=False).head(10)
    else:
        valid_opps = pd.DataFrame()

    # ملخص حالة السوق
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("إجمالي الأسهم المفحوصة", f"{len(df)} سهم")
    c2.metric("الأسهم ذات السيولة الآمنة", f"{len(active_df)} سهم")
    c3.metric("الفرص المحققة لشرط 2:1", f"{len(valid_opps)} سهم")
    c4.metric("الحد الأقصى للصفقة الواحدة", f"{capital * 0.20:,.0f} ج.م")

    st.divider()

    # التقرير العملي النهائي
    if valid_opps.empty:
        st.error("⚠️ لا توجد فرصة مناسبة حالياً تحقق معايير الأمان ونسبة العائد إلى المخاطرة (2:1)، والانتظار والاحتفاظ بالكاش أفضل.")
    else:
        st.success(f"✅ التقرير اليومي: تم رصد أفضل ({len(valid_opps)}) فرص مرتبة حسب القوة والأمان:")
        
        # عرض الجدول المختصر
        summary_cols = [
            "الرمز", "اسم_الشركة", "القطاع", "السعر", "منطقة_الشراء",
            "الهدف_الأول", "الهدف_الثاني", "الهدف_الثالث", "وقف_الخسارة",
            "نسبة_الربح_المتوقعة_%", "نسبة_الخسارة_%", "العائد_للمخاطرة"
        ]
        st.dataframe(valid_opps[summary_cols], use_container_width=True, hide_index=True)

        st.subheader("📋 بطاقات التحليل التفصيلية وإدارة المخاطر لكل سهم")
        for idx, row in valid_opps.iterrows():
            risk_amount = capital * (max_risk_per_trade / 100)
            loss_per_share = max(row["السعر"] - row["وقف_الخسارة"], 0.01)
            suggested_shares = int(min(risk_amount / loss_per_share, (capital * 0.20) / row["السعر"]))
            risk_level = "منخفضة" if row["نسبة_الخسارة_%"] < 4 else ("متوسطة" if row["نسبة_الخسارة_%"] < 7 else "مرتفعة")

            with st.expander(f"🔹 {row['الرمز']} - {row['اسم_الشركة']} | السعر: {row['السعر']} ج.م | العائد للمخاطرة: {row['العائد_للمخاطرة']} : 1"):
                col_a, col_b = st.columns(2)
                with col_a:
                    st.markdown(f"""
                    * **القطاع:** {row['القطاع']}
                    * **منطقة الشراء المناسبة:** `{row['منطقة_الشراء']}` ج.م
                    * **الأهداف السعرية:** الأول `{row['الهدف_الأول']}` | الثاني `{row['الهدف_الثاني']}` | الثالث `{row['الهدف_الثالث']}`
                    * **وقف الخسارة الإلزامي:** `{row['وقف_الخسارة']}` ج.م (خسارة محتملة `-{row['نسبة_الخسارة_%']}%`)
                    * **الكمية المقترحة لمحفظتك:** **{suggested_shares} سهم** (بتكلفة `{suggested_shares * row['السعر']:,.0f}` ج.م)
                    """)
                with col_b:
                    st.markdown(f"""
                    * **درجة المخاطرة:** {risk_level} | **المدة المتوقعة:** {timeframe_text}
                    * **المؤشرات الفنية والمالية:** RSI `{round(row['RSI'], 1)}` | مضاعف السيولة `{round(row['مضاعف_السيولة'], 2)}x` | مكرر الربحية `{round(row['مكرر_الربحية'], 1) if pd.notna(row['مكرر_الربحية']) else 'غير متاح'}`
                    * **أسباب التوقع:** {reason_tag} مع سيولة يومية `{round(row['السيولة_بالمليون'], 1)}` مليون جنيه.
                    * **السيناريو الذي يلغي الشراء:** كسر مستوى `{row['وقف_الخسارة']}` ج.م بإغلاق يومي أو تراجع السيولة بشكل حاد.
                    """)

    # قسم الأسهم التي يجب تجنبها (تحذير المخاطر)
    st.divider()
    st.subheader("🚫 أسهم يجب تجنبها اليوم (تشبع شرائي خطير أو انهيار اتجاه)")
    avoid_df = active_df[(active_df["RSI"] > 75) | ((active_df["RSI"] < 30) & (active_df["مكرر_الربحية"] < 0))].head(5)
    if not avoid_df.empty:
        st.dataframe(avoid_df[["الرمز", "اسم_الشركة", "السعر", "التغير_%", "RSI", "السيولة_بالمليون"]].round(2), use_container_width=True, hide_index=True)

except Exception as e:
    st.error(f"تعذر جلب البيانات الحية حالياً: {e}")
