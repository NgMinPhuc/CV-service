"""Tests for Plan 002 use cases: CV, JD, Profile, Evidence, Ownership, DeleteCv, PurgeUser."""

from __future__ import annotations

import pytest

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
from cv_service.domain.errors import (
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
)
from cv_service.domain.models import (
    AuthContext,
    CvFileFormat,
    NuggetEvidence,
    NuggetImportance,
    NuggetLabel,
    Role,
    SkillLevel,
)
from cv_service.infrastructure.ai_client.fake import FakeEmbedder
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.postgres.repositories import decode_page_token, encode_page_token
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy


@pytest.mark.asyncio
async def test_profile_carries_redacted_and_capped_job_text(
    memory_store: InMemoryStore, taxonomy: SkillTaxonomy, user_a_auth: AuthContext
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text="Experience\nBuilt Python services.",
        label="CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Junior Data Engineer",
        raw_text="Maintain daily Python loading jobs. Send your CV to hr@example.com.\n"
        + "More details. " * 600,
        target_level=SkillLevel.JUNIOR,
    )
    profile = await GetProfileUseCase(
        cv_repo=memory_store, jd_repo=memory_store, profile_repo=memory_store
    ).execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)

    assert profile.jd_title == "Junior Data Engineer"
    assert profile.jd_text.startswith("Maintain daily Python loading jobs.")
    assert "hr@example.com" not in profile.jd_text
    assert len(profile.jd_text) == 4000


class FailingEmbedder:
    async def embed_texts(self, texts: list[str], auth_token: str = "") -> list[list[float]]:
        raise ExternalServiceError("AI service down")


class CapturingEmbedder(FakeEmbedder):
    def __init__(self) -> None:
        super().__init__(dimension=16)
        self.last_token = ""

    async def embed_texts(self, texts: list[str], auth_token: str = "") -> list[list[float]]:
        self.last_token = auth_token
        return await super().embed_texts(texts, auth_token=auth_token)


