# 台股 AI 分析系統（0050 / 0056 / 2412）

```
yfinance ─┐                                   ┌─ Streamlit Cloud（前端，唯讀、免登入）
證交所籌碼 ─┼─► Google Cloud Run（後端）─► Supabase ─┤
Google News┘      ▲ Cloud Scheduler 每日觸發    (Postgres)  └─ 看圖、看 AI 訊號
                  └─ 呼叫 Claude 做 AI 判斷
```

| 項目 | 說明 |
|---|---|
| 標的 | 0050 元大台灣50、0056 元大高股息、2412 中華電信（`common/stocks.py` 可增減） |
| 資料 | 價格/基本面/新聞：yfinance 存入 Supabase；籌碼：證交所三大法人（yfinance 沒有）；新聞另補 Google News RSS |
| 後端 | Cloud Run + Cloud Scheduler，每個交易日收盤後跑一次（抓資料 → 11 面向分析 → AI 判斷 → 寫入訊號） |
| 前端 | Streamlit Cloud，只讀 Supabase；沒有登入、沒有下單 |

已移除：自動下單與持倉守護、登入／註冊／金鑰加密、ccxt 交易所串接、LightGBM 模型、Discord 通知。

## 一、交易依據與「三個以上達標」怎麼判斷

11 個面向各自判斷成 **多方達標 / 空方達標 / 未達標**：

| 面向 | 多方達標（空方則相反） |
|---|---|
| 基本面 | 殖利率、本益比、ETF 折溢價與長期報酬／個股 ROE、自由現金流、營收成長，計分 ≥ +2（可用指標需 ≥ 2 項） |
| 支撐壓力 | 轉折高低點群聚出的價位（被測試 ≥ 2 次）；貼近支撐止跌且風險報酬比 ≥ 1.5，或放量突破壓力 |
| MA/EMA | 收盤 > MA20 > MA60、EMA12 > EMA26、MA20 上彎（多頭排列） |
| 葛蘭碧八大法則 | 買1~買4 出現（均線預設 MA20）；乖離過大門檻用該標的自己的 5%/95% 分位數 |
| MACD | 近 3 日黃金交叉，或 DIF>DEA、零軸上、柱狀體連 2 日放大 |
| RSI | 由 30 以下回升／超賣，或 50~70 且上升 |
| KD | 黃金交叉（K≤80）、或 K<20 回升 |
| 布林通道 | 收斂後向上突破、由下軌外收回、或 %B≤0.15 且收紅 |
| 成交量 | 價漲量增（量 ≥ 1.3 倍 20 日均量）；或 OBV 與月線同向 |
| 籌碼面 | 外資＋投信 5 日合計買超 ≥ 日均量 1%，且 10 日也是買超 |
| 消息面 | 由 AI 讀近 7 日新聞標題判斷（無 AI 時用關鍵字） |

**流程**
1. 程式先用上述規則算出每個面向的初判與證據（數字都由程式算，可重現）。
2. 把證據交給 Claude：技術面向 AI 只能在規則結果上**微調一級**（多↔未達標↔空，不能直接多翻空）；基本面、消息面由 AI 依資料獨立判斷。
3. **達標數由程式用 AI 的逐項判斷自己重算**（不採信 AI 自報的數量）：多方達標 ≥ 3 且比空方多 ≥ 1 → 買進；空方達標 ≥ 3 且比多方多 ≥ 1 → 賣出/減碼；否則觀望。（`MIN_CRITERIA`、`MIN_MARGIN` 可調）
4. AI 另有**否決權**：遇到重大利空、近期除息導致技術失真等情況，可把買進/賣出降為觀望（必須寫出理由）；AI 不能憑空製造訊號。
5. 停損／目標價由程式依支撐壓力與 ATR 計算，不由 AI 決定。
6. 沒有 API Key 或 AI 呼叫失敗時，自動退回純規則版（畫面會標示「純規則」）。

> 注意：11 個面向裡有 9 個是技術指標，彼此高度相關（價格一漲，MA、MACD、RSI 多半一起轉多），所以「三個達標」不等於三個獨立證據。想更嚴格可把 `MIN_CRITERIA` 調成 4~5。

## 二、部署

### 1. Supabase
1. 建立專案，到 SQL Editor 貼上 `supabase/schema.sql` 執行（後端啟動時也會自動建立）。
2. Connect → **Session pooler** 連線字串，這就是 `SUPABASE_DB_URL`。Cloud Run 與 Streamlit Cloud 都走 IPv4，直連（Direct connection）是 IPv6，會連不上。
3. 資料表已啟用 RLS 且沒有 policy，因此用 Supabase 的 anon 金鑰完全讀不到資料；前後端是用資料庫帳號直連，不受影響。
4. （選用）前端改用唯讀帳號，避免 Streamlit Secrets 外洩時被寫入：
   ```sql
   create role stock_reader login password '換成強密碼';
   grant usage on schema public to stock_reader;
   do $$ declare t text; begin
     foreach t in array array['stock_prices','stock_fundamentals','stock_chips','stock_news','stock_signals'] loop
       execute format('grant select on %I to stock_reader', t);
       execute format('create policy read_all on %I for select to stock_reader using (true)', t);
     end loop; end $$;
   ```
   連線字串的使用者改成 `stock_reader.<專案代號>`（pooler 格式）。

