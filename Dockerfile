FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app/src/gen \
    GRPC_PORT=8104 \
    SKILLS_TAXONOMY_PATH=/app/taxonomy/skills.yaml \
    MIGRATIONS_DIR=/app/migrations

WORKDIR /app

RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --shell /sbin/nologin --create-home appuser \
    && chown appuser:appgroup /app

# Dependencies get their own layer: code changes neither reinstall nor re-download them.
COPY pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/requirements.txt \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY --chown=appuser:appgroup pyproject.toml README.md ./
COPY --chown=appuser:appgroup src ./src
COPY --chown=appuser:appgroup migrations ./migrations
COPY --chown=appuser:appgroup taxonomy ./taxonomy

RUN pip install --no-cache-dir --no-deps .

USER appuser

EXPOSE 8104

ENTRYPOINT ["python", "-m", "cv_service.main"]
