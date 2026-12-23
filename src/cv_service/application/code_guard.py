"""Deterministic code guards for SuggestImprovements (Plan 003, Stage 3)."""

from __future__ import annotations

import re

from cv_service.domain.models import RewriteDraft, SuggestionGuardStatus
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

# Matches standalone numeric literals, versions, and metrics including technical unit suffixes
# (e.g., 40%, 2.5x, 10k, 1,000, $500, 120ms, 50GB, v2.1, 3.11.4).
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\$?v?\d+(?:,\d{3})*(?:\.\d+)*(?:%|[A-Za-z]+)?")

_INTERNAL_IDENTIFIER_RE = re.compile(
    r"\b(?:allowed_skill_ids|skill_id|evidence_quotes|original_text|"
    r"suggested_text|passage_id|also_skill_ids)\b"
)


def extract_numbers(text: str) -> set[str]:
    """Extract normalized numeric/version/metric tokens from text."""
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

    # 3) Fact-preservation check for rewrites: numbers, versions, and taxonomy skills in
    # original_text must not be dropped from suggested_text.
    if draft.original_text.strip():
        original_numbers = extract_numbers(draft.original_text)
        if original_numbers - suggested_numbers:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

        original_skills = set(taxonomy.extract_skill_ids(draft.original_text))
        if original_skills - suggested_skills:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

    # 4) Rationale must be user-facing and never leak internal field names.
    if draft.rationale and _INTERNAL_IDENTIFIER_RE.search(draft.rationale):
        return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

    return None
