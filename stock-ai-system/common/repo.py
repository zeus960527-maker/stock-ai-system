"""資料庫存取（Supabase / PostgreSQL）。後端寫入、前端讀取都走這裡。"""
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from .db import get_engine

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "supabase" / "schema.sql"


def _clean(v):
    """NaN / numpy 型別 → 可寫入資料庫的 Python 原生型別。"""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


# ------------------------------------------------------------------
# Schema
# ------------------------------------------------------------------
def ensure_schema():
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    sql = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    with get_engine().begin() as conn:
        for stmt in (s.strip() for s in sql.split(";")):
            if stmt:
                conn.execute(text(stmt))


# ------------------------------------------------------------------
# 價格
# ------------------------------------------------------------------
def last_price_date(symbol):
    with get_engine().connect() as conn:
        r = conn.execute(text("SELECT MAX(trade_date) FROM stock_prices WHERE symbol=:s"), {"s": symbol}).scalar()
    return r


def upsert_prices(symbol, df):
    """df：index 為日期，欄位 open/high/low/close/adj_close/volume。"""
    rows = []
    for idx, r in df.iterrows():
        rows.append({
            "s": symbol, "d": pd.Timestamp(idx).date(),
            "o": _clean(r.get("open")), "h": _clean(r.get("high")), "l": _clean(r.get("low")),
            "c": _clean(r.get("close")), "a": _clean(r.get("adj_close")),
            "v": int(_clean(r.get("volume")) or 0),
        })
    rows = [x for x in rows if x["c"] is not None]
    if not rows:
        return 0
    sql = text("""
        INSERT INTO stock_prices (symbol, trade_date, open, high, low, close, adj_close, volume, updated_at)
        VALUES (:s, :d, :o, :h, :l, :c, :a, :v, now())
        ON CONFLICT (symbol, trade_date) DO UPDATE SET
            open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close,
            adj_close=EXCLUDED.adj_close, volume=EXCLUDED.volume, updated_at=now()
    """)
    with get_engine().begin() as conn:
        conn.execute(sql, rows)
    return len(rows)


def load_prices(symbol, days=900):
    since = date.today() - timedelta(days=days)
    with get_engine().connect() as conn:
        df = pd.read_sql(
            text("SELECT trade_date, open, high, low, close, adj_close, volume FROM stock_prices "
                 "WHERE symbol=:s AND trade_date>=:since ORDER BY trade_date"),
            conn, params={"s": symbol, "since": since})
    if df.empty:
        return df
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.set_index("trade_date")
    df.index.name = "date"
    df["volume"] = df["volume"].astype(float)
    return df


# ------------------------------------------------------------------
# 基本面
# ------------------------------------------------------------------
def save_fundamentals(symbol, data, as_of=None):
    as_of = as_of or date.today()
    with get_engine().begin() as conn:
        conn.execute(text("""
            INSERT INTO stock_fundamentals (symbol, as_of, data, updated_at)
            VALUES (:s, :d, CAST(:j AS JSONB), now())
            ON CONFLICT (symbol, as_of) DO UPDATE SET data=EXCLUDED.data, updated_at=now()
        """), {"s": symbol, "d": as_of, "j": json.dumps(data, ensure_ascii=False, default=str)})


def load_fundamentals(symbol):
    with get_engine().connect() as conn:
        r = conn.execute(text("SELECT data, as_of FROM stock_fundamentals WHERE symbol=:s "
                              "ORDER BY as_of DESC LIMIT 1"), {"s": symbol}).fetchone()
    if not r:
        return None
    data = r[0] if isinstance(r[0], dict) else json.loads(r[0])
    data["as_of"] = str(r[1])
    return data


# ------------------------------------------------------------------
# 籌碼
# ------------------------------------------------------------------
def upsert_chips(rows):
    """rows: list of dict(symbol, trade_date, foreign_net, trust_net, dealer_net, total_net)。"""
    if not rows:
        return 0
    sql = text("""
        INSERT INTO stock_chips (symbol, trade_date, foreign_net, trust_net, dealer_net, total_net)
        VALUES (:symbol, :trade_date, :foreign_net, :trust_net, :dealer_net, :total_net)
        ON CONFLICT (symbol, trade_date) DO UPDATE SET
            foreign_net=EXCLUDED.foreign_net, trust_net=EXCLUDED.trust_net,
            dealer_net=EXCLUDED.dealer_net, total_net=EXCLUDED.total_net
    """)
    with get_engine().begin() as conn:
        conn.execute(sql, rows)
    return len(rows)


def chips_dates(symbol):
    with get_engine().connect() as conn:
        rows = conn.execute(text("SELECT trade_date FROM stock_chips WHERE symbol=:s"), {"s": symbol}).fetchall()
    return {r[0] for r in rows}


def load_chips(symbol, days=90):
    since = date.today() - timedelta(days=days)
    with get_engine().connect() as conn:
        df = pd.read_sql(
            text("SELECT trade_date, foreign_net, trust_net, dealer_net, total_net FROM stock_chips "
                 "WHERE symbol=:s AND trade_date>=:since ORDER BY trade_date"),
            conn, params={"s": symbol, "since": since})
    if not df.empty:
        df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df


