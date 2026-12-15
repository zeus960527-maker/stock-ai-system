"""設定讀取（不依賴 Streamlit）。

後端：只讀環境變數（Cloud Run / .env）。
前端：app.py 啟動時會把 st.secrets 內的值灌進 os.environ，所以這裡一律只讀環境變數。
"""
import os
from zoneinfo import ZoneInfo

TAIWAN_TZ = ZoneInfo("Asia/Taipei")


def get_config(name, default=""):
    return os.getenv(name, default).strip()


def get_float(name, default):
    try:
        return float(get_config(name, str(default)))
    except ValueError:
        return float(default)


def get_int(name, default):
    try:
        return int(float(get_config(name, str(default))))
    except ValueError:
        return int(default)


def database_url():
    """回傳 SQLAlchemy 格式（postgresql+psycopg2://）的連線字串。"""
    url = get_config("SUPABASE_DB_URL")
    if not url:
        return None
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


# ---- 策略參數（可用環境變數覆寫）----
# 「達標」門檻：11 個面向中，同方向至少幾個達標才發出買進 / 賣出訊號
MIN_CRITERIA = get_int("MIN_CRITERIA", 3)
# 多空達標數至少要差幾個（避免 3 比 3 這種互相打架的情況）
MIN_MARGIN = get_int("MIN_MARGIN", 1)
# 葛蘭碧法則使用的均線週期（20 = 月線、60 = 季線）
GRANVILLE_MA = get_int("GRANVILLE_MA", 20)
# AI 模型
AI_MODEL = get_config("AI_MODEL", "claude-sonnet-5-5")
