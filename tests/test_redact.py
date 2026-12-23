"""Tests for PII redaction (NFR6)."""

from __future__ import annotations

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
