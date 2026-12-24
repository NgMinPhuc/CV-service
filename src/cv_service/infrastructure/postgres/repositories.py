"""PostgreSQL + pgvector repository implementations with AES-GCM encryption at rest."""

from __future__ import annotations

import base64
import json
import logging
import uuid
from datetime import date, datetime
from typing import Any

from pgvector import HalfVector
from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg import errors as psycopg_errors
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from cv_service.domain.errors import (
    BudgetExceededError,
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
)
from cv_service.domain.models import (
    CandidateProfile,
    ChunkRef,
    CvFileFormat,
    CvPassage,
    CvPassageType,
    CvRecord,
    CvSuggestion,
    CvSummary,
    DailyUsage,
    JdRecord,
    JdSkill,
    NuggetEvidence,
    NuggetImportance,
    NuggetLabel,
    PurgeResult,
    SkillLevel,
    SuggestionGuardStatus,
    SuggestionKind,
)
from cv_service.domain.ports import Encryptor

logger = logging.getLogger(__name__)


def encode_page_token(created_at: datetime, item_id: str) -> str:
    payload = json.dumps({"created_at": created_at.isoformat(), "id": item_id}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_page_token(token: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        cursor_ts = datetime.fromisoformat(str(data["created_at"]))
        cursor_id = str(uuid.UUID(str(data["id"])))
        return cursor_ts, cursor_id
    except Exception as exc:
        raise InvalidInputError("Invalid page_token") from exc


def _normalize_page_size(page_size: int) -> int:
    if page_size <= 0:
        return 20
    return min(page_size, 100)


# Longer than any access token (15 minutes) plus a running request, but not forever: if the
# account deletion fails half-way, the surviving account must be usable again.
_PURGE_MARK_TTL = "1 hour"


async def _lock_and_check_not_purged(conn: AsyncConnection[Any], user_id: str) -> None:
    """Serialize against PurgeUser for user_id and refuse writes for purged users."""
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            (f"user_purge:{user_id}",),
        )
        await cur.execute(
            "SELECT 1 FROM purged_users WHERE user_id = %s AND purged_at > NOW() - %s::interval",
            (user_id, _PURGE_MARK_TTL),
        )
        if await cur.fetchone() is not None:
            raise PreconditionFailedError("User account has been deleted")


class PostgresStore:
    """Unified Postgres + pgvector store implementing all CV-service repository ports."""

    def __init__(self, database_url: str, encryptor: Encryptor) -> None:
        self._database_url = database_url
        self._encryptor = encryptor
        self._pool: AsyncConnectionPool[Any] | None = None

    async def open(self) -> None:
        async def _configure(conn: AsyncConnection[Any]) -> None:
            await register_vector_async(conn)

        self._pool = AsyncConnectionPool(
            conninfo=self._database_url,
            min_size=1,
            max_size=10,
            open=False,
            configure=_configure,
        )
        await self._pool.open()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _require_pool(self) -> AsyncConnectionPool[Any]:
        if self._pool is None:
            raise RuntimeError("PostgresStore pool is not opened")
        return self._pool

    # ── CvRepository ──────────────────────────────────────────────────────────

    async def save_cv(self, record: CvRecord) -> None:
        pool = self._require_pool()
        file_enc = (
            self._encryptor.encrypt_bytes(record.raw_file_bytes)
            if record.raw_file_bytes is not None
            else None
        )
        text_enc = self._encryptor.encrypt_text(record.extracted_text)
        sections_enc = self._encryptor.encrypt_text(json.dumps(record.sections, ensure_ascii=False))

        async with pool.connection() as conn, conn.transaction():
            await _lock_and_check_not_purged(conn, record.user_id)
            await conn.execute(
                """
                INSERT INTO cvs (
                    id, user_id, label, format, file_content_enc,
                    extracted_text_enc, sections_json, sections_enc,
                    extracted_skill_ids, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, '{}'::jsonb, %s, %s, %s)
                """,
                (
                    record.cv_id,
                    record.user_id,
                    record.label,
                    record.file_format.value,
                    file_enc,
                    text_enc,
                    sections_enc,
                    record.extracted_skill_ids,
                    record.created_at,
                ),
            )
            for passage in record.passages:
                p_text_enc = self._encryptor.encrypt_text(passage.text)
                vec = HalfVector(passage.embedding) if passage.embedding else None
                await conn.execute(
                    """
                    INSERT INTO cv_passages (
                        id, cv_id, user_id, passage_type, text_enc, embedding, position
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        passage.passage_id,
                        record.cv_id,
                        record.user_id,
                        passage.passage_type.value,
                        p_text_enc,
                        vec,
                        passage.position,
                    ),
                )

    async def get_cv(self, cv_id: str) -> CvRecord | None:
        pool = self._require_pool()
        try:
            uuid.UUID(cv_id)
        except ValueError:
            return None

        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT id, user_id, label, format, file_content_enc,
                       extracted_text_enc, sections_enc, sections_json,
                       extracted_skill_ids, created_at
                FROM cvs
                WHERE id = %s
                """,
                (cv_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None

            await cur.execute(
                """
                SELECT id, cv_id, user_id, passage_type, text_enc, embedding, position
                FROM cv_passages
                WHERE cv_id = %s
                ORDER BY position ASC
                """,
                (cv_id,),
            )
            passage_rows = await cur.fetchall()

        passages: list[CvPassage] = []
        for p in passage_rows:
            emb = list(p[5].to_list()) if p[5] is not None else []
            passages.append(
                CvPassage(
                    passage_id=str(p[0]),
                    cv_id=str(p[1]),
                    user_id=str(p[2]),
                    passage_type=CvPassageType[str(p[3])],
                    text=self._encryptor.decrypt_text(bytes(p[4])),
                    embedding=[float(x) for x in emb],
                    position=int(p[6]),
                )
            )

        raw_file = self._encryptor.decrypt_bytes(bytes(row[4])) if row[4] is not None else None
        if row[6] is not None:
            sections = dict(json.loads(self._encryptor.decrypt_text(bytes(row[6]))))
        else:
            sections = dict(row[7] or {})
        return CvRecord(
            cv_id=str(row[0]),
            user_id=str(row[1]),
            label=str(row[2]),
            file_format=CvFileFormat[str(row[3])],
            raw_file_bytes=raw_file,
            extracted_text=self._encryptor.decrypt_text(bytes(row[5])),
            sections=sections,
            extracted_skill_ids=list(row[8] or []),
            passages=passages,
            created_at=row[9],
        )

    async def backfill_sections_enc(self, *, batch_size: int = 100) -> int:
        """Encrypt legacy plaintext cvs.sections_json rows into sections_enc in small batches.

        Idempotent, concurrency-safe (FOR UPDATE SKIP LOCKED), and crash-safe (each batch
        commits atomically so sections_json is never cleared without sections_enc written).
        """
        pool = self._require_pool()
        converted = 0
        batches = 0
        while True:
            async with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, sections_json
                    FROM cvs
                    WHERE sections_enc IS NULL
                    ORDER BY id
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                    """,
                    (batch_size,),
                )
                rows = await cur.fetchall()
                if not rows:
                    break
                for row_id, raw_sections in rows:
                    sections_dict = dict(raw_sections or {})
                    sections_enc = self._encryptor.encrypt_text(
                        json.dumps(sections_dict, ensure_ascii=False)
                    )
                    await cur.execute(
                        """
                        UPDATE cvs
                        SET sections_enc = %s, sections_json = '{}'::jsonb
                        WHERE id = %s
                        """,
                        (sections_enc, row_id),
                    )
                converted += len(rows)
                batches += 1

        if converted > 0:
            logger.info(
                "cv_sections_enc_backfill_completed",
                extra={"converted_count": converted, "batch_count": batches},
            )
        return converted

    async def list_cvs(
        self,
        user_id: str,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[CvSummary], str, int]:
        pool = self._require_pool()
        limit = _normalize_page_size(page_size)

        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*) FROM cvs WHERE user_id = %s", (user_id,))
            count_row = await cur.fetchone()
            total_size = int(count_row[0]) if count_row else 0

            if page_token:
                cursor_ts, cursor_id = decode_page_token(page_token)
                await cur.execute(
                    """
                    SELECT id, user_id, label, format, extracted_skill_ids, created_at
                    FROM cvs
                    WHERE user_id = %s AND (created_at, id) < (%s, %s::uuid)
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, cursor_ts, cursor_id, limit + 1),
                )
            else:
                await cur.execute(
                    """
                    SELECT id, user_id, label, format, extracted_skill_ids, created_at
                    FROM cvs
                    WHERE user_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, limit + 1),
                )
            rows = await cur.fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        items = [
            CvSummary(
                cv_id=str(r[0]),
                user_id=str(r[1]),
                label=str(r[2]),
                file_format=CvFileFormat[str(r[3])],
                extracted_skill_ids=list(r[4] or []),
                created_at=r[5],
            )
            for r in page_rows
        ]
        next_token = (
            encode_page_token(items[-1].created_at, items[-1].cv_id) if has_more and items else ""
        )
        return items, next_token, total_size

    async def delete_cv(self, cv_id: str, user_id: str) -> bool:
        pool = self._require_pool()
        try:
            uuid.UUID(cv_id)
        except ValueError:
            return False

        async with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM cvs WHERE id = %s AND user_id = %s",
                (cv_id, user_id),
            )
            return bool(cur.rowcount > 0)

    # ── JdRepository ──────────────────────────────────────────────────────────

    async def save_jd(self, record: JdRecord) -> None:
        pool = self._require_pool()
        skills_json = [
            {
                "skill_id": s.skill_id,
                "required_level": s.required_level.value,
                "weight": s.weight,
            }
            for s in record.extracted_skills
        ]
        async with pool.connection() as conn, conn.transaction():
            await _lock_and_check_not_purged(conn, record.user_id)
            await conn.execute(
                """
                INSERT INTO jds (
                    id, user_id, title, raw_text, target_level, extracted_skills, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    record.jd_id,
                    record.user_id,
                    record.title,
                    record.raw_text,
                    record.target_level.value,
                    Jsonb(skills_json),
                    record.created_at,
                ),
            )

    async def get_jd(self, jd_id: str) -> JdRecord | None:
        pool = self._require_pool()
        try:
            uuid.UUID(jd_id)
        except ValueError:
            return None

        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT id, user_id, title, raw_text, target_level, extracted_skills, created_at
                FROM jds
                WHERE id = %s
                """,
                (jd_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None

        skills = [
            JdSkill(
                skill_id=str(item["skill_id"]),
                required_level=SkillLevel[str(item["required_level"])],
                weight=float(item["weight"]),
            )
            for item in (row[5] or [])
        ]
        return JdRecord(
            jd_id=str(row[0]),
            user_id=str(row[1]),
            title=str(row[2]),
            raw_text=str(row[3]),
            target_level=SkillLevel[str(row[4])],
            extracted_skills=skills,
            created_at=row[6],
        )

    async def list_jds(
        self,
        user_id: str,
        page_size: int,
        page_token: str | None,
    ) -> tuple[list[JdRecord], str, int]:
        pool = self._require_pool()
        limit = _normalize_page_size(page_size)

        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*) FROM jds WHERE user_id = %s", (user_id,))
            count_row = await cur.fetchone()
            total_size = int(count_row[0]) if count_row else 0

            if page_token:
                cursor_ts, cursor_id = decode_page_token(page_token)
                await cur.execute(
                    """
                    SELECT id, user_id, title, raw_text, target_level, extracted_skills, created_at
                    FROM jds
                    WHERE user_id = %s AND (created_at, id) < (%s, %s::uuid)
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, cursor_ts, cursor_id, limit + 1),
                )
            else:
                await cur.execute(
                    """
                    SELECT id, user_id, title, raw_text, target_level, extracted_skills, created_at
                    FROM jds
                    WHERE user_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, limit + 1),
                )
            rows = await cur.fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        items: list[JdRecord] = []
        for r in page_rows:
            skills = [
                JdSkill(
                    skill_id=str(item["skill_id"]),
                    required_level=SkillLevel[str(item["required_level"])],
                    weight=float(item["weight"]),
                )
                for item in (r[5] or [])
            ]
            items.append(
                JdRecord(
                    jd_id=str(r[0]),
                    user_id=str(r[1]),
                    title=str(r[2]),
                    raw_text=str(r[3]),
                    target_level=SkillLevel[str(r[4])],
                    extracted_skills=skills,
                    created_at=r[6],
                )
            )
        next_token = (
            encode_page_token(items[-1].created_at, items[-1].jd_id) if has_more and items else ""
        )
        return items, next_token, total_size

    # ── ProfileRepository ─────────────────────────────────────────────────────

    async def upsert_profile(self, profile: CandidateProfile) -> None:
        pool = self._require_pool()
        jd_skills_json = [
            {
                "skill_id": s.skill_id,
                "required_level": s.required_level.value,
                "weight": s.weight,
            }
            for s in profile.jd_skills
        ]
        async with pool.connection() as conn, conn.transaction():
            await _lock_and_check_not_purged(conn, profile.user_id)
            await conn.execute(
                """
                INSERT INTO skill_profiles (
                    id, user_id, cv_id, jd_id, target_level,
                    cv_skill_ids, jd_skills, gap_skill_ids
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (cv_id, jd_id) DO UPDATE SET
                    target_level = EXCLUDED.target_level,
                    cv_skill_ids = EXCLUDED.cv_skill_ids,
                    jd_skills = EXCLUDED.jd_skills,
                    gap_skill_ids = EXCLUDED.gap_skill_ids,
                    updated_at = NOW()
                """,
                (
                    str(uuid.uuid4()),
                    profile.user_id,
                    profile.cv_id,
                    profile.jd_id,
                    profile.target_level.value,
                    profile.cv_skill_ids,
                    Jsonb(jd_skills_json),
                    profile.gap_skill_ids,
                ),
            )

    # ── EvidenceRepository ────────────────────────────────────────────────────

    async def replace_session_evidence(
        self,
        *,
        user_id: str,
        session_id: str,
        cv_id: str,
        jd_id: str,
        evidences: list[NuggetEvidence],
    ) -> int:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.transaction():
            await _lock_and_check_not_purged(conn, user_id)
            await conn.execute(
                "DELETE FROM session_evidence WHERE session_id = %s AND user_id = %s",
                (session_id, user_id),
            )
            for ev in evidences:
                await conn.execute(
                    """
                    INSERT INTO session_evidence (
                        id, user_id, session_id, cv_id, jd_id, skill_id,
                        nugget_id, nugget_text, importance, label, quote, card_id, chunk_ids
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(uuid.uuid4()),
                        user_id,
                        session_id,
                        cv_id,
                        jd_id,
                        ev.skill_id,
                        ev.nugget_id,
                        ev.nugget_text,
                        ev.importance.value,
                        ev.label.value,
                        ev.quote,
                        ev.card_id,
                        ev.chunk_ids,
                    ),
                )
        return len(evidences)

    async def list_evidence(
        self,
        *,
        cv_id: str,
        jd_id: str,
        session_id: str | None = None,
    ) -> list[NuggetEvidence]:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.cursor() as cur:
            if session_id:
                await cur.execute(
                    """
                    SELECT skill_id, nugget_id, nugget_text, importance, label,
                           quote, card_id, chunk_ids
                    FROM session_evidence
                    WHERE cv_id = %s AND jd_id = %s AND session_id = %s
                    ORDER BY created_at ASC
                    """,
                    (cv_id, jd_id, session_id),
                )
            else:
                await cur.execute(
                    """
                    SELECT skill_id, nugget_id, nugget_text, importance, label,
                           quote, card_id, chunk_ids
                    FROM session_evidence
                    WHERE cv_id = %s AND jd_id = %s
                    ORDER BY created_at ASC
                    """,
                    (cv_id, jd_id),
                )
            rows = await cur.fetchall()

        return [
            NuggetEvidence(
                skill_id=str(r[0]),
                nugget_id=str(r[1]),
                nugget_text=str(r[2]),
                importance=NuggetImportance[str(r[3])],
                label=NuggetLabel[str(r[4])],
                quote=str(r[5]),
                card_id=str(r[6]),
                chunk_ids=list(r[7] or []),
            )
            for r in rows
        ]

    # ── SuggestionRepository ──────────────────────────────────────────────────

    async def save_suggestions(
        self,
        *,
        user_id: str,
        cv_id: str,
        jd_id: str,
        session_id: str,
        suggestions: list[CvSuggestion],
    ) -> None:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.transaction():
            await _lock_and_check_not_purged(conn, user_id)
            try:
                for position, sug in enumerate(suggestions):
                    orig_enc = self._encryptor.encrypt_text(sug.original_text)
                    sugg_enc = self._encryptor.encrypt_text(sug.suggested_text)
                    study_json = [_chunk_to_dict(c) for c in sug.study_materials]
                    await conn.execute(
                        """
                        INSERT INTO suggestions (
                            id, user_id, cv_id, jd_id, session_id, skill_id, kind, section,
                            original_text_enc, suggested_text_enc, rationale,
                            evidence_quotes, study_materials, guard_status, position
                        )
                        VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            sug.suggestion_id,
                            user_id,
                            cv_id,
                            jd_id,
                            session_id,
                            sug.skill_id,
                            sug.kind.value,
                            sug.section.value,
                            orig_enc,
                            sugg_enc,
                            sug.rationale,
                            Jsonb(sug.evidence_quotes),
                            Jsonb(study_json),
                            sug.guard_status.value,
                            position,
                        ),
                    )
            except psycopg_errors.ForeignKeyViolation as exc:
                constraint = exc.diag.constraint_name or ""
                if "jd_id" in constraint:
                    raise NotFoundError("JD not found") from exc
                raise NotFoundError("CV not found") from exc

    async def list_latest_suggestions(self, *, cv_id: str, jd_id: str) -> list[CvSuggestion]:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT id, skill_id, kind, section, original_text_enc, suggested_text_enc,
                       rationale, evidence_quotes, study_materials, guard_status
                FROM suggestions
                WHERE cv_id = %(cv)s AND jd_id = %(jd)s
                  AND created_at = (
                      SELECT MAX(created_at) FROM suggestions
                      WHERE cv_id = %(cv)s AND jd_id = %(jd)s
                  )
                ORDER BY position ASC, id ASC
                """,
                {"cv": cv_id, "jd": jd_id},
            )
            rows = await cur.fetchall()
        return [
            CvSuggestion(
                suggestion_id=str(r[0]),
                skill_id=str(r[1]),
                kind=SuggestionKind(str(r[2])),
                section=CvPassageType(str(r[3])),
                original_text=self._encryptor.decrypt_text(bytes(r[4])),
                suggested_text=self._encryptor.decrypt_text(bytes(r[5])),
                rationale=str(r[6]),
                evidence_quotes=[str(q) for q in (r[7] or [])],
                study_materials=[ChunkRef(**c) for c in (r[8] or [])],
                guard_status=SuggestionGuardStatus(str(r[9])),
            )
            for r in rows
        ]

    # ── UsageRepository ───────────────────────────────────────────────────────

    async def reserve(
        self,
        *,
        day: date,
        user_id: str,
        estimate_usd: float,
        daily_budget_usd: float,
        daily_limit_per_user: int,
    ) -> int:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            # Serialize all reservations of the day so parallel requests cannot all pass.
            await cur.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"llm_usage:{day.isoformat()}",)
            )
            await cur.execute(
                """
                SELECT COALESCE(SUM(cost_usd), 0), COUNT(*) FILTER (WHERE user_id = %s)
                FROM llm_usage WHERE day = %s
                """,
                (user_id, day),
            )
            row = await cur.fetchone()
            total = float(row[0]) if row else 0.0
            user_requests = int(row[1]) if row else 0
            if daily_budget_usd > 0 and total + estimate_usd > daily_budget_usd:
                raise BudgetExceededError("Daily LLM budget exhausted; try again tomorrow")
            if daily_limit_per_user > 0 and user_requests >= daily_limit_per_user:
                raise BudgetExceededError("Daily suggestion limit reached for this user")
            await cur.execute(
                """
                INSERT INTO llm_usage (day, user_id, cost_usd, tokens, status)
                VALUES (%s, %s, %s, 0, 'reserved') RETURNING id
                """,
                (day, user_id, estimate_usd),
            )
            inserted = await cur.fetchone()
            if inserted is None:
                raise RuntimeError("llm_usage reservation insert returned no row")
            return int(inserted[0])

    async def finalize(self, reservation_id: int, *, cost_usd: float, tokens: int) -> None:
        pool = self._require_pool()
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE llm_usage SET cost_usd = %s, tokens = %s, status = 'final' WHERE id = %s",
                (cost_usd, tokens, reservation_id),
            )

    async def release(self, reservation_id: int) -> None:
        pool = self._require_pool()
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM llm_usage WHERE id = %s", (reservation_id,))

    async def get_daily_usage(self, *, day: date, user_id: str) -> DailyUsage:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT COALESCE(SUM(cost_usd), 0), COUNT(*) FILTER (WHERE user_id = %s)
                FROM llm_usage WHERE day = %s
                """,
                (user_id, day),
            )
            row = await cur.fetchone()
        if row is None:
            return DailyUsage(total_cost_usd=0.0, user_requests=0)
        return DailyUsage(total_cost_usd=float(row[0]), user_requests=int(row[1]))

    # ── PurgeRepository ───────────────────────────────────────────────────────

    async def purge_user(self, user_id: str) -> PurgeResult:
        pool = self._require_pool()
        async with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            await cur.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (f"user_purge:{user_id}",),
            )
            await cur.execute(
                """
                INSERT INTO purged_users (user_id, purged_at)
                VALUES (%s, NOW())
                ON CONFLICT (user_id) DO UPDATE SET purged_at = EXCLUDED.purged_at
                """,
                (user_id,),
            )
            await cur.execute(
                "DELETE FROM purged_users WHERE purged_at <= NOW() - %s::interval",
                (_PURGE_MARK_TTL,),
            )
            await cur.execute("DELETE FROM suggestions WHERE user_id = %s", (user_id,))
            # Anonymize instead of delete: the global daily spend (NFR4 cap) must stay correct
            # after a purge, otherwise delete-account would reset the budget. Trade-off: rows
            # remain, but without any link to the user.
            await cur.execute(
                "UPDATE llm_usage SET user_id = 'purged' WHERE user_id = %s", (user_id,)
            )
            await cur.execute("DELETE FROM session_evidence WHERE user_id = %s", (user_id,))
            deleted_evidences = cur.rowcount
            await cur.execute("DELETE FROM skill_profiles WHERE user_id = %s", (user_id,))
            await cur.execute("DELETE FROM cv_passages WHERE user_id = %s", (user_id,))
            await cur.execute("DELETE FROM cvs WHERE user_id = %s", (user_id,))
            deleted_cvs = cur.rowcount
            await cur.execute("DELETE FROM jds WHERE user_id = %s", (user_id,))
            deleted_jds = cur.rowcount

        return PurgeResult(
            deleted_cvs=deleted_cvs,
            deleted_jds=deleted_jds,
            deleted_evidences=deleted_evidences,
        )


def _chunk_to_dict(chunk: ChunkRef) -> dict[str, Any]:
    return {
        "chunk_id": chunk.chunk_id,
        "document_id": chunk.document_id,
        "document_title": chunk.document_title,
        "heading_path": chunk.heading_path,
        "text": chunk.text,
        "skill_ids": chunk.skill_ids,
        "source_url": chunk.source_url,
        "license": chunk.license,
        "attribution": chunk.attribution,
    }
