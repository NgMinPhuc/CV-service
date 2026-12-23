"""Tests for skills taxonomy (208 skills), tricky aliases, JD weights, and level inference."""

from __future__ import annotations

import pytest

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


def test_unicode_and_nfd_word_boundaries(taxonomy: SkillTaxonomy) -> None:
    # Vietnamese words containing 'r' must not match r-lang (NFC and NFD)
    nfc_text = "Chúng tôi tin rằng mục tiêu rõ ràng trong công việc."
    nfd_text = (
        "Chu\u0301ng to\u0302i tin ra\u0306\u0300ng mu\u0323c tie\u0302u ro\u0303 ra\u0300ng."
    )
    assert "r-lang" not in taxonomy.extract_skill_ids(nfc_text)
    assert "r-lang" not in taxonomy.extract_skill_ids(nfd_text)

    # Decomposed letter + combining mark must not match standalone short skill
    short_tax = SkillTaxonomy(
        [
            SkillEntry(skill_id="r-lang", name="R", category="language", aliases=("r",)),
            SkillEntry(skill_id="c", name="C", category="language", aliases=()),
        ]
    )
    assert short_tax.extract_skill_ids("r\u0300 c\u0327") == []
    assert short_tax.extract_skill_ids("Experience with R and C.") == ["c", "r-lang"]


def test_over_generic_aliases_blocked_while_full_names_match(taxonomy: SkillTaxonomy) -> None:
    prose = (
        "Our platform includes Auth, Storage, and failure patterns across Apache Airflow. "
        "The rest of the team works over a span of time at Elastic."
    )
    found = set(taxonomy.extract_skill_ids(prose))
    assert "authentication" not in found
    assert "design-patterns" not in found
    assert "apache-httpd" not in found
    assert "http-rest" not in found
    assert "html" not in found
    assert "elasticsearch" not in found
    assert "airflow" in found

    explicit = (
        "Strong knowledge of authentication, OAuth, design patterns, "
        "Apache HTTP Server, httpd, Elasticsearch, REST API, and HTML."
    )
    found_explicit = set(taxonomy.extract_skill_ids(explicit))
    assert {
        "authentication",
        "oauth",
        "design-patterns",
        "apache-httpd",
        "elasticsearch",
        "http-rest",
        "html",
    }.issubset(found_explicit)


def test_intro_section_weighted_lower_when_heading_present(taxonomy: SkillTaxonomy) -> None:
    jd_with_heading = """
About Us
We build developer tools on Redis and PostgreSQL.

What you’ll do
- Build Go backend services.

You might be a good fit if
- Experience with Docker.
"""
    skills = taxonomy.extract_jd_skills(
        title="Backend Engineer",
        raw_text=jd_with_heading,
        target_level=SkillLevel.MID,
    )
    by_id = {s.skill_id: s.weight for s in skills}
    assert by_id["go"] == 1.0
    assert by_id["docker"] == 1.0
    assert by_id["redis"] < 1.0
    assert by_id["postgresql"] < 1.0

    # Posting with no recognised heading keeps default weight 1.0
    jd_no_heading = "We need a backend engineer experienced with Redis and Go."
    skills_no_heading = taxonomy.extract_jd_skills(
        title="Backend Engineer",
        raw_text=jd_no_heading,
        target_level=SkillLevel.MID,
    )
    assert {s.skill_id: s.weight for s in skills_no_heading} == {"redis": 1.0, "go": 1.0}


def test_vietnamese_headings_and_ranking_tie_break(taxonomy: SkillTaxonomy) -> None:
    vn_jd = """
### **Giới thiệu chung**
Công ty phát triển sản phẩm trên Redis.

### **Mô tả công việc**
- Phát triển dịch vụ bằng Golang.

### **Yêu cầu công việc**
- Thành thạo Python, PostgreSQL và Python tooling.
- Kinh nghiệm với Docker.

### **Ưu tiên**
- Biết thêm Kubernetes.
"""
    skills = taxonomy.extract_jd_skills(
        title="Backend Engineer (Golang)",
        raw_text=vn_jd,
        target_level=SkillLevel.MID,
    )
    ids = [s.skill_id for s in skills]
    by_id = {s.skill_id: s.weight for s in skills}

    # Go is in title -> #1; Python has 2 mentions -> before PostgreSQL & Docker;
    # PostgreSQL appears before Docker -> before Docker;
    # Kubernetes is under Ưu tiên (0.5); Redis is intro-only (< 0.5).
    assert ids == ["go", "python", "postgresql", "docker", "kubernetes", "redis"]
    assert by_id["go"] == 1.0
    assert by_id["kubernetes"] == 0.5
    assert by_id["redis"] < 0.5


