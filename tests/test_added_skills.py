"""Skills that real resumes and job posts mention but the first catalogue lacked."""

from __future__ import annotations

from pathlib import Path

import pytest

from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

_TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "taxonomy" / "skills.yaml"


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_yaml(_TAXONOMY_PATH)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Databases: MySQL, MongoDB, SQLite", {"mysql", "mongodb", "sqlite"}),
        ("Languages: C, C++, Python", {"c", "cpp", "python"}),
        ("Strong in C/C++ and Bash scripting", {"c", "cpp", "bash"}),
        ("CI/CD with GitLab CI, Helm and Argo CD", {"cicd", "helm", "argocd"}),
        ("Google Cloud Platform (GCP), BigQuery", {"gcp", "bigquery"}),
        ("Built RAG pipelines on LLMs", {"llm"}),
        ("Jetpack Compose and Firebase", {"jetpack-compose", "firebase"}),
        ("Embedded C on FreeRTOS", {"embedded-systems"}),
        ("SOLID principles, data structures", {"oop", "dsa"}),
        ("Lập trình C cơ bản", {"c"}),
        ("Built a RAG pipeline", {"llm"}),
        ("C & C++, or C++ & C", {"c", "cpp"}),
        ("C Programming, Java", {"c", "java"}),
        ("Wrote drivers in C. Built test tools.", {"c"}),
        ("ELK stack, DynamoDB", {"elasticsearch", "aws"}),
    ],
)
def test_new_skills_are_found(taxonomy: SkillTaxonomy, text: str, expected: set[str]) -> None:
    assert expected <= set(taxonomy.extract_skill_ids(text))


@pytest.mark.parametrize(
    "text",
    [
        "Presented quarterly results to C-level executives and the C suite",
        "Raised a Series C round led by investors",
        "Reviewed by John C. Smith in Washington, D.C.",
        "Lead C&B policy, R&D and M&C reviews",
        "K. Woosik, J. Kim, C. Rott, et al., a paper on detectors",
        "A P P L I C AT I O N",
        "Took the helm of a team of six; at the helm since 2020",
        "Reported RAG status to the steering group every week",
        "Solid communication skills and a solid track record",
        "Vitamin C supplier, grade C materials",
    ],
)
def test_ordinary_prose_is_not_a_new_skill(taxonomy: SkillTaxonomy, text: str) -> None:
    assert taxonomy.extract_skill_ids(text) == []
