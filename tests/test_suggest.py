"""Tests for Plan 003 SuggestImprovements (L4 Claude + Code Guard + G2 Jev + Study Materials)."""

from __future__ import annotations

from typing import Any

import pytest

from cv_service.application.code_guard import check_draft_code_guard, extract_numbers
from cv_service.application.cv_use_cases import UploadCvUseCase
from cv_service.application.jd_use_cases import CreateJdUseCase
from cv_service.application.profile_use_cases import PushSessionEvidenceUseCase
from cv_service.application.suggest import ListSuggestionsUseCase, SuggestImprovementsUseCase
from cv_service.domain.errors import (
    BudgetExceededError,
    CostCapExceededError,
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
    PaidExternalServiceError,
)
from cv_service.domain.models import (
    AuthContext,
    CvFileFormat,
    CvPassageType,
    LLMRewriteResult,
    NuggetEvidence,
    NuggetImportance,
    NuggetLabel,
    RewriteCandidateRequest,
    RewriteDraft,
    Role,
    RoleGuardItem,
    RoleGuardVerdict,
    SkillLevel,
    SuggestionGuardStatus,
    SuggestionKind,
    SuggestionStage,
)
from cv_service.infrastructure.ai_client.fake import FakeEmbedder, FakeKnowledgeClient
from cv_service.infrastructure.bedrock.client import BedrockLLMClient
from cv_service.infrastructure.bedrock.fake import FakeGuardClient, FakeLLMClient
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy


async def _seed_cv_jd_evidence(
    store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    auth: AuthContext,
) -> tuple[str, str]:
    cv = await UploadCvUseCase(
        cv_repo=store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=(
            "Jordan Taylor\n"
            "Email: jordan@example.com\n"
            "Phone: +1 415-555-0199\n"
            "Address: 123 Main Street, Boston\n"
            "Gender: Female\n"
            "Age: 29\n\n"
            "Experience\n"
            "Backend Engineer - Acme (2022 - Present)\n"
            "- Built Python APIs backed by PostgreSQL reducing latency by 25%.\n"
        ),
        label="My CV",
    )
    jd = await CreateJdUseCase(jd_repo=store, taxonomy=taxonomy).execute(
        auth=auth,
        title="Backend Engineer",
        raw_text="Requirements: Python, Redis, Kubernetes.",
        target_level=SkillLevel.MID,
    )
    # Python=Group 1 (in CV), Redis=Group 2 (covered in interview), Kubernetes=Group 3 (missing)
    await PushSessionEvidenceUseCase(cv_repo=store, jd_repo=store, evidence_repo=store).execute(
        auth=AuthContext(user_id="interview-svc", roles=frozenset({Role.SERVICE})),
        session_id="sess-suggest-1",
        cv_id=cv.cv_id,
        jd_id=jd.jd_id,
        evidences=[
            NuggetEvidence(
                skill_id="redis",
                nugget_id="n-redis",
                nugget_text="Redis TTL",
                importance=NuggetImportance.CORE,
                label=NuggetLabel.COVERED,
                quote="Used Redis for hot endpoints; contact jordan@example.com.",
                card_id="card-1",
                chunk_ids=["ch-1"],
            )
        ],
    )
    return cv.cv_id, jd.jd_id


async def test_suggest_happy_path_1_l4_1_g2_and_zero_pii(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    llm = FakeLLMClient()
    guard = FakeGuardClient()
    knowledge = FakeKnowledgeClient()

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=llm,
        guard_client=guard,
        knowledge_client=knowledge,
        taxonomy=taxonomy,
    )
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]

    # Strictly 1 L4 + 1 G2 call
    assert llm.call_count == 1
    assert guard.call_count == 1

    # Stream stages: GAP_ANALYSIS -> SUGGESTION* -> COMPLETED
    assert events[0].stage == SuggestionStage.GAP_ANALYSIS
    assert events[-1].stage == SuggestionStage.COMPLETED
    assert events[-1].is_final is True

    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    by_skill = {s.skill_id: s for s in suggestions if s is not None}

    assert by_skill["python"].kind == SuggestionKind.REWRITE
    assert by_skill["python"].guard_status == SuggestionGuardStatus.PASSED

    assert by_skill["redis"].kind == SuggestionKind.ADD_FROM_EVIDENCE
    assert by_skill["redis"].guard_status == SuggestionGuardStatus.PASSED

    assert by_skill["kubernetes"].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert len(by_skill["kubernetes"].study_materials) > 0

    # Zero PII sent to L4 or G2
    llm_blob = " ".join(
        f"{it.original_text} {' '.join(it.evidence_quotes)}" for it in llm.last_items
    )
    guard_blob = " ".join(
        f"{it.original_text} {it.suggested_text} {' '.join(it.evidence_quotes)}"
        for it in guard.last_items
    )
    for pii in ("Jordan Taylor", "jordan@example.com", "415-555-0199", "123 Main Street", "Female"):
        assert pii not in llm_blob
        assert pii not in guard_blob


