# Playlink — self-hosted web app for sharing one PS5.
# Python stdlib only, no build step. Runs non-root with a read-only rootfs.
FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8099 \
    DB_PATH=/data/app.db \
    STATIC_DIR=/app/static \
    ENGINE_URL=http://127.0.0.1:19113

WORKDIR /app

RUN addgroup -g 1000 playlink \
    && adduser -D -u 1000 -G playlink playlink \
    && mkdir -p /data \
    && chown playlink:playlink /data

COPY app.py /app/
COPY static /app/static

USER 1000:1000
EXPOSE 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8099')+'/healthz')" || exit 1

CMD ["python", "-u", "/app/app.py"]
