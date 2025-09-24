# ---------- stage 1: build deps/wheels ----------
FROM python:3.10-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gcc libffi-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --upgrade pip && \
    pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt

# ---------- stage 2: runtime ----------
FROM python:3.10-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=UTC

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

# непривилегированный пользователь
RUN useradd -ms /bin/bash appuser
WORKDIR /app
USER appuser

# зависимости
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*

# код и данные
COPY --chown=appuser:appuser telegram_nutri_bot.py ./telegram_nutri_bot.py
COPY --chown=appuser:appuser nutrients_per100g.csv ./nutrients_per100g.csv
COPY --chown=appuser:appuser healthcheck.py ./healthcheck.py

# Healthcheck без HEREDOC
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python /app/healthcheck.py || exit 1

# Запуск
CMD ["python", "telegram_nutri_bot.py"]
