FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app/src/gen \
    GRPC_PORT=8104 \
    SKILLS_TAXONOMY_PATH=/app/taxonomy/skills.yaml \
    MIGRATIONS_DIR=/app/migrations

WORKDIR /app

RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --shell /sbin/nologin --create-home appuser

COPY pyproject.toml README.md ./
COPY src ./src
COPY migrations ./migrations
COPY taxonomy ./taxonomy

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8104

ENTRYPOINT ["python", "-m", "cv_service.main"]
