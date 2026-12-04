FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AUDIXA_ENV=production \
    AUDIXA_DATA_DIR=/data \
    DATABASE_PATH=/data/audixa.db \
    AUDIXA_MEDIA_DIR=/data/processed \
    AUDIXA_CACHE_DIR=/data/cache \
    MODEL_CACHE_DIR=/data/models \
    AUDIXA_AUTO_DOWNLOAD_MODEL=1

# Install FFmpeg (includes ffprobe) and gosu for safe persistent-disk privilege drop
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg gosu \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Cache dependency installation layer separately from application source
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend source, templates, and vendored static assets
COPY app.py wsgi.py security.py transcriber.py audio_processor.py chapters.py db.py exporter.py ./
COPY scripts ./scripts
COPY static ./static
COPY templates ./templates

# Pre-download Faster-Whisper Small weights into /app/models/small so startup
# seeds the mounted /data/models volume without repeating remote downloads per job.
RUN python scripts/setup_model.py

RUN groupadd --system appuser \
    && useradd --system --gid appuser --create-home appuser \
    && chmod +x /app/scripts/docker-entrypoint.sh \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data

EXPOSE 5000

ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-5000} --workers 1 --threads 8 --timeout 120 --access-logfile - wsgi:app"]
