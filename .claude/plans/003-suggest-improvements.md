# Plan 003: CV-service — `SuggestImprovements` (L4 Claude + kiểm code + G2 Jev), streaming

- **Status**: Completed (verified with fakes; live Bedrock/Jev manual test pending credentials)
- **Date**: 2026-11-30 | **Subagents**: CV-service Implementer, CV-service Security Reviewer
- **Target Components**: `src/cv_service/domain/ports.py`, `application/suggest.py`, `infrastructure/{bedrock,jev,ai_client}`, `api/grpc/`, `tests/`

---

## 1. Objective & Scope
Gợi ý sửa CV theo `docs/ai/RAG_DESIGN.md` §6 và LLM_CALLS (L4, G2): đúng **1 Claude + 1 Jev mỗi yêu cầu**, câu vi phạm hạ thành "nên học" (FR7, NFR2, NFR4, NFR6). Cần plan 002 xong.
Ngoài phạm vi: adapter guard bằng Claude (ablation A16), xuất CV (FR10).

---

## 2. Implementation Steps
- [x] **Step 0: Điều kiện trước** - đã implement cả adapter Bedrock/Jev thật lẫn adapter giả tất định (`AI_FAKE=1` / `LLM_FAKE=1` / `GUARD_FAKE=1`); test live cloud chờ credentials
- [x] **Step 1: Phân tích (code)** - kỹ năng JD chia 3 nhóm (trong CV · `covered` từ `session_evidence` · thiếu hẳn); stream stage `GAP_ANALYSIS`
- [x] **Step 2: L4 Claude** - port `LLMClient`, adapter Bedrock Converse (1 request JSON schema, input đã `redact`, log token + chi phí, trần chi phí theo env) + fake
- [x] **Step 3: Kiểm code** - kỹ năng ⊆ CV ∪ `covered` (`DOWNGRADED_HALLUCINATION`), số liệu ⊆ câu gốc đã tin cậy từ server (`DOWNGRADED_METRICS`, hỗ trợ đơn vị `GB`/`rps`/`qps`/`ms`/`%`…)
- [x] **Step 4: G2 Jev** - port `GuardClient`, adapter Jev `noul` (1 request batched, fail-closed khi thiếu `item_id`) + fake; đạt → `PASSED`, không đạt → `DOWNGRADED_ROLE_CLAIM`
- [x] **Step 5: Hạ cấp + tài liệu** - câu bị hạ và nhóm thiếu hẳn → `STUDY_RECOMMENDATION` kèm chunk từ AI `GetSkillChunks`; lưu `suggestions`; stream từng `SUGGESTION` rồi `COMPLETED`
- [x] **Step 6: Test** - đếm đúng ≤1 L4 + ≤1 G2 (0 G2 nếu code đã hạ hết), từng luật hạ cấp, chống bypass `original_text` từ LLM, fail-closed Jev, không có PII gửi model, lỗi không lưu nửa vời

---

## 3. Verification Checklist
- [x] `pytest` pass; `ruff check . && mypy src` sạch
- [ ] Manual: 1 lần gọi Bedrock + Jev thật trên CV mẫu tự tạo (chờ AWS Bedrock & Jev credentials)

---

## 4. Completion Summary
- **Completed**: 2026-11-30 | **Deliverables**: `src/cv_service/application/{code_guard.py,suggest.py}`, `src/cv_service/infrastructure/{bedrock,jev,ai_client}/`, `tests/test_suggest.py`
- **Notes**: Đã sửa 3 finding review (bind `original_text`/`evidence_quotes` từ input gốc server trước guard, fail-closed Jev, mở rộng regex số liệu có đơn vị). Client Bedrock: tách thư viện chung với AI-service sau theo ADR-0002.
- **Notes (2026-11-30, plan 004)**: Adapter Jev viết lại theo docs SDK `typesafe-sdk` (docs.typesafe.ai/sdk/python) nhưng CHƯA kiểm với Jev thật và SDK chưa cài/chạy trong venv; chỉ test bằng client giả.
