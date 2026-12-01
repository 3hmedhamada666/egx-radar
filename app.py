import streamlit as st
import requests
import pandas as pd
import numpy as np
import yfinance as yf
import plotly.graph_objects as go
import json
from datetime import datetime

st.set_page_config(page_title="EGX Hedge Fund Engine", layout="wide")

st.title("منصة الاستخبارات المالية وإدارة المحافظ - البورصة المصرية")
st.caption(f"توقيت الفحص المباشر: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | التحليل المالي والفني المتقدم")

if "portfolio" not in st.session_state:
    st.session_state.portfolio = []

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
    st.sidebar.download_button("حفظ ملف محفظتي على جهازي", data=port_json, file_name="my_egx_portfolio.json", mime="application/json")
    if st.sidebar.button("مسح المحفظة الحالية"):
        st.session_state.portfolio = []
        st.rerun()

uploaded_port = st.sidebar.file_uploader("استرجاع محفظتي من ملف سابق", type=["json"])
if uploaded_port is not None:
    if st.sidebar.button("تأكيد تحميل المحفظة"):
        st.session_state.portfolio = json.load(uploaded_port)
        st.rerun()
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

if st.button("تحديث البيانات وتشغيل المحركات الذكية", type="primary"):
    st.cache_data.clear()
try:
    market_df = fetch_live_egx()

    up_stocks = len(market_df[market_df["التغير_%"] > 0])
    down_stocks = len(market_df[market_df["التغير_%"] < 0])
    market_ratio = round((up_stocks / max(up_stocks + down_stocks, 1)) * 100, 1)
    if market_ratio >= 60:
        mood_text = f"صاعد وقوي ({market_ratio}% من الأسهم خضراء) - بيئة ممتازة للشراء"
    elif market_ratio >= 40:
        mood_text = f"متذبذب ({market_ratio}% صاعد) - انتق الأسهم عالية السيولة فقط"
    else:
        mood_text = f"هابط ({market_ratio}% فقط صاعد) - احذر وقلل حجم صفقاتك"
    st.info(f"مؤشر حرارة البورصة المصرية اليوم: {mood_text}")

    scan_df = market_df.copy()
    if sharia_filter:
        banned = ["بنك", "مصرف", "قروض", "تمويل", "تأمين", "قابضة مالية", "هيرميس", "سي آي كابيتال", "بلتون", "فوري"]
        scan_df = scan_df[(~scan_df["اسم_الشركة"].str.contains("|".join(banned), na=False)) & (~scan_df["القطاع"].str.contains("Finance|بنوك|مالية", case=False, na=False))]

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
                decision = "بيع فورا (وقف خسارة)"
                reason = f"كسر مستوى الأمان ({stop_p})"
                sell_list.append(sym)
            elif curr_p >= target_p or row["RSI"] >= 73:
                decision = "بيع لجني الأرباح"
                reason = f"وصل للهدف ({target_p})"
                sell_list.append(sym)
            elif not top5.empty and (top5.iloc[0]["درجة_الثقة_%"] - row["درجة_الثقة_%"] >= 25) and pnl_pct < 2.0:
                best_alt = top5.iloc[0]["الرمز"]
                decision = f"استبدل بـ ({best_alt})"
                reason = f"سهمك راكد بينما {best_alt} يشهد تجميعا قويا"
                swap_list.append(f"{sym} -> {best_alt}")
            else:
                decision = "احتفظ (Hold)"
                reason = f"في مسار آمن نحو الهدف ({target_p})"
                hold_list.append(sym)

            port_records.append({
                "الرمز": sym, "سعر_الشراء": buy_p, "السعر_الحالي": curr_p, "الكمية": qty,
                "الربح_الخسارة_جنيه": round(pnl, 1), "العائد_%": round(pnl_pct, 2),
                "وقف_الخسارة": stop_p, "الهدف": target_p, "القرار_الذكي": decision, "السبب": reason
            })

    total_portfolio_value = total_current + cash_available
    total_pnl = total_current - total_invested
    if not top5.empty:
        top = top5.iloc[0]
        alloc = min(cash_available, total_portfolio_value * 0.25)
        shares = int(alloc / top["السعر"])
        est_gain = round(shares * (top["الهدف_الأول"] - top["السعر"]), 0)
        st.success(
            f"ترشيح اليوم الأقوى: {top['الرمز']} ({top['اسم_الشركة']}) | "
            f"الثقة: {top['درجة_الثقة_%']}% | السعر: {top['السعر']} ج.م | "
            f"الأهداف: {top['الهدف_الأول']} ثم {top['الهدف_الثاني']} | "
            f"وقف الخسارة: {top['وقف_الخسارة']} | الكمية المقترحة: {shares} سهم (ربح متوقع: {est_gain:,.0f} ج.م)"
        )

    st.subheader("التقرير التنفيذي اليومي")
    c_buy, c_sell, c_hold = st.columns(3)
    with c_buy:
        st.info("ماذا أشتري؟\n\n" + (f"سهم {top5.iloc[0]['الرمز']} بسعر {top5.iloc[0]['السعر']} ج.م" if not top5.empty else "الانتظار والاحتفاظ بالكاش"))
    with c_sell:
        st.error("ماذا أبيع أو أستبدل؟\n\n" + (", ".join(sell_list + swap_list) if (sell_list or swap_list) else "لا توجد أوامر بيع اليوم"))
    with c_hold:
        st.warning("ماذا أحتفظ به؟\n\n" + (", ".join(hold_list) if hold_list else "محفظتك فارغة حاليا"))

    st.divider()

    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "محفظتي الشخصية",
        "أفضل 5 فرص زخم",
        "القيمة العادلة (الأسهم الرخيصة)",
        "اقتناص الارتداد من القاع",
        "الفحص البصري (الشارت)",
        "خريطة القطاعات"
    ])

    with tab1:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("إجمالي المحفظة + الكاش", f"{total_portfolio_value:,.0f} ج.م")
        m2.metric("صافي الربح / الخسارة", f"{total_pnl:,.0f} ج.م", f"{round((total_pnl/max(total_invested,1))*100, 2)}%")
        m3.metric("قيمة الأسهم الحالية", f"{total_current:,.0f} ج.م")
        m4.metric("الكاش المتاح", f"{cash_available:,.0f} ج.م")
        if port_records:
            st.dataframe(pd.DataFrame(port_records), use_container_width=True, hide_index=True)
        else:
            st.info("أضف أسهمك من القائمة الجانبية، ولا تنس الضغط على (حفظ ملف محفظتي) للاحتفاظ بها دائما.")

    with tab2:
        if top5.empty:
            st.warning("لا توجد فرصة زخم تحقق شرط العائد إلى المخاطرة (2:1) حاليا.")
        else:
            top5["تخصيص_رأس_المال"] = round(min(cash_available / max(len(top5), 1), total_portfolio_value * 0.20), 0)
            cols_5 = ["الرمز", "اسم_الشركة", "درجة_الثقة_%", "السعر", "الهدف_الأول", "الهدف_الثاني", "الهدف_الثالث", "وقف_الخسارة", "ربح_متوقع_%", "خسارة_محتملة_%", "العائد_للمخاطرة", "تخصيص_رأس_المال"]
            st.dataframe(top5[cols_5], use_container_width=True, hide_index=True)

    with tab3:
        st.subheader("أسهم تتداول بأقل من قيمتها العادلة (تحليل مالي عميق)")
        val_df = scan_df[
            (scan_df["القيمة_العادلة"].notna()) &
            (scan_df["خصم_التقييم_%"] >= 15.0) &
            (scan_df["مكرر_الربحية"] > 0) &
            (scan_df["الديون_للملكية"].fillna(0.5) < 1.5) &
            (scan_df["السيولة_مليون"] >= 2.0)
        ].sort_values(by="خصم_التقييم_%", ascending=False)
        if not val_df.empty:
            cols_v = ["الرمز", "اسم_الشركة", "القطاع", "السعر", "القيمة_العادلة", "خصم_التقييم_%", "مكرر_الربحية", "هامش_الربح_%", "الديون_للملكية", "التوزيع_%"]
            st.dataframe(val_df[cols_v].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد أسهم بخصم تقييم كبير حاليا.")

    with tab4:
        st.subheader("شركات رابحة هبطت بشكل مبالغ فيه وتقترب من الارتداد")
        rebound_df = scan_df[
            (scan_df["RSI"] <= 38) &
            (scan_df["السعر"] <= scan_df["BB_Lower"].fillna(scan_df["السعر"]) * 1.03) &
            (scan_df["مكرر_الربحية"] > 0) &
            (scan_df["السيولة_مليون"] >= 2.0)
        ].sort_values(by="RSI", ascending=True)
        if not rebound_df.empty:
            rebound_df["وقف_خسارة_ارتداد"] = (rebound_df["السعر"] * 0.95).round(2)
            rebound_df["هدف_الارتداد"] = (rebound_df["EMA50"].fillna(rebound_df["السعر"] * 1.10)).round(2)
            st.dataframe(rebound_df[["الرمز", "اسم_الشركة", "السعر", "RSI", "وقف_خسارة_ارتداد", "هدف_الارتداد", "مكرر_الربحية", "السيولة_مليون"]].round(2), use_container_width=True, hide_index=True)
        else:
            st.info("لا توجد أسهم في مناطق تشبع بيعي متطرف حاليا.")

    with tab5:
        chart_options = top5["الرمز"].tolist() if not top5.empty else scan_df.head(25)["الرمز"].tolist()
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
