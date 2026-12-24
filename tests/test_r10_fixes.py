"""Focused tests for R10 backend reliability fixes (B1, B3, B4, B7, B8, B10, suggest.py)."""

from __future__ import annotations

import asyncio
from typing import Any

import grpc
import pytest
from common import common_pb2
from cv import cv_service_pb2

from cv_service.api.grpc.servicer import CvServiceServicer
from cv_service.application.cv_use_cases import (
    DeleteCvUseCase,
    ListCvsUseCase,
    UploadCvUseCase,
)
from cv_service.application.jd_use_cases import CreateJdUseCase, ListJdsUseCase
from cv_service.application.profile_use_cases import (
    GetProfileUseCase,
    PurgeUserUseCase,
    PushSessionEvidenceUseCase,
)
from cv_service.application.suggest import ListSuggestionsUseCase, SuggestImprovementsUseCase
from cv_service.domain.errors import (
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
)
from cv_service.domain.models import (
    AuthContext,
    ChunkRef,
    CvFileFormat,
    LLMRewriteResult,
    RewriteCandidateRequest,
    Role,
    RoleGuardItem,
    RoleGuardVerdict,
    SkillLevel,
    SuggestionGuardStatus,
    SuggestionKind,
    SuggestionStage,
)
from cv_service.infrastructure.ai_client.fake import FakeEmbedder, FakeKnowledgeClient
from cv_service.infrastructure.auth import _AUTH_CONTEXT_VAR
from cv_service.infrastructure.bedrock.fake import FakeGuardClient, FakeLLMClient
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

_SAMPLE_CV = (
    "Alex Rivera\n"
    "Experience\n"
    "Backend Engineer - Northwind (2022 - Present)\n"
    "- Built Python APIs backed by PostgreSQL reducing latency by 20%.\n"
)


class _DummyContext:
    def __init__(self) -> None:
        self.aborted_code: grpc.StatusCode | None = None
        self.aborted_details: str | None = None

    async def abort(self, code: grpc.StatusCode, details: str) -> None:
        self.aborted_code = code
        self.aborted_details = details
        raise grpc.aio.AbortError(code, details)


def _build_servicer(
    store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    *,
    llm_client: Any = None,
    guard_client: Any = None,
    knowledge_client: Any = None,
) -> CvServiceServicer:
    return CvServiceServicer(
        upload_cv=UploadCvUseCase(
            cv_repo=store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
        ),
        list_cvs=ListCvsUseCase(store),
        create_jd=CreateJdUseCase(jd_repo=store, taxonomy=taxonomy),
        list_jds=ListJdsUseCase(store),
        get_profile=GetProfileUseCase(cv_repo=store, jd_repo=store, profile_repo=store),
        push_evidence=PushSessionEvidenceUseCase(cv_repo=store, jd_repo=store, evidence_repo=store),
        suggest_improvements=SuggestImprovementsUseCase(
            cv_repo=store,
            jd_repo=store,
            evidence_repo=store,
            suggestion_repo=store,
            llm_client=llm_client or FakeLLMClient(),
            guard_client=guard_client or FakeGuardClient(),
            knowledge_client=knowledge_client or FakeKnowledgeClient(),
            taxonomy=taxonomy,
        ),
        list_suggestions=ListSuggestionsUseCase(
            cv_repo=store, jd_repo=store, suggestion_repo=store
        ),
        delete_cv=DeleteCvUseCase(store),
        purge_user=PurgeUserUseCase(store),
        taxonomy=taxonomy,
    )


# ── B1: Purged user writes are refused ────────────────────────────────────────


async def test_b1_purged_user_refuses_writes(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    admin_auth = AuthContext(user_id="admin-1", roles=frozenset({Role.ADMIN}))
    await PurgeUserUseCase(memory_store).execute(auth=admin_auth, user_id=user_a_auth.user_id)

    with pytest.raises(PreconditionFailedError, match="deleted"):
        await UploadCvUseCase(
            cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
        ).execute(
            auth=user_a_auth,
            file_format=CvFileFormat.TEXT,
            file_content=b"",
            raw_text=_SAMPLE_CV,
            label="Late CV",
        )

    with pytest.raises(PreconditionFailedError, match="deleted"):
        await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
            auth=user_a_auth,
            title="Backend",
            raw_text="Python and PostgreSQL",
            target_level=SkillLevel.MID,
        )

    cvs, _, total_cvs = await memory_store.list_cvs(user_a_auth.user_id, 20, None)
    jds, _, total_jds = await memory_store.list_jds(user_a_auth.user_id, 20, None)
    assert cvs == [] and total_cvs == 0
    assert jds == [] and total_jds == 0


# ── B3: CV deleted during SuggestImprovements + neutral INTERNAL fallback ─────