async def test_upload_cv_rolls_back_on_embed_failure(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    uc = UploadCvUseCase(
        cv_repo=memory_store,
        embedder=FailingEmbedder(),
        taxonomy=taxonomy,
    )
    with pytest.raises(ExternalServiceError):
        await uc.execute(
            auth=user_a_auth,
            file_format=CvFileFormat.TEXT,
            file_content=b"",
            raw_text="Experience\nBuilt Python microservices with PostgreSQL.",
            label="Main CV",
        )

    items, _, total = await ListCvsUseCase(memory_store).execute(
        auth=user_a_auth, page_size=10, page_token=None
    )
    assert total == 0
    assert items == []


async def test_full_profile_ownership_evidence_delete_and_purge(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
    user_b_auth: AuthContext,
    service_auth: AuthContext,
) -> None:
    embedder = CapturingEmbedder()
    upload_uc = UploadCvUseCase(cv_repo=memory_store, embedder=embedder, taxonomy=taxonomy)
    create_jd_uc = CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy)
    profile_uc = GetProfileUseCase(
        cv_repo=memory_store, jd_repo=memory_store, profile_repo=memory_store
    )
    evidence_uc = PushSessionEvidenceUseCase(
        cv_repo=memory_store, jd_repo=memory_store, evidence_repo=memory_store
    )
    delete_uc = DeleteCvUseCase(memory_store)
    purge_uc = PurgeUserUseCase(memory_store)

    cv = await upload_uc.execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text="Experience\nBuilt Python and PostgreSQL services deployed on Docker.",
        label="Backend CV",
    )
    assert embedder.call_count == 1
    assert embedder.last_token == user_a_auth.raw_token
    assert len(cv.passages) == 1
    assert len(cv.passages[0].embedding) == 16

    jd = await create_jd_uc.execute(
        auth=user_a_auth,
        title="Senior Backend Engineer",
        raw_text=(
            "Requirements:\n- 5+ years of experience with Python, PostgreSQL, Kubernetes\n"
            "Nice to Have:\n- Redis"
        ),
        target_level=SkillLevel.UNSPECIFIED,
    )
    assert jd.target_level == SkillLevel.SENIOR

    # Owner can fetch profile and gap is JD - CV
    profile = await profile_uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)
    assert "python" in profile.cv_skill_ids
    assert "postgresql" in profile.cv_skill_ids
    assert "kubernetes" in profile.gap_skill_ids
    assert "redis" in profile.gap_skill_ids
    assert "python" not in profile.gap_skill_ids
    assert len(profile.cv_passages) == 1

    # Ownership isolation: user B cannot access user A's CV/JD (indistinguishable from not found)
    with pytest.raises(NotFoundError, match=f"CV not found: {cv.cv_id}"):
        await profile_uc.execute(auth=user_b_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)

    # ADMIN is not a data-access role: it cannot read another user's profile
    admin_auth = AuthContext(user_id="adm", roles=frozenset({Role.ADMIN}), raw_token="t")
    with pytest.raises(NotFoundError, match=f"CV not found: {cv.cv_id}"):
        await profile_uc.execute(auth=admin_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)

    # SERVICE role (Interview-service) CAN fetch profile & push evidence
    svc_profile = await profile_uc.execute(auth=service_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)
    assert svc_profile.cv_id == cv.cv_id

    # PushSessionEvidence is idempotent by session_id (overwrites)
    ev1 = [
        NuggetEvidence(
            skill_id="redis",
            nugget_id="n-1",
            nugget_text="Redis TTL",
            importance=NuggetImportance.CORE,
            label=NuggetLabel.COVERED,
            quote="Used Redis with TTL for session caching.",
            card_id="c-1",
            chunk_ids=["ch-1"],
        ),
        NuggetEvidence(
            skill_id="kubernetes",
            nugget_id="n-2",
            nugget_text="K8s probes",
            importance=NuggetImportance.CORE,
            label=NuggetLabel.MISSING,
            quote="",
            card_id="c-2",
            chunk_ids=[],
        ),
    ]
    stored_1 = await evidence_uc.execute(
        auth=service_auth, session_id="sess-1", cv_id=cv.cv_id, jd_id=jd.jd_id, evidences=ev1
    )
    assert stored_1 == 2

    # Overwrite same session_id with 1 item
    stored_2 = await evidence_uc.execute(
        auth=service_auth, session_id="sess-1", cv_id=cv.cv_id, jd_id=jd.jd_id, evidences=[ev1[0]]
    )
    assert stored_2 == 1
    current_ev = await memory_store.list_evidence(
        cv_id=cv.cv_id, jd_id=jd.jd_id, session_id="sess-1"
    )
    assert len(current_ev) == 1

    # User B cannot delete User A's CV
    assert await delete_uc.execute(auth=user_b_auth, cv_id=cv.cv_id) is False
    # User A deletes own CV -> GetProfile returns NotFoundError
    assert await delete_uc.execute(auth=user_a_auth, cv_id=cv.cv_id) is True
    with pytest.raises(NotFoundError):
        await profile_uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)

    # Candidate cannot call PurgeUser
    with pytest.raises(PermissionDeniedError):
        await purge_uc.execute(auth=user_a_auth, user_id=user_a_auth.user_id)

    # SERVICE purges user A (1 JD left) and second purge is idempotent (all 0)
    res1 = await purge_uc.execute(auth=service_auth, user_id=user_a_auth.user_id)
    assert res1.deleted_jds == 1
    res2 = await purge_uc.execute(auth=service_auth, user_id=user_a_auth.user_id)
    assert res2.deleted_cvs == 0
    assert res2.deleted_jds == 0
    assert res2.deleted_evidences == 0


async def test_keyset_pagination_for_cvs_and_jds(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    embedder = FakeEmbedder(dimension=8)
    upload_uc = UploadCvUseCase(cv_repo=memory_store, embedder=embedder, taxonomy=taxonomy)
    list_cvs_uc = ListCvsUseCase(memory_store)
    create_jd_uc = CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy)
    list_jds_uc = ListJdsUseCase(memory_store)

    for i in range(5):
        await upload_uc.execute(
            auth=user_a_auth,
            file_format=CvFileFormat.TEXT,
            file_content=b"",
            raw_text=f"Experience\nWorked on Python service #{i}.",
            label=f"CV {i}",
        )
        await create_jd_uc.execute(
            auth=user_a_auth,
            title=f"JD {i}",
            raw_text="Requires Python and Docker.",
            target_level=SkillLevel.MID,
        )

    seen_cvs: list[str] = []
    token: str | None = None
    while True:
        page, next_token, total = await list_cvs_uc.execute(
            auth=user_a_auth, page_size=2, page_token=token
        )
        assert total == 5
        seen_cvs.extend(c.cv_id for c in page)
        if not next_token:
            break
        token = next_token
    assert len(seen_cvs) == 5
    assert len(set(seen_cvs)) == 5

    seen_jds: list[str] = []
    token = None
    while True:
        page_jds, next_token, total = await list_jds_uc.execute(
            auth=user_a_auth, page_size=2, page_token=token
        )
        assert total == 5
        seen_jds.extend(j.jd_id for j in page_jds)
        if not next_token:
            break
        token = next_token
    assert len(seen_jds) == 5
    assert len(set(seen_jds)) == 5