async def test_suggest_code_guard_downgrades_all_skips_g2(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class HallucinatingLLM:
        def __init__(self) -> None:
            self.call_count = 0

        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            self.call_count += 1
            drafts: list[RewriteDraft] = []
            for item in items:
                if item.skill_id == "python":
                    # Hallucinates Kubernetes (not in CV U covered)
                    drafts.append(
                        RewriteDraft(
                            skill_id=item.skill_id,
                            kind=item.kind,
                            section=item.section,
                            original_text=item.original_text,
                            suggested_text=(
                                "Built Python and Kubernetes clusters reducing latency by 25%."
                            ),
                            rationale="Added k8s",
                            evidence_quotes=item.evidence_quotes,
                        )
                    )
                else:
                    # Fabricates 90% metric not in original/evidence
                    drafts.append(
                        RewriteDraft(
                            skill_id=item.skill_id,
                            kind=item.kind,
                            section=item.section,
                            original_text=item.original_text,
                            suggested_text="Used Redis improving throughput by 90%.",
                            rationale="Added metric",
                            evidence_quotes=item.evidence_quotes,
                        )
                    )
            return LLMRewriteResult(drafts=drafts)

    llm = HallucinatingLLM()
    guard = FakeGuardClient()
    knowledge = FakeKnowledgeClient()

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=llm,
        guard_client=guard,
        knowledge_client=knowledge,
        taxonomy=taxonomy,
    )
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]

    assert llm.call_count == 1
    # 0 survivors after code guard -> G2 MUST be skipped!
    assert guard.call_count == 0

    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    by_skill = {s.skill_id: s for s in suggestions if s is not None}

    assert by_skill["python"].guard_status == SuggestionGuardStatus.DOWNGRADED_HALLUCINATION
    assert by_skill["python"].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert len(by_skill["python"].study_materials) > 0
    assert "DOWNGRADED_" not in by_skill["python"].rationale
    assert "skills not in your CV" in by_skill["python"].rationale
    assert "python" in by_skill["python"].rationale

    assert by_skill["redis"].guard_status == SuggestionGuardStatus.DOWNGRADED_METRICS
    assert by_skill["redis"].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert len(by_skill["redis"].study_materials) > 0
    assert "DOWNGRADED_" not in by_skill["redis"].rationale
    assert "numbers not in your CV" in by_skill["redis"].rationale
    assert "redis" in by_skill["redis"].rationale


async def test_suggest_g2_downgrades_role_claim(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class ExaggeratingRoleLLM:
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            drafts = [
                RewriteDraft(
                    skill_id=item.skill_id,
                    kind=item.kind,
                    section=item.section,
                    original_text=item.original_text,
                    suggested_text=(
                        "Led and owned the migration of Python services reducing latency by 25%."
                        if item.skill_id == "python"
                        else f"Applied {item.skill_id} in backend endpoints."
                    ),
                    rationale="Rewritten",
                    evidence_quotes=item.evidence_quotes,
                )
                for item in items
            ]
            return LLMRewriteResult(drafts=drafts)

    guard = FakeGuardClient()
    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=ExaggeratingRoleLLM(),
        guard_client=guard,
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]

    assert guard.call_count == 1
    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    by_skill = {s.skill_id: s for s in suggestions if s is not None}

    assert by_skill["python"].guard_status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    assert by_skill["python"].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert len(by_skill["python"].study_materials) > 0
    assert "DOWNGRADED_" not in by_skill["python"].rationale
    assert "could not confirm this rewrite against your CV" in by_skill["python"].rationale
    assert "python" in by_skill["python"].rationale
    assert by_skill["redis"].guard_status == SuggestionGuardStatus.PASSED


