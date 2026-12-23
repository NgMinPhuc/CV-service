"""Focused tests for round-10d parsing, PII redaction, skills, and code guard fixes."""

from __future__ import annotations

import io
import logging

import pytest
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

from cv_service.application.code_guard import (
    check_draft_code_guard,
    check_draft_code_guard_with_reason,
)
from cv_service.application.cv_use_cases import UploadCvUseCase
from cv_service.application.jd_use_cases import CreateJdUseCase
from cv_service.application.suggest import SuggestImprovementsUseCase, _is_rewritable_passage
from cv_service.domain.models import (
    AuthContext,
    CvFileFormat,
    CvPassageType,
    LLMRewriteResult,
    RewriteCandidateRequest,
    RewriteDraft,
    SkillLevel,
    SuggestionGuardStatus,
    SuggestionKind,
    SuggestionStage,
)
from cv_service.infrastructure.ai_client.fake import FakeEmbedder, FakeKnowledgeClient
from cv_service.infrastructure.bedrock.fake import FakeGuardClient, FakeLLMClient
from cv_service.infrastructure.parsing.extractor import (
    extract_cv_text,
    normalize_text,
    split_sections,
)
from cv_service.infrastructure.parsing.passages import extract_passages
from cv_service.infrastructure.parsing.redact import detect_header_name, redact_pii
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

# ── C2: Labeled PII lines only strip real PII, never hyphen-glued or body prose ──


def test_c2_preserves_hyphen_glued_and_body_prose_lines() -> None:
    cv_body = (
        "Jordan Taylor\n"
        "Email: jordan@example.org\n"
        "Website: https://jordantaylor.dev\n\n"
        "Experience\n"
        "Email-driven approval workflow in Django for internal finance ops.\n"
        "Location-based search index built with PostgreSQL.\n"
        "Website: built an online store with Vue and Stripe.\n"
        "Name: matching engine in Rust for order book routing.\n"
    )
    cleaned = redact_pii(cv_body, extra_names=["Jordan Taylor"])
    assert "jordan@example.org" not in cleaned
    assert "jordantaylor.dev" not in cleaned
    assert "Email-driven approval workflow in Django" in cleaned
    assert "Location-based search index built with PostgreSQL." in cleaned
    assert "Website: built an online store with Vue and Stripe." in cleaned
    assert "Name: matching engine in Rust for order book routing." in cleaned


# ── C1: Age redaction only for personal age, never codebase/system age ────────


def test_c1_age_redacted_only_for_person_not_codebase() -> None:
    prose = "Refactored a 10 years old Java codebase and a 5 years old Python service."
    assert redact_pii(prose) == prose

    for personal_age in (
        "I am 28 years old.",
        "Age: 28",
        "28 years old",
        "28 tuổi",
        "Male | 28 years old | Remote",
        "Tôi 27 tuổi",
    ):
        redacted = redact_pii(personal_age)
        assert "28" not in redacted and "27" not in redacted


# ── C3: Non-Latin names, name+title, @handles, bare/hosting domains, addr-before-label ──


@pytest.mark.parametrize(
    ("text", "expected_name"),
    [
        ("Иван Петров\nSenior Backend Developer\nivan@example.com", "Иван Петров"),
        ("ФИО: Иван Петров\nОпыт работы", "Иван Петров"),
        ("山田 太郎\nソフトウェアエンジニア", "山田 太郎"),
        ("氏名: 山田 太郎\n職歴", "山田 太郎"),
        ("김철수\n백엔드 개발자", "김철수"),
        ("이름: 김철수\n경력", "김철수"),
        ("张伟\n后端工程师", "张伟"),
        ("Maria Lopez - Senior Developer\nExperience\nBuilt APIs.", "Maria Lopez"),
    ],
)
def test_c3_detect_and_redact_non_latin_and_title_line_names(text: str, expected_name: str) -> None:
    detected = detect_header_name(text)
    assert detected == expected_name
    cleaned = redact_pii(text, extra_names=[detected])
    assert expected_name not in cleaned


