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

_MAX_PASSAGE_CHARS = 1500
_BULLET_RE = re.compile(r"^\s*[-•*]\s+")
_SENTENCE_END_RE = re.compile(r"[.!?…:;]\s*$")
_DATE_OR_ROLE_HEADER_RE = re.compile(
    r"(?:\b(?:19|20)\d{2}\b|\bpresent\b|\bcurrent\b|\s\|\s|\s-\s|\s–\s|\s—\s)",
    re.IGNORECASE,
)

# A short line that ends with a date, e.g. "Software Engineer Oct 2016 – Present".
_ROLE_DATE_LINE_RE = re.compile(
    r"\b(?:(?:19|20)\d{2}|present|current|now|nay|hiện tại)\b[\s)\]]*(?:\|.*)?$",
    re.IGNORECASE,
)
_MAX_EMPLOYER_CHARS = 60
_MAX_ROLE_LINE_CHARS = 90
_PAGE_FOOTER_RE = re.compile(
    r"(?i)^\s*(?:(?:page\s+)?\d{1,2}\s*(?:/|of)\s*\d{1,2}|"
    r".{0,45}\bcurriculum\s+vitae\s+\d{1,2})\s*$"
)


def _strip_page_footers(text: str) -> str:
    """Drop standalone page-number lines and CV footer lines before building passages."""
    kept = [ln for ln in text.splitlines() if not _PAGE_FOOTER_RE.match(ln)]
    return "\n".join(kept).strip()


def _is_role_date_line(line: str) -> bool:
    return (
        0 < len(line) <= _MAX_ROLE_LINE_CHARS
        and not _BULLET_RE.match(line)
        and not line[0].islower()
        and bool(_ROLE_DATE_LINE_RE.search(line))
    )


def _is_bulleted_employer(line: str, next_line: str) -> bool:
    """Return True for "- Company City, ST" directly above a role/date line."""
    return (
        len(line) <= _MAX_EMPLOYER_CHARS
        and not _SENTENCE_END_RE.search(line)
        and _is_role_date_line(next_line)
    )


def _is_bullet_continuation(prev_line: str, line: str) -> bool:
    """Return True if a non-bullet line wraps the previous bullet instead of starting a new role."""
    if not line:
        return False
    if line[0].islower():
        return True
    prev_ends_sentence = bool(_SENTENCE_END_RE.search(prev_line))
    looks_like_header = bool(_DATE_OR_ROLE_HEADER_RE.search(line))
    return not prev_ends_sentence and not looks_like_header


def _pack_pieces(pieces: list[str], sep: str, max_chars: int) -> list[str]:
    """Greedily join pieces with sep into chunks of at most max_chars."""
    packed: list[str] = []
    current = ""
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if not current:
            current = piece
        elif len(current) + len(sep) + len(piece) <= max_chars:
            current = f"{current}{sep}{piece}"
        else:
            packed.append(current)
            current = piece
    if current:
        packed.append(current)
    return packed


