"""End-to-end gRPC aio server + client tests covering all 9 RPCs, health, and auth."""

from __future__ import annotations

import grpc
import pytest
from common import common_pb2
from cv import cv_service_pb2, cv_service_pb2_grpc
from grpc_health.v1 import health_pb2, health_pb2_grpc

from cv_service.api.grpc.server import build_grpc_server, mark_serving
from cv_service.api.grpc.servicer import CvServiceServicer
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
from cv_service.infrastructure.ai_client.fake import FakeEmbedder, FakeKnowledgeClient
from cv_service.infrastructure.auth import JwtVerifier
from cv_service.infrastructure.bedrock.fake import FakeGuardClient, FakeLLMClient
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy
from tests.conftest import RsaKeyHelper


async def test_grpc_e2e_all_rpcs_auth_and_streaming(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    jwt_verifier: JwtVerifier,
    rsa_key: RsaKeyHelper,
) -> None:
    servicer = CvServiceServicer(
        upload_cv=UploadCvUseCase(
            cv_repo=memory_store, embedder=FakeEmbedder(dimension=16), taxonomy=taxonomy
        ),
        list_cvs=ListCvsUseCase(memory_store),
        create_jd=CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy),
        list_jds=ListJdsUseCase(memory_store),
        get_profile=GetProfileUseCase(
            cv_repo=memory_store, jd_repo=memory_store, profile_repo=memory_store
        ),
        push_evidence=PushSessionEvidenceUseCase(
            cv_repo=memory_store, jd_repo=memory_store, evidence_repo=memory_store
        ),
        suggest_improvements=SuggestImprovementsUseCase(
            cv_repo=memory_store,
            jd_repo=memory_store,
            evidence_repo=memory_store,
            suggestion_repo=memory_store,
            llm_client=FakeLLMClient(),
            guard_client=FakeGuardClient(),
            knowledge_client=FakeKnowledgeClient(),
            taxonomy=taxonomy,
        ),
        list_suggestions=ListSuggestionsUseCase(
            cv_repo=memory_store, jd_repo=memory_store, suggestion_repo=memory_store
        ),
        delete_cv=DeleteCvUseCase(memory_store),
        purge_user=PurgeUserUseCase(memory_store),
        taxonomy=taxonomy,
    )

    server, port = build_grpc_server(servicer=servicer, jwt_verifier=jwt_verifier, port=0)
    await server.start()
    await mark_serving(server)

    user_token = rsa_key.mint_token(user_id="user-e2e", roles=["CANDIDATE"])
    svc_token = rsa_key.mint_token(user_id="identity-svc", roles=["SERVICE"])
    user_md = [("authorization", f"Bearer {user_token}")]
    svc_md = [("authorization", f"Bearer {svc_token}")]

    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            # 1) Health check requires no token
            health_stub = health_pb2_grpc.HealthStub(channel)
            h_resp = await health_stub.Check(health_pb2.HealthCheckRequest(service="cv.CvService"))
            assert h_resp.status == health_pb2.HealthCheckResponse.SERVING

            stub = cv_service_pb2_grpc.CvServiceStub(channel)

            # 2) Unauthenticated call rejected
            with pytest.raises(grpc.aio.AioRpcError) as exc_info:
                await stub.ListCvs(cv_service_pb2.ListCvsRequest())
            assert exc_info.value.code() == grpc.StatusCode.UNAUTHENTICATED

            # 3) UploadCv + ListCvs
            up_resp = await stub.UploadCv(
                cv_service_pb2.UploadCvRequest(
                    format=cv_service_pb2.CV_FILE_FORMAT_TEXT,
                    raw_text="Experience\nBuilt Python and PostgreSQL services.",
                    label="E2E CV",
                ),
                metadata=user_md,
            )
            assert up_resp.cv_id
            assert len(up_resp.passages) == 1

            list_cvs_resp = await stub.ListCvs(
                cv_service_pb2.ListCvsRequest(page=common_pb2.PageRequest(page_size=10)),
                metadata=user_md,
            )
            assert len(list_cvs_resp.cvs) == 1
            assert list_cvs_resp.page.total_size == 1

            # 4) CreateJd + ListJds
            jd_resp = await stub.CreateJd(
                cv_service_pb2.CreateJdRequest(
                    title="Backend Engineer",
                    raw_text="Requirements: 3 years of experience with Python, Redis, Docker.",
                ),
                metadata=user_md,
            )
            assert jd_resp.jd_id
            assert jd_resp.target_level == common_pb2.SKILL_LEVEL_MID

            list_jds_resp = await stub.ListJds(
                cv_service_pb2.ListJdsRequest(page=common_pb2.PageRequest(page_size=10)),
                metadata=user_md,
            )
            assert len(list_jds_resp.jds) == 1

            # 5) GetProfile via SERVICE token
            prof_resp = await stub.GetProfile(
                cv_service_pb2.GetProfileRequest(cv_id=up_resp.cv_id, jd_id=jd_resp.jd_id),
                metadata=svc_md,
            )
            assert "python" in prof_resp.profile.cv_skill_ids
            assert "redis" in prof_resp.profile.gap_skill_ids
            assert "docker" in prof_resp.profile.gap_skill_ids

            # 6a) PushSessionEvidence is SERVICE-only: CANDIDATE and ADMIN are denied
            admin_token = rsa_key.mint_token(user_id="admin-e2e", roles=["ADMIN"])
            forged = cv_service_pb2.PushSessionEvidenceRequest(
                session_id="sess-forged",
                cv_id=up_resp.cv_id,
                jd_id=jd_resp.jd_id,
                evidences=[
                    common_pb2.NuggetEvidence(
                        skill_id="redis",
                        nugget_id="n-forged",
                        label=common_pb2.NUGGET_LABEL_COVERED,
                        quote="forged",
                    )
                ],
            )
            for forged_md in (user_md, [("authorization", f"Bearer {admin_token}")]):
                with pytest.raises(grpc.aio.AioRpcError) as denied:
                    await stub.PushSessionEvidence(forged, metadata=forged_md)
                assert denied.value.code() == grpc.StatusCode.PERMISSION_DENIED

            # 6) PushSessionEvidence via SERVICE token
            ev_resp = await stub.PushSessionEvidence(
                cv_service_pb2.PushSessionEvidenceRequest(
                    session_id="sess-e2e",
                    cv_id=up_resp.cv_id,
                    jd_id=jd_resp.jd_id,
                    evidences=[
                        common_pb2.NuggetEvidence(
                            skill_id="redis",
                            nugget_id="n-1",
                            importance=common_pb2.NUGGET_IMPORTANCE_CORE,
                            label=common_pb2.NUGGET_LABEL_COVERED,
                            quote="Implemented Redis caching with TTL.",
                        )
                    ],
                ),
                metadata=svc_md,
            )
            assert ev_resp.stored_count == 1

            # 7) SuggestImprovements streaming RPC
            stream_events = [
                msg
                async for msg in stub.SuggestImprovements(
                    cv_service_pb2.SuggestImprovementsRequest(
                        cv_id=up_resp.cv_id,
                        jd_id=jd_resp.jd_id,
                        session_id="sess-e2e",
                    ),
                    metadata=user_md,
                )
            ]
            assert stream_events[0].stage == cv_service_pb2.SUGGESTION_STAGE_GAP_ANALYSIS
            assert stream_events[-1].stage == cv_service_pb2.SUGGESTION_STAGE_COMPLETED
            assert stream_events[-1].is_final is True
            assert len(stream_events) >= 4

            # 7b) ListSuggestions returns the same run without another model call
            listed = await stub.ListSuggestions(
                cv_service_pb2.ListSuggestionsRequest(cv_id=up_resp.cv_id, jd_id=jd_resp.jd_id),
                metadata=user_md,
            )
            assert list(listed.suggestions) == [
                m.suggestion for m in stream_events if m.HasField("suggestion")
            ]

            # 8) Candidate cannot call PurgeUser
            with pytest.raises(grpc.aio.AioRpcError) as perm_exc:
                await stub.PurgeUser(
                    cv_service_pb2.PurgeUserRequest(user_id="user-e2e"),
                    metadata=user_md,
                )
            assert perm_exc.value.code() == grpc.StatusCode.PERMISSION_DENIED

            # 9) DeleteCv -> GetProfile returns NOT_FOUND
            del_resp = await stub.DeleteCv(
                cv_service_pb2.DeleteCvRequest(cv_id=up_resp.cv_id),
                metadata=user_md,
            )
            assert del_resp.deleted is True

            with pytest.raises(grpc.aio.AioRpcError) as nf_exc:
                await stub.GetProfile(
                    cv_service_pb2.GetProfileRequest(cv_id=up_resp.cv_id, jd_id=jd_resp.jd_id),
                    metadata=user_md,
                )
            assert nf_exc.value.code() == grpc.StatusCode.NOT_FOUND

            # 10) PurgeUser via SERVICE token
            purge_resp = await stub.PurgeUser(
                cv_service_pb2.PurgeUserRequest(user_id="user-e2e"),
                metadata=svc_md,
            )
            assert purge_resp.deleted_jds == 1
    finally:
        await server.stop(grace=1.0)


