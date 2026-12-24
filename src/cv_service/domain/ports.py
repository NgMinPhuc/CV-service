"""Domain port interfaces (Protocols) for dependency inversion."""

from __future__ import annotations

from datetime import date
from typing import Protocol

from cv_service.domain.models import (
    CandidateProfile,
    ChunkRef,
    CvRecord,
    CvSuggestion,
    CvSummary,
    DailyUsage,
    JdRecord,
    LLMRewriteResult,
    NuggetEvidence,
    PurgeResult,
    RewriteCandidateRequest,
    RoleGuardItem,
    RoleGuardVerdict,
)


class Encryptor(Protocol):
    def encrypt_bytes(self, plaintext: bytes) -> bytes: ...

    def decrypt_bytes(self, ciphertext: bytes) -> bytes: ...

    def encrypt_text(self, plaintext: str) -> bytes: ...

    def decrypt_text(self, ciphertext: bytes) -> str: ...


class CvRepository(Protocol):
    async def save_cv(self, record: CvRecord) -> None: ...

    async def get_cv(self, cv_id: str) -> CvRecord | None: ...

    async def list_cvs(
        self,
        user_id: str,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[CvSummary], str, int]: ...

    async def delete_cv(self, cv_id: str, user_id: str) -> bool: ...


class JdRepository(Protocol):
    async def save_jd(self, record: JdRecord) -> None: ...

    async def get_jd(self, jd_id: str) -> JdRecord | None: ...

    async def list_jds(
        self,
        user_id: str,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[JdRecord], str, int]: ...


class ProfileRepository(Protocol):
    async def upsert_profile(self, profile: CandidateProfile) -> None: ...


class EvidenceRepository(Protocol):
    async def replace_session_evidence(
        self,
        *,
        user_id: str,
        session_id: str,
        cv_id: str,
        jd_id: str,
        evidences: list[NuggetEvidence],
    ) -> int: ...

    async def list_evidence(
        self,
        *,
        cv_id: str,
        jd_id: str,
        session_id: str | None = None,
    ) -> list[NuggetEvidence]: ...


class SuggestionRepository(Protocol):
    async def save_suggestions(
        self,
        *,
        user_id: str,
        cv_id: str,
        jd_id: str,
        session_id: str,
        suggestions: list[CvSuggestion],
    ) -> None: ...

    async def list_latest_suggestions(self, *, cv_id: str, jd_id: str) -> list[CvSuggestion]:
        """Return the suggestions of the latest saved run, in the order they were produced."""
        ...


class UsageRepository(Protocol):
    """Env-level LLM usage ledger (NFR4 cost cap) with atomic reservations."""

    async def reserve(
        self,
        *,
        day: date,
        user_id: str,
        estimate_usd: float,
        daily_budget_usd: float,
        daily_limit_per_user: int,
    ) -> int:
        """Atomically re-check both caps and reserve `estimate_usd`.

        Raises BudgetExceededError. Limits <= 0 are disabled.
        """
        ...

    async def finalize(self, reservation_id: int, *, cost_usd: float, tokens: int) -> None:
        """Replace the reservation by the actual cost/tokens."""
        ...

    async def release(self, reservation_id: int) -> None:
        """Drop a reservation whose model call was never attempted."""
        ...

    async def get_daily_usage(self, *, day: date, user_id: str) -> DailyUsage: ...


class PurgeRepository(Protocol):
    async def purge_user(self, user_id: str) -> PurgeResult: ...


class Embedder(Protocol):
    async def embed_texts(self, texts: list[str], auth_token: str = "") -> list[list[float]]: ...


class KnowledgeClient(Protocol):
    async def get_skill_chunks(
        self,
        skill_ids: list[str],
        limit_per_skill: int = 3,
        auth_token: str = "",
    ) -> dict[str, list[ChunkRef]]: ...


class LLMClient(Protocol):
    async def generate_rewrites(
        self,
        items: list[RewriteCandidateRequest],
        *,
        target_level: str,
        allowed_skill_ids: list[str],
    ) -> LLMRewriteResult: ...


class GuardClient(Protocol):
    async def check_role_claims(
        self,
        items: list[RoleGuardItem],
    ) -> list[RoleGuardVerdict]: ...