### 2. Google Cloud（Cloud Run + Cloud Scheduler）
```bash
PROJECT_ID=你的專案ID; REGION=asia-east1
gcloud config set project $PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com cloudscheduler.googleapis.com \
  secretmanager.googleapis.com artifactregistry.googleapis.com

# 金鑰放 Secret Manager（不要寫進程式或映像）
printf '%s' 'postgresql://postgres.xxx:密碼@aws-0-xxx.pooler.supabase.com:5432/postgres' | gcloud secrets create supabase-db-url --data-file=-
printf '%s' 'sk-ant-xxxx' | gcloud secrets create anthropic-api-key --data-file=-
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
for s in supabase-db-url anthropic-api-key; do
  gcloud secrets add-iam-policy-binding $s \
    --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor
done

# 部署（在專案根目錄；不開放匿名呼叫）
gcloud run deploy stock-backend --source . --region $REGION --no-allow-unauthenticated \
  --memory 1Gi --timeout 900 --concurrency 1 --max-instances 1 \
  --set-secrets SUPABASE_DB_URL=supabase-db-url:latest,ANTHROPIC_API_KEY=anthropic-api-key:latest

# 讓 Cloud Scheduler 用服務帳號呼叫它
gcloud iam service-accounts create stock-scheduler
SERVICE_URL=$(gcloud run services describe stock-backend --region $REGION --format='value(status.url)')
gcloud run services add-iam-policy-binding stock-backend --region $REGION \
  --member="serviceAccount:stock-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" --role=roles/run.invoker

# 平日 17:30 台北時間（證交所三大法人約 16:30 後才公布）；21:30 再補跑一次，抓晚到的資料（可重複執行、不會重複寫入）
for spec in "stock-daily|30 17 * * 1-5" "stock-daily-late|30 21 * * 1-5"; do
  gcloud scheduler jobs create http "${spec%%|*}" --location $REGION --schedule "${spec##*|}" \
    --time-zone "Asia/Taipei" --uri "${SERVICE_URL}/jobs/daily" --http-method POST \
    --oidc-service-account-email stock-scheduler@${PROJECT_ID}.iam.gserviceaccount.com \
    --oidc-token-audience "${SERVICE_URL}" --attempt-deadline 30m
done

# 第一次手動跑（會回補 3 年價格與近 45 天三大法人，約 3~5 分鐘）
curl -X POST -H "Authorization: Bearer $(gcloud auth print-identity-token)" "${SERVICE_URL}/jobs/daily"
```
端點：`POST /jobs/fetch`（只抓資料）、`/jobs/analyze`（只分析，加 `?ai=false` 可略過 AI）、`/jobs/daily`（全部）、`GET /health`。

### 3. Streamlit Cloud
1. 把整個專案推到 GitHub。
2. New app → Main file path 填 `frontend/app.py`。
3. Advanced settings → Secrets：
   ```toml
   SUPABASE_DB_URL = "postgresql://postgres.xxx:密碼@aws-0-xxx.pooler.supabase.com:5432/postgres"
   ```

## 三、本機開發
```bash
pip install -r backend/requirements.txt -r frontend/requirements.txt
cp .env.example .env && nano .env
python tests/test_core.py                      # 核心邏輯測試（不連網、不連資料庫）
python backend/jobs.py daily                   # 抓資料 + 分析；--no-ai 可略過 AI
streamlit run frontend/app.py
```

## 四、專案結構
```
common/     前後端共用：stocks.py 標的 / indicators.py 指標 / criteria.py 11 面向規則
            ai_judge.py AI 判斷 / repo.py 資料庫存取
backend/    collectors.py 資料收集 / analyzer.py 每日分析 / jobs.py 工作 / server.py Cloud Run 入口
frontend/   app.py 畫面 / charts.py 圖表
supabase/   schema.sql
tests/      test_core.py
```

## 五、已知限制
- **Yahoo 可能對雲端 IP 限流**（HTTP 429）。程式有重試，單項失敗不影響其他項目；仍常失敗的話，可改用固定出口 IP 的方案或換資料源。
- yfinance 的台股 **ETF 基本面欄位常缺漏**（本益比、NAV 等），不足 2 項時基本面會標「資料不足」而不計入達標；個股（2412）較完整。
- 證交所三大法人欄位名稱歷來調整過，程式以名稱比對而非固定位置；若證交所再改格式，籌碼面會顯示「資料不足」（log 會印出欄位）。
- 資料是**日線、收盤後更新**，不是即時報價；ETF 除息日價格跳空會造成技術訊號失真（AI 可用否決權處理，但不保證）。
- 這是輔助分析工具，**不構成投資建議**；訊號尚未經過歷史回測驗證。
