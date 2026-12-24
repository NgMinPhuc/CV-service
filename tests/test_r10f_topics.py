"""Typed interview topics: Vietnamese subject names and single typos."""

from __future__ import annotations

from pathlib import Path

import pytest

from cv_service.application.jd_use_cases import CreateJdUseCase
from cv_service.domain.models import AuthContext, Role, SkillLevel
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

_TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "taxonomy" / "skills.yaml"


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_yaml(_TAXONOMY_PATH)


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ("Cơ sở dữ liệu", ["sql"]),
        ("lap trinh huong doi tuong", ["oop"]),
        ("ôn mạng máy tính", ["networking"]),
        ("kiểm thử phần mềm", ["unit-testing"]),
        ("kubernets", ["kubernetes"]),
        ("angualr", ["angular"]),
        ("javscript cơ bản", ["javascript"]),
        ("string", []),
        ("nấu ăn", []),
        ("pipeline", []),
        ("x" * 100, []),
    ],
)
def test_resolve_topic(taxonomy: SkillTaxonomy, topic: str, expected: list[str]) -> None:
    assert taxonomy.resolve_topic(topic) == expected


async def test_only_topics_use_the_loose_match(
    taxonomy: SkillTaxonomy, memory_store: InMemoryStore
) -> None:
    create = CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy)
    auth = AuthContext(user_id="u1", roles=frozenset({Role.CANDIDATE}))
    topic = await create.execute(
        auth=auth, title="Topic: postgress", raw_text="postgress", target_level=SkillLevel.MID
    )
    assert [s.skill_id for s in topic.extracted_skills] == ["postgresql"]
    jd = await create.execute(
        auth=auth, title="Nhân viên", raw_text="Nhập cơ sở dữ liệu", target_level=SkillLevel.MID
    )
    assert jd.extracted_skills == []


@pytest.mark.parametrize(
    ("topic", "expected_skill"),
    [
        ("react hooks", "react"),
        ("React hooks", "react"),
        ("react hooks & rendering", "react"),
        ("go channels", "go"),
        ("go concurrency", "go"),
        ("spring transactions", "spring"),
        ("spark partitions", "spark"),
        ("rails migrations", "ruby-on-rails"),
        ("swift optionals", "swift"),
        ("express middleware", "express"),
        ("helm charts", "helm"),
        ("ray actors", "ray"),
        ("C pointers", "c"),
        ("R dataframes", "r-lang"),
    ],
)
def test_resolve_topic_ambiguous_skills(
    taxonomy: SkillTaxonomy, topic: str, expected_skill: str
) -> None:
    resolved = taxonomy.extract_skill_ids(topic) or taxonomy.resolve_topic(topic)
    assert expected_skill in resolved


@pytest.mark.parametrize(
    "topic",
    [
        "nấu phở",
        "underwater basket weaving",
        "go to market strategy",
        "how to react quickly",
        "express yourself",
        "vitamin c",
        "plan c",
        "plan C",
    ],
)
def test_resolve_topic_rejects_non_skills_and_prose(taxonomy: SkillTaxonomy, topic: str) -> None:
    assert taxonomy.extract_skill_ids(topic) == []
    assert taxonomy.resolve_topic(topic) == []


@pytest.mark.parametrize(
    "prose",
    [
        "We need to react quickly and express our ideas.",
        "This spring we will go to market with a spark of creativity.",
        "Take the helm of the project and keep it on the rails.",
        "Take vitamin c or follow plan c for a swift recovery.",
        "A ray of sunshine through the window.",
    ],
)
def test_extract_skill_ids_prose_unchanged(taxonomy: SkillTaxonomy, prose: str) -> None:
    assert taxonomy.extract_skill_ids(prose) == []