async def test_push_evidence_isolated_across_users_same_session_id(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
    user_b_auth: AuthContext,
    service_auth: AuthContext,
) -> None:
    embedder = FakeEmbedder(dimension=8)
    upload_uc = UploadCvUseCase(cv_repo=memory_store, embedder=embedder, taxonomy=taxonomy)
    create_jd_uc = CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy)
    evidence_uc = PushSessionEvidenceUseCase(
        cv_repo=memory_store, jd_repo=memory_store, evidence_repo=memory_store
    )

    cv_a = await upload_uc.execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text="Experience\nBuilt Python backend.",
        label="A CV",
    )
    jd_a = await create_jd_uc.execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Requires Python and Redis.",
        target_level=SkillLevel.MID,
    )
    cv_b = await upload_uc.execute(
        auth=user_b_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text="Experience\nBuilt Go backend.",
        label="B CV",
    )
    jd_b = await create_jd_uc.execute(
        auth=user_b_auth,
        title="Backend",
        raw_text="Requires Go and Redis.",
        target_level=SkillLevel.MID,
    )

    ev_a = NuggetEvidence(
        skill_id="redis",
        nugget_id="n-a",
        nugget_text="Redis A",
        importance=NuggetImportance.CORE,
        label=NuggetLabel.COVERED,
        quote="User A Redis quote.",
        card_id="c-a",
    )
    ev_b = NuggetEvidence(
        skill_id="redis",
        nugget_id="n-b",
        nugget_text="Redis B",
        importance=NuggetImportance.CORE,
        label=NuggetLabel.COVERED,
        quote="User B Redis quote.",
        card_id="c-b",
    )

    # A user JWT can never push evidence (would allow forged COVERED nuggets).
    with pytest.raises(PermissionDeniedError):
        await evidence_uc.execute(
            auth=user_a_auth,
            session_id="shared-sess-id",
            cv_id=cv_a.cv_id,
            jd_id=jd_a.jd_id,
            evidences=[ev_a],
        )
    # CV and JD must belong to the same user.
    with pytest.raises(PermissionDeniedError):
        await evidence_uc.execute(
            auth=service_auth,
            session_id="shared-sess-id",
            cv_id=cv_a.cv_id,
            jd_id=jd_b.jd_id,
            evidences=[ev_a],
        )

    await evidence_uc.execute(
        auth=service_auth,
        session_id="shared-sess-id",
        cv_id=cv_a.cv_id,
        jd_id=jd_a.jd_id,
        evidences=[ev_a],
    )
    await evidence_uc.execute(
        auth=service_auth,
        session_id="shared-sess-id",
        cv_id=cv_b.cv_id,
        jd_id=jd_b.jd_id,
        evidences=[ev_b],
    )

    # User B's push must NOT wipe User A's evidence
    a_rows = await memory_store.list_evidence(
        cv_id=cv_a.cv_id, jd_id=jd_a.jd_id, session_id="shared-sess-id"
    )
    b_rows = await memory_store.list_evidence(
        cv_id=cv_b.cv_id, jd_id=jd_b.jd_id, session_id="shared-sess-id"
    )
    assert len(a_rows) == 1 and a_rows[0].nugget_id == "n-a"
    assert len(b_rows) == 1 and b_rows[0].nugget_id == "n-b"


def test_decode_page_token_rejects_invalid_uuid() -> None:
    from datetime import UTC, datetime

    bad_token = encode_page_token(datetime.now(UTC), "not-a-valid-uuid")
    with pytest.raises(InvalidInputError, match="Invalid page_token"):
        decode_page_token(bad_token)


