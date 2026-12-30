"""Domain models and enums for CV-service."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Role(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    CANDIDATE = "CANDIDATE"
    ADMIN = "ADMIN"
    SERVICE = "SERVICE"


class SkillLevel(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    JUNIOR = "JUNIOR"
    MID = "MID"
    SENIOR = "SENIOR"


class CvFileFormat(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    PDF = "PDF"
    DOCX = "DOCX"
    TEXT = "TEXT"


class CvPassageType(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    PROJECT = "PROJECT"
    EXPERIENCE = "EXPERIENCE"
    SUMMARY = "SUMMARY"
    EDUCATION = "EDUCATION"
    OTHER = "OTHER"


class NuggetImportance(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    CORE = "CORE"
    DETAIL = "DETAIL"


class NuggetLabel(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    COVERED = "COVERED"
    PARTIAL = "PARTIAL"
    MISSING = "MISSING"
    CONTRADICTED = "CONTRADICTED"
    OUT_OF_EVIDENCE = "OUT_OF_EVIDENCE"


class SuggestionKind(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    REWRITE = "REWRITE"
    ADD_FROM_EVIDENCE = "ADD_FROM_EVIDENCE"
    STUDY_RECOMMENDATION = "STUDY_RECOMMENDATION"


class SuggestionGuardStatus(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    PASSED = "PASSED"
    DOWNGRADED_HALLUCINATION = "DOWNGRADED_HALLUCINATION"
    DOWNGRADED_METRICS = "DOWNGRADED_METRICS"
    DOWNGRADED_ROLE_CLAIM = "DOWNGRADED_ROLE_CLAIM"


class SuggestionStage(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    GAP_ANALYSIS = "GAP_ANALYSIS"
    SUGGESTION = "SUGGESTION"
    COMPLETED = "COMPLETED"


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    roles: frozenset[Role]
    raw_token: str = ""

    @property
    def is_service(self) -> bool:
        return Role.SERVICE in self.roles

    @property
    def is_admin(self) -> bool:
        return Role.ADMIN in self.roles

    @property
    def is_privileged(self) -> bool:
        return self.is_service or self.is_admin


@dataclass(frozen=True)
class SkillRef:
    skill_id: str
    name: str


@dataclass(frozen=True)
class JdSkill:
    skill_id: str
    required_level: SkillLevel
    weight: float


@dataclass(frozen=True)
class CvPassage:
    passage_id: str
    cv_id: str
    user_id: str
    passage_type: CvPassageType
    text: str
    embedding: list[float] = field(default_factory=list)
    position: int = 0


@dataclass(frozen=True)
class CvRecord:
    cv_id: str
    user_id: str
    label: str
    file_format: CvFileFormat
    raw_file_bytes: bytes | None
    extracted_text: str
    sections: dict[str, str]
    extracted_skill_ids: list[str]
    passages: list[CvPassage]
    created_at: datetime


@dataclass(frozen=True)
class CvSummary:
    cv_id: str
    user_id: str
    label: str
    file_format: CvFileFormat
    extracted_skill_ids: list[str]
    created_at: datetime


@dataclass(frozen=True)
class JdRecord:
    jd_id: str
    user_id: str
    title: str
    raw_text: str
    target_level: SkillLevel
    extracted_skills: list[JdSkill]
    created_at: datetime


@dataclass(frozen=True)
class CandidateProfile:
    cv_id: str
    jd_id: str
    user_id: str
    target_level: SkillLevel
    cv_skill_ids: list[str]
    jd_skills: list[JdSkill]
    gap_skill_ids: list[str]
    cv_passages: list[CvPassage]
    jd_title: str = ""
    jd_text: str = ""  # contact data removed, length capped


@dataclass(frozen=True)
class NuggetEvidence:
    skill_id: str
    nugget_id: str
    nugget_text: str
    importance: NuggetImportance
    label: NuggetLabel
    quote: str
    card_id: str
    chunk_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ChunkRef:
    chunk_id: str
    document_id: str
    document_title: str
    heading_path: str
    text: str
    skill_ids: list[str]
    source_url: str
    license: str
    attribution: str


@dataclass(frozen=True)
class CvSuggestion:
    suggestion_id: str
    skill_id: str
    kind: SuggestionKind
    section: CvPassageType
    original_text: str
    suggested_text: str
    rationale: str
    evidence_quotes: list[str]
    study_materials: list[ChunkRef]
    guard_status: SuggestionGuardStatus


@dataclass(frozen=True)
class SuggestionStreamEvent:
    stage: SuggestionStage
    suggestion: CvSuggestion | None = None
    is_final: bool = False


@dataclass(frozen=True)
class PurgeResult:
    deleted_cvs: int
    deleted_jds: int
    deleted_evidences: int


@dataclass(frozen=True)
class RewriteCandidateRequest:
    """Single item sent to L4 Claude for CV rewriting (strictly redacted)."""

    skill_id: str
    kind: SuggestionKind  # REWRITE or ADD_FROM_EVIDENCE
    section: CvPassageType
    passage_id: str
    original_text: str
    evidence_quotes: list[str] = field(default_factory=list)
    # Other JD skills that picked the same passage (one REWRITE request per passage).
    also_skill_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DailyUsage:
    """Aggregated L4 usage for one UTC day."""

    total_cost_usd: float
    user_requests: int


@dataclass(frozen=True)
class RewriteDraft:
    """Single draft returned by L4 Claude."""

    skill_id: str
    kind: SuggestionKind
    section: CvPassageType
    original_text: str
    suggested_text: str
    rationale: str
    evidence_quotes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class LLMRewriteResult:
    drafts: list[RewriteDraft]
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0


@dataclass(frozen=True)
class RoleGuardItem:
    """Single pair evaluated by G2 output guard (strictly redacted)."""

    item_id: str
    original_text: str
    suggested_text: str
    evidence_quotes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RoleGuardVerdict:
    item_id: str
    passed: bool
    probability: float = 1.0