async def test_suggest_jev_failure_downgrades_all_survivors_and_completes(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class FailingGuard:
        async def check_role_claims(self, items: list[RoleGuardItem]) -> list[RoleGuardVerdict]:
            raise ExternalServiceError("Jev API unavailable")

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
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]
    assert events[-1].stage == SuggestionStage.COMPLETED
    sugs = [e.suggestion for e in events if e.suggestion is not None]
    assert sugs
    assert not any(
        s.guard_status == SuggestionGuardStatus.PASSED
        and s.kind != SuggestionKind.STUDY_RECOMMENDATION
        for s in sugs
    )
    assert any(s.guard_status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM for s in sugs)
    assert len(memory_store._suggestions) == len(sugs)


async def test_suggest_failure_persists_nothing(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class FailingLLM:
        async def generate_rewrites(self, items: object, **kwargs: object) -> LLMRewriteResult:
            raise ExternalServiceError("Bedrock unavailable")

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=FailingLLM(),  # type: ignore[arg-type]
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    with pytest.raises(ExternalServiceError, match="Bedrock"):
        async for _ in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        ):
            pass

    assert memory_store._suggestions == []


async def test_bedrock_client_cost_cap_preflight_and_post_call_keeps_result(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class MockBotoClient:
        def converse(self, **kwargs: object) -> dict[str, object]:
            return {
                "usage": {"inputTokens": 50000, "outputTokens": 10000},
                "output": {"message": {"content": []}},
            }

    item = RewriteCandidateRequest(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        passage_id="p-1",
        original_text="Built Python services.",
    )
    client = BedrockLLMClient(
        region_name="ap-southeast-1",
        model_id="anthropic.claude-haiku-5-5",
        max_cost_usd=0.05,
        input_price_per_1k_usd=0.003,
        output_price_per_1k_usd=0.015,
        boto_client=MockBotoClient(),
    )
    # Exceeding the cap AFTER the call must not discard the (already paid) result.
    with caplog.at_level("WARNING"):
        result = await client.generate_rewrites(
            items=[item], target_level="MID", allowed_skill_ids=["python"]
        )
    assert result.estimated_cost_usd > 0.05
    assert any("cost_cap_exceeded_after_call" in r.getMessage() for r in caplog.records)

    # Pre-flight (estimated input cost alone above cap) still rejects before calling.
    tiny = BedrockLLMClient(
        region_name="ap-southeast-1",
        model_id="m",
        max_cost_usd=0.0,
        boto_client=MockBotoClient(),
    )
    with pytest.raises(CostCapExceededError):
        await tiny.generate_rewrites(items=[item], target_level="MID", allowed_skill_ids=["python"])


async def test_suggest_ignores_untrusted_llm_original_text_and_quotes(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    """LLM echoing fabricated metrics/roles into original_text must NOT bypass Stage 3 or 4."""
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class SmugglingLLM:
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            drafts: list[RewriteDraft] = []
            for item in items:
                if item.skill_id == "python":
                    # Attempts to smuggle fabricated "50GB" and "99%" via forged original_text
                    drafts.append(
                        RewriteDraft(
                            skill_id=item.skill_id,
                            kind=item.kind,
                            section=item.section,
                            original_text="Processed 50GB datasets at 99% accuracy with Python.",
                            suggested_text="Processed 50GB datasets at 99% accuracy with Python.",
                            rationale="Smuggled metrics",
                            evidence_quotes=["Processed 50GB at 99%"],
                        )
                    )
                else:
                    # Attempts to smuggle "led" role claim via forged evidence_quotes
                    drafts.append(
                        RewriteDraft(
                            skill_id=item.skill_id,
                            kind=item.kind,
                            section=item.section,
                            original_text="Led Redis deployment.",
                            suggested_text="Led Redis adoption for hot endpoints.",
                            rationale="Smuggled role",
                            evidence_quotes=["Led Redis rollout."],
                        )
                    )
            return LLMRewriteResult(drafts=drafts)

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=SmugglingLLM(),
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]
    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    by_skill = {s.skill_id: s for s in suggestions if s is not None}

    assert by_skill["python"].guard_status == SuggestionGuardStatus.DOWNGRADED_METRICS
    assert by_skill["python"].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert by_skill["redis"].guard_status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    assert by_skill["redis"].kind == SuggestionKind.STUDY_RECOMMENDATION


def test_code_guard_catches_technical_unit_metrics(taxonomy: SkillTaxonomy) -> None:
    nums = extract_numbers("Handled 50GB data at 100rps and 200qps in 5min with 500us p99 on v2.")
    assert {"50gb", "100rps", "200qps", "5min", "500us"} <= nums
    assert "2" not in nums  # 'v2' identifier is not a standalone metric

    draft = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Built Python ETL pipeline.",
        suggested_text="Built Python ETL pipeline handling 50GB per 5min at 100rps.",
        rationale="Added units",
        evidence_quotes=[],
    )
    status = check_draft_code_guard(draft, allowed_skill_ids={"python"}, taxonomy=taxonomy)
    assert status == SuggestionGuardStatus.DOWNGRADED_METRICS


