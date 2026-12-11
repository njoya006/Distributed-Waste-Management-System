# Analytics service (Feature 45). Compose block: services/analytics/compose-service.yaml
FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
RUN pip install .

COPY alembic.ini ./
COPY alembic ./alembic

RUN useradd --create-home --uid 10001 analytics
USER analytics

EXPOSE 8006

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8006/healthz', timeout=3)"

# API replicas only serve. The single poller container (same image) applies the migrations
# first, so several replicas never change the schema at the same time; see compose-service.yaml.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8006"]
