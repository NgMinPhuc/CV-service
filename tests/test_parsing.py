"""Tests for PDF, DOCX, and plain text parsing, section splitting, and passage extraction."""

from __future__ import annotations

import pytest

from cv_service.application.code_guard import check_draft_code_guard
from cv_service.domain.errors import InvalidInputError
from cv_service.domain.models import (
    CvFileFormat,
    CvPassageType,
    RewriteDraft,
    SuggestionGuardStatus,
    SuggestionKind,
)
from cv_service.infrastructure.ai_client.grpc_client import AiKnowledgeGrpcClient
from cv_service.infrastructure.config import Settings
from cv_service.infrastructure.parsing.extractor import (
    extract_cv_text,
    normalize_text,
    split_sections,
)
from cv_service.infrastructure.parsing.passages import extract_passages
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy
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


def test_b1_long_passages_split_and_header_body_preserved() -> None:
    # Unheaded long CV splits into <=1500-char passages
    para = "Built distributed backend services in Python and PostgreSQL for internal tooling. " * 15
    long_unheaded = "\n\n".join([para, para, para])
    sections = split_sections(long_unheaded)
    passages = extract_passages(
        cv_id="cv-long", user_id="u1", full_text=long_unheaded, sections=sections
    )
    assert len(passages) >= 2
    assert all(len(p.text) <= 1500 for p in passages)

    # Substantial non-contact header content before first heading is kept
    cv_with_header_bio = (
        "Jordan Lee\n"
        "Email: jordan@example.com\n\n"
        "Backend engineer with seven years building Go microservices, PostgreSQL storage engines, "
        "and Kubernetes deployment pipelines for high-reliability teams.\n\n"
        "Education\n"
        "B.Sc. Computer Science, State University\n"
    )
    sec2 = split_sections(cv_with_header_bio)
    p2 = extract_passages(cv_id="cv-hdr", user_id="u1", full_text=cv_with_header_bio, sections=sec2)
    assert any(p.passage_type == CvPassageType.OTHER and "Go microservices" in p.text for p in p2)
    assert all("jordan@example.com" not in p.text for p in p2)


def test_b2_embed_timeout_default_is_90s() -> None:
    assert Settings().ai_embed_timeout_seconds == 90.0
    client = AiKnowledgeGrpcClient("localhost:8103")
    assert client._embed_timeout_seconds == 90.0


def test_b3_vietnamese_and_english_headings() -> None:
    vn_cv = """
MỤC TIÊU NGHỀ NGHIỆP
Kỹ sư phần mềm tập trung vào hệ thống backend.

KINH NGHIỆM LÀM VIỆC
Backend Engineer - Công ty ABC (2021 - 2024)
- Phát triển API bằng Go và PostgreSQL.

du an
Hệ thống thanh toán nội bộ
- Thiết kế hàng đợi xử lý bất đồng bộ với Kafka.

Học vấn
Đại học Bách Khoa

Kỹ năng
Go, Python, Docker

Chứng chỉ
AWS Solutions Architect

Hoạt động
Câu lạc bộ lập trình sinh viên
"""
    sections = split_sections(normalize_text(vn_cv))
    assert {
        "summary",
        "experience",
        "projects",
        "education",
        "skills",
        "certifications",
        "other",
    } <= set(sections.keys())

    en_cv = """
Work History
Engineer - Acme (2022 - 2024)
- Maintained Python services.

Open Source
CLI Tool
- Built Rust parser.

Publications
Distributed Consensus Notes

Languages
English, Vietnamese
"""
    en_sections = split_sections(normalize_text(en_cv))
    assert {"experience", "projects", "other"} <= set(en_sections.keys())


