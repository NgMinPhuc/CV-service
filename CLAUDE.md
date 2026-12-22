# CLAUDE.md — CV-service

Python 3.11 gRPC microservice (`cv.CvService`, port `:8104`) implementing CV/JD parsing, deterministic skill extraction, candidate profile building, interview evidence storage, and grounded streaming CV improvement suggestions.

## Architecture (Clean Architecture — 4 layers)
- `src/cv_service/domain/`: pure dataclasses, enums, domain errors, and `Protocol` ports (`models.py`, `errors.py`, `ports.py`). No infrastructure imports.
- `src/cv_service/application/`: use cases (`cv_use_cases.py`, `jd_use_cases.py`, `profile_use_cases.py`, `suggest.py`, `code_guard.py`).
- `src/cv_service/infrastructure/`: config, AES-256-GCM crypto, JSON logging, OTel, JWT RS256 auth interceptor, PDF/DOCX/text parsing + PII redaction, skills taxonomy, Postgres + pgvector repositories & migrations, AI-service gRPC client, Bedrock L4 / Guardrails G2 adapters, and deterministic fakes.
- `src/cv_service/api/grpc/`: `CvServiceServicer` and `grpc.aio` server setup.
- `src/gen/`: Buf-generated Python/pyi/gRPC stubs (do not edit manually).

## Non-Negotiable Rules
1. **No PII in logs or external AI calls**:
   - Structured JSON logs (`infrastructure/logging.py`) emit only IDs, counts, latencies, and token/cost metrics. Never log CV text, quotes, or user PII.
   - Always run `redact_pii()` before storing passages and before sending any text to Bedrock (L4 / G2).
2. **Encryption at rest**: CV raw bytes, extracted text, passage text, and suggestion texts are encrypted with AES-256-GCM (`AesGcmEncryptor`).
3. **Model call budget**:
   - 8 core RPCs make **0** LLM/guard calls (`UploadCv` makes 1 `EmbedTexts` call to AI-service).
   - `SuggestImprovements` makes strictly **<=1** Bedrock L4 call and **<=1** Bedrock Guardrails G2 call (0 G2 calls if code guards downgrade all drafts).
4. **Access & cost cap**: `PushSessionEvidence` is `SERVICE`-only (Traefik exposes the whole service to browsers; a user JWT could forge COVERED evidence). `ADMIN` only has `PurgeUser`. Every L4 call reserves budget in `llm_usage` first (`LLM_DAILY_BUDGET_USD`, `SUGGEST_DAILY_LIMIT_PER_USER`, `LLM_MAX_COST_USD` as reservation) and exceeding raises `RESOURCE_EXHAUSTED`. If Guardrails (G2) is unavailable, survivors are downgraded (fail-closed), not aborted.
5. **Proto sync**: Sync contracts and `taxonomy/skills.yaml` from `Interview-proto` via `./scripts/sync-proto.sh <40-char-sha>` followed by `buf generate proto/shared`.

## Common Commands
```bash
# Lint & typecheck
.venv/bin/ruff check .
.venv/bin/mypy src

# Unit + E2E tests
.venv/bin/pytest -q

# Postgres integration tests (requires running pgvector Postgres)
TEST_DATABASE_URL=postgresql://cv_app:dev_cv_pw@localhost:5432/cv .venv/bin/pytest -q
```
