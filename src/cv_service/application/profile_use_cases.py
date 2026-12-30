"""Candidate profile, session evidence, and user purge use cases."""

from __future__ import annotations

import logging

from cv_service.domain.errors import InvalidInputError, NotFoundError, PermissionDeniedError
from cv_service.domain.models import AuthContext, CandidateProfile, NuggetEvidence, PurgeResult
from cv_service.domain.ports import (
    CvRepository,
    EvidenceRepository,
    JdRepository,
    ProfileRepository,
    PurgeRepository,
)
from cv_service.infrastructure.parsing.redact import redact_pii

logger = logging.getLogger(__name__)

# Enough for the duties and requirements of a job post; the rest is usually company text.
_MAX_PROFILE_JD_CHARS = 4000


class GetProfileUseCase:
    def __init__(
        self,
        *,
        cv_repo: CvRepository,
        jd_repo: JdRepository,
        profile_repo: ProfileRepository,
    ) -> None:
        self._cv_repo = cv_repo
        self._jd_repo = jd_repo
        self._profile_repo = profile_repo

    async def execute(
        self,
        *,
        auth: AuthContext,
        cv_id: str,
        jd_id: str,
    ) -> CandidateProfile:
        if not cv_id.strip() or not jd_id.strip():
            raise InvalidInputError("cv_id and jd_id are required")

        cv = await self._cv_repo.get_cv(cv_id.strip())
        if cv is None or (not auth.is_service and cv.user_id != auth.user_id):
            if cv is not None:
                logger.info("cv_ownership_denied", extra={"cv_id": cv.cv_id})
            raise NotFoundError(f"CV not found: {cv_id}")
        jd = await self._jd_repo.get_jd(jd_id.strip())
        if jd is None or (not auth.is_service and jd.user_id != auth.user_id):
            if jd is not None:
                logger.info("jd_ownership_denied", extra={"jd_id": jd.jd_id})
            raise NotFoundError(f"JD not found: {jd_id}")

        cv_skill_set = set(cv.extracted_skill_ids)
        gap_skill_ids = [
            s.skill_id for s in jd.extracted_skills if s.skill_id not in cv_skill_set
        ]

        profile = CandidateProfile(
            cv_id=cv.cv_id,
            jd_id=jd.jd_id,
            user_id=cv.user_id,
            target_level=jd.target_level,
            cv_skill_ids=list(cv.extracted_skill_ids),
            jd_skills=list(jd.extracted_skills),
            gap_skill_ids=gap_skill_ids,
            cv_passages=list(cv.passages),
            jd_title=redact_pii(jd.title),
            jd_text=redact_pii(jd.raw_text)[:_MAX_PROFILE_JD_CHARS],
        )
        await self._profile_repo.upsert_profile(profile)

        logger.info(
            "profile_built",
            extra={
                "cv_id": cv.cv_id,
                "jd_id": jd.jd_id,
                "cv_skill_count": len(profile.cv_skill_ids),
                "jd_skill_count": len(profile.jd_skills),
                "gap_skill_count": len(profile.gap_skill_ids),
                "passage_count": len(profile.cv_passages),
            },
        )
        return profile


class PushSessionEvidenceUseCase:
    def __init__(
        self,
        *,
        cv_repo: CvRepository,
        jd_repo: JdRepository,
        evidence_repo: EvidenceRepository,
    ) -> None:
        self._cv_repo = cv_repo
        self._jd_repo = jd_repo
        self._evidence_repo = evidence_repo

    async def execute(
        self,
        *,
        auth: AuthContext,
        session_id: str,
        cv_id: str,
        jd_id: str,
        evidences: list[NuggetEvidence],
    ) -> int:
        if not auth.is_service:
            raise PermissionDeniedError("PushSessionEvidence requires SERVICE role")
        if not session_id.strip() or not cv_id.strip() or not jd_id.strip():
            raise InvalidInputError("session_id, cv_id, and jd_id are required")

        cv = await self._cv_repo.get_cv(cv_id.strip())
        if cv is None:
            raise NotFoundError(f"CV not found: {cv_id}")
        jd = await self._jd_repo.get_jd(jd_id.strip())
        if jd is None:
            raise NotFoundError(f"JD not found: {jd_id}")

        if cv.user_id != jd.user_id:
            raise PermissionDeniedError("CV and JD belong to different users")

        stored = await self._evidence_repo.replace_session_evidence(
            user_id=cv.user_id,
            session_id=session_id.strip(),
            cv_id=cv.cv_id,
            jd_id=jd.jd_id,
            evidences=evidences,
        )
        logger.info(
            "session_evidence_stored",
            extra={
                "session_id": session_id.strip(),
                "cv_id": cv.cv_id,
                "jd_id": jd.jd_id,
                "stored_count": stored,
            },
        )
        return stored


class PurgeUserUseCase:
    def __init__(self, purge_repo: PurgeRepository) -> None:
        self._purge_repo = purge_repo

    async def execute(self, *, auth: AuthContext, user_id: str) -> PurgeResult:
        if not auth.is_privileged:
            raise PermissionDeniedError("PurgeUser requires SERVICE or ADMIN role")
        target_user_id = user_id.strip()
        if not target_user_id:
            raise InvalidInputError("user_id is required")

        result = await self._purge_repo.purge_user(target_user_id)
        logger.info(
            "user_purged",
            extra={
                "target_user_id": target_user_id,
                "deleted_cvs": result.deleted_cvs,
                "deleted_jds": result.deleted_jds,
                "deleted_evidences": result.deleted_evidences,
            },
        )
        return result