# ------------------------------------------------------------------
# 新聞
# ------------------------------------------------------------------
def upsert_news(symbol, items):
    if not items:
        return 0
    sql = text("""
        INSERT INTO stock_news (symbol, url_hash, title, publisher, url, summary, published_at, source)
        VALUES (:symbol, :url_hash, :title, :publisher, :url, :summary, :published_at, :source)
        ON CONFLICT (symbol, url_hash) DO UPDATE SET
            title=EXCLUDED.title, summary=EXCLUDED.summary, published_at=EXCLUDED.published_at
    """)
    rows = [{**it, "symbol": symbol} for it in items]
    with get_engine().begin() as conn:
        conn.execute(sql, rows)
    return len(rows)


def load_news(symbol, days=7, limit=30):
    since = datetime.utcnow() - timedelta(days=days)
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            "SELECT title, publisher, url, summary, published_at, source FROM stock_news "
            "WHERE symbol=:s AND (published_at IS NULL OR published_at>=:since) "
            "ORDER BY published_at DESC NULLS LAST LIMIT :n"),
            {"s": symbol, "since": since, "n": limit}).fetchall()
    return [dict(zip(("title", "publisher", "url", "summary", "published_at", "source"), r)) for r in rows]


# ------------------------------------------------------------------
# 訊號
# ------------------------------------------------------------------
def save_signal(symbol, as_of, result, close, levels, trade):
    with get_engine().begin() as conn:
        conn.execute(text("""
            INSERT INTO stock_signals
              (symbol, as_of, action, long_count, short_count, close, entry_price, stop_loss, take_profit,
               criteria, levels, ai_summary, ai_risks, veto_reason, ai_used, ai_model)
            VALUES
              (:symbol, :as_of, :action, :lc, :sc, :close, :entry, :stop, :target,
               CAST(:criteria AS JSONB), CAST(:levels AS JSONB), :summary, CAST(:risks AS JSONB),
               :veto, :ai_used, :ai_model)
            ON CONFLICT (symbol, as_of) DO UPDATE SET
              action=EXCLUDED.action, long_count=EXCLUDED.long_count, short_count=EXCLUDED.short_count,
              close=EXCLUDED.close, entry_price=EXCLUDED.entry_price, stop_loss=EXCLUDED.stop_loss,
              take_profit=EXCLUDED.take_profit, criteria=EXCLUDED.criteria, levels=EXCLUDED.levels,
              ai_summary=EXCLUDED.ai_summary, ai_risks=EXCLUDED.ai_risks, veto_reason=EXCLUDED.veto_reason,
              ai_used=EXCLUDED.ai_used, ai_model=EXCLUDED.ai_model, created_at=now()
        """), {
            "symbol": symbol, "as_of": as_of, "action": result["action"],
            "lc": result["long_count"], "sc": result["short_count"], "close": close,
            "entry": trade.get("entry"), "stop": trade.get("stop"), "target": trade.get("target"),
            "criteria": json.dumps({
                "items": result["criteria"],
                "news_sentiment": result.get("news_sentiment"),
                "news_events": result.get("news_events"),
                "ai_error": result.get("ai_error"),
            }, ensure_ascii=False, default=str),
            "levels": json.dumps(levels, ensure_ascii=False, default=str),
            "summary": result.get("summary"), "risks": json.dumps(result.get("risks") or [], ensure_ascii=False),
            "veto": result.get("veto_reason"), "ai_used": bool(result.get("ai_used")), "ai_model": result.get("ai_model"),
        })


_SIG_COLS = ("symbol, as_of, action, long_count, short_count, close, entry_price, stop_loss, take_profit, "
             "criteria, levels, ai_summary, ai_risks, veto_reason, ai_used, ai_model, created_at")


def _row_to_signal(r):
    keys = [k.strip() for k in _SIG_COLS.split(",")]
    d = dict(zip(keys, r))
    for k in ("criteria", "levels", "ai_risks"):
        if isinstance(d[k], str):
            d[k] = json.loads(d[k])
    return d


def load_latest_signal(symbol):
    with get_engine().connect() as conn:
        r = conn.execute(text(f"SELECT {_SIG_COLS} FROM stock_signals WHERE symbol=:s "
                              "ORDER BY as_of DESC LIMIT 1"), {"s": symbol}).fetchone()
    return _row_to_signal(r) if r else None


def load_signal_history(symbol, n=60):
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            "SELECT as_of, action, long_count, short_count, close, entry_price, stop_loss, take_profit, ai_used "
            "FROM stock_signals WHERE symbol=:s ORDER BY as_of DESC LIMIT :n"), {"s": symbol, "n": n}).fetchall()
    cols = ("as_of", "action", "long_count", "short_count", "close", "entry_price", "stop_loss", "take_profit", "ai_used")
    return pd.DataFrame(rows, columns=cols)
