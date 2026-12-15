"""排程工作（可由 Cloud Run HTTP 觸發，也可直接命令列執行）。

    python backend/jobs.py fetch      # 只抓資料
    python backend/jobs.py analyze    # 只做分析
    python backend/jobs.py daily      # 抓資料 + 分析（Cloud Scheduler 每天跑這個）
    python backend/jobs.py analyze --no-ai
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # 本機開發可用 .env
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except Exception:
    pass

import analyzer  # noqa: E402
import collectors  # noqa: E402
from common import repo  # noqa: E402
from common.stocks import STOCKS  # noqa: E402


def run_fetch():
    """每個資料來源獨立 try/except：某一項失敗不影響其他項。"""
    out = {}
    for code in STOCKS:
        for name, fn in (("prices", collectors.fetch_prices), ("fundamentals", collectors.fetch_fundamentals),
                         ("news", collectors.fetch_news)):
            try:
                out[f"{code}.{name}"] = fn(code)
            except Exception as e:
                collectors.log(f"❌ {code} {name} 失敗：{e!r}")
                out[f"{code}.{name}"] = f"error: {e!r}"
            time.sleep(1)
    try:
        out["chips"] = collectors.fetch_chips()
    except Exception as e:
        collectors.log(f"❌ 三大法人失敗：{e!r}")
        out["chips"] = f"error: {e!r}"
    return out


def run_analyze(use_ai=True):
    return analyzer.analyze_all(use_ai=use_ai)


def run_daily(use_ai=True):
    return {"fetch": run_fetch(), "analyze": run_analyze(use_ai=use_ai)}


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "daily"
    use_ai = "--no-ai" not in args
    repo.ensure_schema()
    result = {"fetch": run_fetch, "analyze": lambda: run_analyze(use_ai), "daily": lambda: run_daily(use_ai)}[cmd]()
    print(result)


if __name__ == "__main__":
    main()
