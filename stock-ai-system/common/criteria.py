"""11 個交易依據的「規則判斷」。

每個面向回傳：
    key      固定代碼
    label    中文名稱
    rule     long（多方達標）/ short（空方達標）/ neutral（未達標）
    reason   一句話說明（含實際數字）
    metrics  原始數字（給 AI 與前端顯示）

這一層是「可重現的客觀規則」；AI 在 ai_judge.py 會拿這些證據做最後判斷（可微調一級、並獨立判斷消息面）。
"""
import numpy as np
import pandas as pd

from .config import GRANVILLE_MA
from .indicators import (
    GRANVILLE_RULES, find_levels, granville, nearest_levels,
)

CRITERIA_ORDER = [
    ("fundamental", "基本面"),
    ("support_resistance", "支撐壓力"),
    ("ma_ema", "MA/EMA"),
    ("granville", "葛蘭碧八大法則"),
    ("macd", "MACD"),
    ("rsi", "RSI"),
    ("kd", "KD"),
    ("bollinger", "布林通道"),
    ("volume", "成交量"),
    ("chips", "籌碼面"),
    ("news", "消息面"),
]
LABELS = dict(CRITERIA_ORDER)


def _res(key, rule, reason, metrics=None):
    return {"key": key, "label": LABELS[key], "rule": rule, "reason": reason, "metrics": metrics or {}}


def _f(x, nd=2):
    try:
        if x is None or not np.isfinite(x):
            return None
        return round(float(x), nd)
    except Exception:
        return None


def _insufficient(key, why="資料不足"):
    return _res(key, "neutral", why)


# ------------------------------------------------------------------
# 1. 基本面
# ------------------------------------------------------------------
def eval_fundamental(fund, close, cfg):
    key = "fundamental"
    if not fund:
        return _insufficient(key, "尚無基本面資料")
    info = fund.get("info") or {}
    th = cfg.get("fund", {})
    score, n, notes, metrics = 0, 0, [], {}

    def add(s, text):
        nonlocal score, n
        score += s
        n += 1
        notes.append(text)

    ttm_div = fund.get("ttm_dividend")
    if ttm_div and close:
        y = ttm_div / close
        metrics["ttm_yield"] = _f(y, 4)
        ms = th.get("min_yield", 0.03)
        if y >= ms:
            add(1, f"近12月殖利率 {y:.2%} ≥ {ms:.1%}")
        elif y < ms * 0.6:
            add(-1, f"近12月殖利率 {y:.2%} 偏低")
        else:
            add(0, f"近12月殖利率 {y:.2%} 普通")

    pe = info.get("trailingPE")
    if pe and pe > 0:
        metrics["pe"] = _f(pe)
        if pe <= th.get("pe_cheap", 18):
            add(1, f"本益比 {pe:.1f} 偏低")
        elif pe >= th.get("pe_rich", 25):
            add(-1, f"本益比 {pe:.1f} 偏高")
        else:
            add(0, f"本益比 {pe:.1f} 合理")

    if cfg.get("type") == "stock":
        roe = info.get("returnOnEquity")
        if roe is not None:
            metrics["roe"] = _f(roe, 4)
            if roe >= th.get("min_roe", 0.08):
                add(1, f"ROE {roe:.1%} 良好")
            elif roe < 0.05:
                add(-1, f"ROE {roe:.1%} 偏低")
            else:
                add(0, f"ROE {roe:.1%} 普通")
        fcf = info.get("freeCashflow")
        if fcf is not None:
            metrics["free_cashflow"] = fcf
            add(1 if fcf > 0 else -1, "自由現金流為" + ("正" if fcf > 0 else "負"))
        rg = info.get("revenueGrowth")
        if rg is not None:
            metrics["revenue_growth"] = _f(rg, 4)
            if rg > 0.02:
                add(1, f"營收成長 {rg:.1%}")
            elif rg < -0.05:
                add(-1, f"營收衰退 {rg:.1%}")
            else:
                add(0, f"營收成長 {rg:.1%} 持平")
    else:
        nav = info.get("navPrice")
        if nav and nav > 0 and close:
            prem = close / nav - 1
            if abs(prem) < 0.2:   # 資料明顯錯誤時不採用
                metrics["premium_to_nav"] = _f(prem, 4)
                if prem > 0.01:
                    add(-1, f"溢價 {prem:.2%}")
                elif prem < -0.01:
                    add(1, f"折價 {prem:.2%}")
                else:
                    add(0, f"折溢價 {prem:+.2%} 正常")
        r3 = info.get("threeYearAverageReturn")
        if r3 is not None:
            metrics["ret_3y_avg"] = _f(r3, 4)
            if r3 >= th.get("min_ret3y", 0.08):
                add(1, f"3年平均報酬 {r3:.1%}")
            elif r3 < 0:
                add(-1, f"3年平均報酬 {r3:.1%}")
            else:
                add(0, f"3年平均報酬 {r3:.1%}")

    metrics["score"], metrics["n_metrics"] = score, n
    if n < 2:
        return _res(key, "neutral", "可用的基本面指標不足 2 項，不計入達標", metrics)
    rule = "long" if score >= 2 else "short" if score <= -2 else "neutral"
    return _res(key, rule, f"基本面計分 {score:+d}/{n}：" + "；".join(notes), metrics)