async def test_b3_cv_deleted_before_llm_skips_paid_call(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=_SAMPLE_CV,
        label="My CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Python and Kubernetes",
        target_level=SkillLevel.MID,
    )

    class DeletingKnowledgeClient(FakeKnowledgeClient):
        async def get_skill_chunks(
            self,
            skill_ids: list[str],
            limit_per_skill: int = 3,
            auth_token: str = "",
        ) -> dict[str, list[ChunkRef]]:
            await memory_store.delete_cv(cv.cv_id, user_a_auth.user_id)
            return await super().get_skill_chunks(
                skill_ids, limit_per_skill=limit_per_skill, auth_token=auth_token
            )

    llm = FakeLLMClient()
    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=llm,
        guard_client=FakeGuardClient(),
        knowledge_client=DeletingKnowledgeClient(),
        taxonomy=taxonomy,
    )

    with pytest.raises(NotFoundError, match="CV not found"):
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id):
            pass
    assert llm.call_count == 0


async def test_b3_cv_deleted_during_llm_maps_save_to_not_found(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=_SAMPLE_CV,
        label="My CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Python and Kubernetes",
        target_level=SkillLevel.MID,
    )

    class DeletingDuringLLM(FakeLLMClient):
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            await memory_store.delete_cv(cv.cv_id, user_a_auth.user_id)
            return await super().generate_rewrites(
                items, target_level=target_level, allowed_skill_ids=allowed_skill_ids
            )

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=DeletingDuringLLM(),
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )

    with pytest.raises(NotFoundError, match="CV not found"):
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id):
            pass


async def test_b3_servicer_never_leaks_unexpected_exception_text(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    servicer = _build_servicer(memory_store, taxonomy)

    async def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("secret-db-constraint-name-leaked")

    servicer._list_cvs.execute = _boom  # type: ignore[method-assign]
    ctx = _DummyContext()
    token = _AUTH_CONTEXT_VAR.set(user_a_auth)
    try:
        with pytest.raises(grpc.aio.AbortError):
            await servicer.ListCvs(cv_service_pb2.ListCvsRequest(), ctx)  # type: ignore[arg-type]
    finally:
        _AUTH_CONTEXT_VAR.reset(token)

    assert ctx.aborted_code == grpc.StatusCode.INTERNAL
    assert ctx.aborted_details == "Internal server error"
    assert "secret-db" not in (ctx.aborted_details or "")


# ── B4: NUL rejected in all incoming strings except pasted CV/JD raw_text ─────


async def test_b4_nul_rejected_in_strings_but_stripped_in_body_text(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    servicer = _build_servicer(memory_store, taxonomy)
    token = _AUTH_CONTEXT_VAR.set(user_a_auth)
    try:
        # NUL in UploadCv.label -> INVALID_ARGUMENT
        ctx = _DummyContext()
        with pytest.raises(grpc.aio.AbortError):
            await servicer.UploadCv(
                cv_service_pb2.UploadCvRequest(
                    format=cv_service_pb2.CV_FILE_FORMAT_TEXT,
                    raw_text=_SAMPLE_CV,
                    label="Bad\x00Label",
                ),
                ctx,  # type: ignore[arg-type]
            )
        assert ctx.aborted_code == grpc.StatusCode.INVALID_ARGUMENT

        # NUL in CreateJd.title -> INVALID_ARGUMENT
        ctx = _DummyContext()
        with pytest.raises(grpc.aio.AbortError):
            await servicer.CreateJd(
                cv_service_pb2.CreateJdRequest(
                    title="Bad\x00Title",
                    raw_text="Python developer",
                    target_level=common_pb2.SKILL_LEVEL_MID,
                ),
                ctx,  # type: ignore[arg-type]
            )
        assert ctx.aborted_code == grpc.StatusCode.INVALID_ARGUMENT

        # NUL in pasted CV raw_text -> stripped and accepted
        ctx = _DummyContext()
        resp = await servicer.UploadCv(
            cv_service_pb2.UploadCvRequest(
                format=cv_service_pb2.CV_FILE_FORMAT_TEXT,
                raw_text="Alex Rivera\x00\nExperience\nBuilt Python APIs with PostgreSQL.",
                label="Clean Label",
            ),
            ctx,  # type: ignore[arg-type]
        )
        assert resp.cv_id

        # NUL in pasted JD raw_text -> stripped and accepted
        ctx = _DummyContext()
        jd_resp = await servicer.CreateJd(
            cv_service_pb2.CreateJdRequest(
                title="Clean Title",
                raw_text="Python\x00 and PostgreSQL",
                target_level=common_pb2.SKILL_LEVEL_MID,
            ),
            ctx,  # type: ignore[arg-type]
        )
        assert jd_resp.jd_id
    finally:
        _AUTH_CONTEXT_VAR.reset(token)


# ── B7: label and title at most 200 characters ────────────────────────────────


async def test_b7_label_and_title_max_200_chars(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    upload_uc = UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    )
    jd_uc = CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy)

    with pytest.raises(InvalidInputError, match="200"):
        await upload_uc.execute(
            auth=user_a_auth,
            file_format=CvFileFormat.TEXT,
            file_content=b"",
            raw_text=_SAMPLE_CV,
            label="a" * 201,
        )

    ok_cv = await upload_uc.execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=_SAMPLE_CV,
        label="a" * 200,
    )
    assert len(ok_cv.label) == 200

    with pytest.raises(InvalidInputError, match="200"):
        await jd_uc.execute(
            auth=user_a_auth,
            title="b" * 201,
            raw_text="Python and PostgreSQL",
            target_level=SkillLevel.MID,
        )

    ok_jd = await jd_uc.execute(
        auth=user_a_auth,
        title="b" * 200,
        raw_text="Python and PostgreSQL",
        target_level=SkillLevel.MID,
    )
    assert len(ok_jd.title) == 200


