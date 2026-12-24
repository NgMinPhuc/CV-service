"""Regression tests for Round 11f CV-service fixes (invented data only)."""

from __future__ import annotations

from unittest.mock import MagicMock

from cv_service.application.code_guard import check_draft_code_guard_with_reason
from cv_service.domain.models import RewriteDraft, SuggestionGuardStatus, SuggestionKind
from cv_service.infrastructure.parsing.extractor import _extract_pdf_page, _looks_glued_pdf_page
from cv_service.infrastructure.parsing.passages import _dedup_passage_lines, _segment_entries
from cv_service.infrastructure.parsing.redact import detect_header_name, redact_pii
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy


# ---------------------------------------------------------------------------
# 1. PDF glued-word fallback
# ---------------------------------------------------------------------------
def test_glued_pdf_page_falls_back_to_space_width() -> None:
    glued = (
        "SeniorSoftwareEngineeratExampleCorpBuildingDistributedSystems "
        "DesignedandmaintainedscalablemicroservicesusingPythonandGo "
        "Collaboratedwithproductteamstodeliverfeaturesonschedule "
        "Implementedobservabilityandautomateddeploymentpipelines "
        "ReducedlatencyacrossallcoreAPIendpointsbythirtypercent"
    )
    spaced = (
        "Senior Software Engineer at Example Corp Building Distributed Systems "
        "Designed and maintained scalable microservices using Python and Go "
        "Collaborated with product teams to deliver features on schedule "
        "Implemented observability and automated deployment pipelines "
        "Reduced latency across all core API endpoints by thirty percent"
    )
    assert _looks_glued_pdf_page(glued) is True
    assert _looks_glued_pdf_page(spaced) is False

    page = MagicMock()
    page.extract_text.side_effect = lambda **kw: spaced if kw.get("space_width") == 200.0 else glued
    assert _extract_pdf_page(page) == spaced
    assert page.extract_text.call_count == 2


def test_normal_pdf_page_does_not_override_space_width() -> None:
    normal = "Senior Backend Engineer\nBuilt scalable APIs with Python and PostgreSQL for 4 years."
    page = MagicMock()
    page.extract_text.return_value = normal
    assert _extract_pdf_page(page) == normal
    assert page.extract_text.call_count == 1


# ---------------------------------------------------------------------------
# 2. Redaction edge cases (a)-(e)
# ---------------------------------------------------------------------------
def test_redact_standalone_personal_domain_inside_section_keeps_tech_and_company_prose() -> None:
    text = (
        "Experience\n"
        "Backend Engineer at Acme Corp\n"
        "alex-example.com\n"
        "- Built real-time APIs with Node.js, ASP.NET, Socket.io, and next.js.\n"
        "- Integrated partner portal on Booking.com for hotel inventory.\n"
    )
    redacted = redact_pii(text)
    assert "alex-example.com" not in redacted
    assert "[REDACTED_URL]" in redacted
    assert "Node.js" in redacted
    assert "ASP.NET" in redacted
    assert "Socket.io" in redacted
    assert "next.js" in redacted
    assert "Booking.com" in redacted


def test_redact_vietnamese_address_inside_section() -> None:
    text = (
        "Experience\n"
        "Backend Engineer\n"
        "- Địa chỉ liên hệ: 42 Nguyễn Trãi, Phường Bến Thành, Quận 1, TP.HCM\n"
        "Địa chỉ liên hệ: 15 Lê Lợi, Đà Nẵng\n"
        "- Built payment services in Go.\n"
    )
    redacted = redact_pii(text)
    assert "Nguyễn Trãi" not in redacted
    assert "Lê Lợi" not in redacted
    assert "Built payment services in Go." in redacted


def test_redact_name_with_apostrophe_and_hyphen() -> None:
    text = (
        "Mary-Jane Zor'vath\n"
        "Backend Engineer\n"
        "Experience\n"
        "Mary-Jane Zor'vath led the platform migration.\n"
    )
    name = detect_header_name(text)
    assert name == "Mary-Jane Zor'vath"
    redacted = redact_pii(text, extra_names=[name])
    assert "Zor'vath" not in redacted
    assert "Mary-Jane" not in redacted


def test_redact_japanese_label_with_space_before_colon_and_korean_name() -> None:
    text = "氏名 : 김 민 수\nExperience\n김 민 수 built backend services in Python.\n"
    name = detect_header_name(text)
    assert name == "김 민 수"
    redacted = redact_pii(text, extra_names=[name])
    assert "김 민 수" not in redacted
    assert "氏名" not in redacted
    assert "built backend services in Python." in redacted


def test_redact_url_path_after_redacted_email_on_contact_line() -> None:
    text = (
        "Hanoi, Vietnam +84 912 345 678 alex.demo@example.com sites.example.com/alexdemo\n"
        "Experience\n"
        "Built integrations for partner.example.com/docs.\n"
    )
    redacted = redact_pii(text)
    assert "alexdemo" not in redacted
    assert "[REDACTED_EMAIL] [REDACTED_URL]" in redacted
    # Company URL inside experience prose stays intact
    assert "partner.example.com/docs" in redacted