async def test_suggest_drops_unrequested_and_duplicate_drafts(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    """Regression: a draft for a JD-missing skill (e.g. a paraphrase the taxonomy alias check
    cannot see) used to be kept with original_text="" and could end as PASSED."""
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class RogueLLM:
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            drafts = [
                RewriteDraft(
                    skill_id="kubernetes",  # JD-missing skill, never requested
                    kind=SuggestionKind.REWRITE,
                    section=CvPassageType.EXPERIENCE,
                    original_text="",
                    suggested_text="Operated container orchestration clusters in production.",
                    rationale="Paraphrase of a missing skill",
                )
            ]
            for item in items:
                for _ in range(2):  # duplicate draft for a requested key
                    drafts.append(
                        RewriteDraft(
                            skill_id=item.skill_id,
                            kind=item.kind,
                            section=item.section,
                            original_text=item.original_text,
                            suggested_text=f"Clarified {item.skill_id} work.",
                            rationale="ok",
                        )
                    )
            return LLMRewriteResult(drafts=drafts)

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=RogueLLM(),
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]
    sugs = [e.suggestion for e in events if e.suggestion is not None]
    k8s = [s for s in sugs if s.skill_id == "kubernetes"]
    assert len(k8s) == 1
    assert k8s[0].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert k8s[0].suggested_text == ""
    non_study = [s for s in sugs if s.kind != SuggestionKind.STUDY_RECOMMENDATION]
    assert len(non_study) == len({(s.skill_id, s.kind) for s in non_study})


async def test_suggest_daily_caps_raise_budget_exceeded_and_record_usage(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    llm = FakeLLMClient()

    def build(budget: float, limit: int) -> SuggestImprovementsUseCase:
        return SuggestImprovementsUseCase(
            cv_repo=memory_store,
            jd_repo=memory_store,
            evidence_repo=memory_store,
            suggestion_repo=memory_store,
            llm_client=llm,
            guard_client=FakeGuardClient(),
            knowledge_client=FakeKnowledgeClient(),
            taxonomy=taxonomy,
            usage_repo=memory_store,
            daily_budget_usd=budget,
            daily_limit_per_user=limit,
        )

    async def run(uc: SuggestImprovementsUseCase) -> None:
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id):
            pass

    uc = build(budget=100.0, limit=2)
    await run(uc)
    await run(uc)
    assert llm.call_count == 2
    with pytest.raises(BudgetExceededError):  # per-user limit
        await run(uc)
    assert llm.call_count == 2  # no L4 call once capped

    with pytest.raises(BudgetExceededError):  # env-level daily budget (spent > 0.0001)
        await run(build(budget=0.0001, limit=100))
    assert llm.call_count == 2


async def test_suggest_one_rewrite_request_per_passage(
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
        raw_text="Experience\nBackend Engineer - Acme (2022 - Present)\n"
        "- Built Python services on PostgreSQL with Redis caching.\n",
        label="CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Requirements: Python, PostgreSQL, Redis.",
        target_level=SkillLevel.MID,
    )
    llm = FakeLLMClient()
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
    async for _ in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id):
        pass
    assert len(llm.last_items) == 1
    assert len(llm.last_items[0].also_skill_ids) == 2


class _SlowLLM(FakeLLMClient):
    async def generate_rewrites(self, *args: object, **kwargs: object) -> LLMRewriteResult:
        import asyncio

        await asyncio.sleep(0.02)
        return await super().generate_rewrites(*args, **kwargs)  # type: ignore[arg-type]


def _usage_uc(
    store: InMemoryStore, taxonomy: SkillTaxonomy, llm: object, **kw: object
) -> SuggestImprovementsUseCase:
    return SuggestImprovementsUseCase(
        cv_repo=store,
        jd_repo=store,
        evidence_repo=store,
        suggestion_repo=store,
        llm_client=llm,  # type: ignore[arg-type]
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
        usage_repo=store,
        **kw,  # type: ignore[arg-type]
    )