# ------------------------------------------------------------------
# 2. 支撐壓力
# ------------------------------------------------------------------
def eval_support_resistance(df):
    key = "support_resistance"
    if len(df) < 80 or pd.isna(df["atr14"].iloc[-1]):
        return _insufficient(key)
    close = float(df["close"].iloc[-1])
    prev = float(df["close"].iloc[-2])
    atr = float(df["atr14"].iloc[-1])
    levels = find_levels(df)
    sup, res = nearest_levels(levels, close)
    metrics = {"support": sup, "resistance": res}

    # 突破 / 跌破：用「3 天前以前」就存在的價位，看這 3 天內是否越過
    prior = find_levels(df.iloc[:-3])
    c4 = float(df["close"].iloc[-4])
    vr = df["vol_ratio"].iloc[-1]
    for L in prior:
        p = L["price"]
        if L["touches"] >= 2 and c4 <= p and close > p * 1.003 and (pd.isna(vr) or vr >= 1.1):
            return _res(key, "long", f"放量突破壓力 {p}（該價位被測試 {L['touches']} 次）", metrics)
    for L in prior:
        p = L["price"]
        if L["touches"] >= 2 and c4 >= p and close < p * 0.997:
            return _res(key, "short", f"跌破支撐 {p}（該價位被測試 {L['touches']} 次）", metrics)

    # 判斷進出場只採用「至少被測試 2 次」的價位；只出現 1 次的近期高低點僅作參考顯示
    strong_s = [x for x in sup if x["touches"] >= 2]
    strong_r = [x for x in res if x["touches"] >= 2]
    S = strong_s[0]["price"] if strong_s else None
    R = strong_r[0]["price"] if strong_r else None
    if S and (close - S) / close <= 0.02 and close >= prev:
        risk = close - (S - 0.5 * atr)
        rr = (R - close) / risk if (R and risk > 0) else None
        metrics["risk_reward"] = _f(rr)
        if rr is None or rr >= 1.5:
            txt = f"{rr:.1f}" if rr else "上方無明顯壓力"
            return _res(key, "long", f"貼近支撐 {S} 且止跌，風險報酬比 {txt}", metrics)
    if R and (R - close) / close <= 0.015 and close < prev:
        return _res(key, "short", f"逼近壓力 {R} 且轉弱", metrics)
    s_txt = f"支撐 {S}" if S else "無下方支撐"
    r_txt = f"壓力 {R}" if R else "無上方壓力"
    return _res(key, "neutral", f"位於區間中段（{s_txt}／{r_txt}）", metrics)


