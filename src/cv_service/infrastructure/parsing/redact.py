"""PII redaction before passage storage and before sending text to Bedrock (NFR6)."""

from __future__ import annotations

import re
import unicodedata

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s,;)\]>]+|"
    r"\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\."
    r"(?:github\.io|gitlab\.io|vercel\.app|netlify\.app|pages\.dev|herokuapp\.com)"
    r"(?:/[^\s,;)\]>]*)?|"
    r"\b(?:[A-Za-z0-9-]+\.)*(?:linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|"
    r"twitter\.com|x\.com|medium\.com|dev\.to|behance\.net|dribbble\.com)/[^\s,;)\]>]+|"
    r"\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\."
    r"(?:com|org|dev|me|app|site|xyz|co|vn|info|tech)/[^\s,;)\]>]+",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)\d{3,4}[\s.-]?\d{3,4}(?!\w)"
)
_LABELED_PII_LINE_RE = re.compile(
    r"(?im)^\s*(?:full\s+name|name|candidate\s+name|address|home\s+address|location|"
    r"date\s+of\s+birth|dob|birth\s*date|age|gender|sex|nationality|marital\s+status|"
    r"phone|mobile|tel|telephone|email|e-mail|portfolio|website|linkedin|github|"
    r"họ\s*(?:và\s*)?tên|ngày\s+sinh|năm\s+sinh|địa\s+chỉ|giới\s+tính|"
    r"số\s+điện\s+thoại|điện\s+thoại|sđt|quốc\s+tịch|tình\s+trạng\s+hôn\s+nhân)\s*[:\-]\s*.*$"
)
_LABELED_NAME_EXTRACT_RE = re.compile(
    r"(?im)^\s*(?:full\s+name|name|candidate\s+name|họ\s*(?:và\s*)?tên)\s*[:\-]\s*(.+?)\s*$"
)
_DOB_LABEL = r"(?:date\s+of\s+birth|birth\s*date|dob|ngày\s+sinh|năm\s+sinh)"
_DOB_DATE = (
    r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s+\d{4})"
)
# Matches birth dates where the label follows the value on the same line or sits on an adjacent
# line (e.g. "15/08/2001 Birth date", "15/08/2001\nBirth date", or "Ngày sinh\n15/08/2001").
_DOB_VALUE_THEN_LABEL_RE = re.compile(
    rf"(?i)(?:^|(?<=\s)){_DOB_DATE}\s*(?:[-–—:,|()]|\n)?\s*{_DOB_LABEL}\b[)\s]*"
)
_DOB_LABEL_THEN_NEXT_LINE_RE = re.compile(rf"(?im)^\s*{_DOB_LABEL}\s*[:\-]?\s*\n\s*{_DOB_DATE}\s*$")
_INLINE_AGE_RE = re.compile(r"(?i)\b(?:age\s*[:\-]?\s*\d{1,2}|\d{1,2}\s*(?:years?\s+old|y/?o))\b")
_INLINE_GENDER_RE = re.compile(
    r"(?i)\b(?:gender|sex|giới\s+tính)\s*[:\-]?\s*(?:male|female|man|woman|non-?binary|other|nam|nữ)\b|"
    r"\b(?:male|female)\s*,\s*\d{2}\b"
)
_STREET_ADDRESS_RE = re.compile(
    r"(?i)\b\d{1,5}\s+[A-Za-z0-9.\- ]{2,40}\s+"
    r"(?:street|st\.?|avenue|ave\.?|road|rd\.?|boulevard|blvd\.?|lane|ln\.?|drive|dr\.?|"
    r"way|court|ct\.?|plaza|ward|district)\b(?:[,\s]+[A-Za-z0-9.\- ]{2,30})*"
)

_SECTION_HEADING_KEYWORDS = frozenset(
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
        "objective",
        "about",
        "contact",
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
        "software",
        "senior",
        "junior",
        "lead",
        "devops",
        "sre",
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
    }
)

_NAME_WORD_RE = re.compile(
    r"^[A-Za-z\u00C0-\u024F\u1E00-\u1EFF][A-Za-z\u00C0-\u024F\u1E00-\u1EFF'\-\.]*$"
)


def _strip_diacritics(text: str) -> str:
    """Return an ASCII-folded version of text (including Vietnamese đ/Đ -> d/D)."""
    nfd = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in nfd if not unicodedata.combining(ch))
    return stripped.replace("đ", "d").replace("Đ", "D")


