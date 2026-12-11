# CV-service

Python 3.11 gRPC microservice (`cv.CvService` on `:8104`) for the AI Technical Interview platform (ADR-0002, ADR-0006, RAG Design §5–6).

## Capabilities
- **CV & JD Ingestion**: Parses PDF (`pypdf`), DOCX (`python-docx`), and plain text with size limits, heading-based section splitting, bullet-merged passage extraction, and PII redaction (`redact_pii`).
- **Deterministic Skill Extraction**: Matches 208 canonical skills and aliases from `taxonomy/skills.yaml` (handling `C++`, `C#`, `Node.js`, `.NET`, `CI/CD`), computes JD skill weights (required `1.0`, preferred/nice-to-have `0.5`), and infers seniority level (`JUNIOR` / `MID` / `SENIOR`).
- **Passage Embeddings**: Calls AI-service `KnowledgeService.EmbedTexts` once per CV upload (forwarding caller JWT); supports `AI_FAKE=1` deterministic embeddings for local dev/tests.
- **Candidate Profiles & Evidence**: Computes `CandidateProfile` (`gap_skill_ids = JD - CV`) and stores idempotent `PushSessionEvidence` per `session_id`.
- **Grounded CV Suggestions (`SuggestImprovements`)**: Server-streaming 5-stage pipeline:
  1. `GAP_ANALYSIS` (code)
  2. L4 Claude via AWS Bedrock Converse (1 JSON-schema call, redacted input, token/cost logging & cost cap)
  3. Code Guard (skill subset ⊆ CV ∪ `covered`, metrics subset ⊆ original)
  4. G2 Jev `noul` output guard (1 batched call for surviving drafts; skipped if 0 survive)
  5. Downgrade violating drafts + missing skills to `STUDY_RECOMMENDATION` with chunks from AI `GetSkillChunks`, persist, and stream.
- **Security & Privacy (NFR5 / NFR6)**: AES-256-GCM encryption at rest, JWT RS256 verification via Identity `GetJwks` with key caching, cascading `DeleteCv`, and idempotent `PurgeUser`.

## Quick Start
```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Sync protos & taxonomy from Interview-proto and regenerate stubs
./scripts/sync-proto.sh <40-char-sha>
buf generate proto/shared

# Run checks
.venv/bin/ruff check .
.venv/bin/mypy src
.venv/bin/pytest -q
```

## Environment Variables
| Variable | Default | Description |
|---|---|---|
| `GRPC_PORT` | `8104` | gRPC listen port |
| `DATABASE_URL` | `postgresql://cv_app:dev_cv_pw@localhost:5432/cv` | PostgreSQL + pgvector DSN |
| `IDENTITY_GRPC_ADDR` | `localhost:8101` | Identity-service gRPC address for `GetJwks` |
| `AI_GRPC_ADDR` | `localhost:8103` | AI-service gRPC address for `EmbedTexts` & `GetSkillChunks` |
| `SKILLS_TAXONOMY_PATH` | `taxonomy/skills.yaml` | Path to canonical skills taxonomy |
| `CV_ENCRYPTION_KEY` (alias `CV_ENC_KEY`) | dev 32-byte key | AES-256-GCM key (32 UTF-8 bytes, 64 hex, or base64) |
| `AWS_REGION` | `ap-southeast-2` | AWS Bedrock region |
| `BEDROCK_MODEL_ID` | `anthropic.claude-haiku-5-5` | Bedrock Claude model ID for L4 (Claude Haiku 5.5; use an inference profile ID if the region requires one) |
| `LLM_INPUT_PRICE_PER_1K_USD` / `LLM_OUTPUT_PRICE_PER_1K_USD` | `0.0001` / `0.0005` | Per-1K-token prices used for cost tracking (Haiku 5.5 list price; set Bedrock prices here) |
| `LLM_MAX_COST_USD` | `0.25` | Per-request L4 cost cap |
| `JEV_API_KEY` / `JEV_API_URL` | `""` | Jev G2 guard API key / optional SDK `base_url` (via `typesafe-sdk`; adapter not yet verified against real Jev) |
| `LLM_DAILY_BUDGET_USD` | `5.0` | Env-level daily L4 spend cap (UTC day). Each request first reserves `LLM_MAX_COST_USD` atomically in `llm_usage` (advisory lock), then settles to actual cost; over cap -> `RESOURCE_EXHAUSTED`. `0` disables |
| `SUGGEST_DAILY_LIMIT_PER_USER` | `10` | Max `SuggestImprovements` L4 calls per user per UTC day (`0` disables). `PurgeUser` anonymizes ledger rows (`user_id='purged'`) so the daily spend stays correct |
| `AI_FAKE` / `LLM_FAKE` / `GUARD_FAKE` | `false` | Enable deterministic fakes for local dev/testing |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `""` | OTLP gRPC collector endpoint |
| `OTEL_SERVICE_NAME` | `cv-service` | OpenTelemetry service name |

## Access control
- `PushSessionEvidence`: **SERVICE role only** (Interview-service); user and ADMIN tokens get `PERMISSION_DENIED`.
- `GetProfile`: owner or SERVICE. `PurgeUser`: SERVICE or ADMIN. ADMIN cannot read other users' data.
