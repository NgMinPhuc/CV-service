"""Deterministic fake L4 LLM client for development and unit/integration tests."""

from __future__ import annotations

from cv_service.domain.models import (
    LLMRewriteResult,
    RewriteCandidateRequest,
    RewriteDraft,
    SuggestionKind,
)


class FakeLLMClient:
    """Produces grounded, deterministic rewrites without adding unseen skills or metrics."""

    def __init__(self) -> None:
        self.call_count = 0
        self.last_items: list[RewriteCandidateRequest] = []

    async def generate_rewrites(
        self,
        items: list[RewriteCandidateRequest],
        *,
        target_level: str,
        allowed_skill_ids: list[str],
    ) -> LLMRewriteResult:
        self.call_count += 1
        self.last_items = list(items)
        drafts: list[RewriteDraft] = []
        for item in items:
            if item.kind == SuggestionKind.ADD_FROM_EVIDENCE:
                quote = item.evidence_quotes[0] if item.evidence_quotes else ""
                suggested = (
                    f"Applied {item.skill_id} in technical work: {quote}"
                    if quote
                    else f"Applied {item.skill_id} in technical work."
                )
                rationale = f"Verified {item.skill_id} knowledge during interview session."
            else:
                suggested = f"Clarified {item.skill_id} contribution: {item.original_text}"
                rationale = (
                    f"Highlights {item.skill_id} alignment for {target_level} role "
                    "while preserving original scope and metrics."
                )
            drafts.append(
                RewriteDraft(
                    skill_id=item.skill_id,
                    kind=item.kind,
                    section=item.section,
                    original_text=item.original_text,
                    suggested_text=suggested,
                    rationale=rationale,
                    evidence_quotes=list(item.evidence_quotes),
                )
            )
        return LLMRewriteResult(
            drafts=drafts,
            input_tokens=100 * len(items),
            output_tokens=60 * len(items),
            estimated_cost_usd=0.001 * len(items),
        )
