"""Tests for skills taxonomy (208 skills), tricky aliases, JD weights, and level inference."""

from __future__ import annotations

from cv_service.domain.models import SkillLevel
from cv_service.infrastructure.taxonomy.skills import SkillEntry, SkillTaxonomy


def test_taxonomy_loads_208_skills(taxonomy: SkillTaxonomy) -> None:
    assert len(taxonomy) == 208


def test_tricky_special_char_aliases(taxonomy: SkillTaxonomy) -> None:
    text = (
        "Experienced in C#, Node.js, .NET Core, k8s, Postgres, and TypeScript. "
        "Avoid false positives on words like 'category' or 'reacting'."
    )
    found = set(taxonomy.extract_skill_ids(text))
    assert "csharp" in found
    assert "nodejs" in found
    assert "dotnet" in found
    assert "postgresql" in found
    assert "kubernetes" in found
    assert "typescript" in found

    # Verify C++ / C# / C / CI/CD boundary matching directly
    special_tax = SkillTaxonomy(
        [
            SkillEntry(skill_id="cpp", name="C++", category="language", aliases=("c++",)),
            SkillEntry(skill_id="c", name="C", category="language", aliases=()),
            SkillEntry(skill_id="cicd", name="CI/CD", category="devops", aliases=("ci/cd",)),
        ]
    )
    matched = set(special_tax.extract_skill_ids("Built C++ engine with CI/CD pipelines."))
    assert matched == {"cpp", "cicd"}
    assert "c" not in matched


def test_jd_skill_weights_required_vs_nice_to_have(taxonomy: SkillTaxonomy) -> None:
    jd_text = """
Requirements:
- Strong Python and PostgreSQL experience
- Docker and Kubernetes in production

Nice to Have:
- Familiarity with Redis or Kafka
- GraphQL is a bonus
"""
    skills = taxonomy.extract_jd_skills(
        title="Backend Engineer",
        raw_text=jd_text,
        target_level=SkillLevel.MID,
    )
    by_id = {s.skill_id: s.weight for s in skills}
    assert by_id["python"] == 1.0
    assert by_id["postgresql"] == 1.0
    assert by_id["docker"] == 1.0
    assert by_id["kubernetes"] == 1.0
    assert by_id["redis"] == 0.5
    assert by_id["kafka"] == 0.5
    assert by_id["graphql"] == 0.5


def test_jd_level_inference_and_request_override(taxonomy: SkillTaxonomy) -> None:
    senior_jd = "We are looking for an engineer with 5+ years of experience in Go and Kubernetes."
    mid_jd = "Requires 3 years of experience building Python APIs."
    junior_jd = "Entry-level position with 1 year of experience in JavaScript."

    assert (
        taxonomy.infer_jd_level(
            title="Backend Engineer",
            raw_text=senior_jd,
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.SENIOR
    )
    assert (
        taxonomy.infer_jd_level(
            title="Backend Engineer",
            raw_text=mid_jd,
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.MID
    )
    assert (
        taxonomy.infer_jd_level(
            title="Software Engineer",
            raw_text=junior_jd,
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.JUNIOR
    )
    # Explicit target_level in request always takes priority
    assert (
        taxonomy.infer_jd_level(
            title="Senior Staff Engineer",
            raw_text=senior_jd,
            requested_level=SkillLevel.JUNIOR,
        )
        == SkillLevel.JUNIOR
    )
