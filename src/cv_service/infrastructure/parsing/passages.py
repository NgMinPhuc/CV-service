"""Extract redacted CV passages (one per project/role/section) with merged bullets."""

from __future__ import annotations

import re
import uuid

from cv_service.domain.models import CvPassage, CvPassageType
from cv_service.infrastructure.parsing.redact import detect_header_name, redact_pii

_SECTION_TO_PASSAGE_TYPE: dict[str, CvPassageType] = {
    "projects": CvPassageType.PROJECT,
    "experience": CvPassageType.EXPERIENCE,
    "summary": CvPassageType.SUMMARY,
    "education": CvPassageType.EDUCATION,
}

_BULLET_RE = re.compile(r"^\s*[-•*]\s+")
_DATE_OR_ROLE_HEADER_RE = re.compile(
    r"(?:\b(?:19|20)\d{2}\b|\bpresent\b|\bcurrent\b|\s\|\s|\s-\s|\s–\s|\s—\s)",
    re.IGNORECASE,
)


def _segment_entries(section_body: str) -> list[str]:
    """Split an Experience or Projects section into entries, merging bullets with their header."""
    raw_lines = section_body.splitlines()
    entries: list[list[str]] = []
    current: list[str] = []
    seen_bullet = False

    for raw_line in raw_lines:
        line = raw_line.strip()
        if not line:
            if current:
                entries.append(current)
                current = []
                seen_bullet = False
            continue

        is_bullet = bool(_BULLET_RE.match(line))
        # A non-bullet line following bullets starts a new role/project entry.
        if not is_bullet and seen_bullet and current:
            entries.append(current)
            current = [line]
            seen_bullet = False
            continue

        # A second header-like line right after a single-line entry can also split entries
        if (
            not is_bullet
            and not seen_bullet
            and len(current) >= 2
            and _DATE_OR_ROLE_HEADER_RE.search(line)
        ):
            entries.append(current)
            current = [line]
            continue

        if is_bullet:
            seen_bullet = True
        current.append(line)

    if current:
        entries.append(current)

    merged: list[str] = []
    for entry in entries:
        text = " ".join(re.sub(r"^\s*[-•*]\s+", "", item).strip() for item in entry).strip()
        if text:
            merged.append(text)
    return merged


def extract_passages(
    *,
    cv_id: str,
    user_id: str,
    full_text: str,
    sections: dict[str, str],
) -> list[CvPassage]:
    """Build redacted CvPassages from parsed CV sections."""
    header_name = detect_header_name(full_text)
    extra_names = [header_name] if header_name else []

    passages: list[CvPassage] = []
    position = 0

    for section_key, body in sections.items():
        if section_key in {"header", "skills"}:
            continue
        passage_type = _SECTION_TO_PASSAGE_TYPE.get(section_key, CvPassageType.OTHER)
        if passage_type in {CvPassageType.EXPERIENCE, CvPassageType.PROJECT}:
            chunks = _segment_entries(body)
        else:
            chunks = [body]

        for chunk in chunks:
            redacted = redact_pii(chunk, extra_names=extra_names)
            if not redacted or len(redacted) < 10:
                continue
            passages.append(
                CvPassage(
                    passage_id=str(uuid.uuid4()),
                    cv_id=cv_id,
                    user_id=user_id,
                    passage_type=passage_type,
                    text=redacted,
                    embedding=[],
                    position=position,
                )
            )
            position += 1

    # Fallback: if no structured sections were found, create a single OTHER passage
    if not passages:
        redacted_full = redact_pii(full_text, extra_names=extra_names)
        if redacted_full:
            passages.append(
                CvPassage(
                    passage_id=str(uuid.uuid4()),
                    cv_id=cv_id,
                    user_id=user_id,
                    passage_type=CvPassageType.OTHER,
                    text=redacted_full,
                    embedding=[],
                    position=0,
                )
            )

    return passages
