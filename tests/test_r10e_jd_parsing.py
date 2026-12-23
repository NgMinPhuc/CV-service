"""Focused tests for round 10e JD parsing: spring season false positives and skill ordering."""

from __future__ import annotations

from pathlib import Path

import pytest

from cv_service.domain.models import SkillLevel
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

_TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "taxonomy" / "skills.yaml"


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_yaml(_TAXONOMY_PATH)


@pytest.mark.parametrize(
    "text",
    [
        "spring/summer 2028",
        "Spring & Summer 2028",
        "summer/spring",
        "Fall 2027 or Spring 2028",
        "Spring 2028 start",
        "We use Python and Scala. Available spring/summer 2028.",
        "Python intern for Spring & Summer 2028.",
        "Python intern for summer/spring term.",
        "Apply for Fall 2027 or Spring 2028 with Go experience.",
        "Machine learning internship, Spring 2028 start, using PyTorch.",
        "Our Winter & Spring 2029 cohort works on PostgreSQL.",
        "Join our Autumn/Spring intake for distributed data pipelines in Python.",
    ],
)
def test_spring_season_not_extracted_as_skill(taxonomy: SkillTaxonomy, text: str) -> None:
    assert "spring" not in taxonomy.extract_skill_ids(text)


@pytest.mark.parametrize(
    "text",
    [
        "Java/Spring",
        "Spring 5",
        "Spring & Hibernate",
        "Spring, Java",
        "Backend API built with Spring 6 and PostgreSQL.",
        "Experience developing microservices in Spring 5.3.",
    ],
)
def test_spring_framework_still_extracted(taxonomy: SkillTaxonomy, text: str) -> None:
    assert "spring" in taxonomy.extract_skill_ids(text)


def test_concrete_technologies_ranked_before_general_categories(taxonomy: SkillTaxonomy) -> None:
    jd = (
        "Requirements:\n"
        "- Strong system design and unit testing practices.\n"
        "- Experience with system design reviews and unit tests.\n"
        "- Proficient in Rust and PostgreSQL.\n"
    )
    skills = taxonomy.extract_jd_skills(
        title="Backend Engineer",
        raw_text=jd,
        target_level=SkillLevel.MID,
    )
    ids = [s.skill_id for s in skills]
    assert ids.index("rust") < ids.index("system-design")
    assert ids.index("postgresql") < ids.index("unit-testing")


def test_title_skill_stays_first_even_if_general_category(taxonomy: SkillTaxonomy) -> None:
    jd = "Requirements:\n- Build services in Go and Redis.\n- Lead system design discussions.\n"
    skills = taxonomy.extract_jd_skills(
        title="System Design Lead",
        raw_text=jd,
        target_level=SkillLevel.SENIOR,
    )
    assert skills[0].skill_id == "system-design"


def test_higher_weight_general_category_stays_above_optional_concrete_skill(
    taxonomy: SkillTaxonomy,
) -> None:
    jd = "Requirements:\n- Strong system design skills.\nNice to have:\n- Experience with Docker.\n"
    skills = taxonomy.extract_jd_skills(
        title="Software Engineer",
        raw_text=jd,
        target_level=SkillLevel.MID,
    )
    ids = [s.skill_id for s in skills]
    assert ids.index("system-design") < ids.index("docker")


@pytest.mark.parametrize(
    "text",
    ["Spring Boot 3", "Build APIs with Spring MVC", "Spring Security/JWT", "Java Spring Data"],
)
def test_spring_projects_count_as_spring(taxonomy: SkillTaxonomy, text: str) -> None:
    assert "spring" in taxonomy.extract_skill_ids(text)


@pytest.mark.parametrize("text", ["Spring intern, Python", "Starting Spring '28"])
def test_spring_intake_is_a_season(taxonomy: SkillTaxonomy, text: str) -> None:
    assert "spring" not in taxonomy.extract_skill_ids(text)
