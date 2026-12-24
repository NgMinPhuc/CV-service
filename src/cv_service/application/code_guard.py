"""Deterministic code guards for SuggestImprovements (Plan 003, Stage 3)."""

from __future__ import annotations

import re
import unicodedata

from cv_service.domain.models import RewriteDraft, SuggestionGuardStatus
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

# Matches standalone numeric literals, versions, and metrics including optional space before
# common technical units (e.g., 40%, 30 percent, 2.5x, 10k, 1,000, $500, 120 ms, 50 GB, 4 s, 2 h).
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])\$?v?\d+(?:,\d{3})*(?:\.\d+)*"
    r"(?:\s*(?:%|percent\b|(?:ms|s|h|m|sec(?:ond)?s?|mins?|kb|mb|gb|tb|x|k)\b)|[A-Za-z]+)?",
    re.IGNORECASE,
)

_NUMBER_WORDS: dict[str, str] = {
    "zero": "0",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
}
_NUMBER_WORD_RE = re.compile(
    r"\b(" + "|".join(_NUMBER_WORDS.keys()) + r")\b",
    re.IGNORECASE,
)

# Known tech short forms <-> full names so expanding/abbreviating is not flagged as missing/added.
_SHORT_FORM_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "ci": ("continuous integration",),
    "cd": ("continuous delivery", "continuous deployment"),
    "cicd": ("continuous integration", "continuous delivery", "continuous deployment"),
    "js": ("javascript",),
    "ts": ("typescript",),
    "k8s": ("kubernetes",),
    "pg": ("postgresql", "postgres"),
    "postgres": ("postgresql",),
    "ml": ("machine learning",),
    "ai": ("artificial intelligence",),
    "db": ("database",),
    "ui": ("user interface",),
    "ux": ("user experience",),
}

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
        r"\bcollaborat(?:ed|ing|e)\b|\bpartner(?:ed|ing|s)?\b|"
        r"\b(?:took|take|taking)\s+part\b|\bco-(?:developed|authored|built|led)\b|"
        r"\bworked\s+with\b|\bpart\s+of\b|\bjoined\s+the\s+team\b|"
        r"\btham\s+gia\b|\bhỗ\s+trợ\b|\bphụ(?!\s+trách)\b|\bphối\s+hợp\b|\bđóng\s+góp\b|\bcùng\b)"
    ),
    # Group 2: Basic / introductory / prototype scope
    re.compile(
        r"(?i)(?:\bbasic\b|\bsimple\b|\belementary\b|\bfoundational\b|\bintroductory\b|"
        r"\bprototype\b|\bmvp\b|\bproof\s+of\s+concept\b|\bpoc\b|"
        r"\bcơ\s+bản\b|\bđơn\s+giản\b|\bsơ\s+bộ\b)"
    ),
    # Group 3: In-progress / ongoing / learning / course / workshop
    re.compile(
        r"(?i)(?:\bin\s+progress\b|\bongoing\b|\bcurrently\b|\bunder\s+development\b|"
        r"\bwip\b|\bworking\s+on\b|\blearn(?:ed|ing)?\b|\bstud(?:ied|ying)\b|"
        r"\bexplor(?:ed|ing)\b|\battended\b|\bcourse\b|\bworkshop\b|"
        r"\bđang\b|\btìm\s+hiểu\b|\bhọc\b|\bkhóa\s+học\b)"
    ),
    # Group 4: Not-yet / unlaunched caveats
    re.compile(
        r"(?i)(?:\bnot\s+yet\b|\bunreleased\b|\bunpublished\b|\bpending\b|"
        r"\bpre-?launch\b|\bchưa\b)"
    ),
    # Group 5: Intern / trainee status
    re.compile(
        r"(?i)(?:\bintern(?:ship)?\b|\btrainee\b|\bapprentice\b|\bthực\s+tập(?:\s+sinh)?\b)"
    ),
)

