"""PDF, DOCX, and plain text CV extraction with size limits and heading-based sectioning."""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from typing import Any

from docx import Document
from docx.oxml.ns import qn
from pypdf import PdfReader

from cv_service.domain.errors import InvalidInputError
from cv_service.domain.models import CvFileFormat

_MAX_DOCX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
_MAX_DOCX_COMPRESSION_RATIO = 100.0
_BINARY_MAGIC_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "PNG image"),
    (b"%PDF-", "PDF document"),
    (b"PK\x03\x04", "ZIP/DOCX archive"),
    (b"PK\x05\x06", "ZIP archive"),
    (b"PK\x07\x08", "ZIP archive"),
    (b"\xff\xd8\xff", "JPEG image"),
    (b"GIF87a", "GIF image"),
    (b"GIF89a", "GIF image"),
)

# Patterns match diacritic-stripped, case-insensitive headings (English + Vietnamese).
_SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "summary",
        re.compile(
            r"^(?:professional\s+summary|executive\s+summary|summary|profile|about(?:\s+me)?|"
            r"career\s+objective|objective|personal\s+statement|overview|introduction|"
            r"professional\s+background|career\s+highlights|"
            r"muc\s+tieu(?:\s+nghe\s+nghiep)?|gioi\s+thieu(?:\s+ban\s+than)?|"
            r"tom\s+tat|so\s+luoc|thong\s+tin\s+chung|ve\s+ban\s+than)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(?:(?:work|professional|relevant|working|employment|research|teaching|"
            r"leadership|industry|freelance|practical)\s+experience|"
            r"workexperience|experience|employment(?:\s+history)?|"
            r"career\s+history|work\s+history|selected\s+work|work|internships?|"
            r"positions?\s+of\s+responsibility|"
            r"kinh\s+nghiem(?:\s+(?:lam\s+viec|cong\s+tac|chuyen\s+mon))?|"
            r"qua\s+trinh\s+lam\s+viec|lich\s+su\s+lam\s+viec|thuc\s+tap)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(?:(?:selected|personal|key|side|notable|academic|research)\s+projects|"
            r"projects(?:\s*(?:&|and)\s*(?:research|open[\s-]source))?|"
            r"side\s+projects\s*(?:&|and)\s*open[\s-]source|"
            r"project\s+portfolio|open[\s-]source(?:\s+(?:projects|contributions))?|"
            r"(?:cac\s+)?du\s+an(?:\s+(?:ca\s+nhan|tieu\s+bieu|da\s+tham\s+gia|"
            r"tham\s+gia|noi\s+bat))?)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(?:technical\s+skills|technicalskills|core\s+skills|"
            r"skills(?:\s*(?:&|and)\s*technologies)?|"
            r"technologies|tech\s+stack|tooling|competencies|core\s+competencies|"
            r"core\s+expertise|areas?\s+of\s+expertise|"
            r"programming\s+languages|tools\s*(?:&|and)\s*technologies|"
            r"ky\s+nang(?:\s+(?:chuyen\s+mon|ky\s+thuat|mem|lap\s+trinh))?|"
            r"cong\s+nghe|chuyen\s+mon)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "education",
        re.compile(
            r"^(?:education(?:\s*(?:&|and)\s*(?:training|achievements?))?|"
            r"educationandachievements|academic\s+background|relevant\s+coursework|"
            r"(?:academic\s+)?qualifications|"
            r"(?:trinh\s+do\s+)?hoc\s+van|dao\s+tao|qua\s+trinh\s+hoc\s+tap)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "certifications",
        re.compile(
            r"^(?:(?:professional\s+)?certifications?|certificates?|"
            r"licenses?\s*(?:&|and)\s*certifications?|"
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
            r"personal\s+details|contact(?:\s+(?:info|information|details))?|"
            r"hoat\s+dong(?:\s+ngoai\s+khoa)?|so\s+thich|ngoai\s+ngu|ngon\s+ngu|"
            r"nguoi\s+tham\s+chieu|thong\s+tin\s+(?:them|bo\s+sung|ca\s+nhan|lien\s+he)|"
            r"cong\s+bo|khoa\s+hoc|tinh\s+nguyen)\s*:?$",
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


_LETTER_SPACED_LINE_RE = re.compile(r"^(?:[^\W\d_][ \t]+){3,}[^\W\d_]:?$", re.UNICODE)


def _join_letter_spaced_line(line: str) -> str:
    """Join letter-spaced headings like 'E X P E R I E N C E' or 'K I N H  N G H I Ệ M'."""
    stripped = line.strip()
    if not _LETTER_SPACED_LINE_RE.match(stripped):
        return stripped
    trailing_colon = ":" if stripped.endswith(":") else ""
    body = stripped[:-1].rstrip() if trailing_colon else stripped
    groups = re.split(r"[ \t]{2,}", body)
    joined = " ".join("".join(g.split()) for g in groups if g.strip())
    return f"{joined}{trailing_colon}"


def normalize_text(text: str) -> str:
    """Normalize ligatures, line endings, bullet symbols, and excess whitespace."""
    # Drop private-use characters (e.g. font-specific icon/ligature glyphs) rather than guessing.
    text = "".join(c for c in text if unicodedata.category(c) != "Co")
    # NFKC expands standard PDF ligatures (ﬁ -> fi, ﬂ -> fl) while preserving Vietnamese NFC.
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    # Normalize common unicode bullets and markdown "* " / "– " bullets (not "**bold**") to "- "
    text = re.sub(r"(?m)^[ \t]*(?:[•▪●◦‣⁃▸►➢➤✓✔■□]\s*|[–*][ \t]+)", "- ", text)
    lines = [
        re.sub(r"[ \t]+", " ", _join_letter_spaced_line(line)).strip() for line in text.split("\n")
    ]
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


def _is_plausible_vietnamese_cp1258(decoded: str) -> bool:
    """Return True if cp1258-decoded text looks like readable Vietnamese text."""
    nfc = unicodedata.normalize("NFC", decoded)
    if not nfc:
        return False
    bad_ctrl = sum(1 for c in nfc if ord(c) < 32 and c not in "\t\n\r")
    if bad_ctrl > 0:
        return False
    printable = sum(1 for c in nfc if c.isprintable() or c in "\t\n\r")
    if printable / len(nfc) < 0.90:
        return False
    has_vn_letter = any(("\u00c0" <= c <= "\u024f") or ("\u1e00" <= c <= "\u1eff") for c in nfc)
    return has_vn_letter


def _decode_text_bytes(data: bytes) -> str:
    """Decode uploaded TEXT bytes, rejecting binary formats and undecodable payloads."""
    for sig, kind in _BINARY_MAGIC_SIGNATURES:
        if data.startswith(sig):
            raise InvalidInputError(f"Uploaded text file appears to be a {kind}, not plain text")

    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise InvalidInputError("Uploaded text file has invalid UTF-16 encoding") from exc

    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise InvalidInputError("Uploaded text file has invalid UTF-8 encoding") from exc

    try:
        decoded = data.decode("utf-8")
        if decoded:
            ctrl = sum(1 for c in decoded if ord(c) < 32 and c not in "\t\n\r")
            if ctrl / len(decoded) > 0.20:
                raise InvalidInputError("Uploaded text file contains binary or undecodable data")
        return decoded
    except UnicodeDecodeError:
        pass

    try:
        cp_decoded = data.decode("cp1258")
        if _is_plausible_vietnamese_cp1258(cp_decoded):
            return unicodedata.normalize("NFC", cp_decoded)
    except UnicodeDecodeError:
        pass

    replaced = data.decode("utf-8", errors="replace")
    if not replaced:
        return ""
    bad = sum(1 for c in replaced if c == "\ufffd" or (ord(c) < 32 and c not in "\t\n\r"))
    if bad / len(replaced) > 0.05:
        raise InvalidInputError("Uploaded text file is not valid UTF-8 text")
    return replaced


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
        if raw_text:
            text = raw_text
        elif file_content:
            if len(file_content) > max_file_bytes:
                raise InvalidInputError(f"CV file exceeds max size of {max_file_bytes} bytes")
            text = _decode_text_bytes(file_content)
        else:
            text = ""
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


_URL_LIKE_RE = re.compile(r"(?i)(?:https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+)")


def _looks_glued_pdf_page(text: str) -> bool:
    """Return True when a PDF page's default extraction appears to have lost word spaces."""
    words = [w for w in text.split() if not _URL_LIKE_RE.search(w)]
    if len(words) < 5:
        return False
    avg_len = sum(len(w) for w in words) / len(words)
    if avg_len >= 12.0:
        return True
    long_words = sum(1 for w in words if len(w) >= 25)
    return long_words >= 3 and (long_words / len(words)) >= 0.05


def _extract_pdf_page(page: Any) -> str:
    text = page.extract_text() or ""
    if _looks_glued_pdf_page(text):
        alt = page.extract_text(space_width=200.0) or ""
        if alt and len(alt.split()) > len(text.split()):
            return alt
    return text


def _extract_pdf(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception as exc:
                raise InvalidInputError(
                    "PDF document is password-protected and cannot be parsed"
                ) from exc
            if not decrypted:
                raise InvalidInputError("PDF document is password-protected and cannot be parsed")
        pages = [_extract_pdf_page(page) for page in reader.pages]
        return "\n".join(pages)
    except InvalidInputError:
        raise
    except Exception as exc:
        raise InvalidInputError("Failed to parse PDF document") from exc


def _validate_docx_zip(data: bytes) -> None:
    """Refuse DOCX zip bombs by checking directory totals, ratio, and streaming byte count."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > _MAX_DOCX_UNCOMPRESSED_BYTES:
                raise InvalidInputError(
                    f"DOCX uncompressed content exceeds max size of "
                    f"{_MAX_DOCX_UNCOMPRESSED_BYTES} bytes"
                )
            if (
                total_uncompressed > 2 * 1024 * 1024
                and len(data) > 0
                and (total_uncompressed / len(data)) > _MAX_DOCX_COMPRESSION_RATIO
            ):
                raise InvalidInputError("DOCX compression ratio exceeds safety limit")

            actual_total = 0
            for info in infos:
                with zf.open(info) as member:
                    while True:
                        chunk = member.read(65536)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > _MAX_DOCX_UNCOMPRESSED_BYTES:
                            raise InvalidInputError(
                                f"DOCX uncompressed content exceeds max size of "
                                f"{_MAX_DOCX_UNCOMPRESSED_BYTES} bytes"
                            )
    except InvalidInputError:
        raise
    except Exception as exc:
        raise InvalidInputError("Failed to parse DOCX document") from exc


_DOCX_WRAPPER_TAGS = frozenset(
    {
        qn("w:sdt"),
        qn("w:sdtContent"),
        qn("w:ins"),
        qn("w:customXml"),
        qn("w:smartTag"),
    }
)
_DOCX_SKIP_LOCAL_NAMES = frozenset({"del", "Fallback", "moveFrom"})


def _local_tag(el: Any) -> str:
    tag = str(el.tag)
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _docx_is_list_paragraph(p_el: Any) -> bool:
    ppr = p_el.find(qn("w:pPr"))
    if ppr is None:
        return False
    if ppr.find(qn("w:numPr")) is not None:
        return True
    pstyle = ppr.find(qn("w:pStyle"))
    if pstyle is not None:
        val = str(pstyle.get(qn("w:val"), "")).lower()
        if "list" in val or "bullet" in val:
            return True
    return False


def _extract_docx_paragraph(p_el: Any) -> list[str]:
    """Extract host paragraph text and any embedded text-box paragraphs on separate lines."""
    host_chunks: list[str] = []
    txbx_blocks: list[list[str]] = []
    seen_txbx: set[tuple[str, ...]] = set()

    def _walk(node: Any) -> None:
        for child in node:
            local = _local_tag(child)
            if local in _DOCX_SKIP_LOCAL_NAMES:
                continue
            tag = child.tag
            if tag == qn("w:txbxContent"):
                block = _extract_docx_blocks(child)
                key = tuple(block)
                if block and key not in seen_txbx:
                    seen_txbx.add(key)
                    txbx_blocks.append(block)
                continue
            if tag == qn("w:t") and child.text:
                host_chunks.append(child.text)
            elif tag == qn("w:tab"):
                host_chunks.append("\t")
            elif tag == qn("w:br"):
                host_chunks.append("\n")
            else:
                _walk(child)

    _walk(p_el)
    result: list[str] = []
    host = "".join(host_chunks).strip()
    if host:
        if _docx_is_list_paragraph(p_el) and not re.match(r"^\s*[-•*]\s+", host):
            host = f"- {host}"
        result.append(host)
    for block in txbx_blocks:
        result.extend(block)
    return result


def _iter_docx_children(parent_el: Any, target_tag: str) -> list[Any]:
    """Yield direct target elements, descending through w:sdt/w:sdtContent/w:ins wrappers."""
    found: list[Any] = []
    for child in parent_el:
        if _local_tag(child) in _DOCX_SKIP_LOCAL_NAMES:
            continue
        if child.tag == target_tag:
            found.append(child)
        elif child.tag in _DOCX_WRAPPER_TAGS:
            found.extend(_iter_docx_children(child, target_tag))
    return found


def _has_nested_table(tc_el: Any) -> bool:
    for child in tc_el:
        if _local_tag(child) in _DOCX_SKIP_LOCAL_NAMES:
            continue
        if child.tag == qn("w:tbl"):
            return True
        if child.tag in _DOCX_WRAPPER_TAGS and _has_nested_table(child):
            return True
    return False


def _is_vmerge_continuation(tc_el: Any) -> bool:
    """Return True if a table cell is a vMerge continuation (<w:vMerge/> without restart)."""
    tc_pr = tc_el.find(qn("w:tcPr"))
    if tc_pr is None:
        return False
    vmerge = tc_pr.find(qn("w:vMerge"))
    if vmerge is None:
        return False
    val = str(vmerge.get(qn("w:val"), "")).lower()
    return val != "restart"


def _extract_docx_blocks(parent_el: Any) -> list[str]:
    """Extract paragraphs, tables, nested tables, and content controls in document order."""
    lines: list[str] = []
    for child in parent_el:
        if _local_tag(child) in _DOCX_SKIP_LOCAL_NAMES:
            continue
        tag = child.tag
        if tag == qn("w:p"):
            lines.extend(_extract_docx_paragraph(child))
        elif tag == qn("w:tbl"):
            prev_row_key: tuple[tuple[str, ...], ...] | None = None
            for tr in _iter_docx_children(child, qn("w:tr")):
                cell_blocks: list[list[str]] = []
                seen_in_row: set[tuple[str, ...]] = set()
                has_nested_tbl = False
                for tc in _iter_docx_children(tr, qn("w:tc")):
                    if _is_vmerge_continuation(tc):
                        continue
                    if _has_nested_table(tc):
                        has_nested_tbl = True
                    block = _extract_docx_blocks(tc)
                    if block:
                        bkey = tuple(block)
                        if bkey not in seen_in_row:
                            seen_in_row.add(bkey)
                            cell_blocks.append(block)
                if not cell_blocks:
                    continue
                row_key = tuple(tuple(b) for b in cell_blocks)
                if row_key == prev_row_key:
                    continue
                prev_row_key = row_key
                if not has_nested_tbl and all(len(b) == 1 for b in cell_blocks):
                    lines.append(" | ".join(b[0] for b in cell_blocks))
                else:
                    for b in cell_blocks:
                        lines.extend(b)
        elif tag in _DOCX_WRAPPER_TAGS:
            lines.extend(_extract_docx_blocks(child))
    return lines


def _extract_docx(data: bytes) -> str:
    _validate_docx_zip(data)
    try:
        doc = Document(io.BytesIO(data))
        parts: list[str] = []
        seen_headers: set[int] = set()
        seen_header_texts: set[tuple[str, ...]] = set()
        for idx, section in enumerate(doc.sections):
            hdr = section.header
            if hdr is None:
                continue
            if idx > 0 and hdr.is_linked_to_previous:
                continue
            hdr_id = id(hdr._element)
            if hdr_id in seen_headers:
                continue
            seen_headers.add(hdr_id)
            hdr_blocks = _extract_docx_blocks(hdr._element)
            hdr_key = tuple(hdr_blocks)
            if hdr_blocks and hdr_key not in seen_header_texts:
                seen_header_texts.add(hdr_key)
                parts.extend(hdr_blocks)

        parts.extend(_extract_docx_blocks(doc.element.body))
        # Drop exact consecutive duplicate lines (e.g. repeated table/textbox rows)
        deduped: list[str] = []
        prev_key: str | None = None
        for line in parts:
            key = " ".join(line.split())
            if key and key == prev_key:
                continue
            deduped.append(line)
            prev_key = key if key else None
        return "\n".join(deduped)
    except InvalidInputError:
        raise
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


_HEADING_NUMBERING_RE = re.compile(
    r"^(?:(?:\d{1,2}|[ivxlcdm]{1,4}|[a-z])[.)]\s+)",
    re.IGNORECASE,
)
_HEADING_TRAILING_PARENS_RE = re.compile(r"\s*\([^)]{1,30}\)\s*$")
_SPACED_LETTERS_RE = re.compile(r"^(?:[A-Za-z]\s+){3,}[A-Za-z]$")


def _normalize_heading_candidate(line: str) -> str:
    """Strip icons, emoji, numbering, trailing parens/colons, and join spaced letters."""
    # Remove icons, emoji, symbols, format/private-use chars
    cleaned = "".join(
        c for c in line if unicodedata.category(c) not in {"So", "Sk", "Cf", "Cs", "Co"}
    )
    cleaned = re.sub(r"^[#=\-_*/|•\s]+|[#=\-_*/|•\s]+$", "", cleaned).strip()
    cleaned = _HEADING_NUMBERING_RE.sub("", cleaned).strip()
    cleaned = _HEADING_TRAILING_PARENS_RE.sub("", cleaned).strip()
    cleaned = cleaned.rstrip(":").strip()
    # Join spaced letters like "E X P E R I E N C E" or "W O R K  E X P E R I E N C E"
    if _SPACED_LETTERS_RE.match(cleaned):
        # Preserve double-space word boundaries if present
        words = re.split(r"\s{2,}", cleaned)
        cleaned = " ".join("".join(w.split()) for w in words)
    return cleaned


def _match_single_heading(cleaned: str, *, prev_blank: bool = False) -> str | None:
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


def _match_heading(line: str, *, prev_blank: bool = False) -> str | None:
    if re.match(r"^\s*[-•*]\s+", line):
        return None
    cleaned = _normalize_heading_candidate(line)
    if not cleaned or len(cleaned) > 60:
        return None
    matched = _match_single_heading(cleaned, prev_blank=prev_blank)
    if matched is not None:
        return matched
    # Bilingual headings like "Kinh nghiệm / Experience" or "KINH NGHIỆM | EXPERIENCE"
    if "/" in cleaned or "|" in cleaned:
        parts = [p.strip() for p in re.split(r"\s*[/|]\s*", cleaned) if p.strip()]
        if len(parts) == 2:
            for part in parts:
                matched = _match_single_heading(part, prev_blank=prev_blank)
                if matched is not None:
                    return matched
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