@pytest.mark.parametrize(
    ("text", "expected_skill"),
    [
        ("React developer", "react"),
        ("Go developer", "go"),
        ("Go backend engineer", "go"),
        ("Senior Go Engineer", "go"),
        ("Go is our main language", "go"),
        ("Built a dashboard in react for admins", "react"),
        ("Xây dựng giao diện bằng react cho khách hàng", "react"),
        ("Developed react components", "react"),
        ("microservices with spring on aws", "spring"),
        ("wrote etl jobs in spark", "spark"),
        ("ios app written in swift", "swift"),
        ("services written in go", "go"),
        ("experience with go", "go"),
        ("Skills: go, python", "go"),
        ("python/go", "go"),
        ("Go, Rust", "go"),
        ("We use Go to build APIs", "go"),
        ("Used React to build the UI", "react"),
        ("Spring developer", "spring"),
    ],
)
def test_english_word_skills_must_match(
    taxonomy: SkillTaxonomy,
    text: str,
    expected_skill: str,
) -> None:
    assert expected_skill in taxonomy.extract_skill_ids(text)


@pytest.mark.parametrize(
    ("text", "rejected_skill"),
    [
        ("We react quickly to incidents", "react"),
        ("swift response", "swift"),
        ("Go above and beyond", "go"),
        ("Grow as you go", "go"),
        ("go-to-market", "go"),
        ("ready to go live", "go"),
        ("express interest", "express"),
        ("Spring 2024 internship", "spring"),
        ("spark curiosity", "spark"),
    ],
)
def test_english_word_skills_must_not_match_prose(
    taxonomy: SkillTaxonomy,
    text: str,
    rejected_skill: str,
) -> None:
    assert rejected_skill not in taxonomy.extract_skill_ids(text)


def test_b7_hyphenated_project_names_and_chatgpt(taxonomy: SkillTaxonomy) -> None:
    # Hyphen-glued suffix must not match as a skill
    assert "bootstrap" not in taxonomy.extract_skill_ids("Contributed to acme-bootstrap repo.")
    # Legitimate hyphenated forms must still match
    assert "spring" in taxonomy.extract_skill_ids("Built microservices with spring-boot.")
    assert "react-native" in taxonomy.extract_skill_ids("Mobile app in react-native.")
    assert "python" in taxonomy.extract_skill_ids("Python-based ETL pipeline.")
    assert "docker" in taxonomy.extract_skill_ids("Deployed via Docker-compose.")
    # Mentioning ChatGPT as a tool is not openai-api skill, while OpenAI API still matches
    assert "openai-api" not in taxonomy.extract_skill_ids("Used ChatGPT to draft docs.")
    assert "openai-api" in taxonomy.extract_skill_ids("Integrated OpenAI API for summarization.")


def test_r_lang_beam_and_langchain_precision_and_recall(taxonomy: SkillTaxonomy) -> None:
    # False positives that must NOT match
    fp_text = (
        "Led R&D initiatives with R Alvarez and J. R. Morales on LiDAR beam count "
        "and steel beam deflection."
    )
    fp_found = set(taxonomy.extract_skill_ids(fp_text))
    assert "r-lang" not in fp_found
    assert "beam" not in fp_found

    # True positives that MUST match
    tp_text = (
        "Skills: Python, R, SQL, Apache Beam, LangChainJS. "
        "Built data pipelines with Beam and R programming, plus LangChain.js agents."
    )
    tp_found = set(taxonomy.extract_skill_ids(tp_text))
    assert {"r-lang", "beam", "langchain", "python", "sql"}.issubset(tp_found)