# ------------------------------------------------------------------
# 3. MA / EMA
# ------------------------------------------------------------------
def eval_ma_ema(df):
    key = "ma_ema"
    r = df.iloc[-1]
    if pd.isna(r["ma60"]) or pd.isna(r["ema26"]):
        return _insufficient(key)
    slope20 = df["ma20"].iloc[-1] / df["ma20"].iloc[-6] - 1
    m = {"close": _f(r["close"]), "ma20": _f(r["ma20"]), "ma60": _f(r["ma60"]),
         "ema12": _f(r["ema12"]), "ema26": _f(r["ema26"]), "ma20_slope5": _f(slope20, 4)}
    if r["close"] > r["ma20"] > r["ma60"] and r["ema12"] > r["ema26"] and slope20 > 0:
        return _res(key, "long", "多頭排列：收盤>MA20>MA60、EMA12>EMA26、MA20 上彎", m)
    if r["close"] < r["ma20"] < r["ma60"] and r["ema12"] < r["ema26"] and slope20 < 0:
        return _res(key, "short", "空頭排列：收盤<MA20<MA60、EMA12<EMA26、MA20 下彎", m)
    return _res(key, "neutral", "均線排列未成多頭或空頭", m)


# ------------------------------------------------------------------
# 4. 葛蘭碧八大法則
# ------------------------------------------------------------------
def eval_granville(df):
    key = "granville"
    ma_col = f"ma{GRANVILLE_MA}"
    if ma_col not in df.columns:
        df = df.assign(**{ma_col: df["close"].rolling(GRANVILLE_MA).mean()})
    g = granville(df, ma_col)
    metrics = {"ma": ma_col.upper(), **{k: _f(v, 4) if isinstance(v, float) else v for k, v in g.items()}}
    if g["ma_slope"] is None:
        return _insufficient(key)
    names = lambda ids: "、".join(f"{GRANVILLE_RULES[i][0]}（{GRANVILLE_RULES[i][1]}）" for i in ids)  # noqa: E731
    nb, ns = len(g["buy"]), len(g["sell"])
    if nb > ns:
        return _res(key, "long", f"以 {ma_col.upper()} 判斷，出現 " + names(g["buy"]), metrics)
    if ns > nb:
        return _res(key, "short", f"以 {ma_col.upper()} 判斷，出現 " + names(g["sell"]), metrics)
    if nb == ns and nb > 0:
        return _res(key, "neutral", f"買賣法則同時出現（{names(g['buy'])} vs {names(g['sell'])}），互相抵銷", metrics)
    return _res(key, "neutral", f"以 {ma_col.upper()} 判斷，未出現八大法則買賣點", metrics)


# ------------------------------------------------------------------
# 5. MACD
# ------------------------------------------------------------------
def eval_macd(df):
    key = "macd"
    r = df.iloc[-1]
    if pd.isna(r["dea"]):
        return _insufficient(key)
    dif, dea, hist = df["dif"], df["dea"], df["macd_hist"]
    m = {"dif": _f(r["dif"], 3), "dea": _f(r["dea"], 3), "hist": _f(r["macd_hist"], 3)}
    if dif.iloc[-1] > dea.iloc[-1]:
        for k in range(3):
            if dif.iloc[-1 - k] > dea.iloc[-1 - k] and dif.iloc[-2 - k] <= dea.iloc[-2 - k]:
                return _res(key, "long", f"{k} 天前 DIF 上穿 DEA（黃金交叉）" if k else "今日 DIF 上穿 DEA（黃金交叉）", m)
        if hist.iloc[-1] > hist.iloc[-2] > hist.iloc[-3] and dif.iloc[-1] > 0:
            return _res(key, "long", "DIF>DEA 且在零軸上，柱狀體連 2 日放大", m)
    elif dif.iloc[-1] < dea.iloc[-1]:
        for k in range(3):
            if dif.iloc[-1 - k] < dea.iloc[-1 - k] and dif.iloc[-2 - k] >= dea.iloc[-2 - k]:
                return _res(key, "short", f"{k} 天前 DIF 下穿 DEA（死亡交叉）" if k else "今日 DIF 下穿 DEA（死亡交叉）", m)
        if hist.iloc[-1] < hist.iloc[-2] < hist.iloc[-3] and dif.iloc[-1] < 0:
            return _res(key, "short", "DIF<DEA 且在零軸下，柱狀體連 2 日放大", m)
    return _res(key, "neutral", "MACD 無明確方向訊號", m)