# ---------------------------------------------------------------------------
# 3. DOCX unbulleted projects segmentation & same-passage deduplication
# ---------------------------------------------------------------------------
def test_segment_three_unbulleted_projects_splits_each_title() -> None:
    section = (
        "Order Management Portal\n"
        "Built a distributed order processing backend with FastAPI and Redis\n"
        "Tech stack: Python, FastAPI, Redis\n"
        "Realtime Analytics Dashboard\n"
        "Implemented streaming metrics aggregation for internal operations teams\n"
        "Tech stack: Go, Kafka, ClickHouse\n"
        "Invoice Billing Engine\n"
        "Automated monthly invoicing and webhook reconciliation for enterprise clients\n"
    )
    entries = _segment_entries(section)
    assert len(entries) == 3
    assert "Order Management Portal" in entries[0]
    assert "Realtime Analytics Dashboard" in entries[1]
    assert "Invoice Billing Engine" in entries[2]


def test_dedup_passage_lines_drops_exact_duplicates() -> None:
    raw = (
        "Senior Engineer, Example Corp\n"
        "- Built distributed APIs in Go\n"
        "- Built distributed APIs in Go\n"
        "- Improved latency by 30%\n"
        "- Built   distributed APIs in Go\n"
    )
    deduped = _dedup_passage_lines(raw)
    assert deduped.count("Built") == 1
    assert "Improved latency by 30%" in deduped


# ---------------------------------------------------------------------------
# 4. Skills: scrum requires work context in prose
# ---------------------------------------------------------------------------
def test_scrum_skill_requires_work_context_in_prose(taxonomy: SkillTaxonomy) -> None:
    assert "scrum" not in taxonomy.extract_skill_ids("The rugby scrum taught me patience.")
    assert "scrum" in taxonomy.extract_skill_ids("Worked in Scrum teams for 3 years.")
    assert "scrum" in taxonomy.extract_skill_ids("Served as Scrum Master for two squads.")
    assert "scrum" in taxonomy.extract_skill_ids("Practiced Agile/Scrum delivery.")
    assert "scrum" in taxonomy.extract_skill_ids("Facilitated daily scrum and sprint planning.")
    assert "scrum" in taxonomy.extract_skill_ids("Skills: Python, scrum, Docker")
    assert "scrum" in taxonomy.extract_skill_ids("Methodologies: Scrum, Waterfall")
    assert "scrum" in taxonomy.extract_skill_ids("Follow the Scrum process.")


def test_wrapped_lines_do_not_split_an_entry() -> None:
    from cv_service.infrastructure.parsing.passages import _segment_entries

    body = """Orbit Planner
Jan 2023 - May 2023
Tech stack: React, TypeScript, Redis, Jest,
Playwright
Maple Shop
Jun 2023 - Dec 2023
Tech stack: Go, Kafka"""
    entries = _segment_entries(body)
    assert any("Jest," in e and "Playwright" in e for e in entries)

    titled = """Night Lamp · C · RA4M2 · BLE · bare-metal · sensors
Firmware for a lamp that follows the room light.
Leaf Scan · Python · YOLO11 · Jetson · depth · camera
Finds sick leaves in a live video."""
    assert len(_segment_entries(titled)) == 2


# ---------------------------------------------------------------------------
# 5. Code guard: present-tense gerund bullets under current job
# ---------------------------------------------------------------------------
def test_code_guard_rejects_past_tense_rewrite_of_gerund_bullets_under_present_job(
    taxonomy: SkillTaxonomy,
) -> None:
    original = (
        "Software Engineer, Example Corp (2023 – Present)\n"
        "- Developing backend microservices in Python\n"
        "- Designing event-driven data pipelines\n"
        "- Building CI/CD automation workflows"
    )
    bad_rewrite = (
        "Software Engineer, Example Corp (2023 – Present)\n"
        "- Developed backend microservices in Python\n"
        "- Designed event-driven data pipelines\n"
        "- Built CI/CD automation workflows"
    )
    good_rewrite = (
        "Software Engineer, Example Corp (2023 – Present)\n"
        "- Developing scalable backend microservices in Python\n"
        "- Designing reliable event-driven data pipelines\n"
        "- Building automated CI/CD workflows"
    )
    allowed = set(taxonomy.extract_skill_ids(original))

    bad_draft = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section="experience",
        original_text=original,
        suggested_text=bad_rewrite,
        rationale="Clarified bullet wording.",
        evidence_quotes=[],
    )
    status, reason = check_draft_code_guard_with_reason(
        bad_draft, allowed_skill_ids=allowed, taxonomy=taxonomy
    )
    assert status == SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM
    assert reason == "ongoing_turned_finished"

    good_draft = RewriteDraft(
        skill_id="python",
        kind=SuggestionKind.REWRITE,
        section="experience",
        original_text=original,
        suggested_text=good_rewrite,
        rationale="Clarified bullet wording.",
        evidence_quotes=[],
    )
    status_ok, reason_ok = check_draft_code_guard_with_reason(
        good_draft, allowed_skill_ids=allowed, taxonomy=taxonomy
    )
    assert status_ok is None
    assert reason_ok is None
