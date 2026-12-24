"""CV-service main entrypoint."""

from __future__ import annotations

import asyncio
import logging
import signal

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
from cv_service.domain.ports import Embedder, GuardClient, KnowledgeClient, LLMClient
from cv_service.infrastructure.ai_client.fake import FakeEmbedder, FakeKnowledgeClient
from cv_service.infrastructure.ai_client.grpc_client import AiKnowledgeGrpcClient
from cv_service.infrastructure.auth import IdentityJwksProvider, JwtVerifier
from cv_service.infrastructure.bedrock.client import BedrockLLMClient
from cv_service.infrastructure.bedrock.fake import FakeGuardClient, FakeLLMClient
from cv_service.infrastructure.bedrock.guardrail import BedrockGuardrailClient
from cv_service.infrastructure.config import Settings
from cv_service.infrastructure.crypto import AesGcmEncryptor
from cv_service.infrastructure.logging import configure_logging
from cv_service.infrastructure.postgres.migrations import run_migrations
from cv_service.infrastructure.postgres.repositories import PostgresStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy
from cv_service.infrastructure.telemetry import configure_telemetry

logger = logging.getLogger(__name__)


async def serve(settings: Settings) -> None:
    configure_logging(settings.log_level)
    tracer = configure_telemetry(
        service_name=settings.otel_service_name,
        otlp_endpoint=settings.otel_exporter_otlp_endpoint,
    )

    await run_migrations(settings.database_url, settings.migrations_dir)

    encryptor = AesGcmEncryptor(settings.cv_encryption_key)
    store = PostgresStore(settings.database_url, encryptor)
    await store.open()
    await store.backfill_sections_enc()

    taxonomy = SkillTaxonomy.from_yaml(settings.skills_taxonomy_path)
    logger.info("taxonomy_loaded", extra={"skill_count": len(taxonomy)})

    embedder: Embedder
    knowledge_client: KnowledgeClient
    if settings.ai_fake:
        embedder = FakeEmbedder(dimension=settings.embedding_dimension)
        knowledge_client = FakeKnowledgeClient()
    else:
        ai_client = AiKnowledgeGrpcClient(
            settings.ai_grpc_addr,
            embed_timeout_seconds=settings.ai_embed_timeout_seconds,
        )
        embedder = ai_client
        knowledge_client = ai_client

    llm_client: LLMClient
    if settings.ai_fake or settings.llm_fake:
        llm_client = FakeLLMClient()
    else:
        llm_client = BedrockLLMClient(
            region_name=settings.aws_region,
            model_id=settings.bedrock_model_id,
            max_cost_usd=settings.llm_max_cost_usd,
            input_price_per_1k_usd=settings.llm_input_price_per_1k_usd,
            output_price_per_1k_usd=settings.llm_output_price_per_1k_usd,
        )

    guard_client: GuardClient
    if settings.ai_fake or settings.guard_fake:
        guard_client = FakeGuardClient()
    else:
        guard_client = BedrockGuardrailClient(
            region_name=settings.aws_region,
            guardrail_id=settings.bedrock_guardrail_id,
            guardrail_version=settings.bedrock_guardrail_version,
        )

    servicer = CvServiceServicer(
        upload_cv=UploadCvUseCase(
            cv_repo=store,
            embedder=embedder,
            taxonomy=taxonomy,
            max_file_bytes=settings.max_cv_file_bytes,
            max_text_chars=settings.max_cv_text_chars,
        ),
        list_cvs=ListCvsUseCase(store),
        create_jd=CreateJdUseCase(
            jd_repo=store,
            taxonomy=taxonomy,
            max_jd_text_chars=settings.max_jd_text_chars,
        ),
        list_jds=ListJdsUseCase(store),
        get_profile=GetProfileUseCase(cv_repo=store, jd_repo=store, profile_repo=store),
        push_evidence=PushSessionEvidenceUseCase(cv_repo=store, jd_repo=store, evidence_repo=store),
        suggest_improvements=SuggestImprovementsUseCase(
            cv_repo=store,
            jd_repo=store,
            evidence_repo=store,
            suggestion_repo=store,
            llm_client=llm_client,
            guard_client=guard_client,
            knowledge_client=knowledge_client,
            taxonomy=taxonomy,
            usage_repo=store,
            daily_budget_usd=settings.llm_daily_budget_usd,
            daily_limit_per_user=settings.suggest_daily_limit_per_user,
            reserve_cost_usd=settings.llm_max_cost_usd,
        ),
        list_suggestions=ListSuggestionsUseCase(
            cv_repo=store, jd_repo=store, suggestion_repo=store
        ),
        delete_cv=DeleteCvUseCase(store),
        purge_user=PurgeUserUseCase(store),
        taxonomy=taxonomy,
    )

    jwks_provider = IdentityJwksProvider(settings.identity_grpc_addr)
    jwt_verifier = JwtVerifier(
        jwks_provider=jwks_provider,
        expected_issuer=settings.jwt_expected_issuer,
        expected_audience=settings.jwt_expected_audience,
    )

    server, bound_port = build_grpc_server(
        servicer=servicer,
        jwt_verifier=jwt_verifier,
        port=settings.grpc_port,
        tracer=tracer,
        max_file_bytes=settings.max_cv_file_bytes,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    await server.start()
    await mark_serving(server)
    logger.info("cv_service_started", extra={"port": bound_port})

    try:
        await stop_event.wait()
    finally:
        logger.info("cv_service_stopping")
        await server.stop(grace=5.0)
        await store.close()


def main() -> None:
    settings = Settings()
    asyncio.run(serve(settings))


if __name__ == "__main__":
    main()
