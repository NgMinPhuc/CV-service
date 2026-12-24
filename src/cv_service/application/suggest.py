"""SuggestImprovements 5-stage streaming pipeline (L4 Claude + Code Guard + G2 Guardrail)."""

from __future__ import annotations

import logging
import math
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime

from cv_service.application.code_guard import check_draft_code_guard_with_reason
from cv_service.domain.errors import (
    CostCapExceededError,
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
    PaidExternalServiceError,
    PreconditionFailedError,
)
from cv_service.domain.models import (
    AuthContext,
    ChunkRef,
    CvPassage,
    CvPassageType,
    CvRecord,
    CvSuggestion,
    JdRecord,
    LLMRewriteResult,
    NuggetLabel,
    RewriteCandidateRequest,
    RewriteDraft,
    RoleGuardItem,
    SuggestionGuardStatus,
    SuggestionKind,
    SuggestionStage,
    SuggestionStreamEvent,
)
from cv_service.domain.ports import (
    CvRepository,
    EvidenceRepository,
    GuardClient,
    JdRepository,
    KnowledgeClient,
    LLMClient,
    SuggestionRepository,
    UsageRepository,
)
from cv_service.infrastructure.parsing.redact import detect_header_name, redact_pii
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

logger = logging.getLogger(__name__)

# AWS Bedrock Guardrails pricing: $0.15 per 1,000 text units (1 text unit = up to 1,000 chars).
_G2_PRICE_PER_1K_TEXT_UNITS_USD = 0.15


def _estimate_g2_cost_usd(items: list[RoleGuardItem]) -> float:
    total_units = 0
    for item in items:
        chars = (
            len(item.original_text)
            + sum(len(q) for q in item.evidence_quotes)
            + len(item.suggested_text)
        )
        total_units += max(1, math.ceil(chars / 1000))
    return (total_units / 1000.0) * _G2_PRICE_PER_1K_TEXT_UNITS_USD


async def _load_owned_cv_and_jd(
    cv_repo: CvRepository,
    jd_repo: JdRepository,
    *,
    auth: AuthContext,
    cv_id: str,
    jd_id: str,
) -> tuple[CvRecord, JdRecord]:
    if not cv_id.strip() or not jd_id.strip():
        raise InvalidInputError("cv_id and jd_id are required")

    cv = await cv_repo.get_cv(cv_id.strip())
    if cv is None or (not auth.is_service and cv.user_id != auth.user_id):
        if cv is not None:
            logger.info("cv_ownership_denied", extra={"cv_id": cv.cv_id})
        raise NotFoundError(f"CV not found: {cv_id}")
    jd = await jd_repo.get_jd(jd_id.strip())
    if jd is None or (not auth.is_service and jd.user_id != auth.user_id):
        if jd is not None:
            logger.info("jd_ownership_denied", extra={"jd_id": jd.jd_id})
        raise NotFoundError(f"JD not found: {jd_id}")
    return cv, jd


