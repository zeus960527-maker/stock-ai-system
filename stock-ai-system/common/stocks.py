"""追蹤標的清單與各標的的基本面判斷門檻。

要新增標的只要在 STOCKS 加一筆即可（前後端都會自動帶入）。
"""

STOCKS = {
    "0050": {
        "yf": "0050.TW",
        "name": "元大台灣50",
        "type": "etf",
        # 基本面門檻（ETF：看殖利率、持股本益比、折溢價、長期報酬）
        "fund": {"min_yield": 0.02, "pe_cheap": 18, "pe_rich": 25, "min_ret3y": 0.08},
        "news_queries": ["元大台灣50", "0050 ETF", "台股 大盤 外資"],
    },
    "0056": {
        "yf": "0056.TW",
        "name": "元大高股息",
        "type": "etf",
        "fund": {"min_yield": 0.04, "pe_cheap": 13, "pe_rich": 18, "min_ret3y": 0.06},
        "news_queries": ["元大高股息", "0056 ETF 配息", "高股息ETF"],
    },
    "2412": {
        "yf": "2412.TW",
        "name": "中華電信",
        "type": "stock",
        # 個股：看本益比、ROE、殖利率、自由現金流、營收成長
        "fund": {"min_yield": 0.035, "pe_cheap": 24, "pe_rich": 30, "min_roe": 0.08},
        "news_queries": ["中華電信", "2412 中華電 法說", "電信 5G 資費"],
    },
}

SYMBOLS = list(STOCKS.keys())


def yf_symbol(code):
    return STOCKS[code]["yf"]


def display_name(code):
    return f"{code} {STOCKS[code]['name']}"
