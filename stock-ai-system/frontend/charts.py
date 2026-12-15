"""Plotly 圖表（台股慣例：紅漲綠跌）。"""
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

UP, DOWN = "#e53935", "#2e9e5b"      # 紅漲綠跌


def _rangebreaks(idx):
    full = pd.date_range(idx.min(), idx.max(), freq="D")
    missing = full.difference(idx)
    return [dict(values=[d.strftime("%Y-%m-%d") for d in missing])]


def price_chart(df, levels=None, bars=180):
    """df 需已含 add_indicators 的欄位。"""
    d = df.iloc[-bars:]
    fig = make_subplots(
        rows=5, cols=1, shared_xaxes=True, vertical_spacing=0.025,
        row_heights=[0.46, 0.12, 0.14, 0.14, 0.14],
        subplot_titles=("", "成交量", "MACD (12,26,9)", "RSI (14)", "KD (9,3,3)"),
    )
    fig.add_trace(go.Candlestick(
        x=d.index, open=d["open"], high=d["high"], low=d["low"], close=d["close"], name="K線",
        increasing_line_color=UP, increasing_fillcolor=UP,
        decreasing_line_color=DOWN, decreasing_fillcolor=DOWN), row=1, col=1)

    lines = [("ma20", "MA20", "#fb8c00"), ("ma60", "MA60", "#8e24aa"),
             ("ema12", "EMA12", "#1e88e5"), ("ema26", "EMA26", "#00acc1")]
    for col, name, color in lines:
        fig.add_trace(go.Scatter(x=d.index, y=d[col], name=name, line=dict(width=1.3, color=color)), row=1, col=1)
    fig.add_trace(go.Scatter(x=d.index, y=d["bb_up"], name="布林上軌", line=dict(width=1, color="#9e9e9e", dash="dot")), row=1, col=1)
    fig.add_trace(go.Scatter(x=d.index, y=d["bb_low"], name="布林下軌", line=dict(width=1, color="#9e9e9e", dash="dot"),
                             fill="tonexty", fillcolor="rgba(158,158,158,0.08)"), row=1, col=1)

    for L in (levels or {}).get("support", []):
        fig.add_hline(y=L["price"], line=dict(color=DOWN, width=1, dash="dash"), row=1, col=1,
                      annotation_text=f"支撐 {L['price']}", annotation_position="bottom right")
    for L in (levels or {}).get("resistance", []):
        fig.add_hline(y=L["price"], line=dict(color=UP, width=1, dash="dash"), row=1, col=1,
                      annotation_text=f"壓力 {L['price']}", annotation_position="top right")

    vol_colors = [UP if c >= o else DOWN for o, c in zip(d["open"], d["close"])]
    fig.add_trace(go.Bar(x=d.index, y=d["volume"] / 1000, marker_color=vol_colors, name="成交量(張)", showlegend=False), row=2, col=1)
    fig.add_trace(go.Scatter(x=d.index, y=d["vol_ma20"] / 1000, name="20日均量", line=dict(width=1, color="#fb8c00"), showlegend=False), row=2, col=1)

    hist_colors = [UP if v >= 0 else DOWN for v in d["macd_hist"].fillna(0)]
    fig.add_trace(go.Bar(x=d.index, y=d["macd_hist"], marker_color=hist_colors, name="MACD柱", showlegend=False), row=3, col=1)
    fig.add_trace(go.Scatter(x=d.index, y=d["dif"], name="DIF", line=dict(width=1.2, color="#1e88e5"), showlegend=False), row=3, col=1)
    fig.add_trace(go.Scatter(x=d.index, y=d["dea"], name="DEA", line=dict(width=1.2, color="#fb8c00"), showlegend=False), row=3, col=1)

    fig.add_trace(go.Scatter(x=d.index, y=d["rsi14"], name="RSI", line=dict(width=1.3, color="#8e24aa"), showlegend=False), row=4, col=1)
    for y in (30, 70):
        fig.add_hline(y=y, line=dict(color="#9e9e9e", width=1, dash="dot"), row=4, col=1)

    fig.add_trace(go.Scatter(x=d.index, y=d["k"], name="K", line=dict(width=1.2, color="#1e88e5"), showlegend=False), row=5, col=1)
    fig.add_trace(go.Scatter(x=d.index, y=d["d"], name="D", line=dict(width=1.2, color="#fb8c00"), showlegend=False), row=5, col=1)
    for y in (20, 80):
        fig.add_hline(y=y, line=dict(color="#9e9e9e", width=1, dash="dot"), row=5, col=1)

    fig.update_xaxes(rangebreaks=_rangebreaks(d.index), rangeslider_visible=False)
    fig.update_layout(
        height=980, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.01, x=0),
        xaxis_rangeslider_visible=False,
    )
    return fig


def chips_chart(chips, days=30):
    d = chips.tail(days).copy()
    fig = go.Figure()
    for col, name, color in (("foreign_net", "外資", "#1e88e5"), ("trust_net", "投信", "#fb8c00"), ("dealer_net", "自營商", "#9e9e9e")):
        fig.add_trace(go.Bar(x=d["trade_date"], y=d[col] / 1000, name=name, marker_color=color))
    fig.update_layout(barmode="group", height=320, margin=dict(l=10, r=10, t=30, b=10),
                      yaxis_title="買賣超（張）", legend=dict(orientation="h", y=1.1))
    fig.update_xaxes(rangebreaks=_rangebreaks(pd.DatetimeIndex(d["trade_date"])))
    return fig
