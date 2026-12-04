# Slim API image for web hosting (no torch / training stack / nba_api).
# Data and model artifacts are not baked in: with R2_* env vars set, the API pulls the
# latest data + models releases from Cloudflare R2 at startup and re-syncs on a timer.
FROM python:3.11-slim

WORKDIR /app

COPY requirements-serve.txt /app/requirements-serve.txt
RUN pip install --no-cache-dir -r /app/requirements-serve.txt

COPY api /app/api
COPY config /app/config
COPY scripts/team_utils.py scripts/r2_sync.py scripts/artifact_manifest.py /app/scripts/
RUN mkdir -p /app/data/raw /app/data/processed /app/models /app/reports \
    && printf '' > /app/scripts/__init__.py

# Optional: bake a pre-exported bundle into the image instead of using R2.
# COPY serve_bundle/ /app/

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV SERVE_PROFILE=web
ENV LOAD_PLAYER_MODEL=1
ENV STRICT_STARTUP_CHECKS=1
ENV ARTIFACT_SYNC_MINUTES=15
# The image has no nba_api / schedule scraper; artifacts come from R2 only.
ENV REFRESH_SCHEDULE_ON_STARTUP=0

EXPOSE 8000

# Shell form so $PORT (set by Render and most PaaS hosts) is honored.
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
