import streamlit as st
import requests
import pandas as pd
import numpy as np

# إعدادات شكل التطبيق
st.set_page_config(page_title="رادار البورصة الخاص", page_icon="📈", layout="wide")

st.title("📈 رادار اقتناص السيولة الذكية - البورصة المصرية")
st.markdown("تطبيقك الخاص لاكتشاف الأسهم التي يدخلها تجميع مؤسسي قبل الانطلاق")

# القائمة الجانبية للتحكم (الأزرار والفلاتر)
st.sidebar.header("⚙️ لوحة التحكم والفلاتر")

min_liquidity = st.sidebar.slider("الحد الأدنى لمضاعف السيولة (مقارنة بـ 10 أيام):", 1.0, 5.0, 1.3, 0.1)
min_turnover = st.sidebar.number_input("الحد الأدنى لقيمة التداول (بالمليون جنيه):", min_value=0.5, max_value=50.0, value=1.5, step=0.5)
min_close_power = st.sidebar.slider("قوة الإغلاق (0.5 = منتصف الجلسة، 0.9 = قرب القمة):", 0.3, 0.95, 0.55, 0.05)

# زر التحديث
if st.button("🔄 افحص السوق الآن", type="primary"):
    with st.spinner("جاري مسح جميع أسهم البورصة المصرية..."):
        try:
            url = "https://" + "scanner.tradingview" + ".com/egypt/scan"
            payload = {
                "filter": [
                    {"left": "exchange", "operation": "equal", "right": "EGX"},
                    {"left": "is_primary", "operation": "equal", "right": True},
                    {"left": "volume", "operation": "greater", "right": 10000}
                ],
                "options": {"lang": "ar"},
                "columns": [
                    "name", "description", "close", "open", "high", "low", 
                    "volume", "average_volume_10d_calc", "change", "RSI", "EMA50", "ATR"
                ],
                "sort": {"sortBy": "volume", "sortOrder": "desc"},
                "range": [0, 300]
            }
            
            response = requests.post(url, json=payload, timeout=15).json()
            rows = [item["d"] for item in response.get("data", [])]
            
            cols = ["الرمز", "اسم_الشركة", "السعر", "الفتح", "الأعلى", "الأدنى", 
                    "حجم_التداول", "متوسط_الحجم_10أيام", "التغير_%", "RSI", "EMA50", "ATR"]
            
            df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول", "متوسط_الحجم_10أيام"])
            
            # الحسابات الخاصة
            df["قيمة_التداول_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
            df = df[df["قيمة_التداول_مليون"] >= min_turnover].copy()
            
            df["مضاعف_السيولة"] = df["حجم_التداول"] / df["متوسط_الحجم_10أيام"]
            day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
            df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
            
            # تطبيق شروطك من الأزرار
            radar = df[
                (df["مضاعف_السيولة"] >= min_liquidity) &
                (df["قوة_الإغلاق"] >= min_close_power)
            ].copy()
            
            radar["وقف_الخسارة"] = (radar["السعر"] - (1.5 * radar["ATR"].fillna(radar["السعر"]*0.03))).round(2)
            radar["الهدف_الأول"] = (radar["السعر"] + (2.5 * radar["ATR"].fillna(radar["السعر"]*0.05))).round(2)
            radar["تقييم_الفرصة"] = (radar["مضاعف_السيولة"] * radar["قوة_الإغلاق"] * 10).round(1)
            
            radar = radar.sort_values(by="تقييم_الفرصة", ascending=False)
            
            # عرض ملخص سريع بالأرقام
            col1, col2, col3 = st.columns(3)
            col1.metric("الأسهم النشطة المفحوصة", f"{len(df)} سهم")
            col2.metric("الفرص المطابقة لشروطك", f"{len(radar)} سهم")
            if not radar.empty:
                col3.metric("أقوى سهم سيولة اليوم", radar.iloc[0]["الرمز"], f"{radar.iloc[0]['التغير_%']:.2f}%")
            
            st.divider()
            
            if radar.empty:
                st.warning("لا توجد أسهم تطابق هذه الشروط حالياً. جرب تقليل الفلاتر من القائمة الجانبية.")
            else:
                final_cols = ["الرمز", "اسم_الشركة", "السعر", "التغير_%", "مضاعف_السيولة", 
                              "قيمة_التداول_مليون", "وقف_الخسارة", "الهدف_الأول", "تقييم_الفرصة"]
                st.dataframe(radar[final_cols].round(2), use_container_width=True, hide_index=True)
                
        except Exception as e:
            st.error(f"حدث خطأ في الاتصال: {e}")
else:
    st.info("👈 اضبط الفلاتر من القائمة الجانبية ثم اضغط على زر (افحص السوق الآن) باللون الأحمر.")