def test_jd_explicit_not_required_and_company_domain_weigh_least(
    taxonomy: SkillTaxonomy,
) -> None:
    jd_text = """
We build cloud security products with Kubernetes and natural language processing (NLP) pipelines.
While direct NLP expertise is not required, curiosity about integrating NLP workflows is helpful.

Requirements:
- Strong experience with Docker, Kubernetes, and Terraform.
- Scripting in Python.

Nice to haves:
- Familiarity with Jenkins and GitHub Actions.
- Exposure to NLP tooling.

About Us:
Our company builds distributed graph databases using Neo4j and Kafka.
"""
    skills = taxonomy.extract_jd_skills(
        title="Platform Engineer",
        raw_text=jd_text,
        target_level=SkillLevel.MID,
    )
    by_id = {s.skill_id: s.weight for s in skills}
    assert by_id["docker"] == 1.0
    assert by_id["terraform-iac"] == 1.0
    assert by_id["python"] == 1.0
    assert by_id["jenkins"] == 0.5
    assert by_id["github-actions"] == 0.5
    # Company domain ("About Us") weighs less than job tools
    assert by_id["kafka"] == 0.3
    # Explicitly not required skill weighs least (below optional and company domain)
    assert by_id["nlp"] == 0.2
    assert skills[-1].skill_id == "nlp"


def test_s7_jd_level_title_precedence_vietnamese_years_and_context(
    taxonomy: SkillTaxonomy,
) -> None:
    # Title seniority wins over lower years
    assert (
        taxonomy.infer_jd_level(
            title="Senior Platform Engineer",
            raw_text="Requirements:\n- At least 3 years of experience with Python.",
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.SENIOR
    )
    # Vietnamese years with "tối thiểu" / "ít nhất" / "từ"
    assert (
        taxonomy.infer_jd_level(
            title="Backend Developer",
            raw_text="Yêu cầu:\n- Ít nhất 6 năm kinh nghiệm lập trình Java.",
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.SENIOR
    )
    assert (
        taxonomy.infer_jd_level(
            title="Software Engineer",
            raw_text="Yêu cầu:\n- Từ 1 năm kinh nghiệm phát triển web.",
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.JUNIOR
    )
    # Company age must not be treated as applicant years
    assert (
        taxonomy.infer_jd_level(
            title="Fresher Engineer",
            raw_text="Our company has 12 years of experience building cloud tools.",
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.JUNIOR
    )
    # Seniority of other people ("mentored by a senior lead", "report to Director") does not count
    assert (
        taxonomy.infer_jd_level(
            title="Software Developer",
            raw_text=(
                "Junior role. You will be mentored by a senior lead and report to the Director."
            ),
            requested_level=SkillLevel.UNSPECIFIED,
        )
        == SkillLevel.JUNIOR
    )


def test_m1_ambiguous_skills_require_technical_company(taxonomy: SkillTaxonomy) -> None:
    # Punctuation-adjacent prose false positives must yield nothing
    for prose in (
        "Collaborate with internal (R&D) groups.",
        "Available for spring/summer 2027 cohort.",
        "We move fast, spark innovation across teams.",
        "Helping creators express who they are online.",
        "Lead the (Go To Market) launch strategy.",
        "Payment rails for global transfers.",
        "Family support through Maven and parental leave.",
        "Attend monthly networking events.",
    ):
        assert taxonomy.extract_skill_ids(prose) == [], f"Unexpected match for: {prose}"

    # Technical company (another skill or tech keyword) must still match
    assert {"python", "r-lang", "sql"}.issubset(taxonomy.extract_skill_ids("Python, R, SQL"))
    assert {"java", "spring"}.issubset(taxonomy.extract_skill_ids("Java/Spring backend"))
    assert {"go", "java"}.issubset(taxonomy.extract_skill_ids("Go or Java services"))


def test_m9_benefits_section_clause_optional_and_not_required_forms(
    taxonomy: SkillTaxonomy,
) -> None:
    jd_text = """
Requirements:
- Redis is a plus, Python and PostgreSQL are must-have.
- .NET framework is a plus.
- You don't need Kafka experience.
- No Scala needed.
- Không biết PHP cũng được.

Nice to Have:
- Docker

Benefits:
- Free AWS certification vouchers and learning stipend.
"""
    skills = taxonomy.extract_jd_skills(
        title="Backend Engineer",
        raw_text=jd_text,
        target_level=SkillLevel.MID,
    )
    by_id = {s.skill_id: s.weight for s in skills}
    assert by_id["python"] == 1.0
    assert by_id["postgresql"] == 1.0
    assert by_id["redis"] == 0.5
    assert by_id["dotnet"] == 0.5
    assert by_id["docker"] == 0.5
    assert by_id["kafka"] == 0.2
    assert by_id["scala"] == 0.2
    assert by_id["php"] == 0.2
    assert "aws" not in by_id
