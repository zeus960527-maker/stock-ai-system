"""Cloud Run 入口：Cloud Scheduler 用 HTTP 呼叫 /jobs/daily 觸發每日更新。

    GET  /health          健康檢查
    POST /jobs/fetch      只抓資料
    POST /jobs/analyze    只做分析
    POST /jobs/daily      抓資料 + 分析

驗證：建議部署成「不允許未驗證呼叫」，由 Cloud Scheduler 用服務帳號 OIDC 呼叫（見 README）。
若另外設了環境變數 CRON_SECRET，則還需帶 header `X-Cron-Secret`（雙重保險）。
"""
import hmac
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi import FastAPI, Header, HTTPException  # noqa: E402

import jobs  # noqa: E402
from common import repo  # noqa: E402
from common.config import get_config  # noqa: E402

_lock = threading.Lock()


@asynccontextmanager
async def lifespan(_app):
    try:
        repo.ensure_schema()
    except Exception as e:   # 資料庫暫時連不上也要讓服務先起來，job 執行時會再報錯
        print(f"[server] ensure_schema 失敗：{e!r}", flush=True)
    yield


app = FastAPI(title="stock-ai-backend", lifespan=lifespan)


def _check_secret(provided):
    secret = get_config("CRON_SECRET")
    if secret and not hmac.compare_digest(secret, provided or ""):
        raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/jobs/{name}")
def run_job(name: str, ai: bool = True, x_cron_secret: str | None = Header(default=None)):
    _check_secret(x_cron_secret)
    fn = {"fetch": jobs.run_fetch, "analyze": lambda: jobs.run_analyze(ai), "daily": lambda: jobs.run_daily(ai)}.get(name)
    if fn is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if not _lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="another job is running")
    try:
        return {"job": name, "result": fn()}
    finally:
        _lock.release()
