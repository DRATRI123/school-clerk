# SCHOOL CLERK PRO API
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
RUN pip install ".[postgres,pdf]"
# Headless Chromium renders Gujarati PDFs (HarfBuzz shaping). ~150 MB.
RUN python -m playwright install --with-deps chromium

COPY alembic.ini ./
COPY alembic ./alembic

RUN useradd --create-home --uid 10001 scp && mkdir -p /data/files && chown -R scp /data
USER scp
ENV SCP_STORAGE_DIR=/data/files
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.asgi:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY:-2} --proxy-headers --forwarded-allow-ips='*'"]
