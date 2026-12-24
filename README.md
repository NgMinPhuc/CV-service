# CV-service

Python 3.11 gRPC microservice (`cv.CvService`, `:8104`) for CV/JD parsing, skill extraction, candidate profiles, interview evidence storage, and grounded CV suggestions (`SuggestImprovements` streams a new run, `ListSuggestions` returns the latest saved one).

Docs: [docs overview](../docs/01-docs/README.md) · [ADR-0002](../docs/01-docs/4-adr/ADR-0002-four-microservices.md) · [LLM_CALLS.md](../docs/01-docs/3-ai/LLM_CALLS.md) · [RAG_DESIGN.md](../docs/01-docs/3-ai/RAG_DESIGN.md)

## Run & Test

```bash
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -e ".[dev]"
./scripts/sync-proto.sh <40-char-sha> && buf generate proto/shared
.venv/bin/ruff check . && .venv/bin/mypy src && .venv/bin/pytest -q   # set TEST_DATABASE_URL for DB tests
```

## Key Environment Variables

Defaults work for local dev; see `src/cv_service/infrastructure/config.py` for the full list.

| Variable | Notes |
|---|---|
| `DATABASE_URL` | PostgreSQL + pgvector DSN |
| `IDENTITY_GRPC_ADDR` / `AI_GRPC_ADDR` | Upstream gRPC addresses (defaults `localhost:8101` / `localhost:8103`) |
| `CV_ENCRYPTION_KEY` (alias `CV_ENC_KEY`) | 32-byte AES-256-GCM key (required in prod) |
| `AWS_REGION` | `ap-southeast-2` (Sydney; `au.`/`apac.`/`global.` profiles only) |
| `CLAUDE_FAST_MODEL_ID` (alias `BEDROCK_MODEL_ID`) | Bedrock L4 model (default `global.anthropic.claude-haiku-4-5-20251001-v1:0`) |
| `BEDROCK_GUARDRAIL_ID` / `BEDROCK_GUARDRAIL_VERSION` | AWS Bedrock Guardrails for G2 output guard |
| `LLM_MAX_COST_USD` / `LLM_DAILY_BUDGET_USD` / `SUGGEST_DAILY_LIMIT_PER_USER` | L4 spend caps (`0.25` / `5.0` / `10`) |
| `AI_FAKE` / `LLM_FAKE` / `GUARD_FAKE` | Set `true` for offline local dev |

## Access Control

- `PushSessionEvidence`: `SERVICE` only. `GetProfile`: owner or `SERVICE`. `PurgeUser`: `SERVICE` or `ADMIN`.
