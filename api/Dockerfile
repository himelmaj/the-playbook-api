FROM python:3.13-slim AS builder-prod

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /build

COPY api/requirements.txt ./

RUN pip install --no-cache-dir --upgrade pip \
    && pip wheel --no-cache-dir --require-hashes --wheel-dir /wheels -r requirements.txt

FROM python:3.13-slim AS builder-dev

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /build

COPY api/requirements-dev.txt ./

RUN pip install --no-cache-dir --upgrade pip \
    && pip wheel --no-cache-dir --require-hashes --wheel-dir /wheels -r requirements-dev.txt

FROM python:3.13-slim AS dev

ARG API_VERSION=1.0.0

LABEL org.opencontainers.image.title="the-playbook-api"
LABEL org.opencontainers.image.version="${API_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV API_VERSION=${API_VERSION}
ENV PLAYS_JSON_PATH=/app/data/plays.json
ENV UVICORN_WORKERS=2

WORKDIR /app

COPY --from=builder-dev /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/* \
    && rm -rf /wheels

COPY api/pyproject.toml /app/pyproject.toml
COPY api/app /app/app
COPY api/tests /app/tests
COPY assets /app/assets
COPY data/plays.json /app/data/plays.json

RUN useradd --create-home --shell /bin/sh appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.parse, urllib.request; host = urllib.parse.urlparse(os.environ.get('PUBLIC_BASE_URL', 'http://127.0.0.1:8000')).netloc or '127.0.0.1:8000'; req = urllib.request.Request('http://127.0.0.1:8000/api/v1/health', headers={'Host': host}); urllib.request.urlopen(req, timeout=3)"

CMD ["sh", "-c", "python -m app.seed && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-2} --loop uvloop --http httptools --timeout-keep-alive 30 --limit-concurrency 200"]

FROM python:3.13-slim AS production

ARG API_VERSION=1.0.0

LABEL org.opencontainers.image.title="the-playbook-api"
LABEL org.opencontainers.image.version="${API_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV API_VERSION=${API_VERSION}
ENV APP_ENV=production
ENV LOG_FORMAT=json
ENV PLAYS_JSON_PATH=/app/data/plays.json
ENV UVICORN_WORKERS=2

WORKDIR /app

COPY --from=builder-prod /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/* \
    && rm -rf /wheels

COPY api/app /app/app
COPY assets /app/assets
COPY data/plays.json /app/data/plays.json

RUN useradd --create-home --shell /bin/sh appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.parse, urllib.request; host = urllib.parse.urlparse(os.environ.get('PUBLIC_BASE_URL', 'http://127.0.0.1:8000')).netloc or '127.0.0.1:8000'; req = urllib.request.Request('http://127.0.0.1:8000/api/v1/health', headers={'Host': host}); urllib.request.urlopen(req, timeout=3)"

CMD ["sh", "-c", "python -m app.seed && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-2} --loop uvloop --http httptools --timeout-keep-alive 30 --limit-concurrency 200"]
