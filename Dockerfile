FROM node:24-bookworm-slim AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FITA_DATA_DIR=/data FITA_FRONTEND_DIR=/app/frontend/dist FITA_VISION_MODELS_DIR=/opt/fita/models
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core util-linux libgl1 libegl1 libgles2 libglib2.0-0 libportaudio2 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 fita && useradd --uid 10001 --gid 10001 --no-create-home fita \
    && mkdir -p /data /app/backend /app/frontend && chown -R fita:fita /data /app
WORKDIR /app/backend
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY backend/fita/core/model_assets.py /tmp/model_assets.py
RUN python /tmp/model_assets.py /opt/fita/models && chmod -R a+rX /opt/fita/models
COPY --chown=fita:fita backend/ /app/backend/
COPY --from=frontend --chown=fita:fita /src/dist /app/frontend/dist
COPY --chown=fita:fita docker-entrypoint.sh /app/entrypoint.sh
RUN chmod 755 /app/entrypoint.sh
USER fita
# Validate native library loading and both CPU model instances inside the actual image.
RUN python -m fita.core.detectors verify /opt/fita/models
RUN python -m fita.core.detectors verify-music
ENTRYPOINT ["/app/entrypoint.sh"]
