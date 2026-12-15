"""台股 AI 分析系統（0050 / 0056 / 2412）— Streamlit 前端。

只讀 Supabase：價格、籌碼、新聞、基本面與後端寫好的 AI 訊號。不需要登入、不會下單。
部署到 Streamlit Cloud：Main file path 填 frontend/app.py；Secrets 填 SUPABASE_DB_URL。
"""
import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Streamlit Secrets → 環境變數（common/ 只讀環境變數）
for _k in ("SUPABASE_DB_URL",):
    if not os.getenv(_k):
        try:
            _v = str(st.secrets.get(_k, "")).strip()
            if _v:
                os.environ[_k] = _v
        except Exception:
            pass

from common import repo  # noqa: E402
from common.config import MIN_CRITERIA  # noqa: E402
from common.criteria import CRITERIA_ORDER  # noqa: E402
from common.indicators import add_indicators  # noqa: E402
from common.stocks import STOCKS  # noqa: E402
import charts  # noqa: E402

st.set_page_config(page_title="台股 AI 分析系統", page_icon="📈", layout="wide")

ACTION = {"buy": ("買進", "#e53935"), "sell": ("賣出 / 減碼", "#2e9e5b"), "hold": ("觀望", "#757575")}
VERDICT = {"long": "🔴 多方達標", "short": "🟢 空方達標", "neutral": "⚪ 未達標"}
VERDICT_SHORT = {"long": "🔴", "short": "🟢", "neutral": "⚪"}
LABEL_ZH = dict(CRITERIA_ORDER)

st.markdown("""
<style>
.block-container {padding-top: 1.6rem;}
.badge {display:inline-block;padding:.25rem .8rem;border-radius:999px;color:#fff;font-weight:700;font-size:1.05rem;}
.card {border:1px solid rgba(128,128,128,.25);border-radius:12px;padding:1rem 1.1rem;}
.muted {color:#8a8a8a;font-size:.85rem;}
</style>
""", unsafe_allow_html=True)


# ------------------------------------------------------------------
# 資料讀取（快取 5 分鐘；後端每天只更新一次，不需要更頻繁）
# ------------------------------------------------------------------
@st.cache_data(ttl=300, show_spinner=False)
def get_prices(code):
    return repo.load_prices(code, days=900)


@st.cache_data(ttl=300, show_spinner=False)
def get_signal(code):
    return repo.load_latest_signal(code)


@st.cache_data(ttl=300, show_spinner=False)
def get_chips(code):
    return repo.load_chips(code, days=90)


@st.cache_data(ttl=300, show_spinner=False)
def get_news(code):
    return repo.load_news(code, days=7, limit=20)


@st.cache_data(ttl=300, show_spinner=False)
def get_fundamentals(code):
    return repo.load_fundamentals(code)


@st.cache_data(ttl=300, show_spinner=False)
def get_history(code):
    return repo.load_signal_history(code, 60)


def badge(action):
    text, color = ACTION.get(action, ("—", "#757575"))
    return f'<span class="badge" style="background:{color}">{text}</span>'


def fmt(x, nd=2):
    return "—" if x is None or (isinstance(x, float) and pd.isna(x)) else f"{x:,.{nd}f}"


# ------------------------------------------------------------------
# 版面
# ------------------------------------------------------------------
st.title("📈 台股 AI 分析系統")
head_l, head_r = st.columns([5, 1])
head_l.caption("追蹤 0050 元大台灣50、0056 元大高股息、2412 中華電信　｜　"
               f"11 項交易依據中，同方向達標 ≥ {MIN_CRITERIA} 項才發出買進／賣出訊號　｜　紅＝多方、綠＝空方（台股慣例）")
if head_r.button("🔄 重新載入"):
    st.cache_data.clear()
    st.rerun()

try:
    signals = {c: get_signal(c) for c in STOCKS}
except Exception as e:
    st.error(f"讀取資料庫失敗：{e}")
    st.info("請確認 Streamlit Secrets 已設定 SUPABASE_DB_URL，且後端已建立資料表並執行過 /jobs/daily。")
    st.stop()