class SuggestImprovementsUseCase:
    """Streams grounded CV suggestions with strictly <=1 L4 call and <=1 G2 call per request."""

    def __init__(
        self,
        *,
        cv_repo: CvRepository,
        jd_repo: JdRepository,
        evidence_repo: EvidenceRepository,
        suggestion_repo: SuggestionRepository,
        llm_client: LLMClient,
        guard_client: GuardClient,
        knowledge_client: KnowledgeClient,
        taxonomy: SkillTaxonomy,
        study_chunks_per_skill: int = 3,
        usage_repo: UsageRepository | None = None,
        daily_budget_usd: float = 0.0,
        daily_limit_per_user: int = 0,
        reserve_cost_usd: float = 0.0,
    ) -> None:
        self._reserve_cost_usd = reserve_cost_usd
        self._usage_repo = usage_repo
        self._daily_budget_usd = daily_budget_usd
        self._daily_limit_per_user = daily_limit_per_user
        self._cv_repo = cv_repo
        self._jd_repo = jd_repo
        self._evidence_repo = evidence_repo
        self._suggestion_repo = suggestion_repo
        self._llm_client = llm_client
        self._guard_client = guard_client
        self._knowledge_client = knowledge_client
        self._taxonomy = taxonomy
        self._study_chunks_per_skill = study_chunks_per_skill
        self._in_flight: set[tuple[str, str, str]] = set()

    async def execute(
        self,
        *,
        auth: AuthContext,
        cv_id: str,
        jd_id: str,
        session_id: str = "",
    ) -> AsyncIterator[SuggestionStreamEvent]:
        cv, jd = await _load_owned_cv_and_jd(
            self._cv_repo, self._jd_repo, auth=auth, cv_id=cv_id, jd_id=jd_id
        )

        lock_key = (cv.user_id, cv.cv_id, jd.jd_id)
        if lock_key in self._in_flight:
            raise PreconditionFailedError("suggestions are already being prepared")
        self._in_flight.add(lock_key)
        try:
            async for event in self._execute_locked(
                auth=auth,
                cv=cv,
                jd=jd,
                session_id=session_id,
            ):
                yield event
        finally:
            self._in_flight.discard(lock_key)

    async def _execute_locked(
        self,
        *,
        auth: AuthContext,
        cv: CvRecord,
        jd: JdRecord,
        session_id: str,
    ) -> AsyncIterator[SuggestionStreamEvent]:
        # ── Stage 1: Gap Analysis (pure code) ─────────────────────────────────
        header_name = detect_header_name(cv.extracted_text) if cv.extracted_text else None
        extra_names = [header_name] if header_name else None

        evidences = await self._evidence_repo.list_evidence(
            cv_id=cv.cv_id,
            jd_id=jd.jd_id,
            session_id=session_id.strip() or None,
        )
        covered_quotes_by_skill: dict[str, list[str]] = {}
        for ev in evidences:
            if ev.label == NuggetLabel.COVERED:
                quote = redact_pii(ev.quote, extra_names=extra_names) if ev.quote else ""
                covered_quotes_by_skill.setdefault(ev.skill_id, [])
                if quote:
                    covered_quotes_by_skill[ev.skill_id].append(quote)

        cv_skill_set = set(cv.extracted_skill_ids)
        covered_skill_set = set(covered_quotes_by_skill.keys())
        allowed_skill_ids = cv_skill_set | covered_skill_set

        rewrite_requests: list[RewriteCandidateRequest] = []
        rewrite_index_by_passage: dict[str, int] = {}
        missing_skill_ids: list[str] = []

        for jd_skill in jd.extracted_skills:
            sid = jd_skill.skill_id
            if sid in cv_skill_set:
                passage = _select_best_passage(cv.passages, sid, self._taxonomy)
                original_text = redact_pii(passage.text, extra_names=extra_names) if passage else ""
                section = passage.passage_type if passage else CvPassageType.EXPERIENCE
                passage_id = passage.passage_id if passage else ""
                if original_text and passage_id in rewrite_index_by_passage:
                    # One REWRITE request per passage: merge extra skills into the first one.
                    idx = rewrite_index_by_passage[passage_id]
                    prev = rewrite_requests[idx]
                    rewrite_requests[idx] = replace(
                        prev,
                        also_skill_ids=[*prev.also_skill_ids, sid],
                        evidence_quotes=[
                            *prev.evidence_quotes,
                            *covered_quotes_by_skill.get(sid, []),
                        ],
                    )
                elif original_text:
                    rewrite_index_by_passage[passage_id] = len(rewrite_requests)
                    rewrite_requests.append(
                        RewriteCandidateRequest(
                            skill_id=sid,
                            kind=SuggestionKind.REWRITE,
                            section=section,
                            passage_id=passage_id,
                            original_text=original_text,
                            evidence_quotes=covered_quotes_by_skill.get(sid, []),
                        )
                    )
            elif sid in covered_skill_set:
                quotes = covered_quotes_by_skill.get(sid, [])
                rewrite_requests.append(
                    RewriteCandidateRequest(
                        skill_id=sid,
                        kind=SuggestionKind.ADD_FROM_EVIDENCE,
                        section=CvPassageType.EXPERIENCE,
                        passage_id="",
                        original_text="",
                        evidence_quotes=quotes,
                    )
                )
            else:
                missing_skill_ids.append(sid)

        logger.info(
            "suggest_gap_analysis_completed",
            extra={
                "cv_id": cv.cv_id,
                "jd_id": jd.jd_id,
                "rewrite_count": len(rewrite_requests),
                "missing_count": len(missing_skill_ids),
            },
        )
        yield SuggestionStreamEvent(stage=SuggestionStage.GAP_ANALYSIS)

        # Fetch study material chunks before the paid L4 call so an AI-service failure
        # cannot waste a paid LLM call or lose its result.
        candidate_study_skills = sorted(
            set(missing_skill_ids) | {req.skill_id for req in rewrite_requests}
        )
        chunks_by_skill: dict[str, list[ChunkRef]] = {}
        if candidate_study_skills:
            chunks_by_skill = await self._knowledge_client.get_skill_chunks(
                candidate_study_skills,
                limit_per_skill=self._study_chunks_per_skill,
                auth_token=auth.raw_token,
            )

        # ── Stage 2: L4 Claude (strictly 1 call if rewrite_requests non-empty) ─
        drafts: list[RewriteDraft] = []
        l4_reservation_id: int | None = None
        l4_cost_usd = 0.0
        l4_tokens = 0
        if rewrite_requests:
            # Re-verify the CV still exists before making the paid LLM call.
            if await self._cv_repo.get_cv(cv.cv_id) is None:
                raise NotFoundError("CV not found")
            llm_result, l4_reservation_id = await self._call_llm_with_budget(
                user_id=cv.user_id,
                rewrite_requests=rewrite_requests,
                target_level=jd.target_level.value,
                allowed_skill_ids=sorted(allowed_skill_ids),
            )
            l4_cost_usd = llm_result.estimated_cost_usd
            l4_tokens = llm_result.input_tokens + llm_result.output_tokens
            # Never trust LLM-returned original_text / evidence_quotes as ground truth:
            # bind every draft back to the trusted server-side RewriteCandidateRequest.
            # Drafts whose (skill_id, kind) was not requested, and duplicates, are dropped.
            trusted_by_key: dict[tuple[str, SuggestionKind], RewriteCandidateRequest] = {
                (req.skill_id, req.kind): req for req in rewrite_requests
            }
            seen_keys: set[tuple[str, SuggestionKind]] = set()
            for raw_draft in llm_result.drafts:
                key = (raw_draft.skill_id, raw_draft.kind)
                trusted = trusted_by_key.get(key)
                if trusted is None or key in seen_keys:
                    logger.warning(
                        "suggest_draft_dropped_unrequested",
                        extra={"cv_id": cv.cv_id, "jd_id": jd.jd_id},
                    )
                    continue
                seen_keys.add(key)
                if trusted.kind == SuggestionKind.REWRITE and _is_identical_rewrite(
                    trusted.original_text, raw_draft.suggested_text
                ):
                    continue
                drafts.append(
                    RewriteDraft(
                        skill_id=trusted.skill_id,
                        kind=trusted.kind,
                        section=trusted.section,
                        original_text=trusted.original_text,
                        suggested_text=raw_draft.suggested_text,
                        rationale=raw_draft.rationale,
                        evidence_quotes=list(trusted.evidence_quotes),
                    )
                )

        # ── Stage 3: Deterministic Code Guard ─────────────────────────────────
        # Track (draft, guard_status_or_none)
        evaluated: list[tuple[RewriteDraft, SuggestionGuardStatus | None]] = []
        survivors: list[tuple[int, RewriteDraft]] = []

        for idx, draft in enumerate(drafts):
            code_violation, guard_rule = check_draft_code_guard_with_reason(
                draft,
                allowed_skill_ids=allowed_skill_ids,
                taxonomy=self._taxonomy,
            )
            evaluated.append((draft, code_violation))
            if code_violation is None:
                survivors.append((idx, draft))
            else:
                logger.info(
                    "suggest_draft_blocked_by_code_guard",
                    extra={
                        "cv_id": cv.cv_id,
                        "jd_id": jd.jd_id,
                        "skill_id": draft.skill_id,
                        "guard_status": code_violation.value,
                        "guard_rule": guard_rule,
                    },
                )

        # ── Stage 4: G2 Output Guard (1 call if survivors non-empty; 0 if empty)
        guard_unavailable = False
        if survivors:
            guard_items = [
                RoleGuardItem(
                    item_id=f"item-{idx}",
                    original_text=redact_pii(draft.original_text, extra_names=extra_names),
                    suggested_text=redact_pii(draft.suggested_text, extra_names=extra_names),
                    evidence_quotes=[
                        redact_pii(q, extra_names=extra_names) for q in draft.evidence_quotes
                    ],
                )
                for idx, draft in survivors
            ]
            try:
                verdicts = await self._guard_client.check_role_claims(guard_items)
                if self._usage_repo is not None and l4_reservation_id is not None:
                    g2_cost_usd = _estimate_g2_cost_usd(guard_items)
                    await self._settle(
                        self._usage_repo,
                        l4_reservation_id,
                        attempted=True,
                        cost=l4_cost_usd + g2_cost_usd,
                        tokens=l4_tokens,
                    )
            except ExternalServiceError:
                # Fail closed without aborting: survivors are downgraded to study material
                # with a clear message that the safety check service was unavailable.
                guard_unavailable = True
                logger.warning(
                    "suggest_g2_guard_unavailable",
                    extra={"cv_id": cv.cv_id, "jd_id": jd.jd_id, "item_count": len(guard_items)},
                )
                verdicts = []
            verdict_by_id = {v.item_id: v.passed for v in verdicts}
            for idx, draft in survivors:
                passed = verdict_by_id.get(f"item-{idx}", False)
                status = (
                    SuggestionGuardStatus.PASSED
                    if passed
                    else SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
                )
                evaluated[idx] = (draft, status)

        # ── Stage 5: Downgrade + Study Materials + Persist + Stream ───────────
        final_suggestions: list[CvSuggestion] = []
        for draft, guard_status in evaluated:
            resolved_status = guard_status or SuggestionGuardStatus.PASSED
            if resolved_status == SuggestionGuardStatus.PASSED:
                final_suggestions.append(
                    CvSuggestion(
                        suggestion_id=str(uuid.uuid4()),
                        skill_id=draft.skill_id,
                        kind=draft.kind,
                        section=draft.section,
                        original_text=draft.original_text,
                        suggested_text=draft.suggested_text,
                        rationale=draft.rationale,
                        evidence_quotes=list(draft.evidence_quotes),
                        study_materials=[],
                        guard_status=SuggestionGuardStatus.PASSED,
                    )
                )
            else:
                final_suggestions.append(
                    CvSuggestion(
                        suggestion_id=str(uuid.uuid4()),
                        skill_id=draft.skill_id,
                        kind=SuggestionKind.STUDY_RECOMMENDATION,
                        section=draft.section,
                        original_text=draft.original_text,
                        suggested_text="",
                        rationale=_downgraded_rationale(
                            resolved_status,
                            draft.skill_id,
                            guard_unavailable=(
                                guard_unavailable
                                and resolved_status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
                            ),
                        ),
                        evidence_quotes=list(draft.evidence_quotes),
                        study_materials=list(chunks_by_skill.get(draft.skill_id, [])),
                        guard_status=resolved_status,
                    )
                )

        for sid in missing_skill_ids:
            final_suggestions.append(
                CvSuggestion(
                    suggestion_id=str(uuid.uuid4()),
                    skill_id=sid,
                    kind=SuggestionKind.STUDY_RECOMMENDATION,
                    section=CvPassageType.OTHER,
                    original_text="",
                    suggested_text="",
                    rationale=(
                        f"Skill '{sid}' is required by the JD but not yet evidenced "
                        "in CV or interview."
                    ),
                    evidence_quotes=[],
                    study_materials=list(chunks_by_skill.get(sid, [])),
                    guard_status=SuggestionGuardStatus.PASSED,
                )
            )

        await self._suggestion_repo.save_suggestions(
            user_id=cv.user_id,
            cv_id=cv.cv_id,
            jd_id=jd.jd_id,
            session_id=session_id.strip(),
            suggestions=final_suggestions,
        )

        guard_status_counts: dict[str, int] = {}
        for s in final_suggestions:
            status_key = s.guard_status.value
            guard_status_counts[status_key] = guard_status_counts.get(status_key, 0) + 1

        logger.info(
            "suggest_improvements_persisted",
            extra={
                "cv_id": cv.cv_id,
                "jd_id": jd.jd_id,
                "total_suggestions": len(final_suggestions),
                "passed_count": sum(
                    1
                    for s in final_suggestions
                    if s.guard_status == SuggestionGuardStatus.PASSED
                    and s.kind != SuggestionKind.STUDY_RECOMMENDATION
                ),
                "downgraded_count": sum(
                    1 for s in final_suggestions if s.guard_status != SuggestionGuardStatus.PASSED
                ),
                "guard_status_counts": guard_status_counts,
            },
        )

        for sug in final_suggestions:
            yield SuggestionStreamEvent(
                stage=SuggestionStage.SUGGESTION,
                suggestion=sug,
                is_final=False,
            )

        yield SuggestionStreamEvent(
            stage=SuggestionStage.COMPLETED,
            suggestion=None,
            is_final=True,
        )

    async def _call_llm_with_budget(
        self,
        *,
        user_id: str,
        rewrite_requests: list[RewriteCandidateRequest],
        target_level: str,
        allowed_skill_ids: list[str],
    ) -> tuple[LLMRewriteResult, int | None]:
        """Reserve budget atomically before L4, then settle the reservation with actual cost."""
        repo = self._usage_repo
        if repo is None:
            result = await self._llm_client.generate_rewrites(
                rewrite_requests,
                target_level=target_level,
                allowed_skill_ids=allowed_skill_ids,
            )
            return result, None
        day = datetime.now(UTC).date()
        reservation_id = await repo.reserve(
            day=day,
            user_id=user_id,
            estimate_usd=self._reserve_cost_usd,
            daily_budget_usd=self._daily_budget_usd,
            daily_limit_per_user=self._daily_limit_per_user,
        )
        cost = 0.0
        tokens = 0
        attempted = True
        try:
            result = await self._llm_client.generate_rewrites(
                rewrite_requests,
                target_level=target_level,
                allowed_skill_ids=allowed_skill_ids,
            )
            cost = result.estimated_cost_usd
            tokens = result.input_tokens + result.output_tokens
            return result, reservation_id
        except CostCapExceededError:
            attempted = False  # rejected pre-flight: no Bedrock call was made
            raise
        except PaidExternalServiceError as exc:
            cost = exc.cost_usd
            tokens = exc.input_tokens + exc.output_tokens
            raise
        finally:
            await self._settle(repo, reservation_id, attempted=attempted, cost=cost, tokens=tokens)

    @staticmethod
    async def _settle(
        repo: UsageRepository, reservation_id: int, *, attempted: bool, cost: float, tokens: int
    ) -> None:
        # A ledger error must never mask a successful, already-paid result.
        try:
            if attempted:
                await repo.finalize(reservation_id, cost_usd=cost, tokens=tokens)
            else:
                await repo.release(reservation_id)
        except Exception:
            logger.error(
                "llm_usage_settle_failed",
                extra={"reservation_id": reservation_id, "cost_usd": cost},
                exc_info=True,
            )


