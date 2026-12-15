"""每日分析：讀 Supabase 的資料 → 11 面向規則判斷 → AI 判斷 → 寫入 stock_signals。"""
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import repo  # noqa: E402
from common.ai_judge import judge  # noqa: E402
from common.config import TAIWAN_TZ  # noqa: E402
from common.criteria import evaluate_all, trade_levels  # noqa: E402
from common.indicators import add_indicators, find_levels, nearest_levels  # noqa: E402
from common.stocks import STOCKS  # noqa: E402

MIN_BARS = 150   # MA60 + 布林 120 日分位數需要足夠的歷史


def log(msg):
    print(f"[analyze] {time.strftime('%m-%d %H:%M:%S')} {msg}", flush=True)


def analyze_symbol(code, use_ai=True):
    cfg = STOCKS[code]
    df = repo.load_prices(code, days=1100)
    if df.empty or len(df) < MIN_BARS:
        raise RuntimeError(f"{code} 價格資料只有 {len(df)} 筆，至少需要 {MIN_BARS} 筆")

    # 盤中執行時最後一根是未收盤的 K 棒，不拿來判斷
    now = datetime.now(TAIWAN_TZ)
    if df.index[-1].date() == now.date() and (now.hour, now.minute) < (13, 45):
        df = df.iloc[:-1]

    df = add_indicators(df)
    fund = repo.load_fundamentals(code)
    chips = repo.load_chips(code, days=60)
    news = repo.load_news(code, days=7, limit=30)

    criteria = evaluate_all(df, cfg, fund, chips, news)
    result = judge(code, cfg, df, criteria, news, fund, use_ai=use_ai)

    close = float(df["close"].iloc[-1])
    sup, res = nearest_levels(find_levels(df), close)
    trade = trade_levels(result["action"], df)
    as_of = df.index[-1].date()
    repo.save_signal(code, as_of, result, close, {"support": sup, "resistance": res}, trade)
    log(f"{code} {as_of} → {result['action']}（多 {result['long_count']}／空 {result['short_count']}，"
        f"AI={'是' if result['ai_used'] else '否'}{'，AI錯誤：' + result['ai_error'] if result.get('ai_error') else ''}）")
    return {"symbol": code, "as_of": str(as_of), "action": result["action"],
            "long": result["long_count"], "short": result["short_count"], "ai_used": result["ai_used"]}


def analyze_all(use_ai=True):
    out = {}
    for code in STOCKS:
        try:
            out[code] = analyze_symbol(code, use_ai=use_ai)
        except Exception as e:
            log(f"❌ {code} 分析失敗：{e!r}")
            out[code] = {"error": repr(e)}
    return out
