import streamlit as st
import requests
import pandas as pd
import numpy as np
from datetime import datetime

st.set_page_config(page_title="مدير المحفظة الذكي - EGX", page_icon="💼", layout="wide")

st.title("💼 مدير الاستثمار والمحفظة الذكي - البورصة المصرية")
st.caption(f"توقيت التحديث الحي: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | بيانات السوق المصري المباشرة")

# تهيئة ذاكرة المحفظة داخل الجلسة (مع أمثلة قابلة للتعديل والحذف)
if "portfolio" not in st.session_state:
    st.session_state.portfolio = [
        {"الرمز": "MFPC", "سعر_الشراء": 38.30, "الكمية": 150},
        {"الرمز": "SWDY", "سعر_الشراء": 120.00, "الكمية": 40}
    ]

# --- القائمة الجانبية: إدارة المحفظة ورأس المال ---
st.sidebar.header("💰 رأس المال وإضافة صفقاتك")
cash_available = st.sidebar.number_input("الكاش المتاح حالياً (جنيه):", min_value=0, max_value=50000000, value=10000, step=500)
sharia_filter = st.sidebar.checkbox("🕌 أسهم متوافقة مع الشريعة فقط", value=True)

st.sidebar.divider()
st.sidebar.subheader("➕ أضف سهماً اشتريته لمحفظتك")
with st.sidebar.form("add_stock_form", clear_on_submit=True):
    new_sym = st.text_input("كود السهم (مثلاً: CSAG أو TMGH):").upper().strip()
    new_price = st.number_input("سعر الشراء للواحد:", min_value=0.01, value=10.0, step=0.1)
    new_qty = st.number_input("عدد الأسهم:", min_value=1, value=100, step=10)
    submitted = st.form_submit_button("إضافة للمحفظة")
    if submitted and new_sym:
        st.session_state.portfolio.append({"الرمز": new_sym, "سعر_الشراء": new_price, "الكمية": new_qty})
        st.rerun()

if st.sidebar.button("🗑️ مسح جميع الأسهم من المحفظة"):
    st.session_state.portfolio = []
    st.rerun()

# --- سحب البيانات الحية للسوق المصري بالكامل ---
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
            "EMA50", "SMA200", "ATR", "price_earnings_ttm"
        ],
        "sort": {"sortBy": "volume", "sortOrder": "desc"},
        "range": [0, 300]
    }
    res = requests.post(url, json=payload, timeout=15).json()
    rows = [item["d"] for item in res.get("data", [])]
    cols = [
        "الرمز", "اسم_الشركة", "القطاع", "السعر", "الفتح", "الأعلى", "الأدنى",
        "حجم_التداول", "متوسط_الحجم_10أيام", "التغير_%", "RSI", "MACD", "MACD_Signal",
        "EMA50", "SMA200", "ATR", "مكرر_الربحية"
    ]
    df = pd.DataFrame(rows, columns=cols).dropna(subset=["السعر", "حجم_التداول"])
    df["القطاع"] = df["القطاع"].fillna("أخرى")
    df["السيولة_مليون"] = (df["السعر"] * df["حجم_التداول"]) / 1_000_000
    df["مضاعف_السيولة"] = (df["حجم_التداول"] / df["متوسط_الحجم_10أيام"].replace(0, 1)).fillna(1.0)
    day_range = (df["الأعلى"] - df["الأدنى"]).replace(0, np.nan)
    df["قوة_الإغلاق"] = ((df["السعر"] - df["الأدنى"]) / day_range).fillna(0.5)
    df["ATR_Safe"] = df["ATR"].fillna(df["السعر"] * 0.03)
    
    # حساب درجة القوة لكل سهم في السوق
    s_liq = np.minimum(df["مضاعف_السيولة"] * 15, 40)
    s_close = df["قوة_الإغلاق"] * 30
    s_trend = np.where(df["السعر"] > df["EMA50"].fillna(0), 20, 5)
    s_macd = np.where(df["MACD"] > df["MACD_Signal"], 10, 0)
    df["درجة_القوة"] = (s_liq + s_close + s_trend + s_macd).round(0).astype(int)
    return df

if st.button("🔄 تحديث الأسعار وإصدار التقرير اليومي", type="primary"):
    st.cache_data.clear()