# ------------------------------------------------------------------
# 6. RSI
# ------------------------------------------------------------------
def eval_rsi(df):
    key = "rsi"
    s = df["rsi14"]
    if s.isna().iloc[-1] or len(s.dropna()) < 5:
        return _insufficient(key)
    r, p, p3 = float(s.iloc[-1]), float(s.iloc[-2]), float(s.iloc[-4])
    m = {"rsi14": _f(r, 1), "rsi_prev": _f(p, 1)}
    recent = s.iloc[-4:]
    if r <= 30 or (recent.iloc[:-1].min() < 30 <= r):
        return _res(key, "long", f"RSI {r:.1f}，超賣或剛由 30 以下回升", m)
    if r >= 70 or (recent.iloc[:-1].max() > 70 >= r):
        return _res(key, "short", f"RSI {r:.1f}，超買或剛由 70 以上回落", m)
    if 50 <= r < 70 and r > p3:
        return _res(key, "long", f"RSI {r:.1f} 位於強勢區且上升", m)
    if 30 < r < 50 and r < p3:
        return _res(key, "short", f"RSI {r:.1f} 位於弱勢區且下降", m)
    return _res(key, "neutral", f"RSI {r:.1f}，無明確訊號", m)


# ------------------------------------------------------------------
# 7. KD
# ------------------------------------------------------------------
def eval_kd(df):
    key = "kd"
    k, d = df["k"], df["d"]
    if k.isna().iloc[-1] or len(k.dropna()) < 5:
        return _insufficient(key)
    kv, dv = float(k.iloc[-1]), float(d.iloc[-1])
    m = {"k": _f(kv, 1), "d": _f(dv, 1)}
    for i in range(2):
        if k.iloc[-1 - i] > d.iloc[-1 - i] and k.iloc[-2 - i] <= d.iloc[-2 - i] and kv <= 80:
            return _res(key, "long", f"K 上穿 D（黃金交叉），K={kv:.1f}", m)
        if k.iloc[-1 - i] < d.iloc[-1 - i] and k.iloc[-2 - i] >= d.iloc[-2 - i] and kv >= 20:
            return _res(key, "short", f"K 下穿 D（死亡交叉），K={kv:.1f}", m)
    if kv < 20 and kv > float(k.iloc[-2]):
        return _res(key, "long", f"K={kv:.1f} 低檔鈍化後回升", m)
    if kv > 80 and kv < float(k.iloc[-2]):
        return _res(key, "short", f"K={kv:.1f} 高檔轉折向下", m)
    return _res(key, "neutral", f"K={kv:.1f}、D={dv:.1f}，無明確訊號", m)


# ------------------------------------------------------------------
# 8. 布林通道
# ------------------------------------------------------------------
def eval_bollinger(df):
    key = "bollinger"
    r = df.iloc[-1]
    if pd.isna(r["bb_up"]) or len(df) < 140:
        return _insufficient(key)
    close, prev = float(r["close"]), float(df["close"].iloc[-2])
    pctb = float(r["bb_pctb"])
    width = df["bb_width"]
    m = {"pctb": _f(pctb, 3), "bb_up": _f(r["bb_up"]), "bb_low": _f(r["bb_low"]), "bandwidth": _f(r["bb_width"], 4)}
    # 擠壓後突破：近 10 日內頻寬曾落在近 120 日最低 20%
    q20 = width.iloc[-120:].quantile(0.2)
    squeezed = bool((width.iloc[-10:] <= q20).any())
    expanding = width.iloc[-1] > width.iloc[-2]
    if squeezed and expanding and close > r["bb_up"]:
        return _res(key, "long", "通道收斂後向上突破上軌、頻寬擴張", m)
    if squeezed and expanding and close < r["bb_low"]:
        return _res(key, "short", "通道收斂後向下跌破下軌、頻寬擴張", m)
    # 回到通道內（假突破）
    for k in range(1, 4):
        if df["close"].iloc[-1 - k] < df["bb_low"].iloc[-1 - k] and close >= r["bb_low"]:
            return _res(key, "long", "由下軌外收回通道內", m)
        if df["close"].iloc[-1 - k] > df["bb_up"].iloc[-1 - k] and close <= r["bb_up"]:
            return _res(key, "short", "由上軌外跌回通道內", m)
    if pctb <= 0.15 and close > prev:
        return _res(key, "long", f"%B={pctb:.2f} 貼近下軌且收紅", m)
    if pctb >= 0.85 and close < prev:
        return _res(key, "short", f"%B={pctb:.2f} 貼近上軌且收黑", m)
    if pctb <= 0.15:
        return _res(key, "neutral", f"%B={pctb:.2f} 貼近下軌，但尚未止跌", m)
    if pctb >= 0.85:
        return _res(key, "neutral", f"%B={pctb:.2f} 貼近上軌，但尚未轉弱", m)
    return _res(key, "neutral", f"%B={pctb:.2f}，在通道中間", m)