async def test_grpc_receive_limit_allows_max_file_size_and_app_rejects_limit_plus_one(
    memory_store: InMemoryStore,
    taxonomy: SkillTaxonomy,
    jwt_verifier: JwtVerifier,
    rsa_key: RsaKeyHelper,
) -> None:
    """B2: server receive limit = max_file_bytes + 1 MB.

    5 MB passes transport and 5 MB + 1 hits the application size limit.
    """
    max_file_bytes = 5 * 1024 * 1024
    servicer = CvServiceServicer(
        upload_cv=UploadCvUseCase(
            cv_repo=memory_store,
            embedder=FakeEmbedder(dimension=16),
            taxonomy=taxonomy,
            max_file_bytes=max_file_bytes,
        ),
        list_cvs=ListCvsUseCase(memory_store),
        create_jd=CreateJdUseCase(jd_repo=memory_store, taxonomy=taxonomy),
        list_jds=ListJdsUseCase(memory_store),
        get_profile=GetProfileUseCase(
            cv_repo=memory_store, jd_repo=memory_store, profile_repo=memory_store
        ),
        push_evidence=PushSessionEvidenceUseCase(
            cv_repo=memory_store, jd_repo=memory_store, evidence_repo=memory_store
        ),
        suggest_improvements=SuggestImprovementsUseCase(
            cv_repo=memory_store,
            jd_repo=memory_store,
            evidence_repo=memory_store,
            suggestion_repo=memory_store,
            llm_client=FakeLLMClient(),
            guard_client=FakeGuardClient(),
            knowledge_client=FakeKnowledgeClient(),
            taxonomy=taxonomy,
        ),
        list_suggestions=ListSuggestionsUseCase(
            cv_repo=memory_store, jd_repo=memory_store, suggestion_repo=memory_store
        ),
        delete_cv=DeleteCvUseCase(memory_store),
        purge_user=PurgeUserUseCase(memory_store),
        taxonomy=taxonomy,
    )

    server, port = build_grpc_server(
        servicer=servicer,
        jwt_verifier=jwt_verifier,
        port=0,
        max_file_bytes=max_file_bytes,
    )
    await server.start()
    await mark_serving(server)

    user_token = rsa_key.mint_token(user_id="user-b2", roles=["CANDIDATE"])
    user_md = [("authorization", f"Bearer {user_token}")]

    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = cv_service_pb2_grpc.CvServiceStub(channel)

            # Exactly max_file_bytes (5 MB > 4 MB gRPC default): must get past gRPC transport
            # and not fail the application's file-size check.
            exact_payload = b"%PDF-1.4\n" + b"0" * (max_file_bytes - 9)
            with pytest.raises(grpc.aio.AioRpcError) as exact_exc:
                await stub.UploadCv(
                    cv_service_pb2.UploadCvRequest(
                        format=cv_service_pb2.CV_FILE_FORMAT_PDF,
                        file_content=exact_payload,
                        label="Exact 5MB",
                    ),
                    metadata=user_md,
                )
            assert exact_exc.value.code() == grpc.StatusCode.INVALID_ARGUMENT
            assert "exceeds max size" not in (exact_exc.value.details() or "").lower()

            # max_file_bytes + 1 byte: must pass gRPC transport and hit app's own size error.
            oversized_payload = b"%PDF-1.4\n" + b"0" * (max_file_bytes - 9 + 1)
            with pytest.raises(grpc.aio.AioRpcError) as over_exc:
                await stub.UploadCv(
                    cv_service_pb2.UploadCvRequest(
                        format=cv_service_pb2.CV_FILE_FORMAT_PDF,
                        file_content=oversized_payload,
                        label="5MB + 1B",
                    ),
                    metadata=user_md,
                )
            assert over_exc.value.code() == grpc.StatusCode.INVALID_ARGUMENT
            assert "exceeds max" in (over_exc.value.details() or "").lower()
    finally:
        await server.stop(grace=1.0)