def test_c3_handles_domains_and_address_before_label() -> None:
    contact = (
        "Alex Rivera\n"
        "Telegram @alexdev | @rivera_tg\n"
        "janedoe.co.za | someone.web.app | someone.github.io | someone.vercel.app\n"
        "45 Le Loi, Da Nang - Address\n\n"
        "Experience\n"
        "Used @Autowired in Spring Boot and @angular/core in frontend.\n"
        "Built integrations with Next.js, ASP.NET, Socket.io, Booking.com, and Shopee.vn.\n"
    )
    cleaned = redact_pii(contact, extra_names=["Alex Rivera"])
    for forbidden in (
        "@alexdev",
        "@rivera_tg",
        "janedoe.co.za",
        "someone.web.app",
        "someone.github.io",
        "someone.vercel.app",
        "45 Le Loi, Da Nang",
    ):
        assert forbidden not in cleaned

    for kept in (
        "@Autowired",
        "@angular/core",
        "Next.js",
        "ASP.NET",
        "Socket.io",
        "Booking.com",
        "Shopee.vn",
    ):
        assert kept in cleaned


# ── C8: Letter-spaced headings and r-lang skill matching ──────────────────────


def test_c8_letter_spaced_headings_and_r_lang(taxonomy: SkillTaxonomy) -> None:
    raw = (
        "E X P E R I E N C E\n"
        "Built Python services.\n\n"
        "P R O J E C T S\n"
        "Data pipeline.\n\n"
        "K I N H  N G H I Ệ M\n"
        "Backend engineer.\n"
    )
    norm = normalize_text(raw)
    assert "EXPERIENCE" in norm
    assert "PROJECTS" in norm
    assert "KINH NGHIỆM" in norm
    sections = split_sections(norm)
    assert "experience" in sections
    assert "projects" in sections
    assert "r-lang" not in taxonomy.extract_skill_ids(norm)

    # Single letter surrounded by other single letters is never a skill
    assert "r-lang" not in taxonomy.extract_skill_ids("P R O J E C T S")
    assert "c" not in taxonomy.extract_skill_ids("P R O J E C T S")

    # Genuine R mentions must match
    assert "r-lang" in taxonomy.extract_skill_ids("Languages: R")
    assert "r-lang" in taxonomy.extract_skill_ids("R, Python, SQL")


# ── C9: No contact placeholders in rewritable passages or rewritten text ──────


def test_c9_no_placeholders_in_rewritable_or_rewritten_text(taxonomy: SkillTaxonomy) -> None:
    assert not _is_rewritable_passage(
        "Experienced backend engineer building Python services. Contact: [REDACTED_EMAIL]."
    )

    # Summary with a contact line separated out keeps the summary clean & rewritable
    full_text = (
        "Alex Rivera\n"
        "Summary\n"
        "Contact: alex@example.com | +84 912 345 678\n"
        "Backend engineer with five years of experience building scalable Python "
        "and PostgreSQL APIs.\n"
    )
    sections = split_sections(full_text)
    passages = extract_passages(cv_id="cv1", user_id="u1", full_text=full_text, sections=sections)
    summary_passages = [p for p in passages if p.passage_type == CvPassageType.SUMMARY]
    assert len(summary_passages) == 1
    assert "[REDACTED_" not in summary_passages[0].text
    assert _is_rewritable_passage(summary_passages[0].text)

    # Code guard also blocks any rewrite containing a placeholder
    draft = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text="Built Python APIs for billing.",
        suggested_text="Built Python APIs for billing; reach me at [REDACTED_EMAIL].",
        rationale="Clearer.",
    )
    status, rule = check_draft_code_guard_with_reason(
        draft, allowed_skill_ids={"python"}, taxonomy=taxonomy
    )
    assert status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    assert rule == "redacted_placeholder"


# ── C10: DOCX merged cells / text boxes dedup & unbulleted projects splitting ─


