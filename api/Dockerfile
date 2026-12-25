FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /build

COPY api/pyproject.toml ./

RUN pip install --no-cache-dir --upgrade pip \
    && pip wheel --no-cache-dir --wheel-dir /wheels ".[dev]"

FROM python:3.13-slim

ARG API_VERSION=1.0.0

LABEL org.opencontainers.image.title="playbook-api"
LABEL org.opencontainers.image.version="${API_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV API_VERSION=${API_VERSION}
ENV PLAYS_JSON_PATH=/app/data/plays.json

WORKDIR /app

COPY --from=builder /wheels /wheels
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

CMD ["sh", "-c", "python -m app.seed && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --loop uvloop --http httptools"]
