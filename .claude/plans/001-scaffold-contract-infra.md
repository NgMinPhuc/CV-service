# Plan 001: CV-service — khung Python, hợp đồng chung, DB, auth, CI

- **Status**: Completed (pending commit/push & manual grpcurl smoke)
- **Date**: 2026-11-30 | **Subagents**: CV-service Implementer, CV-service Security Reviewer
- **Target Components**: `pyproject.toml`, `src/cv_service/{domain,application,infrastructure,api}`, `scripts/sync-proto.sh`, `proto/shared/`, `src/gen/`, `migrations/`, `Dockerfile`, `.github/workflows/ci.yml`, `CLAUDE.md`, `README.md`

---

## 1. Objective & Scope
Dựng repo `CV-service` (đang chỉ có README) theo `docs/cv-service/README.md`: server gRPC `cv.CvService` `:8104` chạy được, mọi RPC trả `UNIMPLEMENTED`, có DB, auth JWT, CI.
Ngoài phạm vi: logic parse/kỹ năng (plan 002), gợi ý CV (plan 003).

---

## 2. Implementation Steps
- [x] **Step 1: Khung repo** - nhánh `feat/cv-service` từ `main`; Python 3.11, `pyproject.toml` (grpcio aio, psycopg 3 + pool, pgvector, pydantic-settings, cryptography, pytest, ruff, mypy); Clean Architecture 4 layer giống AI-service; `CLAUDE.md` + `.claude/`
- [x] **Step 2: Proto + taxonomy** - `scripts/sync-proto.sh <sha>` chép `common, cv, ai, identity` + `taxonomy/skills.yaml` từ `Interview-proto` `dev` (file `SOURCE` ghi SHA `9b4ac6bfe1ddd4a9ab27284c19719966139d5a46`); `buf generate` → `src/gen`
- [x] **Step 3: DB** - migration SQL + runner (`schema_migrations`): `cvs` (AES-GCM), `cv_passages` (`embedding halfvec`), `jds`, `skill_profiles`, `session_evidence`, `suggestions`; mọi bảng có `user_id` để `PurgeUser`
- [x] **Step 4: Auth + config** - interceptor kiểm JWT RS256 bằng JWKS từ Identity `GetJwks` (cache + refresh khi gặp `kid` lạ); RBAC theo RPC; env khớp `deploy/compose.yaml` (`CV_ENCRYPTION_KEY`/`CV_ENC_KEY`)
- [x] **Step 5: Server + quan sát** - `grpc.aio` server `:8104`, health check, log JSON chỉ id (không log văn bản CV), OTel interceptor
- [x] **Step 6: Docker + CI** - Dockerfile non-root; CI: ruff, mypy, pytest (Postgres/pgvector service), kiểm `SOURCE` khớp SHA; push `ghcr.io/ngminphuc/cv-service:dev` khi push `dev`

---

## 3. Verification Checklist
- [x] `pytest` pass (auth interceptor, mã hoá round-trip, migration chạy trên Postgres `pgvector/pgvector:pg17`)
- [x] `ruff check . && mypy src` sạch
- [ ] Manual: `grpcurl` gọi health + `cv.CvService/ListCvs` (đã phủ bằng `tests/test_grpc_e2e.py`)

---

## 4. Completion Summary
- **Completed**: 2026-11-30 | **Deliverables**: `pyproject.toml`, `scripts/sync-proto.sh`, `buf.gen.yaml`, `proto/shared/`, `src/gen/`, `migrations/0001_initial.sql`, `src/cv_service/`, `Dockerfile`, `.github/workflows/ci.yml`, `CLAUDE.md`, `README.md`
- **Notes**: Làm trên nhánh `feat/cv-service`, chưa commit/push.
