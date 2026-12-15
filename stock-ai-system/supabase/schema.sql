-- 在 Supabase → SQL Editor 貼上執行一次即可（後端啟動時也會自動 CREATE IF NOT EXISTS）。

CREATE TABLE IF NOT EXISTS stock_prices (
    symbol     TEXT        NOT NULL,
    trade_date DATE        NOT NULL,
    open       DOUBLE PRECISION,
    high       DOUBLE PRECISION,
    low        DOUBLE PRECISION,
    close      DOUBLE PRECISION,
    adj_close  DOUBLE PRECISION,
    volume     BIGINT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, trade_date)
);

CREATE TABLE IF NOT EXISTS stock_fundamentals (
    symbol  TEXT  NOT NULL,
    as_of   DATE  NOT NULL,
    data    JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, as_of)
);

-- 三大法人買賣超（股數）。來源：證交所公開資料（yfinance 沒有提供籌碼面）
CREATE TABLE IF NOT EXISTS stock_chips (
    symbol     TEXT   NOT NULL,
    trade_date DATE   NOT NULL,
    foreign_net BIGINT,
    trust_net   BIGINT,
    dealer_net  BIGINT,
    total_net   BIGINT,
    PRIMARY KEY (symbol, trade_date)
);

CREATE TABLE IF NOT EXISTS stock_news (
    symbol       TEXT NOT NULL,
    url_hash     TEXT NOT NULL,
    title        TEXT NOT NULL,
    publisher    TEXT,
    url          TEXT,
    summary      TEXT,
    published_at TIMESTAMPTZ,
    source       TEXT,
    PRIMARY KEY (symbol, url_hash)
);
CREATE INDEX IF NOT EXISTS idx_stock_news_time ON stock_news (symbol, published_at DESC);

CREATE TABLE IF NOT EXISTS stock_signals (
    id           BIGSERIAL PRIMARY KEY,
    symbol       TEXT NOT NULL,
    as_of        DATE NOT NULL,
    action       TEXT NOT NULL,              -- buy / sell / hold
    long_count   INT  NOT NULL,
    short_count  INT  NOT NULL,
    close        DOUBLE PRECISION,
    entry_price  DOUBLE PRECISION,
    stop_loss    DOUBLE PRECISION,
    take_profit  DOUBLE PRECISION,
    criteria     JSONB NOT NULL,             -- 11 個面向的規則判斷 + AI 最終判斷
    levels       JSONB,                      -- 支撐壓力
    ai_summary   TEXT,
    ai_risks     JSONB,
    veto_reason  TEXT,
    ai_used      BOOLEAN NOT NULL DEFAULT FALSE,
    ai_model     TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (symbol, as_of)
);

-- Supabase 會把 public schema 透過 REST API 對外開放。
-- 開啟 RLS 且不建立任何 policy = 匿名金鑰完全讀不到；
-- 後端/前端用的是資料庫直連帳號（postgres 或你建的專用角色），不受影響。
ALTER TABLE stock_prices       ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_fundamentals ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_chips        ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_news         ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_signals      ENABLE ROW LEVEL SECURITY;
