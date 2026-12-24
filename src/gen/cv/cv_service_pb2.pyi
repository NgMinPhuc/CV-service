import datetime

from common import common_pb2 as _common_pb2
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class CvFileFormat(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    CV_FILE_FORMAT_UNSPECIFIED: _ClassVar[CvFileFormat]
    CV_FILE_FORMAT_PDF: _ClassVar[CvFileFormat]
    CV_FILE_FORMAT_DOCX: _ClassVar[CvFileFormat]
    CV_FILE_FORMAT_TEXT: _ClassVar[CvFileFormat]

class SuggestionKind(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SUGGESTION_KIND_UNSPECIFIED: _ClassVar[SuggestionKind]
    SUGGESTION_KIND_REWRITE: _ClassVar[SuggestionKind]
    SUGGESTION_KIND_ADD_FROM_EVIDENCE: _ClassVar[SuggestionKind]
    SUGGESTION_KIND_STUDY_RECOMMENDATION: _ClassVar[SuggestionKind]

class SuggestionGuardStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SUGGESTION_GUARD_STATUS_UNSPECIFIED: _ClassVar[SuggestionGuardStatus]
    SUGGESTION_GUARD_STATUS_PASSED: _ClassVar[SuggestionGuardStatus]
    SUGGESTION_GUARD_STATUS_DOWNGRADED_HALLUCINATION: _ClassVar[SuggestionGuardStatus]
    SUGGESTION_GUARD_STATUS_DOWNGRADED_METRICS: _ClassVar[SuggestionGuardStatus]
    SUGGESTION_GUARD_STATUS_DOWNGRADED_ROLE_CLAIM: _ClassVar[SuggestionGuardStatus]

class SuggestionStage(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SUGGESTION_STAGE_UNSPECIFIED: _ClassVar[SuggestionStage]
    SUGGESTION_STAGE_GAP_ANALYSIS: _ClassVar[SuggestionStage]
    SUGGESTION_STAGE_SUGGESTION: _ClassVar[SuggestionStage]
    SUGGESTION_STAGE_COMPLETED: _ClassVar[SuggestionStage]
CV_FILE_FORMAT_UNSPECIFIED: CvFileFormat
CV_FILE_FORMAT_PDF: CvFileFormat
CV_FILE_FORMAT_DOCX: CvFileFormat
CV_FILE_FORMAT_TEXT: CvFileFormat
SUGGESTION_KIND_UNSPECIFIED: SuggestionKind
SUGGESTION_KIND_REWRITE: SuggestionKind
SUGGESTION_KIND_ADD_FROM_EVIDENCE: SuggestionKind
SUGGESTION_KIND_STUDY_RECOMMENDATION: SuggestionKind
SUGGESTION_GUARD_STATUS_UNSPECIFIED: SuggestionGuardStatus
SUGGESTION_GUARD_STATUS_PASSED: SuggestionGuardStatus
SUGGESTION_GUARD_STATUS_DOWNGRADED_HALLUCINATION: SuggestionGuardStatus
SUGGESTION_GUARD_STATUS_DOWNGRADED_METRICS: SuggestionGuardStatus
SUGGESTION_GUARD_STATUS_DOWNGRADED_ROLE_CLAIM: SuggestionGuardStatus
SUGGESTION_STAGE_UNSPECIFIED: SuggestionStage
SUGGESTION_STAGE_GAP_ANALYSIS: SuggestionStage
SUGGESTION_STAGE_SUGGESTION: SuggestionStage
SUGGESTION_STAGE_COMPLETED: SuggestionStage

class CvPassagePreview(_message.Message):
    __slots__ = ("passage_id", "type", "text")
    PASSAGE_ID_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    passage_id: str
    type: _common_pb2.CvPassageType
    text: str
    def __init__(self, passage_id: _Optional[str] = ..., type: _Optional[_Union[_common_pb2.CvPassageType, str]] = ..., text: _Optional[str] = ...) -> None: ...

class CvSummary(_message.Message):
    __slots__ = ("cv_id", "label", "format", "extracted_skills", "created_at")
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    LABEL_FIELD_NUMBER: _ClassVar[int]
    FORMAT_FIELD_NUMBER: _ClassVar[int]
    EXTRACTED_SKILLS_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    cv_id: str
    label: str
    format: CvFileFormat
    extracted_skills: _containers.RepeatedCompositeFieldContainer[_common_pb2.SkillRef]
    created_at: _timestamp_pb2.Timestamp
    def __init__(self, cv_id: _Optional[str] = ..., label: _Optional[str] = ..., format: _Optional[_Union[CvFileFormat, str]] = ..., extracted_skills: _Optional[_Iterable[_Union[_common_pb2.SkillRef, _Mapping]]] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class JdSummary(_message.Message):
    __slots__ = ("jd_id", "title", "target_level", "extracted_skills", "created_at")
    JD_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    TARGET_LEVEL_FIELD_NUMBER: _ClassVar[int]
    EXTRACTED_SKILLS_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    jd_id: str
    title: str
    target_level: _common_pb2.SkillLevel
    extracted_skills: _containers.RepeatedCompositeFieldContainer[_common_pb2.JdSkill]
    created_at: _timestamp_pb2.Timestamp
    def __init__(self, jd_id: _Optional[str] = ..., title: _Optional[str] = ..., target_level: _Optional[_Union[_common_pb2.SkillLevel, str]] = ..., extracted_skills: _Optional[_Iterable[_Union[_common_pb2.JdSkill, _Mapping]]] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class UploadCvRequest(_message.Message):
    __slots__ = ("format", "file_content", "raw_text", "label")
    FORMAT_FIELD_NUMBER: _ClassVar[int]
    FILE_CONTENT_FIELD_NUMBER: _ClassVar[int]
    RAW_TEXT_FIELD_NUMBER: _ClassVar[int]
    LABEL_FIELD_NUMBER: _ClassVar[int]
    format: CvFileFormat
    file_content: bytes
    raw_text: str
    label: str
    def __init__(self, format: _Optional[_Union[CvFileFormat, str]] = ..., file_content: _Optional[bytes] = ..., raw_text: _Optional[str] = ..., label: _Optional[str] = ...) -> None: ...

class UploadCvResponse(_message.Message):
    __slots__ = ("cv_id", "extracted_skills", "passages", "created_at")
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    EXTRACTED_SKILLS_FIELD_NUMBER: _ClassVar[int]
    PASSAGES_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    cv_id: str
    extracted_skills: _containers.RepeatedCompositeFieldContainer[_common_pb2.SkillRef]
    passages: _containers.RepeatedCompositeFieldContainer[CvPassagePreview]
    created_at: _timestamp_pb2.Timestamp
    def __init__(self, cv_id: _Optional[str] = ..., extracted_skills: _Optional[_Iterable[_Union[_common_pb2.SkillRef, _Mapping]]] = ..., passages: _Optional[_Iterable[_Union[CvPassagePreview, _Mapping]]] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class ListCvsRequest(_message.Message):
    __slots__ = ("page",)
    PAGE_FIELD_NUMBER: _ClassVar[int]
    page: _common_pb2.PageRequest
    def __init__(self, page: _Optional[_Union[_common_pb2.PageRequest, _Mapping]] = ...) -> None: ...

class ListCvsResponse(_message.Message):
    __slots__ = ("cvs", "page")
    CVS_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    cvs: _containers.RepeatedCompositeFieldContainer[CvSummary]
    page: _common_pb2.PageResponse
    def __init__(self, cvs: _Optional[_Iterable[_Union[CvSummary, _Mapping]]] = ..., page: _Optional[_Union[_common_pb2.PageResponse, _Mapping]] = ...) -> None: ...

class CreateJdRequest(_message.Message):
    __slots__ = ("title", "raw_text", "target_level")
    TITLE_FIELD_NUMBER: _ClassVar[int]
    RAW_TEXT_FIELD_NUMBER: _ClassVar[int]
    TARGET_LEVEL_FIELD_NUMBER: _ClassVar[int]
    title: str
    raw_text: str
    target_level: _common_pb2.SkillLevel
    def __init__(self, title: _Optional[str] = ..., raw_text: _Optional[str] = ..., target_level: _Optional[_Union[_common_pb2.SkillLevel, str]] = ...) -> None: ...

class CreateJdResponse(_message.Message):
    __slots__ = ("jd_id", "target_level", "extracted_skills", "created_at")
    JD_ID_FIELD_NUMBER: _ClassVar[int]
    TARGET_LEVEL_FIELD_NUMBER: _ClassVar[int]
    EXTRACTED_SKILLS_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    jd_id: str
    target_level: _common_pb2.SkillLevel
    extracted_skills: _containers.RepeatedCompositeFieldContainer[_common_pb2.JdSkill]
    created_at: _timestamp_pb2.Timestamp
    def __init__(self, jd_id: _Optional[str] = ..., target_level: _Optional[_Union[_common_pb2.SkillLevel, str]] = ..., extracted_skills: _Optional[_Iterable[_Union[_common_pb2.JdSkill, _Mapping]]] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class ListJdsRequest(_message.Message):
    __slots__ = ("page",)
    PAGE_FIELD_NUMBER: _ClassVar[int]
    page: _common_pb2.PageRequest
    def __init__(self, page: _Optional[_Union[_common_pb2.PageRequest, _Mapping]] = ...) -> None: ...

class ListJdsResponse(_message.Message):
    __slots__ = ("jds", "page")
    JDS_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    jds: _containers.RepeatedCompositeFieldContainer[JdSummary]
    page: _common_pb2.PageResponse
    def __init__(self, jds: _Optional[_Iterable[_Union[JdSummary, _Mapping]]] = ..., page: _Optional[_Union[_common_pb2.PageResponse, _Mapping]] = ...) -> None: ...

class GetProfileRequest(_message.Message):
    __slots__ = ("cv_id", "jd_id")
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    JD_ID_FIELD_NUMBER: _ClassVar[int]
    cv_id: str
    jd_id: str
    def __init__(self, cv_id: _Optional[str] = ..., jd_id: _Optional[str] = ...) -> None: ...

class GetProfileResponse(_message.Message):
    __slots__ = ("profile",)
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    profile: _common_pb2.CandidateProfile
    def __init__(self, profile: _Optional[_Union[_common_pb2.CandidateProfile, _Mapping]] = ...) -> None: ...

class PushSessionEvidenceRequest(_message.Message):
    __slots__ = ("session_id", "cv_id", "jd_id", "evidences")
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    JD_ID_FIELD_NUMBER: _ClassVar[int]
    EVIDENCES_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    cv_id: str
    jd_id: str
    evidences: _containers.RepeatedCompositeFieldContainer[_common_pb2.NuggetEvidence]
    def __init__(self, session_id: _Optional[str] = ..., cv_id: _Optional[str] = ..., jd_id: _Optional[str] = ..., evidences: _Optional[_Iterable[_Union[_common_pb2.NuggetEvidence, _Mapping]]] = ...) -> None: ...

class PushSessionEvidenceResponse(_message.Message):
    __slots__ = ("stored_count",)
    STORED_COUNT_FIELD_NUMBER: _ClassVar[int]
    stored_count: int
    def __init__(self, stored_count: _Optional[int] = ...) -> None: ...

class SuggestImprovementsRequest(_message.Message):
    __slots__ = ("cv_id", "jd_id", "session_id")
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    JD_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    cv_id: str
    jd_id: str
    session_id: str
    def __init__(self, cv_id: _Optional[str] = ..., jd_id: _Optional[str] = ..., session_id: _Optional[str] = ...) -> None: ...

class CvSuggestion(_message.Message):
    __slots__ = ("suggestion_id", "skill_id", "kind", "section", "original_text", "suggested_text", "rationale", "evidence_quotes", "study_materials", "guard_status")
    SUGGESTION_ID_FIELD_NUMBER: _ClassVar[int]
    SKILL_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    SECTION_FIELD_NUMBER: _ClassVar[int]
    ORIGINAL_TEXT_FIELD_NUMBER: _ClassVar[int]
    SUGGESTED_TEXT_FIELD_NUMBER: _ClassVar[int]
    RATIONALE_FIELD_NUMBER: _ClassVar[int]
    EVIDENCE_QUOTES_FIELD_NUMBER: _ClassVar[int]
    STUDY_MATERIALS_FIELD_NUMBER: _ClassVar[int]
    GUARD_STATUS_FIELD_NUMBER: _ClassVar[int]
    suggestion_id: str
    skill_id: str
    kind: SuggestionKind
    section: _common_pb2.CvPassageType
    original_text: str
    suggested_text: str
    rationale: str
    evidence_quotes: _containers.RepeatedScalarFieldContainer[str]
    study_materials: _containers.RepeatedCompositeFieldContainer[_common_pb2.ChunkRef]
    guard_status: SuggestionGuardStatus
    def __init__(self, suggestion_id: _Optional[str] = ..., skill_id: _Optional[str] = ..., kind: _Optional[_Union[SuggestionKind, str]] = ..., section: _Optional[_Union[_common_pb2.CvPassageType, str]] = ..., original_text: _Optional[str] = ..., suggested_text: _Optional[str] = ..., rationale: _Optional[str] = ..., evidence_quotes: _Optional[_Iterable[str]] = ..., study_materials: _Optional[_Iterable[_Union[_common_pb2.ChunkRef, _Mapping]]] = ..., guard_status: _Optional[_Union[SuggestionGuardStatus, str]] = ...) -> None: ...

class SuggestImprovementsResponse(_message.Message):
    __slots__ = ("stage", "suggestion", "is_final")
    STAGE_FIELD_NUMBER: _ClassVar[int]
    SUGGESTION_FIELD_NUMBER: _ClassVar[int]
    IS_FINAL_FIELD_NUMBER: _ClassVar[int]
    stage: SuggestionStage
    suggestion: CvSuggestion
    is_final: bool
    def __init__(self, stage: _Optional[_Union[SuggestionStage, str]] = ..., suggestion: _Optional[_Union[CvSuggestion, _Mapping]] = ..., is_final: _Optional[bool] = ...) -> None: ...

class ListSuggestionsRequest(_message.Message):
    __slots__ = ("cv_id", "jd_id")
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    JD_ID_FIELD_NUMBER: _ClassVar[int]
    cv_id: str
    jd_id: str
    def __init__(self, cv_id: _Optional[str] = ..., jd_id: _Optional[str] = ...) -> None: ...

class ListSuggestionsResponse(_message.Message):
    __slots__ = ("suggestions",)
    SUGGESTIONS_FIELD_NUMBER: _ClassVar[int]
    suggestions: _containers.RepeatedCompositeFieldContainer[CvSuggestion]
    def __init__(self, suggestions: _Optional[_Iterable[_Union[CvSuggestion, _Mapping]]] = ...) -> None: ...

class DeleteCvRequest(_message.Message):
    __slots__ = ("cv_id",)
    CV_ID_FIELD_NUMBER: _ClassVar[int]
    cv_id: str
    def __init__(self, cv_id: _Optional[str] = ...) -> None: ...

class DeleteCvResponse(_message.Message):
    __slots__ = ("deleted",)
    DELETED_FIELD_NUMBER: _ClassVar[int]
    deleted: bool
    def __init__(self, deleted: _Optional[bool] = ...) -> None: ...

class PurgeUserRequest(_message.Message):
    __slots__ = ("user_id",)
    USER_ID_FIELD_NUMBER: _ClassVar[int]
    user_id: str
    def __init__(self, user_id: _Optional[str] = ...) -> None: ...

class PurgeUserResponse(_message.Message):
    __slots__ = ("deleted_cvs", "deleted_jds", "deleted_evidences")
    DELETED_CVS_FIELD_NUMBER: _ClassVar[int]
    DELETED_JDS_FIELD_NUMBER: _ClassVar[int]
    DELETED_EVIDENCES_FIELD_NUMBER: _ClassVar[int]
    deleted_cvs: int
    deleted_jds: int
    deleted_evidences: int
    def __init__(self, deleted_cvs: _Optional[int] = ..., deleted_jds: _Optional[int] = ..., deleted_evidences: _Optional[int] = ...) -> None: ...