# ------------------------------------------------------------------
# 9. 成交量
# ------------------------------------------------------------------
def eval_volume(df):
    key = "volume"
    r = df.iloc[-1]
    if pd.isna(r["vol_ratio"]):
        return _insufficient(key)
    chg = float(r["close"] / df["close"].iloc[-2] - 1)
    vr = float(r["vol_ratio"])
    m = {"vol_ratio": _f(vr), "price_change": _f(chg, 4), "volume": int(r["volume"])}
    if vr >= 1.3 and chg >= 0.003:
        return _res(key, "long", f"價漲量增：量為 20 日均量 {vr:.1f} 倍、漲 {chg:.2%}", m)
    if vr >= 1.3 and chg <= -0.003:
        return _res(key, "short", f"價跌量增：量為 20 日均量 {vr:.1f} 倍、跌 {chg:.2%}", m)
    if not pd.isna(r["obv_ema20"]):
        if r["obv"] > r["obv_ema20"] and r["close"] > r["ma20"]:
            return _res(key, "long", "OBV 在均線之上且股價在月線之上，資金持續流入", m)
        if r["obv"] < r["obv_ema20"] and r["close"] < r["ma20"]:
            return _res(key, "short", "OBV 在均線之下且股價在月線之下，資金持續流出", m)
    return _res(key, "neutral", f"量能 {vr:.1f} 倍均量，無明確訊號", m)


# ------------------------------------------------------------------
# 10. 籌碼面（三大法人）
# ------------------------------------------------------------------
def eval_chips(chips, df):
    key = "chips"
    if chips is None or len(chips) < 5:
        return _insufficient(key, "三大法人資料不足 5 個交易日")
    chips = chips.sort_values("trade_date")
    last_chip = pd.to_datetime(chips["trade_date"].iloc[-1])
    last_px = pd.to_datetime(df.index[-1])
    if (last_px - last_chip).days > 5:
        return _insufficient(key, f"三大法人資料過舊（最新 {last_chip.date()}）")
    avg_vol = df["vol_ma20"].iloc[-1]
    if pd.isna(avg_vol) or avg_vol <= 0:
        return _insufficient(key)
    ft = (chips["foreign_net"].fillna(0) + chips["trust_net"].fillna(0)).astype(float)
    f5, f10 = ft.iloc[-5:].sum(), ft.iloc[-10:].sum()
    foreign5 = float(chips["foreign_net"].fillna(0).iloc[-5:].sum())
    trust5 = float(chips["trust_net"].fillna(0).iloc[-5:].sum())
    ratio5 = f5 / (5 * avg_vol)
    m = {"foreign_5d": int(foreign5), "trust_5d": int(trust5), "foreign_trust_10d": int(f10),
         "ratio_5d_vs_avgvol": _f(ratio5, 4), "last_chip_date": str(last_chip.date())}
    txt = f"外資5日 {foreign5/1000:+,.0f} 張、投信5日 {trust5/1000:+,.0f} 張（合計約日均量 {ratio5:+.1%}）"
    if ratio5 >= 0.01 and f10 > 0:
        return _res(key, "long", "外資+投信連續買超：" + txt, m)
    if ratio5 <= -0.01 and f10 < 0:
        return _res(key, "short", "外資+投信連續賣超：" + txt, m)
    return _res(key, "neutral", "法人買賣超不明顯：" + txt, m)


