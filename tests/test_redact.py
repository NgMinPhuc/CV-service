"""Tests for PII redaction (NFR6)."""

from __future__ import annotations

import pytest

from cv_service.infrastructure.parsing.redact import detect_header_name, redact_pii


def test_redact_strips_all_pii_categories() -> None:
    sample = (
        "Jordan Taylor\n"
        "Email: jordan.taylor@example.org\n"
        "Phone: +84 912-345-678\n"
        "Address: 123 Main Street, District 1\n"
        "Gender: Female\n"
        "Age: 28\n"
        "LinkedIn: https://linkedin.com/in/jordantaylor\n"
        "GitHub: github.com/jordantaylor\n\n"
        "Built a Python and PostgreSQL microservice reducing latency by 35%.\n"
        "Contact me at backup@company.io or +1 (415) 555-0199. "
        "I am 28 years old living at 456 Oak Avenue, Austin."
    )
    header = detect_header_name(sample)
    assert header == "Jordan Taylor"
    cleaned = redact_pii(sample, extra_names=[header])

    for forbidden in (
        "Jordan Taylor",
        "jordan.taylor@example.org",
        "backup@company.io",
        "912-345-678",
        "555-0199",
        "linkedin.com/in/jordantaylor",
        "github.com/jordantaylor",
        "123 Main Street",
        "456 Oak Avenue",
        "Female",
        "28 years old",
    ):
        assert forbidden not in cleaned

    # Technical content and metrics are preserved
    assert "Python" in cleaned
    assert "PostgreSQL" in cleaned
    assert "35%" in cleaned


def test_redact_does_not_treat_passage_first_line_as_name() -> None:
    passage = "Payment Gateway Service\nBuilt Python APIs."
    assert redact_pii(passage) == passage


def test_redact_schemeless_personal_links_preserves_tech_names() -> None:
    sample = (
        "Built apps with Next.js, Node.js, Socket.IO, and ASP.NET. "
        "See someuser.github.io/portfolio and linkedin.com/in/someuser or myname.dev/cv."
    )
    cleaned = redact_pii(sample)
    assert "someuser.github.io" not in cleaned
    assert "linkedin.com/in/someuser" not in cleaned
    assert "myname.dev/cv" not in cleaned
    for tech in ("Next.js", "Node.js", "Socket.IO", "ASP.NET"):
        assert tech in cleaned


def test_detect_header_name_vietnamese_all_caps_and_two_column() -> None:
    vn_cv = "Nguyễn Minh Khoa\nBackend Developer\nEmail: khoa@example.com\n"
    assert detect_header_name(vn_cv) == "Nguyễn Minh Khoa"

    all_caps_cv = "TRẦN QUỐC BẢO\nSenior DevOps Engineer\n"
    assert detect_header_name(all_caps_cv) == "TRẦN QUỐC BẢO"

    two_col_cv = (
        "CONTACT\n"
        "email@example.com\n"
        "+84 901 234 567\n"
        "EDUCATION\n"
        "2018 - 2022\n"
        "Lê Hoàng Nam\n"
        "Software Engineer\n"
    )
    assert detect_header_name(two_col_cv) == "Lê Hoàng Nam"


def test_redact_name_variants_vietnamese_labels_and_dob_formats() -> None:
    sample = (
        "Họ và tên: Nguyễn Minh Khoa\n"
        "Ngày sinh: 12/04/1999\n"
        "Địa chỉ: 45 Lê Lợi, Quận 1\n"
        "Giới tính: Nam\n"
        "Số điện thoại: 0912345678\n"
        "12/04/1999 Birth date\n"
        "Date of birth\n"
        "12/04/1999\n"
        "Experience\n"
        "Senior Backend Engineer - Acme Robotics (Jan 2021 - Present)\n"
        "Project: Apollo Billing Engine led by Nguyen Minh Khoa and NGUYỄN MINH KHOA.\n"
    )
    cleaned = redact_pii(sample, extra_names=["Nguyễn Minh Khoa"])

    for forbidden in (
        "Nguyễn Minh Khoa",
        "Nguyen Minh Khoa",
        "NGUYỄN MINH KHOA",
        "12/04/1999",
        "45 Lê Lợi",
        "0912345678",
    ):
        assert forbidden not in cleaned

    # Project names, companies, job titles, and employment dates must remain intact
    assert "Senior Backend Engineer" in cleaned
    assert "Acme Robotics" in cleaned
    assert "Jan 2021 - Present" in cleaned
    assert "Apollo Billing Engine" in cleaned


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Alan Sample Email: alan.sample@example.com\nEducation", "Alan Sample"),
        ("# Alan Sample\nalan@example.com", "Alan Sample"),
        ("TRẦN CÔNG THÔNG\nFull-Stack Web Developer", "TRẦN CÔNG THÔNG"),
        ("Hà Nội\nLê Thị Mẫu\nBackend", "Lê Thị Mẫu"),
        ("Alan Sample | Curriculum Vitae\nResearch Interests\nBridges", "Alan Sample"),
        # Two-column CV: the contact block comes last, the e-mail address confirms the name.
        (
            "Oct 2025\nPROJECTS\nAcme Payment Hub\nBuilt it\n"
            + "Line of text here.\n" * 20
            + "ALAN SAMPLE\nasample@example.com",
            "ALAN SAMPLE",
        ),
        ("PROFILE\nAcme Payment Hub\nBuilt it", None),
        ("Summary\nVisual Studio Code\nPython", None),
        ("2019 to 2024\nBuilt tools\nResearch Interests\nAmazon Web Services", None),
    ],
)
def test_detect_header_name_real_layouts(text: str, expected: str | None) -> None:
    assert detect_header_name(text) == expected
