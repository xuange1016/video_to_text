FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pianyu-browsers \
    PIANYU_WEB_DATA=/data XDG_CACHE_HOME=/data/cache \
    HF_HOME=/data/huggingface HF_HUB_DISABLE_XET=1

WORKDIR /app
COPY requirements-web.txt requirements-web.lock ./
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && pip install --no-cache-dir -r requirements-web.lock \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 pianyu \
    && mkdir /data && chown pianyu:pianyu /data \
    && chmod -R a+rX /opt/pianyu-browsers

COPY engine.py platforms.py collection_bilibili.py collection_douyin.py youtube.py downloads.py storage.py LICENSE THIRD_PARTY.md ./
COPY web ./web
USER pianyu
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
CMD ["python", "-m", "uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
