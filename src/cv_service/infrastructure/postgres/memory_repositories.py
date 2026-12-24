"""In-memory repository implementation for fast unit tests (exercises Encryptor)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date

from cv_service.domain.errors import BudgetExceededError, NotFoundError, PreconditionFailedError
from cv_service.domain.models import (
    CandidateProfile,
    CvPassage,
    CvRecord,
    CvSuggestion,
    CvSummary,
    DailyUsage,
    JdRecord,
    NuggetEvidence,
    PurgeResult,
)
from cv_service.domain.ports import Encryptor
from cv_service.infrastructure.postgres.repositories import (
    _normalize_page_size,
    decode_page_token,
    encode_page_token,
)

_StoredCv = tuple[CvRecord, bytes | None, bytes, list[tuple[CvPassage, bytes]]]


class InMemoryStore:
    """In-memory store implementing all 6 repository ports with AES-GCM encryption."""

    def __init__(self, encryptor: Encryptor) -> None:
        self._encryptor = encryptor
        self._cvs: dict[str, _StoredCv] = {}
        self._jds: dict[str, JdRecord] = {}
        self._profiles: dict[tuple[str, str], CandidateProfile] = {}
        self._evidences: dict[tuple[str, str], tuple[str, str, list[NuggetEvidence]]] = {}
        self._suggestions: list[tuple[str, str, str, str, CvSuggestion]] = []
        self._latest_run: dict[tuple[str, str], set[str]] = {}
        self._usage: dict[int, tuple[date, str, float, int]] = {}
        self._usage_seq = 0
        self._usage_lock = asyncio.Lock()
        self._purged_users: set[str] = set()

    def _check_not_purged(self, user_id: str) -> None:
        if user_id in self._purged_users:
            raise PreconditionFailedError("User account has been deleted")

    async def save_cv(self, record: CvRecord) -> None:
        self._check_not_purged(record.user_id)
        file_enc = (
            self._encryptor.encrypt_bytes(record.raw_file_bytes)
            if record.raw_file_bytes is not None
            else None
        )
        text_enc = self._encryptor.encrypt_text(record.extracted_text)
        passages_enc = [(p, self._encryptor.encrypt_text(p.text)) for p in record.passages]
        # Store record without plaintext in backing dict
        scrubbed = replace(record, raw_file_bytes=None, extracted_text="", passages=[])
        self._cvs[record.cv_id] = (scrubbed, file_enc, text_enc, passages_enc)

    async def get_cv(self, cv_id: str) -> CvRecord | None:
        entry = self._cvs.get(cv_id)
        if entry is None:
            return None
        scrubbed, file_enc, text_enc, passages_enc = entry
        passages = [
            replace(p, text=self._encryptor.decrypt_text(p_enc)) for p, p_enc in passages_enc
        ]
        raw_bytes = self._encryptor.decrypt_bytes(file_enc) if file_enc is not None else None
        return replace(
            scrubbed,
            raw_file_bytes=raw_bytes,
            extracted_text=self._encryptor.decrypt_text(text_enc),
            passages=passages,
        )

    async def list_cvs(
        self,
        user_id: str,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[CvSummary], str, int]:
        limit = _normalize_page_size(page_size)
        user_records = sorted(
            (r for r, _, _, _ in self._cvs.values() if r.user_id == user_id),
            key=lambda r: (r.created_at, r.cv_id),
            reverse=True,
        )
        total_size = len(user_records)
        if page_token:
            cursor_ts, cursor_id = decode_page_token(page_token)
            user_records = [
                r for r in user_records if (r.created_at, r.cv_id) < (cursor_ts, cursor_id)
            ]
        has_more = len(user_records) > limit
        page = user_records[:limit]
        summaries = [
            CvSummary(
                cv_id=r.cv_id,
                user_id=r.user_id,
                label=r.label,
                file_format=r.file_format,
                extracted_skill_ids=list(r.extracted_skill_ids),
                created_at=r.created_at,
            )
            for r in page
        ]
        next_token = (
            encode_page_token(summaries[-1].created_at, summaries[-1].cv_id)
            if has_more and summaries
            else ""
        )
        return summaries, next_token, total_size

    async def delete_cv(self, cv_id: str, user_id: str) -> bool:
        entry = self._cvs.get(cv_id)
        if entry is None or entry[0].user_id != user_id:
            return False
        del self._cvs[cv_id]
        # Cascade profiles, evidences, suggestions
        self._profiles = {k: v for k, v in self._profiles.items() if k[0] != cv_id}
        self._evidences = {k: v for k, v in self._evidences.items() if v[0] != cv_id}
        self._suggestions = [s for s in self._suggestions if s[1] != cv_id]
        return True

    async def save_jd(self, record: JdRecord) -> None:
        self._check_not_purged(record.user_id)
        self._jds[record.jd_id] = record

    async def get_jd(self, jd_id: str) -> JdRecord | None:
        return self._jds.get(jd_id)

    async def list_jds(
        self,
        user_id: str,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[JdRecord], str, int]:
        limit = _normalize_page_size(page_size)
        user_records = sorted(
            (r for r in self._jds.values() if r.user_id == user_id),
            key=lambda r: (r.created_at, r.jd_id),
            reverse=True,
        )
        total_size = len(user_records)
        if page_token:
            cursor_ts, cursor_id = decode_page_token(page_token)
            user_records = [
                r for r in user_records if (r.created_at, r.jd_id) < (cursor_ts, cursor_id)
            ]
        has_more = len(user_records) > limit
        page = user_records[:limit]
        next_token = (
            encode_page_token(page[-1].created_at, page[-1].jd_id) if has_more and page else ""
        )
        return page, next_token, total_size

    async def upsert_profile(self, profile: CandidateProfile) -> None:
        self._check_not_purged(profile.user_id)
        self._profiles[(profile.cv_id, profile.jd_id)] = profile

    async def replace_session_evidence(
        self,
        *,
        user_id: str,
        session_id: str,
        cv_id: str,
        jd_id: str,
        evidences: list[NuggetEvidence],
    ) -> int:
        self._check_not_purged(user_id)
        self._evidences[(user_id, session_id)] = (cv_id, jd_id, list(evidences))
        return len(evidences)

    async def list_evidence(
        self,
        *,
        cv_id: str,
        jd_id: str,
        session_id: str | None = None,
    ) -> list[NuggetEvidence]:
        result: list[NuggetEvidence] = []
        for (_uid, e_sess), (e_cv, e_jd, evs) in self._evidences.items():
            if e_cv != cv_id or e_jd != jd_id:
                continue
            if session_id and e_sess != session_id:
                continue
            result.extend(evs)
        return result

    async def save_suggestions(
        self,
        *,
        user_id: str,
        cv_id: str,
        jd_id: str,
        session_id: str,
        suggestions: list[CvSuggestion],
    ) -> None:
        self._check_not_purged(user_id)
        if cv_id not in self._cvs:
            raise NotFoundError("CV not found")
        if jd_id not in self._jds:
            raise NotFoundError("JD not found")
        for sug in suggestions:
            self._suggestions.append((user_id, cv_id, jd_id, session_id, sug))
        if suggestions:
            self._latest_run[(cv_id, jd_id)] = {s.suggestion_id for s in suggestions}

    async def list_latest_suggestions(self, *, cv_id: str, jd_id: str) -> list[CvSuggestion]:
        run = self._latest_run.get((cv_id, jd_id), set())
        return [
            sug
            for _, s_cv, s_jd, _, sug in self._suggestions
            if s_cv == cv_id and s_jd == jd_id and sug.suggestion_id in run
        ]

    async def reserve(
        self,
        *,
        day: date,
        user_id: str,
        estimate_usd: float,
        daily_budget_usd: float,
        daily_limit_per_user: int,
    ) -> int:
        async with self._usage_lock:
            rows = [r for r in self._usage.values() if r[0] == day]
            total = sum(r[2] for r in rows)
            user_requests = sum(1 for r in rows if r[1] == user_id)
            if daily_budget_usd > 0 and total + estimate_usd > daily_budget_usd:
                raise BudgetExceededError("Daily LLM budget exhausted; try again tomorrow")
            if daily_limit_per_user > 0 and user_requests >= daily_limit_per_user:
                raise BudgetExceededError("Daily suggestion limit reached for this user")
            self._usage_seq += 1
            self._usage[self._usage_seq] = (day, user_id, estimate_usd, 0)
            return self._usage_seq

    async def finalize(self, reservation_id: int, *, cost_usd: float, tokens: int) -> None:
        day, user_id, _, _ = self._usage[reservation_id]
        self._usage[reservation_id] = (day, user_id, cost_usd, tokens)

    async def release(self, reservation_id: int) -> None:
        self._usage.pop(reservation_id, None)

    async def get_daily_usage(self, *, day: date, user_id: str) -> DailyUsage:
        rows = [r for r in self._usage.values() if r[0] == day]
        return DailyUsage(
            total_cost_usd=sum(r[2] for r in rows),
            user_requests=sum(1 for r in rows if r[1] == user_id),
        )

    async def purge_user(self, user_id: str) -> PurgeResult:
        self._purged_users.add(user_id)
        # Anonymize (not delete) so the global daily spend stays correct; see Postgres store.
        self._usage = {
            k: (v[0], "purged" if v[1] == user_id else v[1], v[2], v[3])
            for k, v in self._usage.items()
        }
        deleted_cvs = sum(1 for r, _, _, _ in self._cvs.values() if r.user_id == user_id)
        self._cvs = {k: v for k, v in self._cvs.items() if v[0].user_id != user_id}

        deleted_jds = sum(1 for r in self._jds.values() if r.user_id == user_id)
        self._jds = {k: v for k, v in self._jds.items() if v.user_id != user_id}

        deleted_evidences = sum(
            len(v[2]) for (uid, _), v in self._evidences.items() if uid == user_id
        )
        self._evidences = {k: v for k, v in self._evidences.items() if k[0] != user_id}

        self._profiles = {k: v for k, v in self._profiles.items() if v.user_id != user_id}
        self._suggestions = [s for s in self._suggestions if s[0] != user_id]

        return PurgeResult(
            deleted_cvs=deleted_cvs,
            deleted_jds=deleted_jds,
            deleted_evidences=deleted_evidences,
        )
