"""PostgreSQL + pgvector integration tests (migrations, AES-GCM at rest, repos, cascade, purge)."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from cv_service.domain.errors import PreconditionFailedError
from cv_service.domain.models import (
    CandidateProfile,
    ChunkRef,
    CvFileFormat,
    CvPassage,
    CvPassageType,
    CvRecord,
    CvSuggestion,
    JdRecord,
    JdSkill,
    NuggetEvidence,
    NuggetImportance,
    NuggetLabel,
    SkillLevel,
    SuggestionGuardStatus,
    SuggestionKind,
)
from cv_service.infrastructure.crypto import AesGcmEncryptor
from cv_service.infrastructure.postgres.migrations import run_migrations
from cv_service.infrastructure.postgres.repositories import PostgresStore
from tests.conftest import MIGRATIONS_DIR

TEST_DB_URL = os.getenv("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_DB_URL,
    reason="Set TEST_DATABASE_URL to run PostgreSQL + pgvector integration tests",
)


async def test_postgres_migrations_and_full_repository_lifecycle() -> None:
    # 1) Apply migrations twice to verify idempotency
    await run_migrations(TEST_DB_URL, MIGRATIONS_DIR)
    second_run = await run_migrations(TEST_DB_URL, MIGRATIONS_DIR)
    assert second_run == []

    encryptor = AesGcmEncryptor("dev-insecure-32-byte-key-replace")
    store = PostgresStore(TEST_DB_URL, encryptor)
    await store.open()

    user_id = f"pg-user-{uuid.uuid4()}"
    cv_id = str(uuid.uuid4())
    jd_id = str(uuid.uuid4())
    passage_id = str(uuid.uuid4())
    secret_phrase = "SUPER_SECRET_CV_PLAINTEXT_98765"

    try:
        # 2) Save CV with halfvec embedding and verify AES-GCM encryption at rest
        cv = CvRecord(
            cv_id=cv_id,
            user_id=user_id,
            label="PG CV",
            file_format=CvFileFormat.PDF,
            raw_file_bytes=b"%PDF-1.4 fake-secret-bytes",
            extracted_text=f"Experience\n{secret_phrase} using Python and PostgreSQL.",
            sections={"experience": "Built Python services."},
            extracted_skill_ids=["postgresql", "python"],
            passages=[
                CvPassage(
                    passage_id=passage_id,
                    cv_id=cv_id,
                    user_id=user_id,
                    passage_type=CvPassageType.EXPERIENCE,
                    text=f"Built Python service ({secret_phrase}).",
                    embedding=[0.25, -0.5, 0.75, 0.125],
                    position=0,
                )
            ],
            created_at=datetime.now(UTC),
        )
        await store.save_cv(cv)

        # Raw SQL check: ciphertext in DB must NOT contain plaintext
        async with (
            await psycopg.AsyncConnection.connect(TEST_DB_URL) as raw_conn,
            raw_conn.cursor() as cur,
        ):
            await cur.execute(
                """
                SELECT extracted_text_enc, file_content_enc, sections_enc, sections_json
                FROM cvs WHERE id = %s
                """,
                (cv_id,),
            )
            row = await cur.fetchone()
            assert row is not None
            assert secret_phrase.encode("utf-8") not in bytes(row[0])
            assert b"fake-secret-bytes" not in bytes(row[1])
            assert row[2] is not None
            assert b"Built Python services" not in bytes(row[2])
            assert row[3] == {}

        loaded_cv = await store.get_cv(cv_id)
        assert loaded_cv is not None
        assert secret_phrase in loaded_cv.extracted_text
        assert loaded_cv.raw_file_bytes == b"%PDF-1.4 fake-secret-bytes"
        assert loaded_cv.sections == {"experience": "Built Python services."}
        assert len(loaded_cv.passages) == 1
        assert pytest.approx(loaded_cv.passages[0].embedding, abs=1e-2) == [0.25, -0.5, 0.75, 0.125]

        # 3) Save JD, Profile, Evidence (idempotent overwrite), Suggestions
        jd = JdRecord(
            jd_id=jd_id,
            user_id=user_id,
            title="Senior Python Engineer",
            raw_text="Requires Python, PostgreSQL, Kubernetes.",
            target_level=SkillLevel.SENIOR,
            extracted_skills=[
                JdSkill(skill_id="python", required_level=SkillLevel.SENIOR, weight=1.0),
                JdSkill(skill_id="kubernetes", required_level=SkillLevel.SENIOR, weight=1.0),
            ],
            created_at=datetime.now(UTC),
        )
        await store.save_jd(jd)
        assert (await store.get_jd(jd_id)) is not None

        await store.upsert_profile(
            CandidateProfile(
                cv_id=cv_id,
                jd_id=jd_id,
                user_id=user_id,
                target_level=SkillLevel.SENIOR,
                cv_skill_ids=["postgresql", "python"],
                jd_skills=jd.extracted_skills,
                gap_skill_ids=["kubernetes"],
                cv_passages=loaded_cv.passages,
            )
        )

        ev = NuggetEvidence(
            skill_id="kubernetes",
            nugget_id="n-k8s",
            nugget_text="Deployments",
            importance=NuggetImportance.CORE,
            label=NuggetLabel.COVERED,
            quote="Managed K8s deployments.",
            card_id="card-k8s",
            chunk_ids=["chunk-1"],
        )
        assert (
            await store.replace_session_evidence(
                user_id=user_id,
                session_id="pg-sess-1",
                cv_id=cv_id,
                jd_id=jd_id,
                evidences=[ev, ev],
            )
            == 2
        )
        assert (
            await store.replace_session_evidence(
                user_id=user_id, session_id="pg-sess-1", cv_id=cv_id, jd_id=jd_id, evidences=[ev]
            )
            == 1
        )
        assert len(await store.list_evidence(cv_id=cv_id, jd_id=jd_id, session_id="pg-sess-1")) == 1

        await store.save_suggestions(
            user_id=user_id,
            cv_id=cv_id,
            jd_id=jd_id,
            session_id="pg-sess-1",
            suggestions=[
                CvSuggestion(
                    suggestion_id=str(uuid.uuid4()),
                    skill_id="python",
                    kind=SuggestionKind.REWRITE,
                    section=CvPassageType.EXPERIENCE,
                    original_text="Built Python service.",
                    suggested_text="Built reliable Python service.",
                    rationale="Clearer phrasing",
                    evidence_quotes=[],
                    study_materials=[],
                    guard_status=SuggestionGuardStatus.PASSED,
                )
            ],
        )

        # A later run replaces what ListSuggestions returns and keeps its own order.
        def _suggestion(skill_id: str) -> CvSuggestion:
            return CvSuggestion(
                suggestion_id=str(uuid.uuid4()),
                skill_id=skill_id,
                kind=SuggestionKind.STUDY_RECOMMENDATION,
                section=CvPassageType.PROJECT,
                original_text="Gốc: dùng Redis.",
                suggested_text="",
                rationale="Study first",
                evidence_quotes=["quote"],
                study_materials=[
                    ChunkRef("c1", "d1", "Doc", "A > B", "text", ["redis"], "https://x", "MIT", "a")
                ],
                guard_status=SuggestionGuardStatus.PASSED,
            )

        second_run = [_suggestion(s) for s in ("redis", "kubernetes", "docker", "aws")]
        await store.save_suggestions(
            user_id=user_id, cv_id=cv_id, jd_id=jd_id, session_id="", suggestions=second_run
        )
        assert await store.list_latest_suggestions(cv_id=cv_id, jd_id=jd_id) == second_run
        assert await store.list_latest_suggestions(cv_id=cv_id, jd_id=str(uuid.uuid4())) == []

        # 4) ListCvs & ListJds
        cvs, _, total_cvs = await store.list_cvs(user_id=user_id, page_size=10, page_token=None)
        assert total_cvs == 1 and len(cvs) == 1
        jds, _, total_jds = await store.list_jds(user_id=user_id, page_size=10, page_token=None)
        assert total_jds == 1 and len(jds) == 1

        # 4b) llm_usage reservations (atomic cap), finalize, release, anonymizing purge
        import asyncio

        from cv_service.domain.errors import BudgetExceededError

        today = datetime.now(UTC).date()
        before = await store.get_daily_usage(day=today, user_id=user_id)
        rid = await store.reserve(
            day=today,
            user_id=user_id,
            estimate_usd=0.5,
            daily_budget_usd=0,
            daily_limit_per_user=0,
        )
        await store.finalize(rid, cost_usd=0.2, tokens=100)
        after = await store.get_daily_usage(day=today, user_id=user_id)
        assert after.user_requests == before.user_requests + 1
        assert after.total_cost_usd == pytest.approx(before.total_cost_usd + 0.2)
        rid2 = await store.reserve(
            day=today,
            user_id=user_id,
            estimate_usd=0.1,
            daily_budget_usd=0,
            daily_limit_per_user=0,
        )
        await store.release(rid2)
        assert (await store.get_daily_usage(day=today, user_id=user_id)).user_requests == (
            before.user_requests + 1
        )

        limit = before.user_requests + 1 + 3  # exactly 3 more may pass
        results = await asyncio.gather(
            *[
                store.reserve(
                    day=today,
                    user_id=user_id,
                    estimate_usd=0.0,
                    daily_budget_usd=0,
                    daily_limit_per_user=limit,
                )
                for _ in range(10)
            ],
            return_exceptions=True,
        )
        assert sum(1 for r in results if isinstance(r, int)) == 3
        assert sum(1 for r in results if isinstance(r, BudgetExceededError)) == 7

        # 5) PurgeUser deletes everything and is idempotent
        purge1 = await store.purge_user(user_id)
        assert purge1.deleted_cvs == 1
        assert purge1.deleted_jds == 1
        assert purge1.deleted_evidences == 1

        purge2 = await store.purge_user(user_id)
        assert purge2.deleted_cvs == 0
        assert purge2.deleted_jds == 0
        assert purge2.deleted_evidences == 0
        gone = await store.get_daily_usage(day=today, user_id=user_id)
        assert gone.user_requests == 0  # anonymized to 'purged', spend stays in the total
        purged = await store.get_daily_usage(day=today, user_id="purged")
        assert purged.user_requests >= 1
    finally:
        await store.close()


async def test_postgres_purged_user_cannot_write_until_the_mark_expires() -> None:
    await run_migrations(TEST_DB_URL, MIGRATIONS_DIR)
    store = PostgresStore(TEST_DB_URL, AesGcmEncryptor("dev-insecure-32-byte-key-replace"))
    await store.open()
    user_id = f"pg-user-{uuid.uuid4()}"

    def new_jd() -> JdRecord:
        return JdRecord(
            jd_id=str(uuid.uuid4()),
            user_id=user_id,
            title="Engineer",
            raw_text="Requires Python.",
            target_level=SkillLevel.MID,
            extracted_skills=[],
            created_at=datetime.now(UTC),
        )

    try:
        # A write running at the same time as the purge is either deleted by it or refused.
        await asyncio.gather(
            store.save_jd(new_jd()),
            store.purge_user(user_id),
            store.save_jd(new_jd()),
            return_exceptions=True,
        )
        async with await psycopg.AsyncConnection.connect(TEST_DB_URL, autocommit=True) as conn:
            cur = await conn.execute("SELECT count(*) FROM jds WHERE user_id = %s", (user_id,))
            assert await cur.fetchone() == (0,)
            with pytest.raises(PreconditionFailedError):
                await store.save_jd(new_jd())

            await conn.execute(
                "UPDATE purged_users SET purged_at = NOW() - INTERVAL '2 hours' WHERE user_id = %s",
                (user_id,),
            )
        await store.save_jd(new_jd())
        await store.purge_user(user_id)
    finally:
        await store.close()


async def test_postgres_sections_enc_backfill_and_fallback() -> None:
    await run_migrations(TEST_DB_URL, MIGRATIONS_DIR)
    encryptor = AesGcmEncryptor("dev-insecure-32-byte-key-replace")
    store = PostgresStore(TEST_DB_URL, encryptor)
    await store.open()

    user_id = f"pg-backfill-{uuid.uuid4()}"
    legacy_ids = [str(uuid.uuid4()) for _ in range(5)]
    secret_prefix = "LEGACY_SECTION_PLAINTEXT_"

    try:
        # Insert legacy rows with plaintext sections_json and NULL sections_enc.
        async with await psycopg.AsyncConnection.connect(TEST_DB_URL) as conn:
            for idx, cv_id in enumerate(legacy_ids):
                await conn.execute(
                    """
                    INSERT INTO cvs (
                        id, user_id, label, format, file_content_enc,
                        extracted_text_enc, sections_json, sections_enc,
                        extracted_skill_ids, created_at
                    )
                    VALUES (%s, %s, %s, 'TEXT', NULL, %s, %s::jsonb, NULL, %s, NOW())
                    """,
                    (
                        cv_id,
                        user_id,
                        f"Legacy CV {idx}",
                        encryptor.encrypt_text(f"Extracted text {idx}"),
                        f'{{"experience": "{secret_prefix}{idx}"}}',
                        ["python"],
                    ),
                )
            await conn.commit()

        # Before backfill, get_cv falls back to sections_json.
        pre = await store.get_cv(legacy_ids[0])
        assert pre is not None
        assert pre.sections == {"experience": f"{secret_prefix}0"}

        # Two concurrent backfill processes convert all rows safely in small batches.
        c1, c2 = await asyncio.gather(
            store.backfill_sections_enc(batch_size=2),
            store.backfill_sections_enc(batch_size=2),
        )
        assert c1 + c2 == len(legacy_ids)

        # Idempotent: running again converts 0 rows.
        assert await store.backfill_sections_enc(batch_size=2) == 0

        # Raw SQL: sections_enc is populated without plaintext and sections_json is '{}'.
        async with (
            await psycopg.AsyncConnection.connect(TEST_DB_URL) as conn,
            conn.cursor() as cur,
        ):
            for idx, cv_id in enumerate(legacy_ids):
                await cur.execute(
                    "SELECT sections_enc, sections_json FROM cvs WHERE id = %s",
                    (cv_id,),
                )
                row = await cur.fetchone()
                assert row is not None
                assert row[0] is not None
                assert f"{secret_prefix}{idx}".encode() not in bytes(row[0])
                assert row[1] == {}

                loaded = await store.get_cv(cv_id)
                assert loaded is not None
                assert loaded.sections == {"experience": f"{secret_prefix}{idx}"}
    finally:
        await store.purge_user(user_id)
        await store.close()