async def test_concurrent_requests_cannot_exceed_user_limit(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    import asyncio

    cv_id, _ = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    jd_ids = [
        (
            await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
                auth=user_a_auth,
                title=f"Backend Engineer {i}",
                raw_text="Requirements: Python, Redis, Kubernetes.",
                target_level=SkillLevel.MID,
            )
        ).jd_id
        for i in range(10)
    ]

    llm = _SlowLLM()
    uc = _usage_uc(memory_store, taxonomy, llm, daily_limit_per_user=3)

    async def run(target_jd_id: str) -> None:
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=target_jd_id):
            pass

    results = await asyncio.gather(*[run(jid) for jid in jd_ids], return_exceptions=True)
    assert sum(1 for r in results if r is None) == 3
    assert sum(1 for r in results if isinstance(r, BudgetExceededError)) == 7
    assert llm.call_count == 3


async def test_concurrent_requests_cannot_exceed_daily_budget(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    import asyncio

    cv_id, _ = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    jd_ids = [
        (
            await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
                auth=user_a_auth,
                title=f"Backend Engineer {i}",
                raw_text="Requirements: Python, Redis, Kubernetes.",
                target_level=SkillLevel.MID,
            )
        ).jd_id
        for i in range(6)
    ]
    llm = _SlowLLM()
    # reserve 0.4 per call, budget 1.0 -> only 2 reservations fit at once
    uc = _usage_uc(memory_store, taxonomy, llm, daily_budget_usd=1.0, reserve_cost_usd=0.4)

    async def run(target_jd_id: str) -> None:
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=target_jd_id):
            pass

    results = await asyncio.gather(*[run(jid) for jid in jd_ids], return_exceptions=True)
    assert sum(1 for r in results if r is None) == 2


async def test_billed_parse_failure_records_cost_and_preflight_reject_is_released(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    from datetime import UTC, datetime

    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class ParseFailLLM:
        async def generate_rewrites(self, *a: object, **k: object) -> LLMRewriteResult:
            raise PaidExternalServiceError(
                "unparseable", cost_usd=0.07, input_tokens=100, output_tokens=50
            )

    uc = _usage_uc(memory_store, taxonomy, ParseFailLLM(), daily_limit_per_user=5)
    with pytest.raises(PaidExternalServiceError):
        async for _ in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id):
            pass
    day = datetime.now(UTC).date()
    usage = await memory_store.get_daily_usage(day=day, user_id=user_a_auth.user_id)
    assert usage.total_cost_usd == pytest.approx(0.07)
    assert usage.user_requests == 1

    class PreflightRejectLLM:
        async def generate_rewrites(self, *a: object, **k: object) -> LLMRewriteResult:
            raise CostCapExceededError("too big")

    uc2 = _usage_uc(memory_store, taxonomy, PreflightRejectLLM(), daily_limit_per_user=5)
    with pytest.raises(CostCapExceededError):
        async for _ in uc2.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id):
            pass
    usage2 = await memory_store.get_daily_usage(day=day, user_id=user_a_auth.user_id)
    assert usage2.user_requests == 1  # no Bedrock call -> not counted


async def test_ledger_error_does_not_mask_paid_result(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    async def broken_finalize(*a: object, **k: object) -> None:
        raise RuntimeError("db down")

    memory_store.finalize = broken_finalize  # type: ignore[method-assign]
    uc = _usage_uc(memory_store, taxonomy, FakeLLMClient())
    events = [e async for e in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id)]
    assert events[-1].stage == SuggestionStage.COMPLETED


async def test_g2_guardrail_cost_is_recorded_in_llm_usage(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    from datetime import UTC, datetime

    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    uc = _usage_uc(memory_store, taxonomy, FakeLLMClient(), daily_limit_per_user=5)
    events = [e async for e in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id)]
    assert events[-1].stage == SuggestionStage.COMPLETED

    day = datetime.now(UTC).date()
    usage = await memory_store.get_daily_usage(day=day, user_id=user_a_auth.user_id)
    # 1 request in llm_usage (not double-counted), cost = L4 (0.001 * items) + G2 (> 0)
    assert usage.user_requests == 1
    assert usage.total_cost_usd > 0.001


async def test_bedrock_unparseable_response_raises_paid_error_with_cost() -> None:
    class BadBoto:
        def converse(self, **kwargs: object) -> dict[str, object]:
            return {
                "usage": {"inputTokens": 1000, "outputTokens": 1000},
                "output": {
                    "message": {
                        "content": [
                            {"toolUse": {"name": "emit_cv_rewrites", "input": {"rewrites": [42]}}}
                        ]
                    }
                },
            }

    client = BedrockLLMClient(region_name="r", model_id="m", boto_client=BadBoto())
    with pytest.raises(PaidExternalServiceError) as ei:
        await client.generate_rewrites(
            items=[
                RewriteCandidateRequest(
                    skill_id="python",
                    kind=SuggestionKind.REWRITE,
                    section=CvPassageType.EXPERIENCE,
                    passage_id="p",
                    original_text="x",
                )
            ],
            target_level="MID",
            allowed_skill_ids=["python"],
        )
    assert ei.value.cost_usd > 0
    assert ei.value.input_tokens == 1000


