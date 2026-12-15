"""技術指標、支撐壓力、葛蘭碧八大法則。

只依賴 pandas / numpy，前後端共用（前端畫圖、後端判斷用同一份計算，圖上看到的就是 AI 看到的）。

輸入 DataFrame 欄位：open, high, low, close, volume；index 為日期（由舊到新）。
"""
import numpy as np
import pandas as pd

SLOPE_N = 5          # 均線斜率回看天數
SLOPE_THR = 0.001    # 均線 5 日變化 < ±0.1% 視為走平


# ------------------------------------------------------------------
# 指標
# ------------------------------------------------------------------
def _rsi_wilder(close, n=14):
    delta = close.diff()
    up = delta.clip(lower=0)
    down = (-delta).clip(lower=0)
    avg_up = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    avg_down = down.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = avg_up / avg_down.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    # 完全沒有下跌 → RSI = 100
    rsi = rsi.where(~((avg_down == 0) & (avg_up > 0)), 100.0)
    return rsi


def _kd_taiwan(high, low, close, n=9):
    """台股慣用 KD：RSV(9) → K = 2/3*K前 + 1/3*RSV；D = 2/3*D前 + 1/3*K；初始值 50。"""
    hh = high.rolling(n, min_periods=n).max()
    ll = low.rolling(n, min_periods=n).min()
    rng = (hh - ll).replace(0, np.nan)
    rsv = ((close - ll) / rng * 100).to_numpy()
    k = np.full(len(close), np.nan)
    d = np.full(len(close), np.nan)
    pk, pd_ = 50.0, 50.0
    for i, v in enumerate(rsv):
        if np.isnan(v):
            continue
        pk = 2 / 3 * pk + 1 / 3 * v
        pd_ = 2 / 3 * pd_ + 1 / 3 * pk
        k[i], d[i] = pk, pd_
    return pd.Series(k, index=close.index), pd.Series(d, index=close.index)


def add_indicators(df):
    """回傳加上所有指標欄位的新 DataFrame（不改動原本的）。"""
    df = df.copy()
    c, h, l, v = df["close"], df["high"], df["low"], df["volume"].astype(float)

    for n in (5, 10, 20, 60, 120):
        df[f"ma{n}"] = c.rolling(n, min_periods=n).mean()
    df["ema12"] = c.ewm(span=12, adjust=False, min_periods=12).mean()
    df["ema26"] = c.ewm(span=26, adjust=False, min_periods=26).mean()

    # MACD (12, 26, 9)
    df["dif"] = df["ema12"] - df["ema26"]
    df["dea"] = df["dif"].ewm(span=9, adjust=False, min_periods=9).mean()
    df["macd_hist"] = df["dif"] - df["dea"]

    df["rsi14"] = _rsi_wilder(c, 14)
    df["k"], df["d"] = _kd_taiwan(h, l, c, 9)

    # 布林通道 (20, 2)
    std = c.rolling(20, min_periods=20).std(ddof=0)
    df["bb_mid"] = df["ma20"]
    df["bb_up"] = df["bb_mid"] + 2 * std
    df["bb_low"] = df["bb_mid"] - 2 * std
    band = (df["bb_up"] - df["bb_low"]).replace(0, np.nan)
    df["bb_pctb"] = (c - df["bb_low"]) / band
    df["bb_width"] = band / df["bb_mid"]

    # 成交量
    df["vol_ma20"] = v.rolling(20, min_periods=20).mean()
    df["vol_ratio"] = v / df["vol_ma20"].replace(0, np.nan)
    obv = (np.sign(c.diff().fillna(0)) * v).cumsum()
    df["obv"] = obv
    df["obv_ema20"] = obv.ewm(span=20, adjust=False, min_periods=20).mean()

    # ATR (Wilder 14)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    return df


# ------------------------------------------------------------------
# 支撐壓力
# ------------------------------------------------------------------
def find_levels(df, lookback=180, k=5):
    """用「轉折高低點 + 近期極值」找價位，再把相近價位群聚成一條線。

    回傳 list[dict(price, touches, bars_ago)]，價格由低到高。
    touches 越多代表被測試越多次、越重要。
    """
    d = df.iloc[-lookback:]
    n = len(d)
    if n < 2 * k + 5:
        return []
    highs, lows = d["high"].to_numpy(), d["low"].to_numpy()
    close = float(d["close"].iloc[-1])
    atr = d["atr14"].iloc[-1] if "atr14" in d.columns else np.nan
    tol = 0.007
    if np.isfinite(atr) and close > 0:
        tol = max(tol, 0.4 * float(atr) / close)

    pts = []  # (價格, 距今幾根)
    for i in range(k, n - k):
        if highs[i] == highs[i - k:i + k + 1].max():
            pts.append((float(highs[i]), n - 1 - i))
        if lows[i] == lows[i - k:i + k + 1].min():
            pts.append((float(lows[i]), n - 1 - i))
    # 最近 k 根還來不及被確認為轉折點，補上 20 / 60 / 120 日極值
    for w in (20, 60, 120):
        if n >= w:
            seg_h, seg_l = highs[-w:], lows[-w:]
            pts.append((float(seg_h.max()), w - 1 - int(seg_h.argmax())))
            pts.append((float(seg_l.min()), w - 1 - int(seg_l.argmin())))
    if not pts:
        return []

    pts = sorted(set(pts), key=lambda x: x[0])   # 同一根 K 棒的同一極值只算一次
    pts.sort(key=lambda x: x[0])
    clusters, cur = [], [pts[0]]
    for p in pts[1:]:
        mean = np.mean([q[0] for q in cur])
        if abs(p[0] - mean) / mean <= tol:
            cur.append(p)
        else:
            clusters.append(cur)
            cur = [p]
    clusters.append(cur)

    return [{
        "price": round(float(np.mean([q[0] for q in cl])), 2),
        "touches": len(cl),
        "bars_ago": int(min(q[1] for q in cl)),
    } for cl in clusters]