def _split_long_text(text: str, max_chars: int = _MAX_PASSAGE_CHARS) -> list[str]:
    """Split text into chunks of at most max_chars: blank line -> line -> sentence -> hard cut."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    # 1) Blank line boundary
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    if len(paragraphs) > 1:
        result: list[str] = []
        for chunk in _pack_pieces(paragraphs, "\n\n", max_chars):
            if len(chunk) <= max_chars:
                result.append(chunk)
            else:
                result.extend(_split_by_line(chunk, max_chars))
        return result

    return _split_by_line(cleaned, max_chars)


def _split_by_line(text: str, max_chars: int) -> list[str]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) > 1:
        result: list[str] = []
        for chunk in _pack_pieces(lines, "\n", max_chars):
            if len(chunk) <= max_chars:
                result.append(chunk)
            else:
                result.extend(_split_by_sentence(chunk, max_chars))
        return result
    return _split_by_sentence(text, max_chars)


def _split_by_sentence(text: str, max_chars: int) -> list[str]:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if len(sentences) > 1:
        result: list[str] = []
        for chunk in _pack_pieces(sentences, " ", max_chars):
            if len(chunk) <= max_chars:
                result.append(chunk)
            else:
                result.extend(_hard_cut(chunk, max_chars))
        return result
    return _hard_cut(text, max_chars)


def _hard_cut(text: str, max_chars: int) -> list[str]:
    parts: list[str] = []
    remaining = text.strip()
    while len(remaining) > max_chars:
        cut = remaining.rfind(" ", 0, max_chars + 1)
        if cut < max_chars // 2:
            cut = max_chars
        parts.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    if remaining:
        parts.append(remaining)
    return parts


def _is_contact_line(line: str) -> bool:
    """Return True for a line that is mostly contact data, not prose naming the candidate."""
    if "[REDACTED_" not in line:
        return False
    rest = re.sub(r"\[REDACTED_[A-Z_]+\]", "", line)
    return sum(1 for c in rest if c.isalpha()) < 40


def _strip_contact_placeholder_lines(text: str) -> str:
    """Drop contact lines so summary/header text stays clean (C9)."""
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if _is_contact_line(stripped):
            continue
        kept.append(stripped)
    return "\n".join(kept).strip()


def _extract_header_body(header_text: str, *, extra_names: list[str]) -> str:
    """Keep substantial non-contact content from header; drop name/contact lines."""
    redacted = redact_pii(header_text, extra_names=extra_names)
    kept: list[str] = []
    for line in redacted.splitlines():
        stripped = line.strip()
        if not stripped:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if _is_contact_line(stripped):
            continue
        alpha_chars = sum(1 for c in stripped if c.isalpha())
        if alpha_chars < 20 and ("|" in stripped or len(stripped) < 40):
            continue
        kept.append(stripped)
    body = "\n".join(kept).strip()
    return body if len(body) >= 80 else ""


_ENTRY_SUBFIELD_RE = re.compile(
    r"(?i)^(?:tech(?:\s+stack)?|stack|tools?|technologies|skills?|team\s+size|link|url|github|demo|responsibilities)\s*:"
)


_MIN_PROJECT_SENTENCE_CHARS = 40
_MIN_UNWRAPPED_PARAGRAPH_CHARS = 130
# A line ending like this goes on in the next one ("Tech stack: React, Redux,").
_LINE_CONTINUES_RE = re.compile(r"(?i)(?:[,;:&/+(–—-]|\b(?:and|or|with|of|the|và|với))\s*$")


def _dedup_passage_lines(text: str) -> str:
    """Drop exact duplicate non-empty lines within a single passage, preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for line in text.splitlines():
        key = " ".join(line.split())
        if not key:
            if out and out[-1] != "":
                out.append("")
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return "\n".join(out).strip()


def _paragraph_projects(section_body: str) -> list[str]:
    """Return one entry per line when a Projects section is only one-sentence paragraphs."""
    lines = [ln.strip() for ln in section_body.splitlines() if ln.strip()]
    if len(lines) < 2:
        return []
    for line in lines:
        if (
            len(line) < _MIN_PROJECT_SENTENCE_CHARS
            or not line[0].isupper()
            or not line.endswith(".")
            or _BULLET_RE.match(line)
            or _ENTRY_SUBFIELD_RE.match(line)
        ):
            return []
    return lines