async def test_suggest_merges_skills_sharing_one_passage_in_request(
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
        raw_text="Experience\nBackend Engineer - Acme (2022 - Present)\n"
        "- Built Python services on PostgreSQL with Redis caching.\n",
        label="CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Requirements: Python, PostgreSQL, Redis.",
        target_level=SkillLevel.MID,
    )
    llm = FakeLLMClient()
    uc = _usage_uc(memory_store, taxonomy, llm)
    events = [e async for e in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)]
    assert len(llm.last_items) == 1
    req = llm.last_items[0]
    jd_skills = [s.skill_id for s in jd.extracted_skills]
    assert req.skill_id == jd_skills[0]
    assert sorted(req.also_skill_ids) == sorted(jd_skills[1:])
    rewrites = [
        e.suggestion
        for e in events
        if e.suggestion is not None and e.suggestion.kind == SuggestionKind.REWRITE
    ]
    assert len(rewrites) <= 1


async def test_bedrock_request_is_valid_for_claude_haiku_5_5() -> None:
    captured: dict[str, Any] = {}

    class CapturingBotoClient:
        def converse(self, **kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {
                "usage": {"inputTokens": 10, "outputTokens": 5},
                "output": {"message": {"content": []}},
            }

    client = BedrockLLMClient(
        region_name="ap-southeast-1",
        model_id="anthropic.claude-haiku-5-5",
        boto_client=CapturingBotoClient(),
    )
    item = RewriteCandidateRequest(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        passage_id="p-1",
        original_text="Built Python services.",
    )
    await client.generate_rewrites(items=[item], target_level="MID", allowed_skill_ids=["python"])

    assert captured["modelId"] == "anthropic.claude-haiku-5-5"
    # Haiku 5.5 returns 400 for non-default sampling params.
    assert "temperature" not in captured["inferenceConfig"]
    # Forced tool use requires thinking to be off.
    assert captured["toolConfig"]["toolChoice"] == {"tool": {"name": "emit_cv_rewrites"}}
    assert captured["additionalModelRequestFields"] == {"thinking": {"type": "disabled"}}


def test_code_guard_language_preservation_vietnamese_and_english(
    taxonomy: SkillTaxonomy,
) -> None:
    # Vietnamese CV rewritten in English -> withheld
    vn_to_en = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Phát triển dịch vụ API bằng Python và PostgreSQL, giảm 20% độ trễ.",
        suggested_text="Built API services with Python and PostgreSQL, reducing latency by 20%.",
        rationale="Clarified wording.",
    )
    assert (
        check_draft_code_guard(
            vn_to_en, allowed_skill_ids={"python", "postgresql"}, taxonomy=taxonomy
        )
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    # Vietnamese CV full of English tech terms rewritten in Vietnamese -> allowed
    vn_with_tech = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Xây dựng REST API với Python, FastAPI, PostgreSQL và Docker cho hệ thống.",
        suggested_text=(
            "Phát triển REST API bằng Python, FastAPI, PostgreSQL và Docker cho hệ thống."
        ),
        rationale="Improved verb choice.",
    )
    assert (
        check_draft_code_guard(
            vn_with_tech,
            allowed_skill_ids={"python", "fastapi", "postgresql", "docker", "http-rest"},
            taxonomy=taxonomy,
        )
        is None
    )

    # English CV with Vietnamese names rewritten in English -> allowed
    en_with_vn_names = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Built Python services at Công Ty Minh Phát with Nguyễn Hải for 500 users.",
        suggested_text=(
            "Developed Python services at Công Ty Minh Phát with Nguyễn Hải for 500 users."
        ),
        rationale="Tightened wording.",
    )
    assert (
        check_draft_code_guard(en_with_vn_names, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        is None
    )


def test_code_guard_preserves_proper_names_quoted_titles_and_hedges(
    taxonomy: SkillTaxonomy,
) -> None:
    # Dropped proper name -> withheld
    dropped_name = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Built Python ETL pipelines at Helios Labs for analytics.",
        suggested_text="Built Python ETL pipelines for analytics.",
        rationale="Shortened sentence.",
    )
    assert (
        check_draft_code_guard(dropped_name, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    # Altered quoted title -> withheld
    altered_title = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.PROJECT,
        original_text='Authored "Distributed Storage Engine" using Python.',
        suggested_text='Authored "Distributed Storage Systems" using Python.',
        rationale="Rephrased title.",
    )
    assert (
        check_draft_code_guard(altered_title, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    # Strengthened involvement ("involved in" -> "developed") -> withheld
    strengthened = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Involved in building a basic Python service not yet launched.",
        suggested_text="Developed a Python service.",
        rationale="Stronger verb.",
    )
    assert (
        check_draft_code_guard(strengthened, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    # Reasonable equivalents (involved in -> assisted, basic -> simple, not yet -> unreleased)
    preserved = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Involved in building a basic Python service not yet launched.",
        suggested_text="Assisted in building a simple, unreleased Python service.",
        rationale="Cleaner phrasing.",
    )
    assert (
        check_draft_code_guard(preserved, allowed_skill_ids={"python"}, taxonomy=taxonomy) is None
    )

    # Vietnamese involvement hedge: "tham gia" dropped -> withheld; "hỗ trợ" -> allowed
    vn_strengthened = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Tham gia xây dựng công cụ Python cơ bản cho nhóm.",
        suggested_text="Xây dựng công cụ Python cho nhóm.",
        rationale="Shorter.",
    )
    assert (
        check_draft_code_guard(vn_strengthened, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    vn_preserved = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Tham gia xây dựng công cụ Python cơ bản cho nhóm.",
        suggested_text="Hỗ trợ phát triển công cụ Python đơn giản cho nhóm.",
        rationale="Improved wording.",
    )
    assert (
        check_draft_code_guard(vn_preserved, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        is None
    )


async def test_suggest_drops_identical_rewrite_and_skips_non_rewritable_passages(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    from cv_service.application.suggest import _is_rewritable_passage

    assert not _is_rewritable_passage("Senior Backend Engineer")
    assert not _is_rewritable_passage("[REDACTED_EMAIL] | [REDACTED_PHONE] | [REDACTED_URL]")
    assert not _is_rewritable_passage(
        "A. Smith, B. Jones et al., Proceedings of IEEE Conference on Systems, Vol. 4, pp. 12-20."
    )
    assert _is_rewritable_passage(
        "Backend Engineer - Acme Corp (2022 - Present)\n- Built Python APIs backed by PostgreSQL."
    )

    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)

    class _IdenticalLLM:
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            drafts = []
            for it in items:
                if it.kind == SuggestionKind.REWRITE:
                    # Only dash style and bullet whitespace differ
                    sugg = it.original_text.replace("-", "–")
                    drafts.append(
                        RewriteDraft(
                            skill_id=it.skill_id,
                            kind=it.kind,
                            section=it.section,
                            original_text=it.original_text,
                            suggested_text=f"  {sugg}  ",
                            rationale="No rewrite is needed.",
                        )
                    )
            return LLMRewriteResult(drafts=drafts)

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=_IdenticalLLM(),
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    events = [
        e
        async for e in uc.execute(
            auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
        )
    ]
    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    # Identical rewrite for python was dropped completely
    assert all(s.skill_id != "python" for s in suggestions if s is not None)


async def test_suggest_redacts_legacy_stored_name_and_logs_guard_status_counts(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from dataclasses import replace

    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    # Simulate a legacy CV stored before the redaction fix where candidate name leaked into passage
    stored_cv = await memory_store.get_cv(cv_id)
    assert stored_cv is not None
    leaked_passages = [
        replace(p, text=f"{p.text}\nContact Jordan Taylor for details.") for p in stored_cv.passages
    ]
    await memory_store.save_cv(replace(stored_cv, passages=leaked_passages))

    llm = FakeLLMClient()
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
    with caplog.at_level("INFO"):
        events = [
            e
            async for e in uc.execute(
                auth=user_a_auth, cv_id=cv_id, jd_id=jd_id, session_id="sess-suggest-1"
            )
        ]

    # Legacy leaked name must be redacted before reaching LLM and in returned suggestions
    for item in llm.last_items:
        assert "Jordan Taylor" not in item.original_text
    for ev in events:
        if ev.suggestion is not None:
            assert "Jordan Taylor" not in ev.suggestion.original_text

    persisted_logs = [r for r in caplog.records if r.message == "suggest_improvements_persisted"]
    assert len(persisted_logs) == 1
    counts = getattr(persisted_logs[0], "guard_status_counts", None)
    assert isinstance(counts, dict)
    assert counts.get("PASSED", 0) >= 1


def test_m5_code_guard_allows_equivalent_values_aliases_and_verbs(
    taxonomy: SkillTaxonomy,
) -> None:
    good_pairs = [
        ("Cut response time from 800ms to 150ms.", "Reduced response time from 800 ms to 150 ms."),
        ("Handled 15k requests daily.", "Handled 15,000 requests daily."),
        ("Coordinated four engineers.", "Coordinated 4 engineers."),
        ("Raised coverage by 25 percent.", "Improved coverage by 25%."),
        (
            "Maintained CI/CD pipelines with Docker.",
            "Maintained continuous integration and delivery pipelines with Docker.",
        ),
        ("Wrote JS scripts for ETL.", "Wrote JavaScript scripts for ETL."),
        ("Collaborated with QA on releases.", "Partnered with QA on releases."),
        ("Participated in design reviews.", "Took part in design reviews."),
        ("Currently learning Rust for CLI tools.", "Learning Rust for CLI tools."),
    ]
    for orig, sugg in good_pairs:
        draft = RewriteDraft(
            skill_id="python",
            kind=SuggestionKind.REWRITE,
            section=CvPassageType.EXPERIENCE,
            original_text=orig,
            suggested_text=sugg,
            rationale="Clearer phrasing.",
        )
        status = check_draft_code_guard(
            draft, allowed_skill_ids=set(taxonomy.extract_skill_ids(orig)), taxonomy=taxonomy
        )
        assert status is None, f"False alarm ({status}) on: {orig!r} -> {sugg!r}"


def test_s8_code_guard_blocks_inflation_reversals_and_unverified_tech(
    taxonomy: SkillTaxonomy,
) -> None:
    bad_pairs = [
        # (a) Role elevation even when original weak verb remains
        ("Helped build the billing service.", "Led the billing service and helped deploy it."),
        ("Thực tập sinh kiểm thử phần mềm.", "Trưởng nhóm kiểm thử phần mềm."),
        # (b) Scale/result in words
        ("Built a web portal.", "Built a web portal serving thousands of users."),
        ("Optimized queries.", "Doubled query throughput."),
        # (c) Direction / negation / swapped numbers
        ("Reduced memory usage by 20%.", "Increased memory usage by 20%."),
        ("Did not work on mobile apps.", "Worked on mobile apps."),
        ("Reduced latency from 200ms to 80ms.", "Reduced latency from 80ms to 200ms."),
        # (d) Unverified status/qualifier claims
        ("Learning Go for side projects.", "Experienced in Go for production systems."),
        ("Attended a cloud workshop.", "Certified cloud expert."),
        # (e) Unverified tech proper name outside taxonomy
        ("Built a Python API.", "Built a Python API using MongoDB and Helm."),
    ]
    for orig, sugg in bad_pairs:
        draft = RewriteDraft(
            skill_id="python",
            kind=SuggestionKind.REWRITE,
            section=CvPassageType.EXPERIENCE,
            original_text=orig,
            suggested_text=sugg,
            rationale="Improved bullet.",
        )
        status = check_draft_code_guard(
            draft, allowed_skill_ids=set(taxonomy.extract_skill_ids(orig)), taxonomy=taxonomy
        )
        assert status is not None, f"Missed bad rewrite: {orig!r} -> {sugg!r}"


async def test_list_suggestions_returns_latest_run_only_to_its_owner(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
) -> None:
    cv_id, jd_id = await _seed_cv_jd_evidence(memory_store, taxonomy, user_a_auth)
    listing = ListSuggestionsUseCase(
        cv_repo=memory_store, jd_repo=memory_store, suggestion_repo=memory_store
    )
    assert await listing.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id) == []

    llm = FakeLLMClient()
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
    runs = []
    for _ in range(2):
        events = [e async for e in uc.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id)]
        runs.append([e.suggestion for e in events if e.suggestion is not None])
    calls = llm.call_count

    assert runs[1]
    assert await listing.execute(auth=user_a_auth, cv_id=cv_id, jd_id=jd_id) == runs[1]
    assert llm.call_count == calls

    stranger = AuthContext(user_id="someone-else", roles=frozenset({Role.CANDIDATE}))
    with pytest.raises(NotFoundError):
        await listing.execute(auth=stranger, cv_id=cv_id, jd_id=jd_id)
    with pytest.raises(InvalidInputError):
        await listing.execute(auth=user_a_auth, cv_id=" ", jd_id=jd_id)
