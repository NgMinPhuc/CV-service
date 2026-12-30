"""CvService gRPC servicer mapping proto requests/responses to application use cases."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import TypeVar

import grpc
from common import common_pb2
from cv import cv_service_pb2, cv_service_pb2_grpc
from google.protobuf.descriptor import FieldDescriptor
from google.protobuf.message import Message
from google.protobuf.timestamp_pb2 import Timestamp

from cv_service.application.cv_use_cases import (
    DeleteCvUseCase,
    ListCvsUseCase,
    UploadCvUseCase,
)
from cv_service.application.jd_use_cases import CreateJdUseCase, ListJdsUseCase
from cv_service.application.profile_use_cases import (
    GetProfileUseCase,
    PurgeUserUseCase,
    PushSessionEvidenceUseCase,
)
from cv_service.application.suggest import ListSuggestionsUseCase, SuggestImprovementsUseCase
from cv_service.domain.errors import (
    BudgetExceededError,
    CostCapExceededError,
    DomainError,
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
    PreconditionFailedError,
    UnauthenticatedError,
)
from cv_service.domain.models import (
    ChunkRef,
    CvFileFormat,
    CvPassageType,
    CvSuggestion,
    JdSkill,
    NuggetEvidence,
    NuggetImportance,
    NuggetLabel,
    SkillLevel,
    SuggestionGuardStatus,
    SuggestionKind,
    SuggestionStage,
)
from cv_service.infrastructure.auth import get_auth_context
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

logger = logging.getLogger(__name__)

_FORMAT_FROM_PROTO: dict[int, CvFileFormat] = {
    cv_service_pb2.CV_FILE_FORMAT_UNSPECIFIED: CvFileFormat.UNSPECIFIED,
    cv_service_pb2.CV_FILE_FORMAT_PDF: CvFileFormat.PDF,
    cv_service_pb2.CV_FILE_FORMAT_DOCX: CvFileFormat.DOCX,
    cv_service_pb2.CV_FILE_FORMAT_TEXT: CvFileFormat.TEXT,
}

_FORMAT_TO_PROTO: dict[CvFileFormat, cv_service_pb2.CvFileFormat] = {
    CvFileFormat.UNSPECIFIED: cv_service_pb2.CV_FILE_FORMAT_UNSPECIFIED,
    CvFileFormat.PDF: cv_service_pb2.CV_FILE_FORMAT_PDF,
    CvFileFormat.DOCX: cv_service_pb2.CV_FILE_FORMAT_DOCX,
    CvFileFormat.TEXT: cv_service_pb2.CV_FILE_FORMAT_TEXT,
}

_LEVEL_FROM_PROTO: dict[int, SkillLevel] = {
    common_pb2.SKILL_LEVEL_UNSPECIFIED: SkillLevel.UNSPECIFIED,
    common_pb2.SKILL_LEVEL_JUNIOR: SkillLevel.JUNIOR,
    common_pb2.SKILL_LEVEL_MID: SkillLevel.MID,
    common_pb2.SKILL_LEVEL_SENIOR: SkillLevel.SENIOR,
}

_LEVEL_TO_PROTO: dict[SkillLevel, common_pb2.SkillLevel] = {
    SkillLevel.UNSPECIFIED: common_pb2.SKILL_LEVEL_UNSPECIFIED,
    SkillLevel.JUNIOR: common_pb2.SKILL_LEVEL_JUNIOR,
    SkillLevel.MID: common_pb2.SKILL_LEVEL_MID,
    SkillLevel.SENIOR: common_pb2.SKILL_LEVEL_SENIOR,
}

_PASSAGE_TYPE_TO_PROTO: dict[CvPassageType, common_pb2.CvPassageType] = {
    CvPassageType.UNSPECIFIED: common_pb2.CV_PASSAGE_TYPE_UNSPECIFIED,
    CvPassageType.PROJECT: common_pb2.CV_PASSAGE_TYPE_PROJECT,
    CvPassageType.EXPERIENCE: common_pb2.CV_PASSAGE_TYPE_EXPERIENCE,
    CvPassageType.SUMMARY: common_pb2.CV_PASSAGE_TYPE_SUMMARY,
    CvPassageType.EDUCATION: common_pb2.CV_PASSAGE_TYPE_EDUCATION,
    CvPassageType.OTHER: common_pb2.CV_PASSAGE_TYPE_OTHER,
}

_IMPORTANCE_FROM_PROTO: dict[int, NuggetImportance] = {
    common_pb2.NUGGET_IMPORTANCE_UNSPECIFIED: NuggetImportance.UNSPECIFIED,
    common_pb2.NUGGET_IMPORTANCE_CORE: NuggetImportance.CORE,
    common_pb2.NUGGET_IMPORTANCE_DETAIL: NuggetImportance.DETAIL,
}

_LABEL_FROM_PROTO: dict[int, NuggetLabel] = {
    common_pb2.NUGGET_LABEL_UNSPECIFIED: NuggetLabel.UNSPECIFIED,
    common_pb2.NUGGET_LABEL_COVERED: NuggetLabel.COVERED,
    common_pb2.NUGGET_LABEL_PARTIAL: NuggetLabel.PARTIAL,
    common_pb2.NUGGET_LABEL_MISSING: NuggetLabel.MISSING,
    common_pb2.NUGGET_LABEL_CONTRADICTED: NuggetLabel.CONTRADICTED,
    common_pb2.NUGGET_LABEL_OUT_OF_EVIDENCE: NuggetLabel.OUT_OF_EVIDENCE,
}

_KIND_TO_PROTO: dict[SuggestionKind, cv_service_pb2.SuggestionKind] = {
    SuggestionKind.UNSPECIFIED: cv_service_pb2.SUGGESTION_KIND_UNSPECIFIED,
    SuggestionKind.REWRITE: cv_service_pb2.SUGGESTION_KIND_REWRITE,
    SuggestionKind.ADD_FROM_EVIDENCE: cv_service_pb2.SUGGESTION_KIND_ADD_FROM_EVIDENCE,
    SuggestionKind.STUDY_RECOMMENDATION: cv_service_pb2.SUGGESTION_KIND_STUDY_RECOMMENDATION,
}

_GUARD_STATUS_TO_PROTO: dict[SuggestionGuardStatus, cv_service_pb2.SuggestionGuardStatus] = {
    SuggestionGuardStatus.UNSPECIFIED: cv_service_pb2.SUGGESTION_GUARD_STATUS_UNSPECIFIED,
    SuggestionGuardStatus.PASSED: cv_service_pb2.SUGGESTION_GUARD_STATUS_PASSED,
    SuggestionGuardStatus.DOWNGRADED_HALLUCINATION: (
        cv_service_pb2.SUGGESTION_GUARD_STATUS_DOWNGRADED_HALLUCINATION
    ),
    SuggestionGuardStatus.DOWNGRADED_METRICS: (
        cv_service_pb2.SUGGESTION_GUARD_STATUS_DOWNGRADED_METRICS
    ),
    SuggestionGuardStatus.DOWNGRADED_ROLE_CLAIM: (
        cv_service_pb2.SUGGESTION_GUARD_STATUS_DOWNGRADED_ROLE_CLAIM
    ),
}

_STAGE_TO_PROTO: dict[SuggestionStage, cv_service_pb2.SuggestionStage] = {
    SuggestionStage.UNSPECIFIED: cv_service_pb2.SUGGESTION_STAGE_UNSPECIFIED,
    SuggestionStage.GAP_ANALYSIS: cv_service_pb2.SUGGESTION_STAGE_GAP_ANALYSIS,
    SuggestionStage.SUGGESTION: cv_service_pb2.SUGGESTION_STAGE_SUGGESTION,
    SuggestionStage.COMPLETED: cv_service_pb2.SUGGESTION_STAGE_COMPLETED,
}


def _to_timestamp(dt: datetime) -> Timestamp:
    ts = Timestamp()
    utc_dt = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    ts.FromDatetime(utc_dt)
    return ts


def _to_proto_jd_skill(skill: JdSkill) -> common_pb2.JdSkill:
    return common_pb2.JdSkill(
        skill_id=skill.skill_id,
        required_level=_LEVEL_TO_PROTO[skill.required_level],
        weight=skill.weight,
    )


def _to_proto_chunk(chunk: ChunkRef) -> common_pb2.ChunkRef:
    return common_pb2.ChunkRef(
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        document_title=chunk.document_title,
        heading_path=chunk.heading_path,
        text=chunk.text,
        skill_ids=chunk.skill_ids,
        source_url=chunk.source_url,
        license=chunk.license,
        attribution=chunk.attribution,
    )


def _to_proto_suggestion(sug: CvSuggestion) -> cv_service_pb2.CvSuggestion:
    return cv_service_pb2.CvSuggestion(
        suggestion_id=sug.suggestion_id,
        skill_id=sug.skill_id,
        kind=_KIND_TO_PROTO[sug.kind],
        section=_PASSAGE_TYPE_TO_PROTO[sug.section],
        original_text=sug.original_text,
        suggested_text=sug.suggested_text,
        rationale=sug.rationale,
        evidence_quotes=sug.evidence_quotes,
        study_materials=[_to_proto_chunk(c) for c in sug.study_materials],
        guard_status=_GUARD_STATUS_TO_PROTO[sug.guard_status],
    )


def _map_domain_error(exc: DomainError) -> grpc.StatusCode:
    if isinstance(exc, InvalidInputError):
        return grpc.StatusCode.INVALID_ARGUMENT
    if isinstance(exc, NotFoundError):
        return grpc.StatusCode.NOT_FOUND
    if isinstance(exc, PermissionDeniedError):
        return grpc.StatusCode.PERMISSION_DENIED
    if isinstance(exc, UnauthenticatedError):
        return grpc.StatusCode.UNAUTHENTICATED
    if isinstance(exc, PreconditionFailedError):
        return grpc.StatusCode.FAILED_PRECONDITION
    if isinstance(exc, BudgetExceededError | CostCapExceededError):
        return grpc.StatusCode.RESOURCE_EXHAUSTED
    if isinstance(exc, ExternalServiceError):
        return grpc.StatusCode.UNAVAILABLE
    return grpc.StatusCode.INTERNAL


_T = TypeVar("_T")


def _parse_enum(mapping: dict[int, _T], value: int, field_name: str) -> _T:
    parsed = mapping.get(value)
    if parsed is None:
        raise InvalidInputError(f"Invalid {field_name}: {value}")
    return parsed


def _reject_nul_in_message(message: Message, *, skip_fields: frozenset[str] = frozenset()) -> None:
    """Reject NUL bytes in every incoming protobuf string field except skip_fields."""
    for field, value in message.ListFields():
        if field.name in skip_fields:
            continue
        if field.type == FieldDescriptor.TYPE_STRING:
            if field.is_repeated:
                for item in value:
                    if "\x00" in item:
                        raise InvalidInputError(f"{field.name} must not contain NUL characters")
            elif "\x00" in value:
                raise InvalidInputError(f"{field.name} must not contain NUL characters")
        elif field.type == FieldDescriptor.TYPE_MESSAGE:
            if field.is_repeated:
                for item in value:
                    _reject_nul_in_message(item)
            else:
                _reject_nul_in_message(value)


class CvServiceServicer(cv_service_pb2_grpc.CvServiceServicer):
    """gRPC Servicer implementing all 10 CvService RPCs."""

    def __init__(
        self,
        *,
        upload_cv: UploadCvUseCase,
        list_cvs: ListCvsUseCase,
        create_jd: CreateJdUseCase,
        list_jds: ListJdsUseCase,
        get_profile: GetProfileUseCase,
        push_evidence: PushSessionEvidenceUseCase,
        suggest_improvements: SuggestImprovementsUseCase,
        list_suggestions: ListSuggestionsUseCase,
        delete_cv: DeleteCvUseCase,
        purge_user: PurgeUserUseCase,
        taxonomy: SkillTaxonomy,
    ) -> None:
        self._upload_cv = upload_cv
        self._list_cvs = list_cvs
        self._create_jd = create_jd
        self._list_jds = list_jds
        self._get_profile = get_profile
        self._push_evidence = push_evidence
        self._suggest_improvements = suggest_improvements
        self._list_suggestions = list_suggestions
        self._delete_cv = delete_cv
        self._purge_user = purge_user
        self._taxonomy = taxonomy

    def _to_skill_refs(self, skill_ids: list[str]) -> list[common_pb2.SkillRef]:
        refs = [self._taxonomy.to_skill_ref(sid) for sid in skill_ids]
        return [common_pb2.SkillRef(skill_id=r.skill_id, name=r.name) for r in refs]

    async def UploadCv(
        self,
        request: cv_service_pb2.UploadCvRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.UploadCvResponse:
        try:
            _reject_nul_in_message(request, skip_fields=frozenset({"raw_text"}))
            auth = get_auth_context()
            fmt = _parse_enum(_FORMAT_FROM_PROTO, request.format, "format")
            record = await self._upload_cv.execute(
                auth=auth,
                file_format=fmt,
                file_content=bytes(request.file_content),
                raw_text=request.raw_text,
                label=request.label,
            )
            return cv_service_pb2.UploadCvResponse(
                cv_id=record.cv_id,
                extracted_skills=self._to_skill_refs(record.extracted_skill_ids),
                passages=[
                    cv_service_pb2.CvPassagePreview(
                        passage_id=p.passage_id,
                        type=_PASSAGE_TYPE_TO_PROTO[p.passage_type],
                        text=p.text,
                    )
                    for p in record.passages
                ],
                created_at=_to_timestamp(record.created_at),
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "UploadCv"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def ListCvs(
        self,
        request: cv_service_pb2.ListCvsRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.ListCvsResponse:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            items, next_token, total_size = await self._list_cvs.execute(
                auth=auth,
                page_size=request.page.page_size,
                page_token=request.page.page_token,
            )
            return cv_service_pb2.ListCvsResponse(
                cvs=[
                    cv_service_pb2.CvSummary(
                        cv_id=c.cv_id,
                        label=c.label,
                        format=_FORMAT_TO_PROTO[c.file_format],
                        extracted_skills=self._to_skill_refs(c.extracted_skill_ids),
                        created_at=_to_timestamp(c.created_at),
                    )
                    for c in items
                ],
                page=common_pb2.PageResponse(
                    next_page_token=next_token,
                    total_size=total_size,
                ),
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "ListCvs"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def CreateJd(
        self,
        request: cv_service_pb2.CreateJdRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.CreateJdResponse:
        try:
            _reject_nul_in_message(request, skip_fields=frozenset({"raw_text"}))
            auth = get_auth_context()
            level = _parse_enum(_LEVEL_FROM_PROTO, request.target_level, "target_level")
            record = await self._create_jd.execute(
                auth=auth,
                title=request.title,
                raw_text=request.raw_text,
                target_level=level,
            )
            return cv_service_pb2.CreateJdResponse(
                jd_id=record.jd_id,
                target_level=_LEVEL_TO_PROTO[record.target_level],
                extracted_skills=[_to_proto_jd_skill(s) for s in record.extracted_skills],
                created_at=_to_timestamp(record.created_at),
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "CreateJd"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def ListJds(
        self,
        request: cv_service_pb2.ListJdsRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.ListJdsResponse:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            items, next_token, total_size = await self._list_jds.execute(
                auth=auth,
                page_size=request.page.page_size,
                page_token=request.page.page_token,
            )
            return cv_service_pb2.ListJdsResponse(
                jds=[
                    cv_service_pb2.JdSummary(
                        jd_id=j.jd_id,
                        title=j.title,
                        target_level=_LEVEL_TO_PROTO[j.target_level],
                        extracted_skills=[_to_proto_jd_skill(s) for s in j.extracted_skills],
                        created_at=_to_timestamp(j.created_at),
                    )
                    for j in items
                ],
                page=common_pb2.PageResponse(
                    next_page_token=next_token,
                    total_size=total_size,
                ),
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "ListJds"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def GetProfile(
        self,
        request: cv_service_pb2.GetProfileRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.GetProfileResponse:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            profile = await self._get_profile.execute(
                auth=auth,
                cv_id=request.cv_id,
                jd_id=request.jd_id,
            )
            return cv_service_pb2.GetProfileResponse(
                profile=common_pb2.CandidateProfile(
                    cv_id=profile.cv_id,
                    jd_id=profile.jd_id,
                    target_level=_LEVEL_TO_PROTO[profile.target_level],
                    cv_skill_ids=profile.cv_skill_ids,
                    jd_skills=[_to_proto_jd_skill(s) for s in profile.jd_skills],
                    gap_skill_ids=profile.gap_skill_ids,
                    cv_passages=[
                        common_pb2.CvPassage(
                            passage_id=p.passage_id,
                            type=_PASSAGE_TYPE_TO_PROTO[p.passage_type],
                            text=p.text,
                            embedding=p.embedding,
                        )
                        for p in profile.cv_passages
                    ],
                    jd_title=profile.jd_title,
                    jd_text=profile.jd_text,
                )
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "GetProfile"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def PushSessionEvidence(
        self,
        request: cv_service_pb2.PushSessionEvidenceRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.PushSessionEvidenceResponse:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            evidences = [
                NuggetEvidence(
                    skill_id=e.skill_id,
                    nugget_id=e.nugget_id,
                    nugget_text=e.nugget_text,
                    importance=_parse_enum(_IMPORTANCE_FROM_PROTO, e.importance, "importance"),
                    label=_parse_enum(_LABEL_FROM_PROTO, e.label, "label"),
                    quote=e.quote,
                    card_id=e.card_id,
                    chunk_ids=list(e.chunk_ids),
                )
                for e in request.evidences
            ]
            stored = await self._push_evidence.execute(
                auth=auth,
                session_id=request.session_id,
                cv_id=request.cv_id,
                jd_id=request.jd_id,
                evidences=evidences,
            )
            return cv_service_pb2.PushSessionEvidenceResponse(stored_count=stored)
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "PushSessionEvidence"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def SuggestImprovements(
        self,
        request: cv_service_pb2.SuggestImprovementsRequest,
        context: grpc.aio.ServicerContext,
    ) -> AsyncIterator[cv_service_pb2.SuggestImprovementsResponse]:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            async for event in self._suggest_improvements.execute(
                auth=auth,
                cv_id=request.cv_id,
                jd_id=request.jd_id,
                session_id=request.session_id,
            ):
                yield cv_service_pb2.SuggestImprovementsResponse(
                    stage=_STAGE_TO_PROTO[event.stage],
                    suggestion=(
                        _to_proto_suggestion(event.suggestion)
                        if event.suggestion is not None
                        else None
                    ),
                    is_final=event.is_final,
                )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "SuggestImprovements"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def ListSuggestions(
        self,
        request: cv_service_pb2.ListSuggestionsRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.ListSuggestionsResponse:
        try:
            _reject_nul_in_message(request)
            suggestions = await self._list_suggestions.execute(
                auth=get_auth_context(), cv_id=request.cv_id, jd_id=request.jd_id
            )
            return cv_service_pb2.ListSuggestionsResponse(
                suggestions=[_to_proto_suggestion(s) for s in suggestions]
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "ListSuggestions"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def DeleteCv(
        self,
        request: cv_service_pb2.DeleteCvRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.DeleteCvResponse:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            deleted = await self._delete_cv.execute(auth=auth, cv_id=request.cv_id)
            return cv_service_pb2.DeleteCvResponse(deleted=deleted)
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "DeleteCv"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise

    async def PurgeUser(
        self,
        request: cv_service_pb2.PurgeUserRequest,
        context: grpc.aio.ServicerContext,
    ) -> cv_service_pb2.PurgeUserResponse:
        try:
            _reject_nul_in_message(request)
            auth = get_auth_context()
            result = await self._purge_user.execute(auth=auth, user_id=request.user_id)
            return cv_service_pb2.PurgeUserResponse(
                deleted_cvs=result.deleted_cvs,
                deleted_jds=result.deleted_jds,
                deleted_evidences=result.deleted_evidences,
            )
        except DomainError as exc:
            await context.abort(_map_domain_error(exc), str(exc))
            raise
        except grpc.aio.AbortError:
            raise
        except Exception:
            logger.exception("rpc_unexpected_error", extra={"rpc": "PurgeUser"})
            await context.abort(grpc.StatusCode.INTERNAL, "Internal server error")
            raise