def _downgraded_rationale(
    status: SuggestionGuardStatus,
    skill_id: str,
    *,
    guard_unavailable: bool = False,
) -> str:
    """Return a plain candidate-facing rationale for a downgraded rewrite."""
    if guard_unavailable:
        return (
            "The safety check service is temporarily unavailable, so this rewrite could not "
            "be verified and is not shown. Please try again later, or review these materials "
            f"on {skill_id}."
        )
    if status == SuggestionGuardStatus.DOWNGRADED_METRICS:
        return (
            "This rewrite added numbers not in your CV, so it is not shown. "
            f"Review these materials on {skill_id} first."
        )
    if status == SuggestionGuardStatus.DOWNGRADED_HALLUCINATION:
        return (
            "This rewrite mentioned skills not in your CV, so it is not shown. "
            f"Review these materials on {skill_id} first."
        )
    return (
        "We could not confirm this rewrite against your CV, so it is not shown. "
        f"Review these materials on {skill_id} first."
    )


_LEADING_BULLET_RE = re.compile(r"^\s*[-•*▪◦–—]\s+", re.MULTILINE)
_DASH_VARIANTS_RE = re.compile(r"[–—−]")
_PUBLICATION_RE = re.compile(
    r"(?i)(?:^\s*(?:selected\s+)?publications\b|\bdoi\s*:|\bisbn\b|\bissn\b|\bet\s+al\.|"
    r"\bproceedings\s+of\b|\bjournal\s+of\b|\bieee\b|\bacm\b|\barxiv\b|\bvol\.\s*\d|"
    r"\bpp\.\s*\d|\bissue\s+year\b)"
)