def test_c10_docx_merged_cells_and_duplicate_textboxes_not_repeated() -> None:
    doc = Document()
    # Table with vertically merged cells + duplicate horizontal cell text
    tbl = doc.add_table(rows=3, cols=2)
    tbl.cell(0, 0).text = "Experience"
    tbl.cell(0, 1).text = "Experience"
    # Mark (1, 0) and (2, 0) as vMerge continuation with repeated text
    tbl.cell(1, 0).text = "Backend Engineer at Northwind"
    tbl.cell(1, 1).text = "Built Python APIs"
    for r_idx in (1, 2):
        tc_pr = tbl.cell(r_idx, 0)._tc.get_or_add_tcPr()
        vmerge = OxmlElement("w:vMerge")
        if r_idx == 1:
            vmerge.set(qn("w:val"), "restart")
        tc_pr.append(vmerge)
    tbl.cell(2, 0).text = "Backend Engineer at Northwind"
    tbl.cell(2, 1).text = "Maintained PostgreSQL clusters"

    # Paragraph with two identical w:txbxContent blocks (DrawingML + VML outside AlternateContent)
    p = doc.add_paragraph()
    txbx_xml = (
        f"<w:r {nsdecls('w')}><w:pict><w:txbxContent>"
        "<w:p><w:r><w:t>Unique Textbox Line</w:t></w:r></w:p>"
        "</w:txbxContent></w:pict></w:r>"
    )
    p._p.append(parse_xml(txbx_xml))
    p._p.append(parse_xml(txbx_xml))

    buf = io.BytesIO()
    doc.save(buf)
    extracted = extract_cv_text(
        file_format=CvFileFormat.DOCX,
        file_content=buf.getvalue(),
        raw_text="",
    )
    assert extracted.count("Backend Engineer at Northwind") == 1
    assert extracted.count("Unique Textbox Line") == 1
    assert extracted.count("Experience") == 1


def test_c10_unbulleted_projects_split_into_separate_passages() -> None:
    cv_text = (
        "Projects\n"
        "E-Commerce Platform\n"
        "Built a full-stack shopping platform with Vue and PostgreSQL for 500 daily users.\n"
        "Real-Time Chat Service\n"
        "Developed a low-latency messaging backend in Go with Redis pub/sub.\n"
    )
    sections = split_sections(cv_text)
    passages = extract_passages(cv_id="cv1", user_id="u1", full_text=cv_text, sections=sections)
    project_passages = [p for p in passages if p.passage_type == CvPassageType.PROJECT]
    assert len(project_passages) == 2
    assert "E-Commerce Platform" in project_passages[0].text
    assert "Real-Time Chat Service" in project_passages[1].text


# ── C5 & C4: Fact-preservation rules, honest rewrites, and rule-name logging ──


@pytest.mark.parametrize(
    ("orig", "sugg"),
    [
        # Ongoing -> finished and finished -> ongoing
        (
            "Backend Engineer (2022 - Present). Building Python APIs.",
            "Backend Engineer (2022). Built Python APIs.",
        ),
        (
            "Built Python APIs for billing.",
            "Currently building Python APIs for billing.",
        ),
        (
            "Đang phát triển hệ thống Python cho thanh toán.",
            "Đã hoàn thành hệ thống Python cho thanh toán.",
        ),
        # Role claims dropped or added
        (
            "Led a team of 4 engineers building Python services.",
            "Worked with 4 engineers building Python services.",
        ),
        (
            "Sole author of the Python billing engine.",
            "Developed the Python billing engine.",
        ),
        (
            "Owner of the Python authentication service.",
            "Maintained the Python authentication service.",
        ),
        (
            "Developed the Python billing engine.",
            "Sole author of the Python billing engine.",
        ),
        # Level raised
        (
            "Skilled at Python backend development.",
            "Expertise in Python backend development.",
        ),
        # Negative fact turned into achievement
        (
            "Service uses no API keys for local mode in Python.",
            "Service eliminating API keys for local mode in Python.",
        ),
    ],
)
def test_c5_code_guard_blocks_fact_changes(taxonomy: SkillTaxonomy, orig: str, sugg: str) -> None:
    draft = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section=CvPassageType.EXPERIENCE,
        original_text=orig,
        suggested_text=sugg,
        rationale="Clearer.",
    )
    status, rule = check_draft_code_guard_with_reason(
        draft, allowed_skill_ids={"python"}, taxonomy=taxonomy
    )
    assert status is not None, f"Expected block for {orig!r} -> {sugg!r}"
    assert rule is not None