# ------------------------------------------------------------------
# 11. 消息面（規則版＝關鍵字；有 AI 時由 AI 取代）
# ------------------------------------------------------------------
POS_WORDS = ["上調", "調升", "創高", "創新高", "成長", "增加", "優於預期", "利多", "獲利", "配息增", "加碼", "買超", "看好", "突破", "轉盈", "擴產", "得標"]
NEG_WORDS = ["下調", "調降", "衰退", "下滑", "虧損", "不如預期", "利空", "減少", "賣超", "示警", "裁罰", "罰款", "下修", "重挫", "跳水", "停電", "當機", "資安", "調查"]


def eval_news_keywords(news):
    key = "news"
    if not news:
        return _insufficient(key, "近期無相關新聞")
    pos = neg = 0
    for n in news:
        t = (n.get("title") or "") + (n.get("summary") or "")
        pos += sum(w in t for w in POS_WORDS)
        neg += sum(w in t for w in NEG_WORDS)
    tot = pos + neg
    score = (pos - neg) / tot if tot else 0.0
    m = {"headline_count": len(news), "pos_hits": pos, "neg_hits": neg, "score": _f(score)}
    if len(news) >= 3 and tot >= 3 and score >= 0.35:
        return _res(key, "long", f"關鍵字偏多（利多詞 {pos}／利空詞 {neg}，共 {len(news)} 則）", m)
    if len(news) >= 3 and tot >= 3 and score <= -0.35:
        return _res(key, "short", f"關鍵字偏空（利多詞 {pos}／利空詞 {neg}，共 {len(news)} 則）", m)
    return _res(key, "neutral", f"消息面中性（利多詞 {pos}／利空詞 {neg}，共 {len(news)} 則）", m)


# ------------------------------------------------------------------
# 總評估
# ------------------------------------------------------------------
def evaluate_all(df, cfg, fundamentals=None, chips=None, news=None):
    """df 需已經過 add_indicators。回傳 11 個面向的 list（依 CRITERIA_ORDER）。"""
    close = float(df["close"].iloc[-1])
    return [
        eval_fundamental(fundamentals, close, cfg),
        eval_support_resistance(df),
        eval_ma_ema(df),
        eval_granville(df),
        eval_macd(df),
        eval_rsi(df),
        eval_kd(df),
        eval_bollinger(df),
        eval_volume(df),
        eval_chips(chips, df),
        eval_news_keywords(news),
    ]


# ------------------------------------------------------------------
# 進出場價位（由程式計算，不交給 AI）
# ------------------------------------------------------------------
def trade_levels(action, df):
    """buy：停損放支撐下方、停利看壓力；sell：鏡像（停損＝重新站上壓力、目標＝下方支撐）。"""
    if action not in ("buy", "sell") or pd.isna(df["atr14"].iloc[-1]):
        return {"entry": None, "stop": None, "target": None}
    close = float(df["close"].iloc[-1])
    atr = float(df["atr14"].iloc[-1])
    sup, res = nearest_levels(find_levels(df), close)
    if action == "buy":
        stop = close - 2 * atr
        if sup and (close - sup[0]["price"]) <= 2.5 * atr:
            stop = sup[0]["price"] - 0.5 * atr
        risk = max(close - stop, 0.01)
        tp = res[0]["price"] if res and (res[0]["price"] - close) >= 1.2 * risk else close + 1.5 * risk
    else:
        stop = close + 2 * atr
        if res and (res[0]["price"] - close) <= 2.5 * atr:
            stop = res[0]["price"] + 0.5 * atr
        risk = max(stop - close, 0.01)
        tp = sup[0]["price"] if sup and (close - sup[0]["price"]) >= 1.2 * risk else close - 1.5 * risk
    return {"entry": round(close, 2), "stop": round(stop, 2), "target": round(tp, 2)}
