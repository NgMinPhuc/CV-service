"""PII redaction before passage storage and before sending text to Bedrock (NFR6)."""

from __future__ import annotations

import re
import unicodedata

# Bounded quantifiers throughout to guarantee linear-time matching on adversarial inputs (S1).
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,4}\.[A-Za-z]{2,16}\b"
)
_OBFUSCATED_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]{1,64}\s*(?:\(at\)|\[at\]|@)\s*"
    r"[A-Za-z0-9-]{1,63}(?:\s*(?:\.|\[dot\]|\(dot\))\s*[A-Za-z0-9-]{1,63}){0,3}"
    r"\s*(?:\.|\[dot\]|\(dot\))\s*[A-Za-z]{2,16}\b",
    re.IGNORECASE,
)

# Schemes, www, personal hosting, and social/profile platforms (bounded to prevent ReDoS).
# Generic domain.com/path is intentionally excluded so product names (Booking.com/partner,
# Amazon.com/aws, docker.com/compose, Cake.vn/loans) remain intact in experience text (M4).
_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s,;)\]>]{1,200}|"
    r"\b[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,3}\."
    r"(?:github\.io|gitlab\.io|vercel\.app|netlify\.app|pages\.dev|herokuapp\.com)"
    r"(?:/[^\s,;)\]>]{0,120})?|"
    r"\b(?:[A-Za-z0-9-]{1,63}\.){0,2}(?:linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|"
    r"twitter\.com|x\.com|medium\.com|dev\.to|behance\.net|dribbble\.com|"
    r"facebook\.com|fb\.com|t\.me|leetcode\.com|kaggle\.com|instagram\.com)"
    r"/[^\s,;)\]>]{1,120}|"
    r"\b(?:[A-Za-z0-9-]{1,63}\.){0,2}stackoverflow\.com/users/[^\s,;)\]>]{1,120}|"
    r"\b(?:[A-Za-z0-9-]{1,63}\.){0,2}youtube\.com/@[^\s,;)\]>]{1,80}|"
    r"\b[A-Za-z0-9-]{1,63}\.(?:dev|me)/[^\s,;)\]>]{1,120}|"
    r"(?<![A-Za-z0-9/])in/[A-Za-z0-9._-]{2,60}\b",
    re.IGNORECASE,
)

# Bare personal domains (no scheme, no path) redacted only in contact-like lines/areas.
_BARE_PERSONAL_DOMAIN_RE = re.compile(
    r"\b([A-Za-z0-9-]{2,40})\.(dev|io|me|id\.vn|net\.tr)\b(?!/[A-Za-z])",
    re.IGNORECASE,
)
_TECH_BARE_DOMAINS = frozenset({"socket.io", "draw.io", "fly.io", "deno.dev", "web.dev"})

# Candidate phone patterns (validated by _is_valid_phone to avoid false positives like years/ports).
_PHONE_LABEL_PREFIX = (
    r"(?:phone|mobile|tel|telephone|sđt|số\s+điện\s+thoại|điện\s+thoại|zalo|whatsapp|viber|hotline)"
)
_LABELED_PHONE_RE = re.compile(
    rf"(?i)\b({_PHONE_LABEL_PREFIX})\s*[:.\-]?\s*(\(?\+?\d[\d\s().\-]{{6,20}}\d)(?!\w)"
)
_PHONE_CANDIDATE_RE = re.compile(
    r"(?<![\w.])(?:"
    r"\(\+\d{1,3}\)[\s.\-]?\d[\d\s().\-]{5,18}\d|"
    r"\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?[\d\s().\-]{5,18}\d|"
    r"\(0\d{1,3}\)[\s.\-]?\d[\d\s().\-]{5,14}\d|"
    r"\(\d{3}\)[\s.\-]?\d{3}[\s.\-]\d{4}|"
    r"0\d{1,3}[\s.\-]?\d{2,4}[\s.\-]?\d{2,4}(?:[\s.\-]?\d{2,4})?|"
    r"84[\s.\-]\d{2,3}[\s.\-]\d{3}[\s.\-]\d{3,4}|"
    r"\d{3}[.\-]\d{3}[.\-]\d{4}|"
    r"[2-9]\d{9}"
    r")(?!\w)"
)
_PHONE_RE = _PHONE_CANDIDATE_RE
_NON_PHONE_BEFORE_RE = re.compile(
    r"(?i)(?:iso|rfc|ports?|order\s+id|budget|commit|sla|cuda|v|version|id|#)\s*[:.\-]?\s*$"
)
_NON_PHONE_AFTER_RE = re.compile(
    r"(?i)^\s*(?:vnd|usd|eur|gbp|jpy|%|users|requests|records|ms|px|mb|gb|kb)\b"
)
_YEAR_SEQ_RE = re.compile(r"^(?:19|20)\d{2}[\s.\-–—]+(?:19|20)\d{2}")