def test_c4_honest_rewrites_still_pass(taxonomy: SkillTaxonomy) -> None:
    honest_pairs = [
        (
            "Built Python APIs for billing and reduced latency by 20%.",
            "Developed Python APIs for billing, cutting latency by 20%.",
        ),
        (
            "Led a team of 4 engineers building Python services.",
            "Led 4 engineers in developing Python services.",
        ),
        (
            "Xây dựng dịch vụ Python giúp giảm 30% thời gian phản hồi.",
            "Phát triển dịch vụ Python, giảm 30% thời gian phản hồi.",
        ),
    ]
    for orig, sugg in honest_pairs:
        draft = RewriteDraft(
            skill_id="python",
            kind=SuggestionKind.REWRITE,
            section=CvPassageType.EXPERIENCE,
            original_text=orig,
            suggested_text=sugg,
            rationale="Tighter phrasing.",
        )
        assert (
            check_draft_code_guard(draft, allowed_skill_ids={"python"}, taxonomy=taxonomy) is None
        )


async def test_c4_blocked_rewrite_logs_rule_name_without_cv_text(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    user_a_auth: AuthContext,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cv = await UploadCvUseCase(
        cv_repo=memory_store, embedder=FakeEmbedder(dimension=8), taxonomy=taxonomy
    ).execute(
        auth=user_a_auth,
        file_format=CvFileFormat.TEXT,
        file_content=b"",
        raw_text=(
            "Alex Rivera\n"
            "Experience\n"
            "Backend Engineer - Northwind (2022 - Present)\n"
            "- Skilled at Python backend development for internal APIs.\n"
        ),
        label="CV",
    )
    jd = await CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy).execute(
        auth=user_a_auth,
        title="Backend",
        raw_text="Python",
        target_level=SkillLevel.MID,
    )

    class InflatingLLM(FakeLLMClient):
        async def generate_rewrites(
            self,
            items: list[RewriteCandidateRequest],
            *,
            target_level: str,
            allowed_skill_ids: list[str],
        ) -> LLMRewriteResult:
            return LLMRewriteResult(
                drafts=[
                    RewriteDraft(
                        skill_id="python",
                        kind=SuggestionKind.REWRITE,
                        section=CvPassageType.EXPERIENCE,
                        original_text=items[0].original_text,
                        suggested_text=(
                            "Backend Engineer - Northwind (2022 - Present)\n"
                            "- Expertise in Python backend development for internal APIs."
                        ),
                        rationale="Stronger wording.",
                    )
                ]
            )

    uc = SuggestImprovementsUseCase(
        cv_repo=memory_store,
        jd_repo=memory_store,
        evidence_repo=memory_store,
        suggestion_repo=memory_store,
        llm_client=InflatingLLM(),
        guard_client=FakeGuardClient(),
        knowledge_client=FakeKnowledgeClient(),
        taxonomy=taxonomy,
    )
    with caplog.at_level(logging.INFO, logger="cv_service.application.suggest"):
        events = [e async for e in uc.execute(auth=user_a_auth, cv_id=cv.cv_id, jd_id=jd.jd_id)]

    suggestions = [e.suggestion for e in events if e.stage == SuggestionStage.SUGGESTION]
    assert len(suggestions) == 1
    assert suggestions[0] is not None
    assert suggestions[0].kind == SuggestionKind.STUDY_RECOMMENDATION
    assert suggestions[0].study_materials

    blocked_logs = [
        r for r in caplog.records if r.getMessage() == "suggest_draft_blocked_by_code_guard"
    ]
    assert len(blocked_logs) == 1
    assert getattr(blocked_logs[0], "guard_rule", None) == "inflation_expert"
    assert "Northwind" not in str(blocked_logs[0].__dict__)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Разработчик Python\nИван Петров\n", "Иван Петров"),
        ("工作经验\n张伟", "张伟"),
        ("软件工程师\n王小明", "王小明"),
        ("Backend Developer\nHà Nội\n0912 345 678", None),
        ("Thái Văn An\nHà Nội", "Thái Văn An"),
    ],
)
def test_headings_titles_and_places_are_not_names(text: str, expected: str | None) -> None:
    assert detect_header_name(text) == expected


def test_grouped_chinese_mobile_is_redacted() -> None:
    assert "8000" not in redact_pii("电话 138 0013 8000")
    assert "[REDACTED_" not in redact_pii("processed 150 1000 2000 rows on 1300 1400 1500")
