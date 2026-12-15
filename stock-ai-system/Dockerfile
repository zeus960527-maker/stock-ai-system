FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 TZ=Asia/Taipei PYTHONPATH=/app
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY common/ common/
COPY backend/ backend/
COPY supabase/ supabase/
# Cloud Run 會注入 PORT
CMD exec uvicorn backend.server:app --host 0.0.0.0 --port ${PORT:-8080}