tab_names = ["📊 總覽"] + [f"{c} {v['name']}" for c, v in STOCKS.items()]
tabs = st.tabs(tab_names)

# ---------------- 總覽 ----------------
with tabs[0]:
    cols = st.columns(len(STOCKS))
    for col, (code, cfg) in zip(cols, STOCKS.items()):
        s = signals[code]
        with col:
            if not s:
                st.markdown(f'<div class="card"><b>{code} {cfg["name"]}</b><br><span class="muted">尚無訊號資料</span></div>',
                            unsafe_allow_html=True)
                continue
            st.markdown(
                f'<div class="card"><b style="font-size:1.1rem">{code} {cfg["name"]}</b><br>'
                f'{badge(s["action"])}<br><br>'
                f'收盤 <b>{fmt(s["close"])}</b><br>'
                f'多方達標 <b>{s["long_count"]}</b> ／ 空方達標 <b>{s["short_count"]}</b>（共 11 項）<br>'
                f'<span class="muted">資料日期 {s["as_of"]}　{"AI 判斷" if s["ai_used"] else "純規則（未啟用 AI）"}</span></div>',
                unsafe_allow_html=True)
            if s.get("veto_reason"):
                st.warning(f"AI 否決：{s['veto_reason']}")

    st.subheader("11 項交易依據一覽")
    rows = []
    for key, label in CRITERIA_ORDER:
        row = {"面向": label}
        for code in STOCKS:
            s = signals[code]
            item = next((i for i in (s["criteria"]["items"] if s else []) if i["key"] == key), None)
            row[code] = VERDICT_SHORT[item["final"]] if item else "—"
        rows.append(row)
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    st.caption("🔴 多方達標　🟢 空方達標　⚪ 未達標")

