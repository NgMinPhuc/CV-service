"""CV lifecycle use cases: UploadCv, ListCvs, DeleteCv."""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime

from cv_service.domain.errors import ExternalServiceError, InvalidInputError
from cv_service.domain.models import (
    AuthContext,
    CvFileFormat,
    CvPassage,
    CvRecord,
    CvSummary,
)
from cv_service.domain.ports import CvRepository, Embedder
from cv_service.infrastructure.parsing.extractor import extract_cv_text, split_sections
from cv_service.infrastructure.parsing.passages import extract_passages
from cv_service.infrastructure.parsing.redact import detect_header_name, redact_pii
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

logger = logging.getLogger(__name__)

_MAX_LABEL_CHARS = 200


class UploadCvUseCase:
    def __init__(
        self,
        *,
        cv_repo: CvRepository,
        embedder: Embedder,
        taxonomy: SkillTaxonomy,
        max_file_bytes: int = 5 * 1024 * 1024,
        max_text_chars: int = 50_000,
    ) -> None:
        self._cv_repo = cv_repo
        self._embedder = embedder
        self._taxonomy = taxonomy
        self._max_file_bytes = max_file_bytes
        self._max_text_chars = max_text_chars

    async def execute(
        self,
        *,
        auth: AuthContext,
        file_format: CvFileFormat,
        file_content: bytes,
        raw_text: str,
        label: str,
    ) -> CvRecord:
        cleaned_label = label.strip()
        if len(cleaned_label) > _MAX_LABEL_CHARS:
            raise InvalidInputError(f"CV label must not exceed {_MAX_LABEL_CHARS} characters")
        cv_id = str(uuid.uuid4())

        def _parse_and_redact() -> tuple[str, dict[str, str], list[CvPassage], list[str]]:
            extracted = extract_cv_text(
                file_format=file_format,
                file_content=file_content,
                raw_text=raw_text,
                max_file_bytes=self._max_file_bytes,
                max_text_chars=self._max_text_chars,
            )
            raw_sections = split_sections(extracted)
            header_name = detect_header_name(extracted)
            extra_names = [header_name] if header_name else []

            # Store only redacted section text in sections_json (PII-safe).
            redacted_secs = {
                k: redact_pii(v, extra_names=extra_names)
                for k, v in raw_sections.items()
                if k != "header"
            }

            built_passages = extract_passages(
                cv_id=cv_id,
                user_id=auth.user_id,
                full_text=extracted,
                sections=raw_sections,
            )
            skills = self._taxonomy.extract_skill_ids(extracted)
            return extracted, redacted_secs, built_passages, skills

        extracted_text, redacted_sections, passages, skill_ids = await asyncio.to_thread(
            _parse_and_redact
        )

        # Embed all redacted passages in a single call to AI-service.
        # If embedding fails, abort before persisting anything (no partial writes).
        if passages:
            vectors = await self._embedder.embed_texts(
                [p.text for p in passages],
                auth_token=auth.raw_token,
            )
            if len(vectors) != len(passages):
                raise ExternalServiceError("Embedding count mismatch")
            passages = [replace(p, embedding=vec) for p, vec in zip(passages, vectors, strict=True)]

        record = CvRecord(
            cv_id=cv_id,
            user_id=auth.user_id,
            label=cleaned_label or f"CV ({file_format.value})",
            file_format=file_format,
            raw_file_bytes=file_content if file_content else None,
            extracted_text=extracted_text,
            sections=redacted_sections,
            extracted_skill_ids=skill_ids,
            passages=passages,
            created_at=datetime.now(UTC),
        )
        await self._cv_repo.save_cv(record)

        logger.info(
            "cv_uploaded",
            extra={
                "cv_id": record.cv_id,
                "user_id": auth.user_id,
                "format": file_format.value,
                "skill_count": len(skill_ids),
                "passage_count": len(passages),
            },
        )
        return record


class ListCvsUseCase:
    def __init__(self, cv_repo: CvRepository) -> None:
        self._cv_repo = cv_repo

    async def execute(
        self,
        *,
        auth: AuthContext,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[CvSummary], str, int]:
        return await self._cv_repo.list_cvs(
            user_id=auth.user_id,
            page_size=page_size,
            page_token=page_token or None,
        )


class DeleteCvUseCase:
    def __init__(self, cv_repo: CvRepository) -> None:
        self._cv_repo = cv_repo

    async def execute(self, *, auth: AuthContext, cv_id: str) -> bool:
        if not cv_id.strip():
            raise InvalidInputError("cv_id is required")
        deleted = await self._cv_repo.delete_cv(cv_id=cv_id.strip(), user_id=auth.user_id)
        logger.info(
            "cv_deleted",
            extra={"cv_id": cv_id.strip(), "user_id": auth.user_id, "deleted": deleted},
        )
        return deleted
