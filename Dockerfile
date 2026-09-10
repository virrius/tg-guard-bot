FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/data/guard.sqlite3

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY tg_guard_bot ./tg_guard_bot

RUN useradd --uid 10001 --create-home app \
    && mkdir -p /data \
    && chown app:app /data

USER app
VOLUME ["/data"]

CMD ["python", "-m", "tg_guard_bot"]
