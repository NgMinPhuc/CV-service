"""Regression tests for Round 11g CV-service fixes (invented data only)."""

from __future__ import annotations

from cv_service.infrastructure.parsing.extractor import split_sections
from cv_service.infrastructure.parsing.passages import extract_passages


def _passages(text: str) -> list[str]:
    found = extract_passages(cv_id="c", user_id="u", full_text=text, sections=split_sections(text))
    return [p.text for p in found]


def test_contact_lines_next_to_bullets_are_redacted() -> None:
    after = """Jordan Sample
Backend Developer

Experience
- Built Java services for Booking.com partners.
pdqzv.dev
Địa chỉ liên hệ: 45 Lê Lợi, Huế

Skills
Java, PostgreSQL"""
    before = """Jordan Sample
Backend Developer

Experience
pdqzv.dev
Địa chỉ liên hệ: 45 Lê Lợi, Huế
- Built Java services for Booking.com partners with Node.js and ASP.NET.

Skills
Java, PostgreSQL"""
    for text in (after, before):
        joined = "\n".join(_passages(text))
        assert "pdqzv" not in joined
        assert "Lê Lợi" not in joined
        assert "Built Java services for Booking.com partners" in joined


def test_dropped_contact_line_does_not_split_an_entry() -> None:
    text = """Jordan Sample

Experience
Acme Corp, Backend Developer 2021 - 2023
Phone: 0912 345 678
- Built Java services.
- Ran PostgreSQL upgrades."""
    passages = _passages(text)
    assert len(passages) == 1
    assert "Acme Corp" in passages[0] and "PostgreSQL" in passages[0]
    assert "0912" not in passages[0]


def test_labeled_four_syllable_korean_name_is_redacted() -> None:
    text = (
        "氏名 : 김조르바\nEngineer\n\nExperience\n- Built APIs at Acme.\n- 김조르바 led the design."
    )
    joined = "\n".join(_passages(text))
    assert "김조르바" not in joined
    assert "led the design" in joined


def test_projects_written_as_single_sentences_are_split() -> None:
    text = """Jordan Sample

PROJECTS
Store checkout redesign in React and TypeScript for a retail client.
Fleet tracker service in Go with PostgreSQL storage for couriers.
Invoice parser in Python that reads scanned bills for accountants."""
    assert len(_passages(text)) == 3


def test_titled_project_with_sentences_stays_whole() -> None:
    text = """Jordan Sample

PROJECTS
Fleet Tracker
Built a tracking service in Go with PostgreSQL storage for couriers.
Added alerts that warn a courier when a parcel is running late."""
    assert len(_passages(text)) == 1
