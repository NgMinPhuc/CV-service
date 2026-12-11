"""Tests for PDF, DOCX, and plain text parsing, section splitting, and passage extraction."""

from __future__ import annotations

import pytest

from cv_service.domain.errors import InvalidInputError
from cv_service.domain.models import CvFileFormat, CvPassageType
from cv_service.infrastructure.parsing.extractor import extract_cv_text, split_sections
from cv_service.infrastructure.parsing.passages import extract_passages
from tests.conftest import make_synthetic_docx, make_synthetic_pdf

SYNTHETIC_CV_TEXT = """Alex Morgan
Email: alex.morgan@example.com
Phone: +1 415-555-0100

Summary
Backend software engineer building reliable APIs in Python and Go.

Experience
Backend Engineer - Acme Corp (2022 - Present)
- Designed PostgreSQL schemas and Redis caching layers.
- Reduced API p95 latency by 40% across 12 services.

Software Engineer - Beta Labs (2020 - 2022)
- Built Node.js and Docker pipelines for CI/CD.

Projects
Distributed Queue Engine
- Implemented C++ worker pool with gRPC transport.

Education
B.Sc. Computer Science, Example University
"""


def test_parse_text_sections_and_passages() -> None:
    text = extract_cv_text(
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=SYNTHETIC_CV_TEXT,
    )
    sections = split_sections(text)
    assert {"summary", "experience", "projects", "education"} <= set(sections.keys())

    passages = extract_passages(
        cv_id="cv-1",
        user_id="user-1",
        full_text=text,
        sections=sections,
    )
    types = [p.passage_type for p in passages]
    assert CvPassageType.SUMMARY in types
    assert types.count(CvPassageType.EXPERIENCE) == 2
    assert types.count(CvPassageType.PROJECT) == 1
    assert CvPassageType.EDUCATION in types

    # Verify PII is stripped from every passage
    for p in passages:
        assert "alex.morgan@example.com" not in p.text
        assert "415-555-0100" not in p.text
        assert "Alex Morgan" not in p.text


def test_parse_synthetic_pdf() -> None:
    pdf_bytes = make_synthetic_pdf(
        "Summary\nSenior engineer using Python and Kubernetes.\n"
        "Experience\nBuilt gRPC services with PostgreSQL."
    )
    text = extract_cv_text(
        file_format=CvFileFormat.PDF,
        file_content=pdf_bytes,
        raw_text="",
    )
    assert "Python" in text
    assert "PostgreSQL" in text


def test_parse_synthetic_docx() -> None:
    docx_bytes = make_synthetic_docx(
        [
            "Summary",
            "Fullstack engineer skilled in TypeScript, React, and Docker.",
            "Projects",
            "Analytics Dashboard",
            "- Built real-time charts using Next.js and Redis.",
        ]
    )
    text = extract_cv_text(
        file_format=CvFileFormat.DOCX,
        file_content=docx_bytes,
        raw_text="",
    )
    sections = split_sections(text)
    assert "summary" in sections
    assert "projects" in sections
    assert "Next.js" in sections["projects"]


def test_parse_enforces_size_and_length_limits() -> None:
    with pytest.raises(InvalidInputError, match="max size"):
        extract_cv_text(
            file_format=CvFileFormat.PDF,
            file_content=b"x" * 2048,
            raw_text="",
            max_file_bytes=1024,
        )

    with pytest.raises(InvalidInputError, match="max length"):
        extract_cv_text(
            file_format=CvFileFormat.TEXT,
            file_content=b"",
            raw_text="a" * 500,
            max_text_chars=100,
        )