_LABELED_PII_LINE_RE = re.compile(
    r"(?im)^\s*(?:full\s+name|name|candidate\s+name|address|home\s+address|location|"
    r"date\s+of\s+birth|d\.o\.b\.?|dob|birth\s*date|born(?:\s+on)?|age|gender|sex|"
    r"nationality|marital\s+status|phone|mobile|tel|telephone|email|e-mail|"
    r"portfolio|website|linkedin|github|facebook|telegram|skype|zalo|"
    r"passport(?:\s+no\.?)?|cccd|cmnd|"
    r"họ\s*(?:và\s*)?tên|ngày\s+(?:tháng\s+năm\s+)?sinh|năm\s+sinh|sinh\s+ngày|"
    r"quê\s+quán|nơi\s+sinh|địa\s+chỉ(?:\s+liên\s+hệ)?|chỗ\s+ở(?:\s+hiện\s+tại)?|"
    r"giới\s+tính|số\s+điện\s+thoại|điện\s+thoại|sđt|quốc\s+tịch|tình\s+trạng\s+hôn\s+nhân)"
    r"\s*[:\-–—]\s*[^\n]{0,200}$"
)
_LABELED_NAME_EXTRACT_RE = re.compile(
    r"(?im)^\s*(?:full\s+name|name|candidate\s+name|họ\s*(?:và\s*)?tên)\s*[:\-]\s*(.{1,100}?)\s*$"
)

_DOB_LABEL = (
    r"(?:date\s+of\s+birth|birth\s*date|d\.o\.b\.?|dob|born(?:\s+on)?|"
    r"ngày\s+(?:tháng\s+năm\s+)?sinh|năm\s+sinh|sinh\s+ngày)"
)
_DOB_DATE = (
    r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]{0,6}\.?\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]{0,6}\.?,?\s+\d{4})"
)
# Matches inline labeled DOB (e.g. "Sinh ngày 15/08/2001", "Born on 15/08/2001", "| DOB: ...")
_DOB_INLINE_LABEL_RE = re.compile(rf"(?i)(?:^|(?<=[\s|,])){_DOB_LABEL}\s*[:\-–—]?\s*{_DOB_DATE}")
# Matches birth dates where the label follows the value or sits on an adjacent line
_DOB_VALUE_THEN_LABEL_RE = re.compile(
    rf"(?i)(?:^|(?<=\s)){_DOB_DATE}\s{{0,3}}(?:[-–—:,|()]|\n)?\s{{0,3}}{_DOB_LABEL}\b[)\s]{{0,3}}"
)
_DOB_LABEL_THEN_NEXT_LINE_RE = re.compile(
    rf"(?im)^\s*{_DOB_LABEL}\s*[:\-–—]?\s*\n\s*{_DOB_DATE}\s*$"
)
_INLINE_AGE_RE = re.compile(r"(?i)\b(?:age\s*[:\-]?\s*\d{1,2}|\d{1,2}\s*(?:years?\s+old|y/?o))\b")
_INLINE_GENDER_RE = re.compile(
    r"(?i)\b(?:gender|sex|giới\s+tính)\s*[:\-]?\s*(?:male|female|man|woman|non-?binary|other|nam|nữ)\b|"
    r"\b(?:male|female)\s*,\s*\d{2}\b"
)
_INLINE_ID_RE = re.compile(
    r"(?i)\b(?:cccd|cmnd)\s*[:\-]?\s*\d{9,12}\b|"
    r"\bpassport(?:\s+no\.?)?\s*[:\-]?\s*[A-Za-z0-9]{6,12}\b"
)
_INLINE_IM_RE = re.compile(
    r"(?i)\b(?:telegram|skype|zalo|linkedin|github|facebook)\s*[:\-]\s*@?[A-Za-z0-9._:/-]{2,80}"
)