async def test_not_owned_cv_or_jd_matches_unknown_not_found(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
    user_b_auth: AuthContext,
) -> None:
    import grpc

    from cv_service.api.grpc.servicer import _map_domain_error
    from cv_service.application.suggest import SuggestImprovementsUseCase
    from cv_service.infrastructure.ai_client.fake import FakeKnowledgeClient
    from cv_service.infrastructure.bedrock.fake import FakeGuardClient, FakeLLMClient

    embedder = FakeEmbedder(dimension=8)
    upload_uc = UploadCvUseCase(cv_repo=memory_store, embedder=embedder, taxonomy=taxonomy)
    create_jd_uc = CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy)
    profile_uc = GetProfileUseCase(
        cv_repo=memory_store, jd_repo=memory_store, profile_repo=memory_store
    )
    suggest_uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=FakeLLMClient(),
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )

    cv_a = await upload_uc.execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text="Python developer with PostgreSQL experience.",
        label="a.txt",
    )
    jd_a = await create_jd_uc.execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Need Python and Redis.",
        target_level=SkillLevel.SENIOR,
    )
    cv_b = await upload_uc.execute(
        auth=user_b_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text="Go developer.",
        label="b.txt",
    )

    # GetProfile: not-owned CV vs unknown CV
    with pytest.raises(NotFoundError) as owned_cv_err:
        await profile_uc.execute(auth=user_b_auth, cv_id=cv_a.cv_id, jd_id=jd_a.jd_id)
    with pytest.raises(NotFoundError) as unknown_cv_err:
        await profile_uc.execute(auth=user_b_auth, cv_id="unknown-cv", jd_id=jd_a.jd_id)
    assert _map_domain_error(owned_cv_err.value) == grpc.StatusCode.NOT_FOUND
    assert _map_domain_error(unknown_cv_err.value) == grpc.StatusCode.NOT_FOUND
    assert str(owned_cv_err.value) == f"CV not found: {cv_a.cv_id}"
    assert str(unknown_cv_err.value) == "CV not found: unknown-cv"

    # GetProfile: own CV + not-owned JD vs unknown JD
    with pytest.raises(NotFoundError) as owned_jd_err:
        await profile_uc.execute(auth=user_b_auth, cv_id=cv_b.cv_id, jd_id=jd_a.jd_id)
    with pytest.raises(NotFoundError) as unknown_jd_err:
        await profile_uc.execute(auth=user_b_auth, cv_id=cv_b.cv_id, jd_id="unknown-jd")
    assert _map_domain_error(owned_jd_err.value) == grpc.StatusCode.NOT_FOUND
    assert _map_domain_error(unknown_jd_err.value) == grpc.StatusCode.NOT_FOUND
    assert str(owned_jd_err.value) == f"JD not found: {jd_a.jd_id}"
    assert str(unknown_jd_err.value) == "JD not found: unknown-jd"

    # SuggestImprovements: not-owned CV vs unknown CV
    with pytest.raises(NotFoundError) as sug_owned_cv_err:
        async for _ in suggest_uc.execute(auth=user_b_auth, cv_id=cv_a.cv_id, jd_id=jd_a.jd_id):
            pass
    with pytest.raises(NotFoundError) as sug_unknown_cv_err:
        async for _ in suggest_uc.execute(auth=user_b_auth, cv_id="unknown-cv", jd_id=jd_a.jd_id):
            pass
    assert _map_domain_error(sug_owned_cv_err.value) == grpc.StatusCode.NOT_FOUND
    assert _map_domain_error(sug_unknown_cv_err.value) == grpc.StatusCode.NOT_FOUND
    assert str(sug_owned_cv_err.value) == f"CV not found: {cv_a.cv_id}"
    assert str(sug_unknown_cv_err.value) == "CV not found: unknown-cv"

    # SuggestImprovements: own CV + not-owned JD vs unknown JD
    with pytest.raises(NotFoundError) as sug_owned_jd_err:
        async for _ in suggest_uc.execute(auth=user_b_auth, cv_id=cv_b.cv_id, jd_id=jd_a.jd_id):
            pass
    with pytest.raises(NotFoundError) as sug_unknown_jd_err:
        async for _ in suggest_uc.execute(auth=user_b_auth, cv_id=cv_b.cv_id, jd_id="unknown-jd"):
            pass
    assert _map_domain_error(sug_owned_jd_err.value) == grpc.StatusCode.NOT_FOUND
    assert _map_domain_error(sug_unknown_jd_err.value) == grpc.StatusCode.NOT_FOUND
    assert str(sug_owned_jd_err.value) == f"JD not found: {jd_a.jd_id}"
    assert str(sug_unknown_jd_err.value) == "JD not found: unknown-jd"