# ── B8: Refuse enum values outside defined ones ───────────────────────────────


async def test_b8_invalid_enum_values_rejected(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    servicer = _build_servicer(memory_store, taxonomy)
    token = _AUTH_CONTEXT_VAR.set(user_a_auth)
    try:
        for bad_level in (99, -1):
            ctx = _DummyContext()
            with pytest.raises(grpc.aio.AbortError):
                await servicer.CreateJd(
                    cv_service_pb2.CreateJdRequest(
                        title="Backend",
                        raw_text="Python",
                        target_level=bad_level,  # type: ignore[arg-type]
                    ),
                    ctx,  # type: ignore[arg-type]
                )
            assert ctx.aborted_code == grpc.StatusCode.INVALID_ARGUMENT

        ctx = _DummyContext()
        with pytest.raises(grpc.aio.AbortError):
            await servicer.UploadCv(
                cv_service_pb2.UploadCvRequest(
                    format=99,  # type: ignore[arg-type]
                    raw_text=_SAMPLE_CV,
                    label="Test",
                ),
                ctx,  # type: ignore[arg-type]
            )
        assert ctx.aborted_code == grpc.StatusCode.INVALID_ARGUMENT
    finally:
        _AUTH_CONTEXT_VAR.reset(token)


# ── B10: Concurrent SuggestImprovements for same (user, CV, JD) ───────────────


async def test_b10_concurrent_suggest_rejected_and_lock_released_on_disconnect(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=_SAMPLE_CV,
        label="My CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Python and Kubernetes",
        target_level=SkillLevel.MID,
    )

    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingLLM(FakeLLMClient):
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            entered.set()
            await release.wait()
            return await super().generate_rewrites(
                items, target_level=target_level, allowed_skill_ids=allowed_skill_ids
            )

    llm = BlockingLLM()
    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=llm,
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )

    async def _consume() -> list[Any]:
        return [e async for e in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)]

    first_task = asyncio.create_task(_consume())
    await entered.wait()

    # Second concurrent call must fail immediately with PreconditionFailedError
    with pytest.raises(PreconditionFailedError, match="already being prepared"):
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id):
            pass

    # Simulate client disconnect by cancelling the first task
    first_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first_task

    # Lock must be released so a subsequent call succeeds
    release.set()
    events = await _consume()
    assert events[-1].stage == SuggestionStage.COMPLETED


# ── suggest.py:262: Guard unavailable rationale ───────────────────────────────


async def test_suggest_guard_unavailable_has_distinct_user_message(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=_SAMPLE_CV,
        label="My CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Python",
        target_level=SkillLevel.MID,
    )

    class FailingGuard:
        async def check_role_claims(self, items: list[RoleGuardItem]) -> list[RoleGuardVerdict]:
            raise ExternalServiceError("Bedrock Guardrails down")

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=FakeLLMClient(),
        guard_client=FailingGuard(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    events = [e async for e in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)]
    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    assert len(suggestions) == 1
    sug = suggestions[0]
    assert sug is not None
    assert sug.kind == SuggestionKind.STUDY_RECOMMENDATION
    assert sug.guard_status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    assert "temporarily unavailable" in sug.rationale.lower()


# ── suggest.py:289: Fetch study docs before paid L4 call ──────────────────────


async def test_suggest_fetches_study_docs_before_paid_llm_call(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=_SAMPLE_CV,
        label="My CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Python and Kubernetes",
        target_level=SkillLevel.MID,
    )

    class FailingKnowledge:
        async def get_skill_chunks(
            self,
            skill_ids: list[str],
            limit_per_skill: int = 3,
            auth_token: str = "",
        ) -> dict[str, list[ChunkRef]]:
            raise ExternalServiceError("AI-service unavailable")

    llm = FakeLLMClient()
    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=llm,
        guard_client=FakeGuardClient(),
        knowledge_client=FailingKnowledge(),
        taxonomy=taxonomy,
    )
    with pytest.raises(ExternalServiceError, match="AI-service unavailable"):
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id):
            pass
    assert llm.call_count == 0