def _segment_entries(section_body: str) -> list[str]:
    """Split an Experience or Projects section into entries, merging bullets with their header."""
    raw_lines = section_body.splitlines()
    entries: list[tuple[list[str], bool]] = []
    current: list[str] = []
    seen_bullet = False

    for idx, raw_line in enumerate(raw_lines):
        line = raw_line.strip()
        if not line:
            if current:
                entries.append((current, seen_bullet))
                current = []
                seen_bullet = False
            continue

        is_bullet = bool(_BULLET_RE.match(line))
        next_line = raw_lines[idx + 1].strip() if idx + 1 < len(raw_lines) else ""
        # Some PDFs put a bullet in front of the employer name.
        if is_bullet and _is_bulleted_employer(line, next_line):
            if current:
                entries.append((current, seen_bullet))
            current = [line]
            seen_bullet = False
            continue

        # A non-bullet line after bullets either continues a wrapped bullet or starts a new role.
        if not is_bullet and seen_bullet and current:
            opens_new_role = (
                not line[0].islower()
                and not current[-1].endswith(",")
                and not _SENTENCE_END_RE.search(line)
                and _is_role_date_line(next_line)
            )
            if not opens_new_role and _is_bullet_continuation(current[-1], line):
                current[-1] = f"{current[-1]} {line}"
                continue
            entries.append((current, seen_bullet))
            current = [line]
            seen_bullet = False
            continue

        # A second header-like line or new project title right after an unbulleted entry splits it
        if not is_bullet and not seen_bullet and len(current) >= 2:
            prev_is_body = (
                bool(_SENTENCE_END_RE.search(current[-1]))
                # PDF lines wrap well below this length, so only a whole paragraph is longer.
                or len(current[-1]) >= _MIN_UNWRAPPED_PARAGRAPH_CHARS
                or (
                    bool(_ENTRY_SUBFIELD_RE.match(current[-1]))
                    and not _LINE_CONTINUES_RE.search(current[-1])
                )
            )
            line_is_short_title = (
                (
                    (len(line) <= 60 and len(line.split()) <= 8)
                    # "Rust driver · C · STM32 · embedded": a title that lists its stack
                    or (len(line) <= 100 and bool(re.search(r"\s[·|•]\s", line)))
                )
                and not _SENTENCE_END_RE.search(line)
                and not line[0].islower()
                and not _ENTRY_SUBFIELD_RE.match(line)
            )
            is_new_unbulleted_entry = (
                bool(_DATE_OR_ROLE_HEADER_RE.search(line))
                or bool(re.match(r"(?i)^(?:project|dự\s+án|role|company|organization)\s*:", line))
                or (prev_is_body and line_is_short_title)
            )
            if is_new_unbulleted_entry:
                entries.append((current, seen_bullet))
                current = [line]
                continue

        if is_bullet:
            seen_bullet = True
        current.append(line)

    if current:
        entries.append((current, seen_bullet))

    # Join any header-only entry (separated by a blank line from its bullets) with the next entry.
    combined: list[list[str]] = []
    i = 0
    while i < len(entries):
        lines, has_bullet = entries[i]
        if (
            not has_bullet
            and len(lines) <= 3
            and i + 1 < len(entries)
            and entries[i + 1][1]
            and bool(_BULLET_RE.match(entries[i + 1][0][0]))
        ):
            combined.append([*lines, *entries[i + 1][0]])
            i += 2
            continue
        combined.append(lines)
        i += 1

    merged: list[str] = []
    for entry in combined:
        header_parts: list[str] = []
        bullet_lines: list[str] = []
        in_bullets = False
        for idx, item in enumerate(entry):
            stripped = item.strip()
            if not stripped:
                continue
            is_bullet = bool(_BULLET_RE.match(stripped))
            # A bulleted employer line at idx 0 before a role/date line belongs to the header.
            if idx == 0 and is_bullet and len(entry) > 1 and _is_role_date_line(entry[1].strip()):
                header_parts.append(_BULLET_RE.sub("", stripped).strip())
                continue
            if is_bullet:
                in_bullets = True
                bullet_lines.append(f"- {_BULLET_RE.sub('', stripped).strip()}")
            elif in_bullets:
                bullet_lines.append(stripped)
            else:
                header_parts.append(stripped)
        lines_out: list[str] = []
        if header_parts:
            lines_out.append(" ".join(header_parts))
        lines_out.extend(bullet_lines)
        text = "\n".join(lines_out).strip()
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
        if section_key == "skills":
            continue
        if section_key == "header":
            header_body = _extract_header_body(body, extra_names=extra_names)
            if not header_body:
                continue
            for part in _split_long_text(header_body):
                if len(part) < 10:
                    continue
                passages.append(
                    CvPassage(
                        passage_id=str(uuid.uuid4()),
                        cv_id=cv_id,
                        user_id=user_id,
                        passage_type=CvPassageType.OTHER,
                        text=part,
                        embedding=[],
                        position=position,
                    )
                )
                position += 1
            continue

        passage_type = _SECTION_TO_PASSAGE_TYPE.get(section_key, CvPassageType.OTHER)
        if passage_type in {CvPassageType.EXPERIENCE, CvPassageType.PROJECT}:
            # Redact while each line still stands alone: segmenting joins wrapped lines, and the
            # rules for a contact line or a lone domain no longer match after that.
            clean_body = redact_pii(body, extra_names=extra_names)
            chunks = (
                _paragraph_projects(clean_body) if passage_type == CvPassageType.PROJECT else []
            )
            chunks = chunks or _segment_entries(clean_body)
        else:
            chunks = [body]

        for chunk in chunks:
            redacted = _dedup_passage_lines(
                _strip_page_footers(redact_pii(chunk, extra_names=extra_names))
            )
            if passage_type == CvPassageType.SUMMARY:
                redacted = _strip_contact_placeholder_lines(redacted)
            for part in _split_long_text(redacted):
                if not part or len(part) < 10:
                    continue
                passages.append(
                    CvPassage(
                        passage_id=str(uuid.uuid4()),
                        cv_id=cv_id,
                        user_id=user_id,
                        passage_type=passage_type,
                        text=part,
                        embedding=[],
                        position=position,
                    )
                )
                position += 1

    # Fallback: if no structured sections were found, split the redacted full text
    if not passages:
        redacted_full = _strip_page_footers(redact_pii(full_text, extra_names=extra_names))
        for part in _split_long_text(redacted_full):
            if not part:
                continue
            passages.append(
                CvPassage(
                    passage_id=str(uuid.uuid4()),
                    cv_id=cv_id,
                    user_id=user_id,
                    passage_type=CvPassageType.OTHER,
                    text=part,
                    embedding=[],
                    position=position,
                )
            )
            position += 1

    return passages
