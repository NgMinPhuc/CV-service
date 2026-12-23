"""gRPC client for AI-service KnowledgeService (EmbedTexts, GetSkillChunks)."""

from __future__ import annotations

import logging

import grpc
from ai import knowledge_service_pb2, knowledge_service_pb2_grpc

from cv_service.domain.errors import ExternalServiceError
from cv_service.domain.models import ChunkRef

logger = logging.getLogger(__name__)


_EMBED_BATCH_SIZE = 128


class AiKnowledgeGrpcClient:
    """Implements Embedder and KnowledgeClient against AI-service over h2c gRPC."""

    def __init__(
        self,
        ai_grpc_addr: str,
        timeout_seconds: float = 15.0,
        embed_timeout_seconds: float = 90.0,
        embed_batch_size: int = _EMBED_BATCH_SIZE,
    ) -> None:
        self._ai_grpc_addr = ai_grpc_addr
        self._timeout_seconds = timeout_seconds
        self._embed_timeout_seconds = embed_timeout_seconds
        self._embed_batch_size = max(1, embed_batch_size)

    def _metadata(self, auth_token: str) -> list[tuple[str, str]]:
        if auth_token:
            return [("authorization", f"Bearer {auth_token}")]
        return []

    async def embed_texts(self, texts: list[str], auth_token: str = "") -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        dimension = 0
        model_id = ""
        try:
            async with grpc.aio.insecure_channel(self._ai_grpc_addr) as channel:
                stub = knowledge_service_pb2_grpc.KnowledgeServiceStub(channel)  # type: ignore[no-untyped-call]
                for i in range(0, len(texts), self._embed_batch_size):
                    batch = texts[i : i + self._embed_batch_size]
                    response = await stub.EmbedTexts(
                        knowledge_service_pb2.EmbedTextsRequest(texts=batch),
                        metadata=self._metadata(auth_token),
                        timeout=self._embed_timeout_seconds,
                    )
                    batch_vectors = [list(vec.values) for vec in response.embeddings]
                    if len(batch_vectors) != len(batch):
                        raise ExternalServiceError(
                            f"AI EmbedTexts returned {len(batch_vectors)} vectors "
                            f"for {len(batch)} texts"
                        )
                    vectors.extend(batch_vectors)
                    dimension = response.dimension
                    model_id = response.model_id
        except grpc.aio.AioRpcError as exc:
            logger.error(
                "ai_embed_texts_failed",
                extra={"grpc_code": str(exc.code()), "text_count": len(texts)},
            )
            raise ExternalServiceError(f"AI EmbedTexts failed: {exc.code().name}") from exc

        logger.info(
            "ai_embed_texts_succeeded",
            extra={
                "text_count": len(texts),
                "dimension": dimension,
                "model_id": model_id,
            },
        )
        return vectors

    async def get_skill_chunks(
        self,
        skill_ids: list[str],
        limit_per_skill: int = 3,
        auth_token: str = "",
    ) -> dict[str, list[ChunkRef]]:
        if not skill_ids:
            return {}
        try:
            async with grpc.aio.insecure_channel(self._ai_grpc_addr) as channel:
                stub = knowledge_service_pb2_grpc.KnowledgeServiceStub(channel)  # type: ignore[no-untyped-call]
                response = await stub.GetSkillChunks(
                    knowledge_service_pb2.GetSkillChunksRequest(
                        skill_ids=skill_ids,
                        limit_per_skill=limit_per_skill,
                    ),
                    metadata=self._metadata(auth_token),
                    timeout=self._timeout_seconds,
                )
        except grpc.aio.AioRpcError as exc:
            logger.error(
                "ai_get_skill_chunks_failed",
                extra={"grpc_code": str(exc.code()), "skill_count": len(skill_ids)},
            )
            raise ExternalServiceError(f"AI GetSkillChunks failed: {exc.code().name}") from exc

        out: dict[str, list[ChunkRef]] = {}
        for item in response.results:
            out[item.skill_id] = [
                ChunkRef(
                    chunk_id=c.chunk_id,
                    document_id=c.document_id,
                    document_title=c.document_title,
                    heading_path=c.heading_path,
                    text=c.text,
                    skill_ids=list(c.skill_ids),
                    source_url=c.source_url,
                    license=c.license,
                    attribution=c.attribution,
                )
                for c in item.chunks
            ]
        return out