# Strict street address: house number + 1-3 capitalized name-like words + street suffix (M3).
# Avoids matching prose like "Built 3 services the team drive to adoption".
_STREET_ADDRESS_RE = re.compile(
    r"\b\d{1,5}[A-Za-z]?\s+(?:[A-Z][A-Za-z0-9.\-]{1,20}\s+){1,3}"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Lane|Ln\.?|Drive|Dr\.?|"
    r"Way|Court|Ct\.?|Plaza|Ward|District)\b(?:,\s*[A-Z][A-Za-z0-9.\- ]{1,25}){0,2}"
)
# Vietnamese street/ward address patterns
_VN_ADDRESS_RE = re.compile(
    r"(?i)\b(?:số\s+\d{1,5}[A-Za-z]?(?:/\d{1,4})?\s+)?(?:ngõ\s+\d{1,4}\s+)?"
    r"(?:đường|phố)\s+[^\n,;]{2,35}(?:,\s*[^\n,;]{2,25}){0,3}|"
    r"\b\d{1,5}[A-Za-z]?\s+[A-Z\u00C0-\u024F\u1E00-\u1EFF][^\n,;]{2,30},\s*"
    r"(?:quận|q\.|huyện|phường|p\.|tp\.?\s*hcm|hà\s+nội|đà\s+nẵng)\b[^\n]{0,40}"
)

_BODY_SECTION_HEADINGS = frozenset(
    {
        "summary",
        "profile",
        "experience",
        "work",
        "employment",
        "projects",
        "project",
        "skills",
        "technical",
        "education",
        "certifications",
        "awards",
        "publications",
        "languages",
        "interests",
        "research",
        "objective",
        "about",
        "contact",
    }
)

_SECTION_HEADING_KEYWORDS = _BODY_SECTION_HEADINGS | frozenset(
    {
        "resume",
        "curriculum",
        "vitae",
        "engineer",
        "developer",
        "architect",
        "manager",
        "director",
        "analyst",
        "designer",
        "specialist",
        "consultant",
        "scientist",
        "intern",
        "fresher",
        "student",
        "backend",
        "frontend",
        "fullstack",
        "full",
        "stack",
        "software",
        "senior",
        "junior",
        "lead",
        "devops",
        "sre",
        "ios",
        "android",
        "mobile",
        "data",
        "web",
        "cloud",
        "service",
        "gateway",
        "system",
        "platform",
        "application",
        "university",
        "college",
        "institute",
        "company",
        "corp",
        "inc",
        "ltd",
        "llc",
        "tnhh",
        "react",
        "native",
        "visual",
        "studio",
        "code",
        "payment",
        "hub",
        "building",
        "things",
        "ai",
    }
)

_TITLE_STOP_WORDS = frozenset(
    {
        "senior",
        "junior",
        "lead",
        "staff",
        "principal",
        "backend",
        "frontend",
        "fullstack",
        "full",
        "software",
        "engineer",
        "developer",
        "architect",
        "manager",
        "analyst",
        "designer",
        "scientist",
        "intern",
        "fresher",
        "ios",
        "android",
        "devops",
        "data",
        "web",
        "mobile",
        "cloud",
        "qa",
        "tester",
        "phd",
        "msc",
        "bsc",
    }
)

_NAME_PARTICLES = frozenset(
    {"de", "la", "del", "da", "di", "du", "van", "von", "der", "den", "al", "el", "bin", "binti"}
)

_NAME_WORD_RE = re.compile(
    r"^[A-Za-z\u00C0-\u024F\u1E00-\u1EFF][A-Za-z\u00C0-\u024F\u1E00-\u1EFF'\-\.]{0,30}$"
)
_SPACED_NAME_RE = re.compile(
    r"^(?:[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]\s+){3,}[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]$"
)
_HONORIFIC_PREFIX_RE = re.compile(r"^(?:dr|mr|mrs|ms|prof)\.?\s+", re.IGNORECASE)
_CREDENTIAL_SUFFIX_RE = re.compile(
    r",?\s*\b(?:phd|ph\.d\.?|msc|m\.sc\.?|bsc|mba|md)\b\.?$", re.IGNORECASE
)
_NICKNAME_PARENS_RE = re.compile(r"\s*\(([^)]{1,25})\)\s*")
_PRONOUNS_SET = frozenset({"she/her", "he/him", "they/them", "she/they", "he/they"})


def _strip_diacritics(text: str) -> str:
    """Return an ASCII-folded version of text (including Vietnamese đ/Đ -> d/D)."""
    nfd = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in nfd if not unicodedata.combining(ch))
    return stripped.replace("đ", "d").replace("Đ", "D")


