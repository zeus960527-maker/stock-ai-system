"""資料收集：價格 / 基本面 / 新聞（yfinance）＋ 籌碼（證交所三大法人）。全部寫進 Supabase。

為什麼籌碼不是 yfinance？ yfinance 沒有台股「三大法人買賣超」，所以這一項改用證交所公開 API
（免金鑰）。其餘全部走 yfinance；新聞另外補 Google News RSS（Yahoo 對台股新聞很少）。
"""
import hashlib
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import repo  # noqa: E402
from common.config import get_int  # noqa: E402
from common.stocks import STOCKS  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (compatible; stock-ai-system/1.0)"}


def log(msg):
    print(f"[collect] {time.strftime('%m-%d %H:%M:%S')} {msg}", flush=True)


def _retry(fn, tries=3, base_sleep=3.0, what=""):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # yfinance / 網路偶發錯誤
            last = e
            log(f"⚠️ {what} 失敗（{i + 1}/{tries}）：{e!r}")
            time.sleep(base_sleep * (i + 1))
    raise last


# ------------------------------------------------------------------
# 價格（yfinance → stock_prices）
# ------------------------------------------------------------------
def _history(ticker, **kw):
    h = ticker.history(interval="1d", auto_adjust=False, actions=False, **kw)
    if h is None or h.empty:
        raise RuntimeError("yfinance 回傳空資料")
    h = h.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close",
                          "Adj Close": "adj_close", "Volume": "volume"})
    h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
    h = h[["open", "high", "low", "close", "adj_close", "volume"]].dropna(subset=["close"])
    return h[~h.index.duplicated(keep="last")]


def fetch_prices(code):
    import yfinance as yf
    t = yf.Ticker(STOCKS[code]["yf"])
    last = repo.last_price_date(code)
    full = last is None
    if not full:
        recent = _retry(lambda: _history(t, start=(last - timedelta(days=10)).isoformat()), what=f"{code} 價格")
        # 偵測分割 / 還原調整：Yahoo 的 Close 會隨分割回溯調整，若重疊區間舊資料和新資料對不上，就整段重抓
        stored = repo.load_prices(code, days=(date.today() - last).days + 12)
        both = stored["close"].to_frame("old").join(recent["close"].to_frame("new"), how="inner").dropna()
        if len(both) >= 2 and ((both["new"] / both["old"] - 1).abs() > 0.01).any():
            log(f"♻️ {code} 偵測到歷史價格被調整（分割/除權），重新下載全部歷史")
            full = True
        else:
            n = repo.upsert_prices(code, recent)
            log(f"✅ {code} 價格更新 {n} 筆，最新 {recent.index[-1].date()}")
            return n
    h = _retry(lambda: _history(t, period="3y"), what=f"{code} 價格(完整)")
    n = repo.upsert_prices(code, h)
    log(f"✅ {code} 價格完整下載 {n} 筆，最新 {h.index[-1].date()}")
    return n


# ------------------------------------------------------------------
# 基本面（yfinance → stock_fundamentals）
# ------------------------------------------------------------------
INFO_KEEP = [
    "shortName", "quoteType", "trailingPE", "forwardPE", "priceToBook", "returnOnEquity", "profitMargins",
    "revenueGrowth", "earningsGrowth", "freeCashflow", "debtToEquity", "payoutRatio", "dividendRate",
    "dividendYield", "marketCap", "beta", "navPrice", "yield", "threeYearAverageReturn",
    "fiveYearAverageReturn", "totalAssets", "annualReportExpenseRatio", "fiftyTwoWeekHigh", "fiftyTwoWeekLow",
]


def fetch_fundamentals(code):
    import yfinance as yf
    t = yf.Ticker(STOCKS[code]["yf"])
    try:
        info = _retry(lambda: t.info or {}, tries=2, what=f"{code} info")
    except Exception:
        info = {}
    divs = []
    try:
        s = _retry(lambda: t.dividends, tries=2, what=f"{code} 股利")
        if s is not None and len(s):
            s.index = pd.to_datetime(s.index).tz_localize(None)
            s = s[s.index >= pd.Timestamp.today() - pd.Timedelta(days=3 * 365)]
            divs = [{"date": str(i.date()), "amount": float(v)} for i, v in s.items()]
    except Exception:
        pass
    cutoff = str(date.today() - timedelta(days=365))
    ttm = sum(d["amount"] for d in divs if d["date"] >= cutoff)
    data = {
        "type": STOCKS[code]["type"],
        "info": {k: info[k] for k in INFO_KEEP if info.get(k) is not None},
        "dividends": divs,
        "ttm_dividend": round(ttm, 4) if ttm else None,
    }
    repo.save_fundamentals(code, data)
    log(f"✅ {code} 基本面更新（info {len(data['info'])} 欄、近12月股利 {data['ttm_dividend']}）")
    return len(data["info"])


# ------------------------------------------------------------------
# 籌碼（證交所三大法人買賣超 → stock_chips）
# ------------------------------------------------------------------
T86_URL = "https://www.twse.com.tw/rwd/zh/fund/T86"


