"""PII redaction before passage storage and before sending text to Bedrock (NFR6)."""

from __future__ import annotations

import re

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
    r"phone|mobile|tel|telephone|email|e-mail|portfolio|website|linkedin|github)\s*[:\-]\s*.*$"
)
_INLINE_AGE_RE = re.compile(
    r"(?i)\b(?:age\s*[:\-]?\s*\d{1,2}|\d{1,2}\s*(?:years?\s+old|y/?o))\b"
)
_INLINE_GENDER_RE = re.compile(
    r"(?i)\b(?:gender|sex)\s*[:\-]?\s*(?:male|female|man|woman|non-?binary|other)\b|"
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
        "engineer",
        "developer",
        "architect",
        "manager",
        "backend",
        "frontend",
        "fullstack",
        "software",
        "senior",
        "junior",
        "lead",
    }
)


def detect_header_name(text: str) -> str | None:
    """Heuristically detect a standalone candidate name on the very first non-empty line."""
    for raw_line in text.splitlines()[:3]:
        line = raw_line.strip()
        if not line:
            continue
        words = line.split()
        if 2 <= len(words) <= 4 and all(
            re.fullmatch(r"[A-Z][a-zA-Z'\-\.]+", w) for w in words
        ):
            lower_words = {w.lower().rstrip(".") for w in words}
            if not (lower_words & _SECTION_HEADING_KEYWORDS):
                return line
        break
    return None


def redact_pii(text: str, *, extra_names: list[str] | None = None) -> str:
    """Remove emails, phones, URLs, addresses, age, gender and the given known names from text."""
    if not text:
        return ""

    result = text

    # Strip explicit labeled PII lines (e.g. "Address: ...", "DOB: ...", "Gender: ...")
    result = _LABELED_PII_LINE_RE.sub("", result)

    # Strip emails, URLs, phones, street addresses, inline age/gender
    result = _EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _URL_RE.sub("[REDACTED_URL]", result)
    result = _PHONE_RE.sub("[REDACTED_PHONE]", result)
    result = _STREET_ADDRESS_RE.sub("[REDACTED_ADDRESS]", result)
    result = _INLINE_AGE_RE.sub("[REDACTED_AGE]", result)
    result = _INLINE_GENDER_RE.sub("[REDACTED_GENDER]", result)

    # Strip known candidate names if provided
    # The header name is detected once on the full CV text by the caller (never per passage:
    # a passage starting with e.g. "Payment Gateway Service" is not a name).
    for name in extra_names or []:
        cleaned = name.strip()
        if len(cleaned) >= 3:
            result = re.sub(
                rf"(?i)\b{re.escape(cleaned)}\b",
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