def _is_name_word(word: str, *, allow_particle: bool = False) -> bool:
    if not _NAME_WORD_RE.fullmatch(word):
        return False
    if allow_particle and word.lower() in _NAME_PARTICLES:
        return True
    if word.isupper():
        return True
    # Allow hyphenated or apostrophe Title-Case ("Mary-Jane", "O'Neil")
    parts = re.split(r"[-']", word)
    return all((not p) or (p[0].isupper() and not any(ch.isupper() for ch in p[1:])) for p in parts)


# Common Vietnamese family names (without diacritics), used to accept a name line that would
# otherwise look like any other capitalised line.
_VN_SURNAMES = frozenset(
    {
        "nguyen",
        "tran",
        "le",
        "pham",
        "hoang",
        "huynh",
        "phan",
        "vu",
        "vo",
        "dang",
        "bui",
        "do",
        "ho",
        "ngo",
        "duong",
        "ly",
        "trinh",
        "dinh",
        "truong",
        "lam",
        "mai",
        "cao",
        "luong",
        "luu",
        "ta",
        "to",
        "ha",
        "chau",
        "quach",
        "thai",
        "doan",
        "phung",
        "trieu",
    }
)
_VN_PLACE_RE = re.compile(r"^(?:tp\.?\s*)?(?:ho chi minh|ha noi|ha nam|ha tinh|ha giang|thai )")
_CONTACT_CUT_RE = re.compile(
    r"(?i)\s*(?:[|,•·]|\s[-–—]\s|\b(?:e-?mail|mobile|phone|tel|linkedin|github|curriculum|resume|"
    r"cv)\b|\S{1,64}@\S{1,64}|\+?\d).*$"
)
_MAX_HEADER_LINES = 15


def _collapse_spaced_letters(text: str) -> str:
    if _SPACED_NAME_RE.match(text):
        groups = re.split(r"\s{2,}", text)
        return " ".join("".join(g.split()) for g in groups)
    return text


def _name_candidate(line: str) -> str | None:
    """Return the part of a line that has the shape of a person's name, if any."""
    if len(line) > 200:
        return None
    # Cut at emoji / symbol characters (e.g. "Jane Doe 📧 jane@x.com")
    cleaned = "".join("\x00" if unicodedata.category(c) == "So" else c for c in line).split(
        "\x00", 1
    )[0]
    cleaned = cleaned.lstrip("#*_ \t")
    cleaned = _HONORIFIC_PREFIX_RE.sub("", cleaned)
    cleaned = _CREDENTIAL_SUFFIX_RE.sub("", cleaned)
    # Strip parenthetical nicknames/pronouns like "JOHN (JOSH) DOE" or "Jane Doe (she/her)"
    cleaned = _NICKNAME_PARENS_RE.sub(" ", cleaned)
    cleaned = _CONTACT_CUT_RE.sub("", cleaned).strip(" *_:")
    cleaned = _collapse_spaced_letters(cleaned)
    words = cleaned.split()
    if not words:
        return None
    # Trim trailing job title words on the same line (e.g. "Nguyễn Văn An Backend Developer")
    trimmed: list[str] = []
    for idx, w in enumerate(words):
        if idx >= 2 and _strip_diacritics(w).lower().rstrip(".") in _TITLE_STOP_WORDS:
            break
        trimmed.append(w)
    words = trimmed
    if 2 <= len(words) <= 5 and all(
        _is_name_word(w, allow_particle=(0 < i < len(words) - 1)) for i, w in enumerate(words)
    ):
        return " ".join(words)
    return None


def _matches_email(name: str, email_users: list[str]) -> bool:
    """Return True if an e-mail address in the CV is built from this name."""
    words = [re.sub(r"[^a-z]", "", w) for w in _strip_diacritics(name).lower().split()]
    words = [w for w in words if w]
    if not words:
        return False
    return any(
        sum(1 for w in words if len(w) >= 3 and w in user) >= 2
        or any(len(w) >= 4 and w in user and w in (words[0], words[-1]) for w in words)
        for user in email_users
    )


def _is_body_section_heading(line: str) -> bool:
    words = [w.lower().rstrip(":.") for w in line.split()]
    return bool(words) and all(w in _BODY_SECTION_HEADINGS for w in words)