def test_b4_ligatures_and_code_guard_fact_preservation(taxonomy: SkillTaxonomy) -> None:
    # B4b: ligatures normalized without harming Vietnamese or bullets
    raw = "• Built workﬂow engine with high eﬃciency và tối ưu hiệu năng."
    norm = normalize_text(raw)
    assert norm == "- Built workflow engine with high efficiency và tối ưu hiệu năng."

    # B4a: dropped number/version withheld
    dropped_num = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Migrated Python 3.11 service, cutting latency by 40%.",
        suggested_text="Migrated Python service and reduced latency.",
        rationale="Tightened wording.",
    )
    assert (
        check_draft_code_guard(dropped_num, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    # B4a: dropped taxonomy skill withheld
    dropped_skill = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Built Python APIs backed by Redis.",
        suggested_text="Built Python APIs.",
        rationale="Shortened sentence.",
    )
    assert (
        check_draft_code_guard(
            dropped_skill, allowed_skill_ids={"python", "redis"}, taxonomy=taxonomy
        )
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )

    # B4a: internal identifier in rationale withheld
    leaked_rationale = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Built Python APIs.",
        suggested_text="Developed Python APIs.",
        rationale="Kept Python because it is in allowed_skill_ids.",
    )
    assert (
        check_draft_code_guard(leaked_rationale, allowed_skill_ids={"python"}, taxonomy=taxonomy)
        == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    )


def test_b5_wrapped_pdf_bullet_lines_and_new_role_headers() -> None:
    cv_text = """
Experience
Backend Engineer - Acme Corp (2022 - Present)
- Designed PostgreSQL schemas and caching layers
for high-throughput payment services.
- Built internal tooling using
Redis and Docker.
Software Engineer - Beta Labs (2020 - 2022)
- Maintained Node.js APIs.
Gamma Inc
Platform Engineer | 2018 - 2020
- Operated Kubernetes clusters.
"""
    sections = split_sections(normalize_text(cv_text))
    passages = extract_passages(cv_id="cv-wrap", user_id="u1", full_text=cv_text, sections=sections)
    exp = [p.text for p in passages if p.passage_type == CvPassageType.EXPERIENCE]
    assert len(exp) == 3
    assert "caching layers for high-throughput payment services." in exp[0]
    assert "using Redis and Docker." in exp[0]
    assert "Beta Labs" in exp[1]
    assert "Gamma Inc" in exp[2] and "Kubernetes" in exp[2]


def test_b11_markdown_bold_not_treated_as_bullet() -> None:
    text = "**Senior Backend Engineer**\n* Built Go services\n• Maintained PostgreSQL"
    assert normalize_text(text) == (
        "**Senior Backend Engineer**\n- Built Go services\n- Maintained PostgreSQL"
    )


def test_compound_headings_and_bare_portfolio_contact() -> None:
    cv_text = """
Alex Doe
Portfolio: example.dev/alex

TÓM TẮT NĂNG LỰC
Kỹ sư phần mềm backend.

KINH NGHIỆM THỰC TẬP THỰC TẾ
Intern - Acme (2023)
- Xây dựng API.

DỰ ÁN FULL-STACK NỔI BẬT
Hệ thống quản lý
Dự án sử dụng React và Node.js.
Projects: DemoApp

HỌC VẤN & NGHIÊN CỨU KHOA HỌC
Đại học Công Nghệ

Work Experience & Internships
Engineer - Beta (2024)
Experience with Docker and AWS.

Journal Articles
Paper on Distributed Systems
"""
    sections = split_sections(normalize_text(cv_text))
    assert {"header", "summary", "experience", "projects", "education", "other"} <= set(
        sections.keys()
    )
    assert "Portfolio" in sections["header"]
    assert "Dự án sử dụng React" in sections["projects"]
    assert "Projects: DemoApp" in sections["projects"]
    assert "Experience with Docker and AWS." in sections["experience"]


def test_extra_bullets_and_lone_bullet_symbol() -> None:
    raw = "▸ First item\n► Second item\n– Third item\n➢\nFourth item\n✓"
    assert normalize_text(raw) == "- First item\n- Second item\n- Third item\n- Fourth item"


