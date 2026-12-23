"""JD lifecycle use cases: CreateJd, ListJds."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from cv_service.domain.errors import InvalidInputError
from cv_service.domain.models import AuthContext, JdRecord, JdSkill, SkillLevel
from cv_service.domain.ports import JdRepository
from cv_service.infrastructure.parsing.extractor import normalize_text
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

logger = logging.getLogger(__name__)

_MAX_TITLE_CHARS = 200
# The web client marks a typed interview topic with this title prefix.
_TOPIC_TITLE_PREFIX = "Topic: "


class CreateJdUseCase:
    def __init__(
        self,
        *,
        jd_repo: JdRepository,
        taxonomy: SkillTaxonomy,
        max_jd_text_chars: int = 30_000,
    ) -> None:
        self._jd_repo = jd_repo
        self._taxonomy = taxonomy
        self._max_jd_text_chars = max_jd_text_chars

    async def execute(
        self,
        *,
        auth: AuthContext,
        title: str,
        raw_text: str,
        target_level: SkillLevel,
    ) -> JdRecord:
        cleaned_title = title.strip()
        if len(cleaned_title) > _MAX_TITLE_CHARS:
            raise InvalidInputError(f"JD title must not exceed {_MAX_TITLE_CHARS} characters")
        cleaned_text = normalize_text(raw_text)
        if not cleaned_text:
            raise InvalidInputError("JD raw_text is required")
        if len(cleaned_text) > self._max_jd_text_chars:
            raise InvalidInputError(
                f"JD raw_text exceeds max length of {self._max_jd_text_chars} characters"
            )

        resolved_level = self._taxonomy.infer_jd_level(
            title=cleaned_title,
            raw_text=cleaned_text,
            requested_level=target_level,
        )
        jd_skills = self._taxonomy.extract_jd_skills(
            title=cleaned_title,
            raw_text=cleaned_text,
            target_level=resolved_level,
        )
        if not jd_skills and cleaned_title.startswith(_TOPIC_TITLE_PREFIX.strip()):
            jd_skills = [
                JdSkill(skill_id=skill_id, required_level=resolved_level, weight=1.0)
                for skill_id in self._taxonomy.resolve_topic(cleaned_text)
            ]

        record = JdRecord(
            jd_id=str(uuid.uuid4()),
            user_id=auth.user_id,
            title=cleaned_title or "Untitled Job Description",
            raw_text=cleaned_text,
            target_level=resolved_level,
            extracted_skills=jd_skills,
            created_at=datetime.now(UTC),
        )
        await self._jd_repo.save_jd(record)

        logger.info(
            "jd_created",
            extra={
                "jd_id": record.jd_id,
                "user_id": auth.user_id,
                "target_level": resolved_level.value,
                "skill_count": len(jd_skills),
            },
        )
        return record


class ListJdsUseCase:
    def __init__(self, jd_repo: JdRepository) -> None:
        self._jd_repo = jd_repo

    async def execute(
        self,
        *,
        auth: AuthContext,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[JdRecord], str, int]:
        return await self._jd_repo.list_jds(
            user_id=auth.user_id,
            page_size=page_size,
            page_token=page_token or None,
        )