try:
    market_df = fetch_live_egx()
    
    # تطبيق فلتر الشريعة على الفرص الجديدة
    scan_df = market_df.copy()
    if sharia_filter:
        banned = ["بنك", "مصرف", "قروض", "تمويل", "تأمين", "قابضة مالية", "هيرميس", "سي آي كابيتال", "بلتون", "فوري"]
        scan_df = scan_df[(~scan_df["اسم_الشركة"].str.contains("|".join(banned), na=False)) & (~scan_df["القطاع"].str.contains("Finance|بنوك|مالية", case=False, na=False))]

    # استخراج أفضل 5 فرص جديدة في السوق
    top5 = scan_df[
        (scan_df["السيولة_مليون"] >= 4.0) &
        (scan_df["مضاعف_السيولة"] >= 1.5) &
        (scan_df["التغير_%"].between(0.1, 6.0)) &
        (scan_df["RSI"].between(42, 68)) &
        (scan_df["قوة_الإغلاق"] >= 0.55)
    ].sort_values(by="درجة_القوة", ascending=False).head(5).copy()

    if not top5.empty:
        top5["وقف_الخسارة"] = (top5["السعر"] - (1.5 * top5["ATR_Safe"])).round(2)
        top5["الهدف_الأول"] = (top5["السعر"] + (2.0 * top5["ATR_Safe"])).round(2)
        top5["الهدف_الثاني"] = (top5["السعر"] + (3.5 * top5["ATR_Safe"])).round(2)
        top5["الهدف_الثالث"] = (top5["السعر"] + (5.0 * top5["ATR_Safe"])).round(2)
        top5["ربح_متوقع_%"] = (((top5["الهدف_الثاني"] - top5["السعر"]) / top5["السعر"]) * 100).round(1)
        top5["خسارة_محتملة_%"] = (((top5["السعر"] - top5["وقف_الخسارة"]) / top5["السعر"]) * 100).round(1)

    # --- القسم الأول: تحليل محفظتك الحالية وقرارات البيع والاحتفاظ والاستبدال ---
    st.subheader("1️⃣ تحليل محفظتك الحالية (ماذا تبيع؟ ماذا تحتفظ به؟ ماذا تستبدل؟)")
    
    port_records = []
    total_invested = 0
    total_current = 0
    sell_list, hold_list, swap_list = [], [], []

    for item in st.session_state.portfolio:
        sym = item["الرمز"]
        buy_p = item["سعر_الشراء"]
        qty = item["الكمية"]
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
            
            # منطق القرار الذكي للمحفظة
            if curr_p <= stop_p or (pnl_pct <= -5.0):
                decision = "🔴 بيع فوراً (وقف خسارة)"
                reason = f"كسر مستوى الأمان ({stop_p}) لحماية رأس المال"
                sell_list.append(sym)
            elif curr_p >= target_p or row["RSI"] >= 73:
                decision = "🟢 بيع لجني الأرباح"
                reason = f"وصل للهدف ({target_p}) أو تشبع شرائي (RSI {row['RSI']:.0f})"
                sell_list.append(sym)
            elif not top5.empty and (top5.iloc[0]["درجة_القوة"] - row["درجة_القوة"] >= 25) and pnl_pct < 2.0:
                best_alt = top5.iloc[0]["الرمز"]
                decision = f"🔄 استبدل بـ ({best_alt})"
                reason = f"سهمك راكد (قوة {row['درجة_القوة']}) بينما {best_alt} يشهد تجميعاً قوياً ({top5.iloc[0]['درجة_القوة']})"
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
        else:
            st.warning(f"الرمز {sym} غير موجود في بيانات البورصة المصرية، تأكد من كتابته بشكل صحيح.")

    # عرض ملخص المحفظة بالأرقام
    total_portfolio_value = total_current + cash_available
    total_pnl = total_current - total_invested
    
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("إجمالي قيمة المحفظة + الكاش", f"{total_portfolio_value:,.0f} ج.م")
    m2.metric("صافي الربح / الخسارة الفعلي", f"{total_pnl:,.0f} ج.م", f"{round((total_pnl/max(total_invested,1))*100, 2)}%")
    m3.metric("قيمة الأسهم الحالية", f"{total_current:,.0f} ج.م")
    m4.metric("الكاش المتاح للشراء", f"{cash_available:,.0f} ج.م")

    if port_records:
        st.dataframe(pd.DataFrame(port_records), use_container_width=True, hide_index=True)
    else:
        st.info("محفظتك فارغة حالياً. أضف الأسهم التي تمتلكها من القائمة الجانبية ليبدأ النظام بمراقبتها وإخبارك بموعد البيع.")

    st.divider()

    # --- القسم الثاني: التقرير التنفيذي اليومي الموحد ---
    st.subheader("2️⃣ التقرير التنفيذي اليومي (قرارات محددة بالأرقام)")
    c_buy, c_sell, c_hold = st.columns(3)
    with c_buy:
        st.success(f"**🛒 ماذا أشتري؟ (أفضل فرصة جديدة)**\n\n" + (f"سهم **{top5.iloc[0]['الرمز']}** بسعر `{top5.iloc[0]['السعر']}` ج.م (تخصيص `{min(cash_available, total_portfolio_value*0.20):,.0f}` ج.م)" if not top5.empty else "الانتظار والاحتفاظ بالكاش"))
    with c_sell:
        st.error(f"**💸 ماذا أبيع / أستبدل؟**\n\n" + (", ".join(sell_list + swap_list) if (sell_list or swap_list) else "لا توجد أوامر بيع إلزامية اليوم"))
    with c_hold:
        st.warning(f"**⏳ ماذا أحتفظ به؟**\n\n" + (", ".join(hold_list) if hold_list else "لا توجد أسهم قيد الاحتفاظ"))

    st.divider()

    # --- القسم الثالث: أفضل 5 أسهم مرشحة للصعود + قائمة المراقبة ---
    st.subheader("3️⃣ أفضل 5 أسهم مرشحة للصعود في البورصة المصرية اليوم")
    if top5.empty:
        st.warning("لا توجد 5 أسهم تحقق شروط الأمان والسيولة العالية حالياً.")
    else:
        top5["تخصيص_رأس_المال"] = round(min(cash_available / max(len(top5), 1), total_portfolio_value * 0.20), 0)
        cols_5 = ["الرمز", "اسم_الشركة", "درجة_القوة", "السعر", "الهدف_الأول", "الهدف_الثاني", "وقف_الخسارة", "ربح_متوقع_%", "خسارة_محتملة_%", "تخصيص_رأس_المال"]
        st.dataframe(top5[cols_5], use_container_width=True, hide_index=True)

    st.subheader("👀 قائمة المراقبة المبكرة (أسهم تقترب من الانطلاق)")
