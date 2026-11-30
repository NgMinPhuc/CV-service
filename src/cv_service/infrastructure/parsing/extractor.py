"""PDF, DOCX, and plain text CV extraction with size limits and heading-based sectioning."""

from __future__ import annotations

import io
import re

from docx import Document
from pypdf import PdfReader

from cv_service.domain.errors import InvalidInputError
from cv_service.domain.models import CvFileFormat

_SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "summary",
        re.compile(
            r"^(?:professional\s+summary|executive\s+summary|summary|profile|about\s+me|objective)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(?:work\s+experience|professional\s+experience|experience|employment(?:\s+history)?|"
            r"career\s+history)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(?:selected\s+projects|personal\s+projects|key\s+projects|side\s+projects|"
            r"notable\s+projects|projects)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(?:technical\s+skills|core\s+skills|skills(?:\s*&\s*technologies)?|technologies|"
            r"tech\s+stack|competencies)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "education",
        re.compile(
            r"^(?:education|academic\s+background|qualifications)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "certifications",
        re.compile(
            r"^(?:certifications?|licenses?\s*&\s*certifications?|awards?|honors?)\s*:?$",
            re.IGNORECASE,
        ),
    ),
]


def normalize_text(text: str) -> str:
    """Normalize line endings, bullet symbols, and excess whitespace."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    # Normalize common unicode bullets to "- "
    text = re.sub(r"(?m)^[ \t]*[•▪●◦‣⁃*]\s*", "- ", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    blank_count = 0
    for line in lines:
        if not line:
            blank_count += 1
            if blank_count <= 1 and out:
                out.append("")
        else:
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


def _match_heading(line: str) -> str | None:
    cleaned = re.sub(r"^[#=\-_*\s]+|[#=\-_*\s]+$", "", line).strip()
    if not cleaned or len(cleaned) > 60:
        return None
    for section_name, pattern in _SECTION_PATTERNS:
        if pattern.match(cleaned):
            return section_name
    return None


def split_sections(text: str) -> dict[str, str]:
    """Split normalized CV text into canonical sections by heading regex."""
    sections: dict[str, list[str]] = {}
    current = "header"

    for line in text.splitlines():
        heading = _match_heading(line)
        if heading is not None:
            current = heading
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)

    result: dict[str, str] = {}
    for key, lines in sections.items():
        body = "\n".join(lines).strip()
        if body:
            result[key] = body
    return result
