# Project ASCEND 2 — Cloud Container Image (Free-Tier & Always-Free VPS Ready)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    ASCEND_HOST=0.0.0.0 \
    ASCEND_DATA=/var/lib/ascend2/data \
    ASCEND_LOGS=/var/lib/ascend2/logs \
    ASCEND_BACKUPS=/var/lib/ascend2/backups \
    ASCEND_EXPORTS=/var/lib/ascend2/exports

WORKDIR /app

COPY pyproject.toml README.md ./
COPY ascend2 ./ascend2
COPY config ./config

RUN pip install --no-cache-dir . \
    && useradd --create-home --shell /bin/bash ascend \
    && mkdir -p /var/lib/ascend2/data /var/lib/ascend2/logs /var/lib/ascend2/backups /var/lib/ascend2/exports \
    && chown -R ascend:ascend /app /var/lib/ascend2

USER ascend

VOLUME ["/var/lib/ascend2"]

EXPOSE 8766

CMD ["python", "-m", "ascend2", "serve"]