# Semantic families for inflation detection: a rewrite is flagged only if its family is absent
# from the source (baseline_text), comparing meanings across tenses, nouns, and EN/VN.
_INFLATION_FAMILIES: tuple[tuple[str, re.Pattern[str], SuggestionGuardStatus], ...] = (
    (
        "lead",
        re.compile(
            r"(?i)\b(?:lead(?:s|ing|er|ership)?|led|head(?:ed|ing)?|spearhead(?:ed|ing)?|"
            r"direct(?:ed|ing)?|chair(?:ed|ing)?|"
            r"dẫn\s+dắt|trưởng\s+nhóm|chủ\s+trì|lãnh\s+đạo|chỉ\s+đạo)\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "manage",
        re.compile(
            r"(?i)\b(?:manag(?:e|es|ed|ing|er|ement)|own(?:s|ed|ing|er|ership)|"
            r"(?:took|take|taking)\s+ownership|responsible\s+for|in\s+charge\s+of|"
            r"overs(?:aw|ee|eeing|een)|coordinat(?:e|es|ed|ing)|hir(?:e|ed|ing)|"
            r"quản\s+lý|phụ\s+trách|đảm\s+nhiệm|điều\s+phối)\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "architect",
        re.compile(
            r"(?i)\b(?:architect(?:s|ed|ing|ure)?|kiến\s+trúc\s+sư|thiết\s+kế\s+kiến\s+trúc)\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "seniority",
        re.compile(r"(?i)\b(?:senior|sr\.?|staff|principal|director|vp|chief|head\s+of)\b"),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "org_scope",
        re.compile(
            r"(?i)\b(?:company-?wide|org-?wide|whole\s+company|entire\s+company|enterprise|"
            r"established\s+the\s+company)\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "solo",
        re.compile(
            r"(?i)\b(?:alone|by\s+myself|independently|single-?handedly|sole(?:ly)?|"
            r"một\s+mình|duy\s+nhất|tự\s+(?:xây\s+dựng|phát\s+triển|làm|thiết\s+kế|triển\s+khai))\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "production",
        re.compile(r"(?i)\b(?:prod|production(?:-grade)?|live)\b"),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "certified",
        re.compile(r"(?i)\b(?:certified|certifications?)\b"),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "expert",
        re.compile(
            r"(?i)\b(?:expert(?:ise)?|specialist|highly\s+proficient|mastery|"
            r"deep\s+(?:knowledge|expertise)|thành\s+thạo|chuyên\s+gia|chuyên\s+sâu)\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "award",
        re.compile(r"(?i)\b(?:award(?:-winning)?)\b"),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "commercial",
        re.compile(r"(?i)\b(?:commercial)\b"),
        SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM,
    ),
    (
        "double",
        re.compile(
            r"(?i)\b(?:doubl(?:e|es|ed|ing)|tripl(?:e|es|ed|ing)|halv(?:e|es|ed|ing)|"
            r"by\s+half|2x|3x|gấp\s+(?:đôi|ba|nhiều\s+lần))\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_METRICS,
    ),
    (
        "scale",
        re.compile(
            r"(?i)\b(?:millions?|thousands?|hundreds?|dozens?|billions?|"
            r"large\s+user\s+base|highly\s+scalable|extensively|substantially|"
            r"significantly|dramatically|massively|"
            r"hàng\s+(?:nghìn|ngàn|triệu|trăm|chục|loạt))\b"
        ),
        SuggestionGuardStatus.DOWNGRADED_METRICS,
    ),
)

# S8(c) / C5: Genuine negation, absence-to-achievement, ongoing-vs-finished, and role preservation.
_NEGATION_RE = re.compile(
    r"(?i)\b(?:did\s+not|didn['’]t|do\s+not|don['’]t|never|no\s+longer|chưa)\b"
)
_ABSENCE_RE = re.compile(r"(?i)\b(?:no|without|lacks?|zero|không\s+có|không\s+dùng|thiếu)\b")
_ELIMINATION_RE = re.compile(
    r"(?i)\b(?:eliminat(?:e|es|ed|ing)|eradicat(?:e|es|ed|ing)|remov(?:e|es|ed|ing)|"
    r"abolish(?:ed|ing)?|loại\s+bỏ|xóa\s+bỏ)\b"
)
_ONGOING_MARKER_RE = re.compile(
    r"(?i)(?:\b(?:present|current(?:ly)?|ongoing|in\s+progress|under\s+development|"
    r"working\s+on|hiện\s+tại|đến\s+nay|đang)\b|[-–—]\s*nay\b)"
)
_ONGOING_LEAD_VERB_RE = re.compile(
    r"(?im)^\s*(?:[-•*]\s+)?(?:building|developing|maintaining|managing|leading|designing|"
    r"implementing|working|running|operating|learning|studying|exploring)\b"
)
_FINISHED_LEAD_VERB_RE = re.compile(
    r"(?im)^\s*(?:[-•*]\s+)?(?:built|developed|maintained|managed|led|designed|implemented|"
    r"completed|finished|delivered|launched|migrated|đã\s+hoàn\s+thành|đã\s+xây\s+dựng)\b"
)
_PRESERVED_ROLE_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "lead",
        re.compile(
            r"(?i)\b(?:lead(?:s|ing|er|ership)?|led|head(?:ed|ing)?|spearhead(?:ed|ing)?|"
            r"dẫn\s+dắt|trưởng\s+nhóm|chủ\s+trì|lãnh\s+đạo)\b"
        ),
    ),
    (
        "solo",
        re.compile(
            r"(?i)\b(?:alone|by\s+myself|single-?handedly|sole(?:ly)?|một\s+mình|duy\s+nhất)\b"
        ),
    ),
    (
        "owner",
        re.compile(r"(?i)\b(?:own(?:s|ed|ing|er|ership)|phụ\s+trách|đảm\s+nhiệm)\b"),
    ),
)
_DECREASE_RE = re.compile(
    r"(?i)\b(?:reduc(?:ed|ing|e)|cut|lower(?:ed|ing)?|decreas(?:ed|ing|e)|"
    r"minimi[sz](?:ed|ing|e)|giảm)\b"
)
_INCREASE_RE = re.compile(
    r"(?i)\b(?:increas(?:ed|ing|e)|rais(?:ed|ing|e)|grow(?:n|ing)?|grew|"
    r"boost(?:ed|ing)?|tăng)\b"
)
_FROM_TO_RE = re.compile(
    r"(?i)\bfrom\s+(\$?v?\d+(?:,\d{3})*(?:\.\d+)*\s*(?:%|ms|s|h|m|gb|mb|kb|tb|x|k)?)\s+"
    r"to\s+(\$?v?\d+(?:,\d{3})*(?:\.\d+)*\s*(?:%|ms|s|h|m|gb|mb|kb|tb|x|k)?)"
)
_X_OF_Y_RE = re.compile(r"(?i)\b(\d+(?:,\d{3})*)\s+of\s+(\d+(?:,\d{3})*)\b")


def _normalize_number_token(raw: str) -> str:
    """Normalize equivalent numeric formats (900 ms -> 900ms, 30 percent -> 30%, 10k -> 10000)."""
    tok = re.sub(r"\s+", "", raw.replace(",", "").lower())
    if tok.endswith("percent"):
        tok = tok[: -len("percent")] + "%"
    elif re.fullmatch(r"\d+(?:\.\d+)?k", tok):
        val = float(tok[:-1]) * 1000
        tok = str(int(val)) if val.is_integer() else str(val)
    return tok


def _extract_number_sequence(text: str) -> list[str]:
    """Extract normalized numeric tokens in order of appearance."""
    if not text:
        return []
    items: list[tuple[int, str]] = []
    for m in _NUMBER_RE.finditer(text):
        items.append((m.start(), _normalize_number_token(m.group(0))))
    for m in _NUMBER_WORD_RE.finditer(text):
        items.append((m.start(), _NUMBER_WORDS[m.group(1).lower()]))
    items.sort(key=lambda kv: kv[0])
    return [tok for _, tok in items]


def extract_numbers(text: str) -> set[str]:
    """Extract normalized numeric/version/metric tokens from text."""
    return set(_extract_number_sequence(text))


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
        word = m.group(1)
        if not word[0].isupper():
            continue
        prefix = normalized[: m.start()]
        if _SENTENCE_START_RE.search(prefix):
            continue
        tok = _normalize_token(word)
        if len(tok) >= 2 and tok not in _PROPER_NAME_STOPWORDS:
            names.add(tok)
    return names


def _name_matches_text(name: str, norm_text: str, tokens: set[str], compact: str) -> bool:
    """Return True if a proper name or its known short/long form appears in target text."""
    if (_token_variants(name) & tokens) or name in compact:
        return True
    for expanded in _SHORT_FORM_EXPANSIONS.get(name, ()):
        if expanded in norm_text:
            return True
    for short, expansions in _SHORT_FORM_EXPANSIONS.items():
        if (name in expansions or any(name == _normalize_token(e) for e in expansions)) and (
            short in tokens or short in compact
        ):
            return True
    return False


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
    return any(
        not _name_matches_text(name, norm_sugg_text, sugg_tokens, sugg_compact)
        for name in required_names
    )


def _added_proper_names(baseline: str, suggested: str) -> bool:
    """Return True if suggested introduces a technology-looking proper name not in baseline."""
    sugg_names = _extract_proper_names(suggested)
    if not sugg_names:
        return False
    norm_base = _normalize_for_match(baseline)
    base_tokens = {_normalize_token(t) for t in norm_base.split() if t}
    base_compact = norm_base.replace(" ", "")
    return any(
        not _name_matches_text(name, norm_base, base_tokens, base_compact) for name in sugg_names
    )


def _check_inflation_families(
    baseline: str, suggested: str
) -> tuple[SuggestionGuardStatus, str] | None:
    """Return (status, rule_name) if suggested enters an inflation family absent from baseline."""
    base_nfc = unicodedata.normalize("NFC", baseline)
    sugg_nfc = unicodedata.normalize("NFC", suggested)
    for name, pattern, status in _INFLATION_FAMILIES:
        if pattern.search(sugg_nfc) and not pattern.search(base_nfc):
            return status, f"inflation_{name}"
    return None


def _dropped_role_claim(original: str, suggested: str) -> str | None:
    """Return rule name if a lead/solo/owner claim in original was dropped in suggested."""
    orig_nfc = unicodedata.normalize("NFC", original)
    sugg_nfc = unicodedata.normalize("NFC", suggested)
    for name, pattern in _PRESERVED_ROLE_FAMILIES:
        if pattern.search(orig_nfc) and not pattern.search(sugg_nfc):
            return f"dropped_role_{name}"
    return None


def _ongoing_vs_finished_flipped(original: str, suggested: str) -> str | None:
    """Return rule name if ongoing work was turned into finished work or vice versa (C5)."""
    orig_nfc = unicodedata.normalize("NFC", original)
    sugg_nfc = unicodedata.normalize("NFC", suggested)
    orig_lead_ing = bool(_ONGOING_LEAD_VERB_RE.search(orig_nfc))
    sugg_lead_ing = bool(_ONGOING_LEAD_VERB_RE.search(sugg_nfc))
    orig_lead_finished = bool(_FINISHED_LEAD_VERB_RE.search(orig_nfc))
    sugg_lead_finished = bool(_FINISHED_LEAD_VERB_RE.search(sugg_nfc))
    orig_ongoing = bool(_ONGOING_MARKER_RE.search(orig_nfc)) or orig_lead_ing
    sugg_ongoing = bool(_ONGOING_MARKER_RE.search(sugg_nfc)) or sugg_lead_ing
    if orig_ongoing and not sugg_ongoing:
        return "ongoing_turned_finished"
    # Even when the job header keeps "– Present"/"hiện tại"/"nay", turning gerund-led
    # bullets (Developing/Designing/Building) into past-tense bullets flips ongoing work.
    if orig_lead_ing and not orig_lead_finished and sugg_lead_finished:
        return "ongoing_turned_finished"
    if sugg_ongoing and not orig_ongoing:
        return "finished_turned_ongoing"
    return None


def _reversed_direction_or_negation(original: str, suggested: str) -> bool:
    """Return True if negation, absence-to-achievement, or direction/pair flipped."""
    orig_nfc = unicodedata.normalize("NFC", original)
    sugg_nfc = unicodedata.normalize("NFC", suggested)
    if _NEGATION_RE.search(orig_nfc) and not _NEGATION_RE.search(sugg_nfc):
        return True
    if (
        _ABSENCE_RE.search(orig_nfc)
        and not _ELIMINATION_RE.search(orig_nfc)
        and _ELIMINATION_RE.search(sugg_nfc)
    ):
        return True
    orig_dec = bool(_DECREASE_RE.search(orig_nfc))
    orig_inc = bool(_INCREASE_RE.search(orig_nfc))
    sugg_dec = bool(_DECREASE_RE.search(sugg_nfc))
    sugg_inc = bool(_INCREASE_RE.search(sugg_nfc))
    if (orig_dec and not orig_inc and sugg_inc and not sugg_dec) or (
        orig_inc and not orig_dec and sugg_dec and not sugg_inc
    ):
        return True
    for pair_re in (_FROM_TO_RE, _X_OF_Y_RE):
        orig_pairs = {
            (_normalize_number_token(m.group(1)), _normalize_number_token(m.group(2)))
            for m in pair_re.finditer(orig_nfc)
        }
        sugg_pairs = {
            (_normalize_number_token(m.group(1)), _normalize_number_token(m.group(2)))
            for m in pair_re.finditer(sugg_nfc)
        }
        for a, b in orig_pairs:
            if a != b and (b, a) in sugg_pairs:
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


def check_draft_code_guard_with_reason(
    draft: RewriteDraft,
    *,
    allowed_skill_ids: set[str],
    taxonomy: SkillTaxonomy,
) -> tuple[SuggestionGuardStatus | None, str | None]:
    """Return (DOWNGRADED_* status, rule_name) on guard violation, else (None, None)."""
    # 0) Never allow redacted placeholders in rewritten suggested_text (C9).
    if draft.original_text.strip() and "[REDACTED_" in draft.suggested_text:
        return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "redacted_placeholder"

    # 1) Skill hallucination check: skills in suggested_text must be a subset of CV U covered.
    suggested_skills = set(taxonomy.extract_skill_ids(draft.suggested_text))
    hallucinated = suggested_skills - allowed_skill_ids
    if hallucinated:
        return SuggestionGuardStatus.DOWNGRADED_HALLUCINATION, "hallucinated_skill"

    # 2) Metrics fabrication check: numbers in suggested_text must be a subset of original/evidence.
    baseline_text = " ".join([draft.original_text, *draft.evidence_quotes])
    allowed_numbers = extract_numbers(baseline_text)
    suggested_numbers = extract_numbers(draft.suggested_text)
    fabricated_numbers = suggested_numbers - allowed_numbers
    if fabricated_numbers:
        return SuggestionGuardStatus.DOWNGRADED_METRICS, "fabricated_metrics"

    # 3) Fact-preservation checks for rewrites: language, numbers, taxonomy skills, proper names,
    # and involvement/hedge qualifiers in original_text must be preserved.
    if draft.original_text.strip():
        if is_vietnamese(draft.original_text) != is_vietnamese(draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "language_mismatch"

        original_numbers = extract_numbers(draft.original_text)
        missing_numbers = original_numbers - suggested_numbers
        # Allow "2x" <-> "doubled" / "3x" <-> "tripled" semantic equivalence.
        if (
            missing_numbers == {"2x"}
            and re.search(r"(?i)\bdoubl(?:e|es|ed|ing)\b", draft.suggested_text)
        ) or (
            missing_numbers == {"3x"}
            and re.search(r"(?i)\btripl(?:e|es|ed|ing)\b", draft.suggested_text)
        ):
            missing_numbers = set()
        if missing_numbers:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "missing_numbers"

        original_skills = set(taxonomy.extract_skill_ids(draft.original_text))
        if original_skills - suggested_skills:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "dropped_skill"

        if _missing_proper_names(draft.original_text, draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "missing_proper_name"

        if _strengthened_hedges(draft.original_text, draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "strengthened_hedge"

        inflation = _check_inflation_families(baseline_text, draft.suggested_text)
        if inflation is not None:
            return inflation

        dropped_role = _dropped_role_claim(draft.original_text, draft.suggested_text)
        if dropped_role is not None:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, dropped_role

        tense_flip = _ongoing_vs_finished_flipped(draft.original_text, draft.suggested_text)
        if tense_flip is not None:
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, tense_flip

        if _reversed_direction_or_negation(draft.original_text, draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "reversed_negation_or_direction"

        if _added_proper_names(baseline_text, draft.suggested_text):
            return SuggestionGuardStatus.DOWNGRADED_HALLUCINATION, "added_proper_name"

    # 4) Rationale must be user-facing and never leak internal field names.
    if draft.rationale and _INTERNAL_IDENTIFIER_RE.search(draft.rationale):
        return SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM, "internal_identifier_in_rationale"

    return None, None


def check_draft_code_guard(
    draft: RewriteDraft,
    *,
    allowed_skill_ids: set[str],
    taxonomy: SkillTaxonomy,
) -> SuggestionGuardStatus | None:
    """Return a DOWNGRADED_* status if the draft violates code guards, else None."""
    status, _ = check_draft_code_guard_with_reason(
        draft,
        allowed_skill_ids=allowed_skill_ids,
        taxonomy=taxonomy,
    )
    return status