# ---------------- 個股 ----------------
for tab, (code, cfg) in zip(tabs[1:], STOCKS.items()):
    with tab:
        s = signals[code]
        df_raw = get_prices(code)
        if df_raw.empty:
            st.info("尚無價格資料，請先執行後端 /jobs/daily。")
            continue
        last, prev = df_raw.iloc[-1], df_raw.iloc[-2]
        chg = last["close"] / prev["close"] - 1

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("最新收盤", fmt(last["close"]), f"{chg:+.2%}", delta_color="inverse")   # inverse：漲紅跌綠
        c1.caption(f"{df_raw.index[-1].date()}")
        if s:
            c2.markdown("**AI 訊號**")
            c2.markdown(badge(s["action"]), unsafe_allow_html=True)
            c2.caption(f"分析日期 {s['as_of']}")
            c3.metric("多方達標", f"{s['long_count']} / 11")
            c4.metric("空方達標", f"{s['short_count']} / 11")
        else:
            c2.info("尚無訊號")

        if s:
            if s.get("veto_reason"):
                st.warning(f"**AI 否決了本次訊號**：{s['veto_reason']}")
            if s["action"] in ("buy", "sell"):
                t1, t2, t3 = st.columns(3)
                t1.metric("參考進場價", fmt(s["entry_price"]))
                t2.metric("參考停損價", fmt(s["stop_loss"]))
                t3.metric("參考目標價", fmt(s["take_profit"]))
                st.caption("停損/目標由程式依支撐壓力與 ATR 計算，僅供參考。")
            if s.get("ai_summary"):
                st.markdown("#### 🤖 AI 總評")
                st.write(s["ai_summary"])
            if s.get("ai_risks"):
                st.markdown("**主要風險**")
                for r in s["ai_risks"]:
                    st.markdown(f"- {r}")
            err = (s["criteria"] or {}).get("ai_error")
            if err:
                st.caption(f"⚠️ 本次 AI 呼叫失敗，已退回純規則：{err}")

            st.markdown("#### 11 項交易依據")
            tbl = []
            for it in s["criteria"]["items"]:
                changed = it["final"] != it["rule"]
                tbl.append({
                    "面向": it["label"],
                    "判斷": VERDICT[it["final"]] + ("（AI 調整）" if changed else ""),
                    "規則證據": it["reason"],
                    "AI 說明": it.get("ai_reason") or "",
                })
            st.dataframe(pd.DataFrame(tbl), hide_index=True)
            ev = (s["criteria"] or {}).get("news_events") or []
            if ev:
                st.markdown("**AI 擷取的消息重點**：" + "；".join(ev))

        st.markdown("#### K 線與指標")
        bars = st.radio("顯示範圍", [90, 180, 360], index=1, horizontal=True, key=f"bars_{code}",
                        format_func=lambda x: f"近 {x} 個交易日")
        if len(df_raw) >= 130:
            dfi = add_indicators(df_raw)
            st.plotly_chart(charts.price_chart(dfi, (s or {}).get("levels"), bars=bars), key=f"px_{code}")
        else:
            st.info("價格資料不足 130 筆，尚無法繪製指標。")

        chips = get_chips(code)
        st.markdown("#### 籌碼面：三大法人買賣超")
        if chips.empty:
            st.caption("尚無三大法人資料。")
        else:
            st.plotly_chart(charts.chips_chart(chips), key=f"chips_{code}")

        left, right = st.columns(2)
        with left:
            st.markdown("#### 消息面（近 7 日）")
            news = get_news(code)
            if not news:
                st.caption("近期無新聞。")
            for n in news[:12]:
                d = n["published_at"].strftime("%m/%d") if n["published_at"] else ""
                t = f"[{n['title']}]({n['url']})" if n.get("url") else n["title"]
                st.markdown(f"- {t}　<span class='muted'>{n.get('publisher') or ''} {d}</span>", unsafe_allow_html=True)
        with right:
            st.markdown("#### 基本面")
            fd = get_fundamentals(code)
            if not fd:
                st.caption("尚無基本面資料。")
            else:
                info = fd.get("info", {})
                close = float(last["close"])
                rows = []
                if fd.get("ttm_dividend"):
                    rows.append(("近12月每股股利", f"{fd['ttm_dividend']:.2f}"))
                    rows.append(("以最新收盤計殖利率", f"{fd['ttm_dividend'] / close:.2%}"))
                names = {"trailingPE": ("本益比", "{:.1f}"), "priceToBook": ("股價淨值比", "{:.2f}"),
                         "returnOnEquity": ("ROE", "{:.1%}"), "profitMargins": ("淨利率", "{:.1%}"),
                         "revenueGrowth": ("營收成長", "{:.1%}"), "freeCashflow": ("自由現金流", "{:,.0f}"),
                         "debtToEquity": ("負債權益比", "{:.1f}"), "navPrice": ("淨值(NAV)", "{:.2f}"),
                         "threeYearAverageReturn": ("3年平均報酬", "{:.1%}"), "totalAssets": ("基金規模", "{:,.0f}"),
                         "annualReportExpenseRatio": ("總費用率", "{:.2%}")}
                for k, (lab, f) in names.items():
                    if info.get(k) is not None:
                        try:
                            rows.append((lab, f.format(info[k])))
                        except (ValueError, TypeError):
                            pass
                if rows:
                    st.dataframe(pd.DataFrame(rows, columns=["指標", "數值"]), hide_index=True)
                st.caption(f"更新日期 {fd.get('as_of', '')}（來源：yfinance；ETF 的部分欄位 Yahoo 常缺漏）")

        with st.expander("歷史訊號（近 60 個交易日）"):
            h = get_history(code)
            if h.empty:
                st.caption("尚無歷史訊號。")
            else:
                h = h.assign(action=h["action"].map(lambda a: ACTION.get(a, ("—",))[0]))
                h.columns = ["日期", "訊號", "多方達標", "空方達標", "收盤", "進場", "停損", "目標", "AI"]
                st.dataframe(h, hide_index=True)

st.divider()
st.caption("⚠️ 本系統僅為資料整理與輔助分析工具，AI 與規則皆可能出錯，所有內容不構成投資建議；投資有風險，請自行判斷並承擔結果。")