def detect_header_name(text: str) -> str | None:
    """Heuristically detect the candidate's name in the full CV text.

    In order of confidence: a labelled name, a name-shaped line that matches an e-mail address
    (anywhere, since a two-column CV may put the contact block last), a Vietnamese full name near
    the top, then a name-shaped line near the top (skipping CV titles or job-title lines).
    """
    lines = [ln.strip() for ln in unicodedata.normalize("NFC", text).splitlines() if ln.strip()]
    for line in lines:
        labeled = _LABELED_NAME_EXTRACT_RE.match(line)
        if labeled and (candidate := _name_candidate(labeled.group(1))):
            return candidate

    candidates: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if c := _name_candidate(line):
            candidates.append((i, c))
        # Name split over two adjacent lines near the top (e.g. "Jane\nDoe\nEngineer")
        elif i < 4 and i + 1 < len(lines):
            w1 = line.strip("#*_ \t")
            w2 = lines[i + 1].strip("#*_ \t")
            if (
                len(w1.split()) == 1
                and 1 <= len(w2.split()) <= 2
                and _is_name_word(w1)
                and all(_is_name_word(w) for w in w2.split())
                and not _has_heading_word(w1)
                and not _has_heading_word(w2)
            ):
                candidates.append((i, f"{w1} {w2}"))

    email_users = [
        re.sub(r"[^a-z]", "", m.group(0).split("@")[0].lower()) for m in _EMAIL_RE.finditer(text)
    ]
    for _, candidate in candidates:
        if not _has_heading_word(candidate) and _matches_email(candidate, email_users):
            return candidate
    for i, candidate in candidates:
        folded = _strip_diacritics(candidate).lower()
        if (
            i < _MAX_HEADER_LINES
            and folded.split()[0] in _VN_SURNAMES
            and not _VN_PLACE_RE.match(folded)
        ):
            return candidate
    for i, candidate in candidates:
        below_body_heading = i >= 1 and _is_body_section_heading(lines[0])
        if i < 3 and not below_body_heading and not _has_heading_word(candidate):
            return candidate
    return None


def _has_heading_word(line: str) -> bool:
    return any(
        _strip_diacritics(w).lower().rstrip(".") in _SECTION_HEADING_KEYWORDS for w in line.split()
    )


def _is_valid_phone(raw: str, before: str, after: str) -> bool:
    digits = re.sub(r"\D", "", raw)
    if not (9 <= len(digits) <= 15):
        return False
    if _YEAR_SEQ_RE.match(raw):
        return False
    if _NON_PHONE_BEFORE_RE.search(before):
        return False
    if _NON_PHONE_AFTER_RE.search(after):
        return False
    # Reject space-separated 4-digit numbers like "8000 8080 9090" or "2018 2019 2020"
    parts = raw.strip().split()
    if len(parts) >= 3 and all(p.isdigit() and len(p) == 4 for p in parts):
        return False
    if raw.startswith(("+", "(+")):
        return 9 <= len(digits) <= 15
    if raw.startswith(("0", "(0")):
        return 9 <= len(digits) <= 11
    if raw.startswith("84"):
        return len(digits) in (10, 11)
    # US 10-digit (e.g. 415.555.0132, (555) 010-2296) or standalone 10-digit subscriber number
    return len(digits) == 10


_CONTACT_CONTEXT_RE = re.compile(
    r"(?i)\[REDACTED_(?:EMAIL|URL|ADDRESS|PHONE)\]|\b(?:email|e-mail|linkedin|github|contact|"
    r"portfolio|website|phone|mobile|tel)\b|@"
)
_BARE_INTL_PHONE_RE = re.compile(
    r"(?<![\w.])[1-9]\d{1,2}[\s.\-]\d{2,4}[\s.\-]\d{3,4}[\s.\-]\d{3,4}(?!\w)"
)


def _redact_phones(text: str) -> str:
    def _labeled_sub(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(2))
        if 8 <= len(digits) <= 15:
            return "[REDACTED_PHONE]"
        return m.group(0)

    text = _LABELED_PHONE_RE.sub(_labeled_sub, text)

    def _cand_sub(m: re.Match[str]) -> str:
        raw = m.group(0)
        start, end = m.span()
        before = text[max(0, start - 20) : start]
        after = text[end : min(len(text), end + 20)]
        if _is_valid_phone(raw, before, after):
            return "[REDACTED_PHONE]"
        return raw

    text = _PHONE_CANDIDATE_RE.sub(_cand_sub, text)

    def _bare_intl_sub(m: re.Match[str]) -> str:
        raw = m.group(0)
        start, end = m.span()
        before = text[max(0, start - 20) : start]
        after = text[end : min(len(text), end + 20)]
        if _YEAR_SEQ_RE.match(raw) or _NON_PHONE_BEFORE_RE.search(before):
            return raw
        if _NON_PHONE_AFTER_RE.search(after):
            return raw
        digits = re.sub(r"\D", "", raw)
        if not (10 <= len(digits) <= 14):
            return raw
        window = text[max(0, start - 300) : min(len(text), end + 300)]
        if _CONTACT_CONTEXT_RE.search(window):
            return "[REDACTED_PHONE]"
        return raw

    return _BARE_INTL_PHONE_RE.sub(_bare_intl_sub, text)