def _is_name_word(word: str) -> bool:
    if not _NAME_WORD_RE.fullmatch(word):
        return False
    # Accept Title-Case ("Nguyễn", "Taylor") or ALL-CAPS ("NGUYỄN", "TAYLOR").
    return word[0].isupper() and (word.isupper() or not any(ch.isupper() for ch in word[1:]))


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
    }
)
_VN_PLACE_RE = re.compile(r"^(?:tp\.?\s*)?(?:ho chi minh|ha noi|ha nam|ha tinh|ha giang|thai )")
_CONTACT_CUT_RE = re.compile(
    r"(?i)\s*(?:[|,•·(]|\s[-–—]\s|\b(?:e-?mail|mobile|phone|tel|linkedin|github|curriculum|resume|"
    r"cv)\b|\S+@\S+|\+?\d).*$"
)
_MAX_HEADER_LINES = 15


def _name_candidate(line: str) -> str | None:
    """Return the part of a line that has the shape of a person's name, if any."""
    cleaned = _CONTACT_CUT_RE.sub("", line.lstrip("#*_ \t")).strip(" *_:")
    words = cleaned.split()
    if 2 <= len(words) <= 5 and all(_is_name_word(w) for w in words):
        return cleaned
    return None


def _matches_email(name: str, email_users: list[str]) -> bool:
    """Return True if an e-mail address in the CV is built from this name."""
    words = [re.sub(r"[^a-z]", "", w) for w in _strip_diacritics(name).lower().split()]
    return any(
        sum(1 for w in words if len(w) >= 3 and w in user) >= 2
        or any(len(w) >= 4 and w in user and w in (words[0], words[-1]) for w in words)
        for user in email_users
    )


def detect_header_name(text: str) -> str | None:
    """Heuristically detect the candidate's name in the full CV text.

    In order of confidence: a labelled name, a name-shaped line that matches an e-mail address
    (anywhere, since a two-column CV may put the contact block last), a Vietnamese full name near
    the top, then a name-shaped line that is one of the first two.
    """
    lines = [ln.strip() for ln in unicodedata.normalize("NFC", text).splitlines() if ln.strip()]
    for line in lines:
        labeled = _LABELED_NAME_EXTRACT_RE.match(line)
        if labeled and (candidate := _name_candidate(labeled.group(1))):
            return candidate

    candidates = [(i, c) for i, line in enumerate(lines) if (c := _name_candidate(line))]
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
        below_heading = i == 1 and _has_heading_word(lines[0])
        if i < 2 and not below_heading and not _has_heading_word(candidate):
            return candidate
    return None


def _has_heading_word(line: str) -> bool:
    return any(w.lower().rstrip(".") in _SECTION_HEADING_KEYWORDS for w in line.split())


def redact_pii(text: str, *, extra_names: list[str] | None = None) -> str:
    """Remove emails, phones, URLs, addresses, DOBs, age, gender and known names from text."""
    if not text:
        return ""

    result = unicodedata.normalize("NFC", text)

    # Strip explicit labeled PII lines (e.g. "Address: ...", "DOB: ...", "Ngày sinh: ...")
    result = _LABELED_PII_LINE_RE.sub("", result)
    # Strip birth dates where label follows value or sits on an adjacent line
    result = _DOB_LABEL_THEN_NEXT_LINE_RE.sub("", result)
    result = _DOB_VALUE_THEN_LABEL_RE.sub("", result)

    # Strip emails, URLs, phones, street addresses, inline age/gender
    result = _EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _URL_RE.sub("[REDACTED_URL]", result)
    result = _PHONE_RE.sub("[REDACTED_PHONE]", result)
    result = _STREET_ADDRESS_RE.sub("[REDACTED_ADDRESS]", result)
    result = _INLINE_AGE_RE.sub("[REDACTED_AGE]", result)
    result = _INLINE_GENDER_RE.sub("[REDACTED_GENDER]", result)

    # Strip known candidate names (including case variants and without-diacritics variants).
    # The header name is detected once on the full CV text by the caller (never per passage:
    # a passage starting with e.g. "Payment Gateway Service" is not a name).
    seen_variants: set[str] = set()
    for name in extra_names or []:
        cleaned = unicodedata.normalize("NFC", name.strip())
        if len(cleaned) < 3:
            continue
        for variant in (cleaned, _strip_diacritics(cleaned)):
            key = variant.lower()
            if len(variant) >= 3 and key not in seen_variants:
                seen_variants.add(key)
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
