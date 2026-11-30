# Plan 004: CV — sửa finding review (bằng chứng giả, nháp lạ, Jev, trần chi phí, JWKS)

- **Status**: Completed
- **Date**: 2026-11-30 | **Subagents**: general-purpose (implementer CV), general-purpose (reviewer security)
- **Target Components**: `infrastructure/auth.py`, `application/{suggest,profile_use_cases}.py`, `infrastructure/{jev,bedrock,postgres}/`, `migrations/`, `main.py`, `tests/`, `README.md`

---

## 1. Objective & Scope
Sửa các finding review 2026-11-30 phía CV. Ngoài phạm vi: compose (Interview-proto plan 004), phía Interview (Interview plan 004).

---

## 2. Implementation Steps
- [x] **Step 1: `PushSessionEvidence` chỉ `SERVICE`** - bỏ khỏi `_SERVICE_OR_USER_METHODS`, chỉ role `SERVICE`; use case kiểm `cv.user_id == jd.user_id`; test user JWT → `PERMISSION_DENIED`
- [x] **Step 2: Lọc nháp L4** - bỏ nháp có `(skill_id, kind)` không nằm trong `rewrite_requests`, bỏ trùng; test nháp skill thiếu hẳn bị loại, không ra `PASSED`
- [x] **Step 3: Jev adapter** - (đã tìm thấy docs.typesafe.ai/sdk/python; viết lại theo `typesafe-sdk`, chưa chạy với SDK/Jev thật) tìm docs SDK Python TypeSafe Jev; có thì viết lại theo SDK (giữ port `GuardClient`); không có thì đổi tên `JevHttpGuardClient` (experimental), README + plan 003 ghi rõ chưa kiểm với Jev thật
- [x] **Step 4: Trần chi phí theo môi trường (NFR4)** - migration `0002`: bảng `llm_usage` (ngày UTC, user_id, cost_usd, tokens); trước L4 kiểm tổng ngày ≤ `LLM_DAILY_BUDGET_USD` và số yêu cầu/user/ngày ≤ `SUGGEST_DAILY_LIMIT_PER_USER` → `RESOURCE_EXHAUSTED`; ghi usage sau mỗi lần gọi; vượt trần từng request sau khi gọi thì vẫn trả kết quả, chỉ log WARN
- [x] **Step 5: JWKS refresh có giới hạn** - refresh ép buộc do `kid` lạ tối đa 1 lần/30 s (giống Interview); test nhiều `kid` lạ → 1 lần fetch
- [x] **Step 6: Nhỏ** - `ADMIN` không đọc CV/JD/profile của người khác (chỉ `SERVICE` được, ADMIN giữ `PurgeUser`); `detect_header_name` chỉ chạy trên dòng đầu toàn CV, không chạy lại trên từng đoạn; mỗi passage chỉ sinh 1 request viết lại (gộp kỹ năng)
- [x] **Step 7: Review** - subagent review security đọc diff, sửa finding còn lại

---

## 3. Verification Checklist
- [x] `.venv/bin/python -m pytest -q` pass (cả `TEST_DATABASE_URL` trên pgvector:pg17 tạm)
- [x] `ruff check . && mypy src` sạch
- [x] Manual: không áp dụng (đã phủ bằng test gRPC e2e)

---

## 4. Completion Summary
- **Completed**: 2026-11-30 | **Deliverables**: `infrastructure/{auth,jev/client,bedrock/client,postgres/*}.py`, `application/{suggest,profile_use_cases}.py`, `migrations/0002_llm_usage.sql`, `pyproject.toml` (`typesafe-sdk==0.7.6`), tests, README, CLAUDE.md
- **Notes**: Verify 2026-11-30: ruff/mypy sạch, pytest 46 pass (+ Postgres pgvector:pg17: 47 pass). Jev adapter khớp SDK 0.7.6 (kiểm chữ ký), chưa gọi Jev thật. Chưa commit.