def _num(x):
    try:
        return int(str(x).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def parse_t86(payload, codes):
    """解析證交所 T86 回傳，欄位用名稱前綴比對（欄位順序歷年有改過，不寫死位置）。"""
    if not payload or payload.get("stat") != "OK":
        return {}
    fields = [str(f).strip() for f in payload.get("fields", [])]

    def idx(pred):
        return next((i for i, f in enumerate(fields) if pred(f)), None)

    i_code = idx(lambda f: f.startswith("證券代號"))
    i_for = idx(lambda f: f.startswith("外陸資買賣超") or f.startswith("外資及陸資買賣超"))
    i_for2 = idx(lambda f: f.startswith("外資自營商買賣超"))
    i_trust = idx(lambda f: f.startswith("投信買賣超"))
    i_dealer = idx(lambda f: f.startswith("自營商買賣超股數") and "(" not in f and "（" not in f)
    i_total = idx(lambda f: f.startswith("三大法人買賣超"))
    if i_code is None or i_total is None:
        log(f"⚠️ T86 欄位格式無法辨識：{fields}")
        return {}
    out = {}
    for row in payload.get("data", []):
        code = str(row[i_code]).strip()
        if code not in codes:
            continue
        foreign = _num(row[i_for]) if i_for is not None else None
        if foreign is not None and i_for2 is not None:
            foreign += _num(row[i_for2]) or 0
        out[code] = {
            "foreign_net": foreign,
            "trust_net": _num(row[i_trust]) if i_trust is not None else None,
            "dealer_net": _num(row[i_dealer]) if i_dealer is not None else None,
            "total_net": _num(row[i_total]),
        }
    return out


def _fetch_t86(d):
    r = requests.get(T86_URL, params={"date": d.strftime("%Y%m%d"), "selectType": "ALLBUT0999", "response": "json"},
                     headers=UA, timeout=20)
    r.raise_for_status()
    return r.json()


def fetch_chips(backfill_days=None):
    """第一次執行回補近 N 天；之後只補「最新已存日期前 3 天」到今天。"""
    backfill_days = backfill_days or get_int("CHIPS_BACKFILL_DAYS", 45)
    codes = set(STOCKS)
    have = {c: repo.chips_dates(c) for c in codes}
    latest = max((max(v) for v in have.values() if v), default=None)
    start = (latest - timedelta(days=3)) if latest else date.today() - timedelta(days=backfill_days)
    saved, d, requests_made = 0, date.today(), 0
    while d >= start:
        if d.weekday() < 5 and not all(d in have[c] for c in codes):
            if requests_made:
                time.sleep(3.5)   # 證交所限流：約 5 秒內不超過 3 次請求
            requests_made += 1
            try:
                payload = _retry(lambda d=d: _fetch_t86(d), tries=2, what=f"T86 {d}")
            except Exception:
                payload = None
            rows = parse_t86(payload, codes)
            if rows:
                saved += repo.upsert_chips([{"symbol": c, "trade_date": d, **v} for c, v in rows.items()])
        d -= timedelta(days=1)
    log(f"✅ 三大法人更新 {saved} 筆（請求 {requests_made} 次）")
    return saved


# ------------------------------------------------------------------
# 新聞（yfinance + Google News RSS → stock_news）
# ------------------------------------------------------------------
def _title_hash(title):
    norm = re.sub(r"\s+|[-－–—|｜]", "", title or "").lower()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:20]


def _yf_news(code):
    import yfinance as yf
    out = []
    for item in (yf.Ticker(STOCKS[code]["yf"]).news or []):
        c = item.get("content") or item
        title = c.get("title")
        if not title:
            continue
        url = ((c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
               or c.get("link"))
        ts = c.get("pubDate") or c.get("providerPublishTime")
        try:
            pub = (datetime.fromtimestamp(ts, tz=timezone.utc) if isinstance(ts, (int, float))
                   else pd.Timestamp(ts).to_pydatetime())
        except Exception:
            pub = None
        out.append({"title": title.strip(), "publisher": (c.get("provider") or {}).get("displayName") or c.get("publisher"),
                    "url": url, "summary": c.get("summary"), "published_at": pub, "source": "yfinance"})
    return out


def _google_news(query, days=7, limit=12):
    url = f"https://news.google.com/rss/search?q={quote(query + f' when:{days}d')}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        title = (it.findtext("title") or "").strip()
        src = (it.findtext("source") or "").strip() or None
        if src and title.endswith(f" - {src}"):
            title = title[: -len(src) - 3].strip()
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            pub = None
        if title:
            out.append({"title": title, "publisher": src, "url": it.findtext("link"),
                        "summary": None, "published_at": pub, "source": "google_news"})
        if len(out) >= limit:
            break
    return out


def fetch_news(code):
    items = []
    try:
        items += _yf_news(code)
    except Exception as e:
        log(f"⚠️ {code} yfinance 新聞失敗：{e!r}")
    for q in STOCKS[code]["news_queries"]:
        try:
            items += _google_news(q)
        except Exception as e:
            log(f"⚠️ {code} Google News『{q}』失敗：{e!r}")
        time.sleep(1)
    seen, rows = set(), []
    for it in items:
        h = _title_hash(it["title"])
        if h in seen:
            continue
        seen.add(h)
        rows.append({**it, "url_hash": h})
    n = repo.upsert_news(code, rows)
    log(f"✅ {code} 新聞 {n} 則")
    return n