def _normalize_for_identity(text: str) -> str:
    """Normalize whitespace, bullet marks, and dash styles to detect no-op rewrites."""
    cleaned = _LEADING_BULLET_RE.sub("", text)
    cleaned = _DASH_VARIANTS_RE.sub("-", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_identical_rewrite(original: str, suggested: str) -> bool:
    """Return True if suggested_text is identical to original_text after normalizing formatting."""
    return _normalize_for_identity(original) == _normalize_for_identity(suggested)


def _is_rewritable_passage(text: str) -> bool:
    """Filter out heading-only passages, contact blocks, placeholders, and publication lists."""
    stripped = text.strip()
    if len(stripped) < 40 or len(stripped.split()) < 7:
        return False
    if "[REDACTED_" in stripped:
        return False
    alpha_chars = sum(1 for c in stripped if c.isalpha())
    if alpha_chars < 25:
        return False
    return not _PUBLICATION_RE.search(stripped)


def _select_best_passage(
    passages: list[CvPassage],
    skill_id: str,
    taxonomy: SkillTaxonomy,
) -> CvPassage | None:
    """Pick the first rewritable EXPERIENCE/PROJECT passage mentioning skill_id, or fallback."""
    rewritable = [p for p in passages if _is_rewritable_passage(p.text)]
    if not rewritable:
        return None
    matching: list[CvPassage] = []
    for passage in rewritable:
        if skill_id in taxonomy.extract_skill_ids(passage.text):
            matching.append(passage)
    for preferred_type in (CvPassageType.EXPERIENCE, CvPassageType.PROJECT):
        for p in matching:
            if p.passage_type == preferred_type:
                return p
    if matching:
        return matching[0]
    for preferred_type in (CvPassageType.EXPERIENCE, CvPassageType.PROJECT):
        for p in rewritable:
            if p.passage_type == preferred_type:
                return p
    return rewritable[0]


class ListSuggestionsUseCase:
    """Returns the suggestions already saved for a CV and JD; never calls a model."""

    def __init__(
        self,
        *,
        cv_repo: CvRepository,
        jd_repo: JdRepository,
        suggestion_repo: SuggestionRepository,
    ) -> None:
        self._cv_repo = cv_repo
        self._jd_repo = jd_repo
        self._suggestion_repo = suggestion_repo

    async def execute(self, *, auth: AuthContext, cv_id: str, jd_id: str) -> list[CvSuggestion]:
        cv, jd = await _load_owned_cv_and_jd(
            self._cv_repo, self._jd_repo, auth=auth, cv_id=cv_id, jd_id=jd_id
        )
        return await self._suggestion_repo.list_latest_suggestions(cv_id=cv.cv_id, jd_id=jd.jd_id)