def nearest_levels(levels, close, top=3):
    """回傳 (支撐 list, 壓力 list)，各自依離現價由近到遠排序。"""
    sup = sorted([x for x in levels if x["price"] <= close], key=lambda x: close - x["price"])
    res = sorted([x for x in levels if x["price"] > close], key=lambda x: x["price"] - close)
    return sup[:top], res[:top]


# ------------------------------------------------------------------
# 葛蘭碧八大法則
# ------------------------------------------------------------------
GRANVILLE_RULES = {
    "B1": ("買1", "均線由跌轉平/升，股價由下往上突破均線"),
    "B2": ("買2", "均線仍上升，股價回檔跌破均線後又站回（假跌破）"),
    "B3": ("買3", "均線上升，股價回檔靠近均線但不破，再度上攻"),
    "B4": ("買4", "股價遠低於均線（負乖離過大）且止跌，搶反彈"),
    "S1": ("賣1", "均線由升轉平/降，股價由上往下跌破均線"),
    "S2": ("賣2", "均線仍下降，股價反彈突破均線後又跌回（假突破）"),
    "S3": ("賣3", "均線下降，股價反彈靠近均線但無法突破，再度下跌"),
    "S4": ("賣4", "股價遠高於均線（正乖離過大）且轉弱，防回檔"),
}


def granville(df, ma_col="ma20"):
    """偵測最近幾根 K 線是否出現葛蘭碧八大法則。

    回傳 {"buy": [規則代碼], "sell": [規則代碼], "ma_slope": 斜率, "deviation": 乖離率}
    """
    d = df[["open", "high", "low", "close", ma_col]].dropna()
    out = {"buy": [], "sell": [], "ma_slope": None, "deviation": None}
    if len(d) < 40:
        return out
    c = d["close"].to_numpy()
    h = d["high"].to_numpy()
    lo = d["low"].to_numpy()
    m = d[ma_col].to_numpy()
    n = len(c)
    slope = np.full(n, np.nan)
    slope[SLOPE_N:] = m[SLOPE_N:] / m[:-SLOPE_N] - 1
    dev = c / m - 1
    out["ma_slope"] = float(slope[-1])
    out["deviation"] = float(dev[-1])
    thr = SLOPE_THR

    def up_cross(i):    # i 為負索引
        return c[i] > m[i] and c[i - 1] <= m[i - 1]

    def down_cross(i):
        return c[i] < m[i] and c[i - 1] >= m[i - 1]

    # 買1：近 3 根內向上突破、現在仍在均線上；均線「現在」走平或上升，但穿越前是下降/走平
    #     （均線是落後指標，穿越當天它通常還在微降，所以看的是現在的斜率）
    if c[-1] > m[-1] and slope[-1] >= -thr:
        for k in range(0, 3):
            i = -1 - k
            if up_cross(i) and slope[i - SLOPE_N] <= thr:
                out["buy"].append("B1")
                break
    # 買2：均線上升，近 5 根內曾收在均線下（當時均線仍上升），現在站回
    if slope[-1] > thr and c[-1] > m[-1]:
        for j in range(1, 6):
            if c[-1 - j] < m[-1 - j] and slope[-1 - j] > thr:
                out["buy"].append("B2")
                break
    # 買3：均線上升，近 8 根收盤都在均線上，近期回檔靠近均線(1.5% 內)但沒跌破，今天回升
    if slope[-1] > thr and np.all(c[-8:] > m[-8:]) and c[-1] > c[-2]:
        touch = [lo[-1 - j] / m[-1 - j] for j in range(1, 6)]
        if min(touch) <= 1.015:
            out["buy"].append("B3")
    # 賣1：近 3 根內向下跌破、現在仍在均線下；均線現在走平或下降，但跌破前是上升/走平
    if c[-1] < m[-1] and slope[-1] <= thr:
        for k in range(0, 3):
            i = -1 - k
            if down_cross(i) and slope[i - SLOPE_N] >= -thr:
                out["sell"].append("S1")
                break
    # 賣2：均線下降，近 5 根內曾收在均線上（當時均線已在降），現在又跌回
    if slope[-1] < -thr and c[-1] < m[-1]:
        for j in range(1, 6):
            if c[-1 - j] > m[-1 - j] and slope[-1 - j] < -thr:
                out["sell"].append("S2")
                break
    # 賣3：均線下降，近 8 根收盤都在均線下，近期反彈靠近均線(1.5% 內)但沒突破，今天轉弱
    if slope[-1] < -thr and np.all(c[-8:] < m[-8:]) and c[-1] < c[-2]:
        touch = [h[-1 - j] / m[-1 - j] for j in range(1, 6)]
        if max(touch) >= 0.985:
            out["sell"].append("S3")
    # 買4 / 賣4：乖離過大。門檻 = 該標的自己近 250 日乖離的 5% / 95% 分位，且至少 ±3%
    hist = pd.Series(dev[-250:]).dropna()
    lo_thr, hi_thr = -0.06, 0.06
    if len(hist) >= 120:
        lo_thr = min(-0.03, float(hist.quantile(0.05)))
        hi_thr = max(0.03, float(hist.quantile(0.95)))
    if dev[-1] <= lo_thr and c[-1] >= c[-2]:
        out["buy"].append("B4")
    if dev[-1] >= hi_thr and c[-1] <= c[-2]:
        out["sell"].append("S4")
    out["dev_low_thr"], out["dev_high_thr"] = lo_thr, hi_thr
    return out
