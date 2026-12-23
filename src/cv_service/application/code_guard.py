"""Deterministic code guards for SuggestImprovements (Plan 003, Stage 3)."""

from __future__ import annotations

import re
import unicodedata

from cv_service.domain.models import RewriteDraft, SuggestionGuardStatus
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

# Matches standalone numeric literals, versions, and metrics including technical unit suffixes
# (e.g., 40%, 2.5x, 10k, 1,000, $500, 120ms, 50GB, v2.1, 3.11.4).
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\$?v?\d+(?:,\d{3})*(?:\.\d+)*(?:%|[A-Za-z]+)?")

_INTERNAL_IDENTIFIER_RE = re.compile(
    r"\b(?:allowed_skill_ids|skill_id|evidence_quotes|original_text|"
    r"suggested_text|passage_id|also_skill_ids)\b"
)

# Vietnamese-specific diacritic letters (NFC).
_VIETNAMESE_CHAR_RE = re.compile(
    r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)
_ALPHA_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)

# Quoted titles (double or curly quotes, >= 4 chars) that must remain intact.
_QUOTED_TITLE_RE = re.compile(r'["“]([^"”]{4,})["”]')

# Mixed-case identifiers (e.g. FastAPI, LangChainJS, PostgreSQL, gRPC, macOS).
_MIXED_CASE_RE = re.compile(r"\b[A-Za-z0-9]*(?:[a-z][A-Z]|[A-Z][a-z]+[A-Z])[A-Za-z0-9]*\b")

# Capitalized words (Unicode-aware) for mid-sentence proper-name extraction.
_CAP_WORD_RE = re.compile(
    r"(?<![\w\u0300-\u036f])"
    r"([A-Z\u00C0-\u024F\u1E00-\u1EFF][a-zA-Z0-9\u00C0-\u024F\u1E00-\u1EFF]{1,})"
    r"(?![\w\u0300-\u036f])"
)
# Characters that start a sentence, line, or bullet (so a following capital is not a proper name).
_SENTENCE_START_RE = re.compile(r"(?:^|[\n.!?:\-•*▪◦–—|(/])\s*$")

_PROPER_NAME_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "onto",
        "that",
        "this",
        "of",
        "in",
        "on",
        "at",
        "to",
        "by",
        "or",
        "as",
        "an",
        "its",
        "our",
        "their",
        "using",
        "via",
    }
)

# Equivalence groups for involvement level and hedges. If original_text matches any pattern in a
# group, suggested_text must still match at least one pattern in the same group so claims are not
# silently strengthened (e.g. "involved in" -> "developed" or "basic" -> dropped).
_HEDGE_GROUPS: tuple[re.Pattern[str], ...] = (
    # Group 1: Assisted / participated / contributed (involvement level)
    re.compile(
        r"(?i)(?:\binvolved\s+in\b|\bhelp(?:ed|ing)?\b|\bassist(?:ed|ing)?\b|"
        r"\bcontribut(?:ed|ing|e)\b|\bparticipat(?:ed|ing|e)\b|\bsupport(?:ed|ing)?\b|"
        r"\bcollaborat(?:ed|ing|e)\b|\bco-(?:developed|authored|built|led)\b|"
        r"\bworked\s+with\b|\bpart\s+of\b|"
        r"\btham\s+gia\b|\bhỗ\s+trợ\b|\bphụ\b|\bphối\s+hợp\b|\bđóng\s+góp\b|\bcùng\b)"
    ),
    # Group 2: Basic / introductory / prototype scope
    re.compile(
        r"(?i)(?:\bbasic\b|\bsimple\b|\belementary\b|\bfoundational\b|\bintroductory\b|"
        r"\bprototype\b|\bmvp\b|\bproof\s+of\s+concept\b|\bpoc\b|"
        r"\bcơ\s+bản\b|\bđơn\s+giản\b|\bsơ\s+bộ\b)"
    ),
    # Group 3: In-progress / ongoing work
    re.compile(
        r"(?i)(?:\bin\s+progress\b|\bongoing\b|\bcurrently\b|\bunder\s+development\b|"
        r"\bwip\b|\bworking\s+on\b|\bđang\b)"
    ),
    # Group 4: Not-yet / unlaunched caveats
    re.compile(
        r"(?i)(?:\bnot\s+yet\b|\bunreleased\b|\bunpublished\b|\bpending\b|"
        r"\bpre-?launch\b|\bchưa\b)"
    ),
)


def extract_numbers(text: str) -> set[str]:
    """Extract normalized numeric/version/metric tokens from text."""
    if not text:
        return set()
    return {m.group(0).replace(",", "").lower() for m in _NUMBER_RE.finditer(text)}