def _redact_bare_personal_domains(text: str) -> str:
    """Redact bare personal domains (e.g. janedoe.dev) on contact-like lines only (M4)."""
    out_lines: list[str] = []
    for line in text.splitlines():
        words = line.split()
        is_contact_line = len(words) <= 5 or bool(
            re.search(r"(?i)\b(?:portfolio|website|site|blog|contact)\b|\|", line)
        )
        if is_contact_line:

            def _sub_domain(m: re.Match[str]) -> str:
                full = m.group(0).lower()
                if full in _TECH_BARE_DOMAINS:
                    return m.group(0)
                return "[REDACTED_URL]"

            line = _BARE_PERSONAL_DOMAIN_RE.sub(_sub_domain, line)
        out_lines.append(line)
    return "\n".join(out_lines)


def _build_name_variants(name: str) -> list[str]:
    """Return full-name variants (diacritics + ASCII) and initial forms like 'D. Surname'."""
    cleaned = unicodedata.normalize("NFC", name.strip())
    if len(cleaned) < 3:
        return []
    variants: list[str] = []
    seen: set[str] = set()

    def _add(v: str) -> None:
        key = v.lower()
        if len(v) >= 3 and key not in seen:
            seen.add(key)
            variants.append(v)

    for base in (cleaned, _strip_diacritics(cleaned)):
        _add(base)
        parts = base.split()
        if len(parts) >= 2 and len(parts[-1]) >= 3:
            # Initial + Surname, e.g. "D. Surname"
            first_initial = parts[0][0]
            _add(f"{first_initial}. {parts[-1]}")
            if len(parts) >= 3:
                initials = " ".join(f"{p[0]}." for p in parts[:-1])
                _add(f"{initials} {parts[-1]}")
    return variants


def redact_pii(text: str, *, extra_names: list[str] | None = None) -> str:
    """Remove emails, phones, URLs, addresses, DOBs, age, gender and known names from text."""
    if not text:
        return ""

    result = unicodedata.normalize("NFC", text)

    # Strip explicit labeled PII lines (e.g. "Address: ...", "DOB: ...", "Ngày sinh: ...")
    result = _LABELED_PII_LINE_RE.sub("", result)
    # Strip birth dates (inline, value-then-label, or adjacent line)
    result = _DOB_LABEL_THEN_NEXT_LINE_RE.sub("", result)
    result = _DOB_VALUE_THEN_LABEL_RE.sub("", result)
    result = _DOB_INLINE_LABEL_RE.sub("", result)

    # Strip emails (standard + obfuscated), URLs, bare personal domains in contact lines,
    # phones, street/VN addresses, IDs, IM handles, inline age/gender
    result = _EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _OBFUSCATED_EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _URL_RE.sub("[REDACTED_URL]", result)
    result = _redact_bare_personal_domains(result)
    result = _redact_phones(result)
    result = _VN_ADDRESS_RE.sub("[REDACTED_ADDRESS]", result)
    result = _STREET_ADDRESS_RE.sub("[REDACTED_ADDRESS]", result)
    result = _INLINE_ID_RE.sub("[REDACTED_ID]", result)
    result = _INLINE_IM_RE.sub("[REDACTED_URL]", result)
    result = _INLINE_AGE_RE.sub("[REDACTED_AGE]", result)
    result = _INLINE_GENDER_RE.sub("[REDACTED_GENDER]", result)

    # Strip known candidate names (case-insensitive, diacritic-stripped, and initial forms).
    for name in extra_names or []:
        for variant in _build_name_variants(name):
            result = re.sub(
                rf"(?i)(?<![\w\u0300-\u036f]){re.escape(variant)}(?![\w\u0300-\u036f])",
                "[REDACTED_NAME]",
                result,
            )

    # Collapse excessive blank lines and spaces
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in result.splitlines()]
    collapsed: list[str] = []
    prev_blank = False
    for line in lines:
        if not line:
            if not prev_blank and collapsed:
                collapsed.append("")
            prev_blank = True
        else:
            collapsed.append(line)
            prev_blank = False
    return "\n".join(collapsed).strip()
