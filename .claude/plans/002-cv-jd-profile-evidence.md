# Plan 002: CV-service — CV/JD, trích kỹ năng bằng code, hồ sơ, bằng chứng (0 lời gọi model)

- **Status**: Completed (pending manual cross-service smoke)
- **Date**: 2026-11-30 | **Subagents**: CV-service Implementer, CV-service Security Reviewer
- **Target Components**: `src/cv_service/domain/`, `application/`, `infrastructure/{parsing,taxonomy,ai_client,postgres}`, `api/grpc/`, `tests/`

---

## 1. Objective & Scope
Implement 8 RPC không gọi model: `UploadCv`, `CreateJd`, `ListCvs`, `ListJds`, `GetProfile`, `PushSessionEvidence`, `DeleteCv`, `PurgeUser` (FR2, NFR5). Cần plan 001 xong.
Ngoài phạm vi: `SuggestImprovements` (plan 003); đo trích kỹ năng trên SkillSpan (thuộc ABLATION, làm sau).

---

## 2. Implementation Steps
- [x] **Step 1: Parse** - PDF (`pypdf`), DOCX (`python-docx`), text → văn bản chuẩn hoá; tách mục theo heading regex; giới hạn cỡ file/độ dài
- [x] **Step 2: Đoạn CV** - mỗi dự án/vị trí kinh nghiệm = 1 passage (`CvPassageType`), gộp bullet; bỏ PII qua module `redact` (NFR6)
- [x] **Step 3: Trích kỹ năng** - nạp `skills.yaml` (208 kỹ năng + alias); khớp chuỗi có ranh giới từ (`C++`, `C#`, `Node.js`, `.NET`, `CI/CD`); JD trọng số 1.0/0.5, suy mức từ số năm kinh nghiệm, `target_level` request ưu tiên
- [x] **Step 4: Embed** - port `Embedder` → AI `EmbedTexts` (chuyển tiếp JWT); adapter giả `AI_FAKE=1`; AI lỗi → upload thất bại, không lưu nửa vời
- [x] **Step 5: Use case + repo** - 8 RPC (`UploadCv`, `CreateJd`, `ListCvs`, `ListJds`, `GetProfile`, `PushSessionEvidence` idempotent theo `(user_id, session_id)`, `DeleteCv` cascade, `PurgeUser` idempotent)
- [x] **Step 6: Test** - parse 3 định dạng (fixture tự tạo), alias khó, mức JD, redact, gap, quyền, cross-user evidence isolation, `page_token` UUID validation, Purge idempotent, Postgres integration

---

## 3. Verification Checklist
- [x] `pytest` pass; `ruff check . && mypy src` sạch
- [ ] Manual: grpcurl UploadCv (PDF) → CreateJd → GetProfile → DeleteCv (đã phủ bằng `tests/test_grpc_e2e.py`)
- [ ] Chạy cùng Interview (plan 002 bên đó) với `CV_FAKE=0`: StartSession lấy hồ sơ thật

---

## 4. Completion Summary
- **Completed**: 2026-11-30 | **Deliverables**: `src/cv_service/domain/`, `application/{cv,jd,profile}_use_cases.py`, `infrastructure/{parsing,taxonomy,ai_client,postgres}/`, `api/grpc/`, `tests/`
- **Notes**: Đã sửa finding security (scope `DELETE session_evidence` theo `user_id` và validate UUID trong `page_token`).