def test_entry_boundaries_blank_line_after_header_and_employer_before_role() -> None:
    # (a) Header followed by blank line then bullets stays one entry
    md_exp = """
Experience
Senior Engineer - Acme Corp (2022 - Present)

- Built Go microservices.
- Operated Kubernetes clusters.
"""
    sec_a = split_sections(normalize_text(md_exp))
    p_a = extract_passages(cv_id="cv-a", user_id="u1", full_text=md_exp, sections=sec_a)
    assert len(p_a) == 1
    assert "Acme Corp" in p_a[0].text and "Kubernetes" in p_a[0].text

    # (b) Employer line before role/date line opens a new entry instead of gluing to previous bullet
    pdf_exp = """
Experience
First Corp Austin, TX
Backend Engineer | 2020 - 2022
- Built payment pipelines in Python without trailing period
Second Corp Seattle, WA
Staff Engineer | 2022 - Present
- Led Go platform migration.
"""
    sec_b = split_sections(normalize_text(pdf_exp))
    p_b = extract_passages(cv_id="cv-b", user_id="u1", full_text=pdf_exp, sections=sec_b)
    exp_b = [p.text for p in p_b if p.passage_type == CvPassageType.EXPERIENCE]
    assert len(exp_b) == 2
    assert "Second Corp" not in exp_b[0]
    assert exp_b[1].startswith("Second Corp Seattle, WA Staff Engineer")


def test_bulleted_employer_line_opens_its_own_entry() -> None:
    from cv_service.infrastructure.parsing.passages import _segment_entries

    entries = _segment_entries(
        "- Acme Springfield, IL\n"
        "Software Engineer Oct 2016 – Present\n"
        "- Search: Built the indexing service\n"
        "used by every team.\n"
        "- Globex Portland, OR\n"
        "Data Engineer Jan 2014 – Oct 2016\n"
        "- Billing: Wrote the daily reports."
    )
    assert entries == [
        "Acme Springfield, IL Software Engineer Oct 2016 – Present\n"
        "- Search: Built the indexing service used by every team.",
        "Globex Portland, OR Data Engineer Jan 2014 – Oct 2016\n"
        "- Billing: Wrote the daily reports.",
    ]


def test_wrapped_capitalised_line_before_piped_header_stays_with_its_bullet() -> None:
    from cv_service.infrastructure.parsing.passages import _segment_entries

    entries = _segment_entries(
        "ACME | INTERN\n"
        "June 2014 – Sep 2014 | Springfield, IL\n"
        "- Reviewed code using Backbone, Jade,\n"
        "Stylus and Scala using Play\n"
        "GLOBEX | ENGINEER\n"
        "May 2013 – Aug 2013 | Portland, OR\n"
        "- Shipped the editor."
    )
    assert len(entries) == 2
    assert entries[0].endswith("Backbone, Jade, Stylus and Scala using Play")
    assert entries[1].startswith("GLOBEX | ENGINEER May 2013")


def test_extract_passages_preserves_one_bullet_per_line() -> None:
    cv_text = (
        "Experience\n"
        "Backend Engineer - Acme Corp (2022 - Present)\n"
        "- Built Python APIs for billing.\n"
        "- Reduced PostgreSQL query latency by 30%.\n"
        "- Managed Docker deployments.\n"
    )
    sections = split_sections(cv_text)
    passages = extract_passages(
        cv_id="cv-bullets",
        user_id="user-1",
        full_text=cv_text,
        sections=sections,
    )
    exp = [p for p in passages if p.passage_type == CvPassageType.EXPERIENCE]
    assert len(exp) == 1
    lines = exp[0].text.splitlines()
    assert lines == [
        "Backend Engineer - Acme Corp (2022 - Present)",
        "- Built Python APIs for billing.",
        "- Reduced PostgreSQL query latency by 30%.",
        "- Managed Docker deployments.",
    ]
