"""PDF, DOCX, and plain text CV extraction with size limits and heading-based sectioning."""

from __future__ import annotations

import io
import re
import unicodedata

from docx import Document
from pypdf import PdfReader

from cv_service.domain.errors import InvalidInputError
from cv_service.domain.models import CvFileFormat

# Patterns match diacritic-stripped, case-insensitive headings (English + Vietnamese).
_SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "summary",
        re.compile(
            r"^(?:professional\s+summary|executive\s+summary|summary|profile|about(?:\s+me)?|"
            r"career\s+objective|objective|personal\s+statement|overview|introduction|"
            r"muc\s+tieu(?:\s+nghe\s+nghiep)?|gioi\s+thieu(?:\s+ban\s+than)?|"
            r"tom\s+tat|so\s+luoc|thong\s+tin\s+chung|ve\s+ban\s+than)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(?:work\s+experience|professional\s+experience|relevant\s+experience|"
            r"working\s+experience|experience|employment(?:\s+history)?|"
            r"career\s+history|work\s+history|internships?|"
            r"kinh\s+nghiem(?:\s+(?:lam\s+viec|cong\s+tac|chuyen\s+mon))?|"
            r"qua\s+trinh\s+lam\s+viec|lich\s+su\s+lam\s+viec|thuc\s+tap)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(?:selected\s+projects|personal\s+projects|key\s+projects|side\s+projects|"
            r"notable\s+projects|projects|project\s+portfolio|open[\s-]source(?:\s+projects)?|"
            r"(?:cac\s+)?du\s+an(?:\s+(?:ca\s+nhan|tieu\s+bieu|da\s+tham\s+gia|"
            r"tham\s+gia|noi\s+bat))?)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(?:technical\s+skills|core\s+skills|skills(?:\s*(?:&|and)\s*technologies)?|"
            r"technologies|tech\s+stack|competencies|core\s+competencies|"
            r"programming\s+languages|tools\s*(?:&|and)\s*technologies|"
            r"ky\s+nang(?:\s+(?:chuyen\s+mon|ky\s+thuat|mem))?|cong\s+nghe|chuyen\s+mon)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "education",
        re.compile(
            r"^(?:education(?:\s*(?:&|and)\s*training)?|academic\s+background|"
            r"(?:academic\s+)?qualifications|"
            r"(?:trinh\s+do\s+)?hoc\s+van|dao\s+tao|qua\s+trinh\s+hoc\s+tap)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "certifications",
        re.compile(
            r"^(?:certifications?|certificates?|licenses?\s*(?:&|and)\s*certifications?|"
            r"courses?\s*(?:&|and)\s*certificates?|"
            r"awards?|honors?(?:\s*(?:&|and)\s*awards?)?|achievements?|"
            r"chung\s+chi|bang\s+cap|giai\s+thuong|danh\s+hieu|thanh\s+tich|thanh\s+tuu)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "other",
        re.compile(
            r"^(?:publications?|journal\s+articles?|conference\s+papers?|"
            r"languages?|interests?|hobbies(?:\s*(?:&|and)\s*interests?)?|"
            r"(?:extracurricular\s+)?activities|volunteer(?:ing|\s+experience)?|references?|"
            r"additional\s+information|courses?|training|leadership|community|speaking|talks|"
            r"hoat\s+dong(?:\s+ngoai\s+khoa)?|so\s+thich|ngoai\s+ngu|ngon\s+ngu|"
            r"nguoi\s+tham\s+chieu|thong\s+tin\s+(?:them|bo\s+sung)|cong\s+bo|"
            r"khoa\s+hoc|tinh\s+nguyen)\s*:?$",
            re.IGNORECASE,
        ),
    ),
]

_COMPOUND_HEADING_PREFIXES: list[tuple[str, re.Pattern[str]]] = [
    (
        "summary",
        re.compile(
            r"^(?:summary|profile|about\s+me|objective|tom\s+tat|muc\s+tieu|gioi\s+thieu)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(?:work\s+experience|professional\s+experience|relevant\s+experience|"
            r"experience|employment|career|work\s+history|internships?|"
            r"kinh\s+nghiem|qua\s+trinh\s+lam\s+viec|thuc\s+tap)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(?:projects?|project\s+portfolio|open[\s-]source|du\s+an|cac\s+du\s+an)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(?:technical\s+skills|core\s+skills|skills|technologies|tech\s+stack|"
            r"competencies|ky\s+nang|cong\s+nghe)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "education",
        re.compile(r"^(?:education|academic|hoc\s+van|dao\s+tao)\b", re.IGNORECASE),
    ),
    (
        "certifications",
        re.compile(
            r"^(?:certifications?|certificates?|courses?\s*(?:&|and)\s*cert|"
            r"awards?|honors?|achievements?|chung\s+chi|giai\s+thuong)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "other",
        re.compile(
            r"^(?:publications?|journal\s+articles?|conference\s+papers?|languages?|"
            r"interests?|hobbies|activities|volunteer|references?|"
            r"hoat\s+dong|so\s+thich|ngoai\s+ngu)\b",
            re.IGNORECASE,
        ),
    ),
]

_HEADING_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_TITLE_CASE_CONNECTORS = frozenset({"&", "/", "-", "and", "of", "va"})


def _strip_diacritics(text: str) -> str:
    """Fold Unicode diacritics (including Vietnamese đ/Đ) to ASCII for heading matching."""
    folded = text.replace("đ", "d").replace("Đ", "D")
    return "".join(
        c for c in unicodedata.normalize("NFD", folded) if unicodedata.category(c) != "Mn"
    )


def normalize_text(text: str) -> str:
    """Normalize ligatures, line endings, bullet symbols, and excess whitespace."""
    # NFKC expands PDF ligatures (ﬁ -> fi, ﬂ -> fl) while preserving Vietnamese NFC and bullets.
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    # Normalize common unicode bullets and markdown "* " / "– " bullets (not "**bold**") to "- "
    text = re.sub(r"(?m)^[ \t]*(?:[•▪●◦‣⁃▸►➢➤✓✔■□]\s*|[–*][ \t]+)", "- ", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    blank_count = 0
    pending_bullet = False
    for line in lines:
        if not line:
            if not pending_bullet:
                blank_count += 1
                if blank_count <= 1 and out:
                    out.append("")
            continue
        if line == "-":
            pending_bullet = True
            continue
        if pending_bullet:
            if not line.startswith("- "):
                line = f"- {line}"
            pending_bullet = False
        blank_count = 0
        out.append(line)
    return "\n".join(out).strip()


def extract_cv_text(
    *,
    file_format: CvFileFormat,
    file_content: bytes,
    raw_text: str,
    max_file_bytes: int = 5 * 1024 * 1024,
    max_text_chars: int = 50_000,
) -> str:
    """Extract and normalize text from PDF, DOCX, or plain text input."""
    if file_format == CvFileFormat.TEXT:
        text = raw_text if raw_text else file_content.decode("utf-8", errors="replace")
    elif file_format == CvFileFormat.PDF:
        if not file_content:
            raise InvalidInputError("PDF upload requires non-empty file_content")
        if len(file_content) > max_file_bytes:
            raise InvalidInputError(f"CV file exceeds max size of {max_file_bytes} bytes")
        text = _extract_pdf(file_content)
    elif file_format == CvFileFormat.DOCX:
        if not file_content:
            raise InvalidInputError("DOCX upload requires non-empty file_content")
        if len(file_content) > max_file_bytes:
            raise InvalidInputError(f"CV file exceeds max size of {max_file_bytes} bytes")
        text = _extract_docx(file_content)
    else:
        raise InvalidInputError(f"Unsupported CV format: {file_format}")

    normalized = normalize_text(text)
    if not normalized:
        raise InvalidInputError("Extracted CV text is empty")
    if len(normalized) > max_text_chars:
        raise InvalidInputError(
            f"Extracted CV text exceeds max length of {max_text_chars} characters"
        )
    return normalized


def _extract_pdf(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(pages)
    except Exception as exc:
        raise InvalidInputError("Failed to parse PDF document") from exc


def _extract_docx(data: bytes) -> str:
    try:
        doc = Document(io.BytesIO(data))
        parts: list[str] = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts)
    except Exception as exc:
        raise InvalidInputError("Failed to parse DOCX document") from exc


def _is_title_case_heading(cleaned: str) -> bool:
    words = cleaned.split()
    if not words:
        return False
    for word in words:
        folded = _strip_diacritics(word).strip(":,()").lower()
        if not folded or folded in _TITLE_CASE_CONNECTORS:
            continue
        first_alpha = next((c for c in word if c.isalpha()), None)
        if first_alpha is not None and not first_alpha.isupper():
            return False
    return True


def _match_heading(line: str, *, prev_blank: bool = False) -> str | None:
    if re.match(r"^\s*[-•*]\s+", line):
        return None
    cleaned = re.sub(r"^[#=\-_*\s]+|[#=\-_*\s]+$", "", line).strip()
    if not cleaned or len(cleaned) > 60:
        return None
    folded = _strip_diacritics(cleaned)
    for section_name, pattern in _SECTION_PATTERNS:
        if pattern.match(folded):
            return section_name

    # Compound headings: short standalone line (<=8 words, no sentence end, no year/colon value)
    # starting with a known heading phrase in UPPER CASE, or Title Case after a blank line.
    if (
        len(cleaned.split()) <= 8
        and not re.search(r"[.!?]$", cleaned)
        and not re.search(r":\s*\S", cleaned)
        and not _HEADING_YEAR_RE.search(cleaned)
    ):
        has_alpha = sum(1 for c in cleaned if c.isalpha()) >= 2
        is_upper = has_alpha and cleaned == cleaned.upper()
        is_title = has_alpha and prev_blank and _is_title_case_heading(cleaned)
        if is_upper or is_title:
            for section_name, pattern in _COMPOUND_HEADING_PREFIXES:
                if pattern.match(folded):
                    return section_name
    return None


def split_sections(text: str) -> dict[str, str]:
    """Split normalized CV text into canonical sections by heading regex."""
    sections: dict[str, list[str]] = {}
    current = "header"
    prev_blank = True

    for line in text.splitlines():
        if not line.strip():
            prev_blank = True
            sections.setdefault(current, []).append(line)
            continue
        heading = _match_heading(line, prev_blank=prev_blank)
        if heading is not None:
            current = heading
            sections.setdefault(current, [])
            prev_blank = True
            continue
        prev_blank = False
        sections.setdefault(current, []).append(line)

    result: dict[str, str] = {}
    for key, lines in sections.items():
        body = "\n".join(lines).strip()
        if body:
            result[key] = body
    return result
