"""Deterministic code guards for SuggestImprovements (Plan 003, Stage 3)."""

from __future__ import annotations

import re

from cv_service.domain.models import RewriteDraft, SuggestionGuardStatus
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

# Matches standalone numeric literals / metrics including technical unit suffixes
# (e.g., 40%, 2.5x, 10k, 1,000, $500, 120ms, 50GB, 100rps, 200qps, 5min, 3TB).
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])\$?\d+(?:,\d{3})*(?:\.\d+)?(?:%|[A-Za-z]+)?"
)


def extract_numbers(text: str) -> set[str]:
    """Extract normalized numeric/metric tokens from text."""
    if not text:
        return set()
    return {m.group(0).replace(",", "").lower() for m in _NUMBER_RE.finditer(text)}


def check_draft_code_guard(
    draft: RewriteDraft,
    *,
    allowed_skill_ids: set[str],
    taxonomy: SkillTaxonomy,
) -> SuggestionGuardStatus | None:
    """Return a DOWNGRADED_* status if the draft violates code guards, else None."""
    # 1) Skill hallucination check: skills in suggested_text must be a subset of CV U covered.
    suggested_skills = set(taxonomy.extract_skill_ids(draft.suggested_text))
    hallucinated = suggested_skills - allowed_skill_ids
    if hallucinated:
        return SuggestionGuardStatus.DOWNGRADED_HALLUCINATION

    # 2) Metrics fabrication check: numbers in suggested_text must be a subset of original/evidence.
    baseline_text = " ".join([draft.original_text, *draft.evidence_quotes])
    allowed_numbers = extract_numbers(baseline_text)
    suggested_numbers = extract_numbers(draft.suggested_text)
    fabricated_numbers = suggested_numbers - allowed_numbers
    if fabricated_numbers:
        return SuggestionGuardStatus.DOWNGRADED_METRICS

    return None