def is_vietnamese(text: str) -> bool:
    """Deterministically detect whether text is Vietnamese using NFC diacritics.

    English passages with a few capitalized Vietnamese names have 0 lowercase diacritic words,
    whereas Vietnamese passages full of English tech terms still contain lowercase Vietnamese
    function/content words with diacritics.
    """
    normalized = unicodedata.normalize("NFC", text)
    words = _ALPHA_WORD_RE.findall(normalized)
    if not words:
        return False
    vn_words = [w for w in words if _VIETNAMESE_CHAR_RE.search(w)]
    if not vn_words:
        return False
    vn_lower_words = [w for w in vn_words if w.islower()]
    if len(vn_lower_words) >= 2:
        return True
    if len(words) <= 6 and len(vn_words) >= 2 and len(vn_lower_words) >= 1:
        return True
    # Handle ALL-CAPS Vietnamese text where lowercase diacritic words are absent.
    upper_ratio = sum(1 for w in words if w.isupper()) / len(words)
    return upper_ratio >= 0.5 and len(vn_words) >= 3 and (len(vn_words) / len(words)) >= 0.15


def _normalize_for_match(text: str) -> str:
    """Lowercase and collapse punctuation/hyphens/whitespace for tolerant substring matching."""
    norm = unicodedata.normalize("NFC", text).lower()
    return re.sub(r"[^a-z0-9\u00c0-\u024f\u1e00-\u1eff]+", " ", norm).strip()


def _normalize_token(token: str) -> str:
    return re.sub(
        r"[^a-z0-9\u00c0-\u024f\u1e00-\u1eff]+", "", unicodedata.normalize("NFC", token).lower()
    )


def _token_variants(norm_tok: str) -> set[str]:
    """Return simple singular/plural variants so pluralisation changes do not trigger the guard."""
    variants = {norm_tok, f"{norm_tok}s", f"{norm_tok}es"}
    if norm_tok.endswith("ies") and len(norm_tok) > 3:
        variants.add(f"{norm_tok[:-3]}y")
    elif norm_tok.endswith("y") and len(norm_tok) > 2:
        variants.add(f"{norm_tok[:-1]}ies")
    if norm_tok.endswith("es") and len(norm_tok) > 3:
        variants.add(norm_tok[:-2])
    if norm_tok.endswith("s") and len(norm_tok) > 2:
        variants.add(norm_tok[:-1])
    return variants


def _extract_proper_names(text: str) -> set[str]:
    """Extract mixed-case and mid-sentence capitalized tokens from original_text."""
    normalized = unicodedata.normalize("NFC", text)
    names: set[str] = set()
    for m in _MIXED_CASE_RE.finditer(normalized):
        tok = _normalize_token(m.group(0))
        if len(tok) >= 2 and tok not in _PROPER_NAME_STOPWORDS:
            names.add(tok)
    for m in _CAP_WORD_RE.finditer(normalized):
        prefix = normalized[: m.start()]
        if _SENTENCE_START_RE.search(prefix):
            continue
        tok = _normalize_token(m.group(1))
        if len(tok) >= 2 and tok not in _PROPER_NAME_STOPWORDS:
            names.add(tok)
    return names


def _missing_proper_names(original: str, suggested: str) -> bool:
    """Return True if a quoted title or proper name from original is missing in suggested."""
    norm_sugg_text = _normalize_for_match(suggested)
    # 1) Quoted titles must remain intact (ignoring case, punctuation, whitespace).
    for m in _QUOTED_TITLE_RE.finditer(unicodedata.normalize("NFC", original)):
        quoted = _normalize_for_match(m.group(1))
        if quoted and quoted not in norm_sugg_text:
            return True

    # 2) Proper names (mixed-case or mid-sentence capitalized) must still appear.
    required_names = _extract_proper_names(original)
    if not required_names:
        return False
    sugg_tokens = {_normalize_token(t) for t in norm_sugg_text.split() if t}
    sugg_compact = norm_sugg_text.replace(" ", "")
    for name in required_names:
        variants = _token_variants(name)
        if not (variants & sugg_tokens) and name not in sugg_compact:
            return True
    return False


def _strengthened_hedges(original: str, suggested: str) -> bool:
    """Return True if an involvement qualifier or hedge in original was dropped in suggested."""
    orig_nfc = unicodedata.normalize("NFC", original)
    sugg_nfc = unicodedata.normalize("NFC", suggested)
    for group_re in _HEDGE_GROUPS:
        if group_re.search(orig_nfc) and not group_re.search(sugg_nfc):
            return True
    return False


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

    # 3) Fact-preservation checks for rewrites: language, numbers, taxonomy skills, proper names,
    # and involvement/hedge qualifiers in original_text must be preserved.
    if draft.original_text.strip():
        if is_vietnamese(draft.original_text) != is_vietnamese(draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

        original_numbers = extract_numbers(draft.original_text)
        if original_numbers - suggested_numbers:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

        original_skills = set(taxonomy.extract_skill_ids(draft.original_text))
        if original_skills - suggested_skills:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

        if _missing_proper_names(draft.original_text, draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

        if _strengthened_hedges(draft.original_text, draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

    # 4) Rationale must be user-facing and never leak internal field names.
    if draft.rationale and _INTERNAL_IDENTIFIER_RE.search(draft.rationale):
        return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM

    return None
