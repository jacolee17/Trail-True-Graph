FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TRAIL_HOST=0.0.0.0 \
    TRAIL_PORT=4180 \
    TRAIL_DEFAULT_MODEL=open-geo-v7 \
    TRAIL_RUNTIME=/data/runtime

WORKDIR /app

COPY server ./server
COPY prototype ./prototype
COPY scripts/compress_runtime_storage.py ./scripts/compress_runtime_storage.py
COPY marketing/xhs-studio/index.html ./marketing/xhs-studio/index.html

RUN mkdir -p /data/runtime

EXPOSE 4180

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4180/api/health', timeout=3)" || exit 1

CMD ["python3", "server/app.py"]
