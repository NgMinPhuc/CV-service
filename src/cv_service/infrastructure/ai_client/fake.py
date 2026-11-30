"""Deterministic fake adapters for AI EmbedTexts and GetSkillChunks (AI_FAKE=1)."""

from __future__ import annotations

import hashlib
import math

from cv_service.domain.models import ChunkRef


class FakeEmbedder:
    """Deterministic unit-normalized vector generator keyed by text hash."""

    def __init__(self, dimension: int = 512) -> None:
        self._dimension = dimension
        self.call_count = 0

    async def embed_texts(self, texts: list[str], auth_token: str = "") -> list[list[float]]:
        self.call_count += 1
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            raw = [
                ((digest[i % len(digest)] / 255.0) * 2.0 - 1.0)
                for i in range(self._dimension)
            ]
            norm = math.sqrt(sum(v * v for v in raw)) or 1.0
            vectors.append([round(v / norm, 6) for v in raw])
        return vectors


class FakeKnowledgeClient:
    """Deterministic study chunk provider for development and tests."""

    def __init__(self) -> None:
        self.call_count = 0

    async def get_skill_chunks(
        self,
        skill_ids: list[str],
        limit_per_skill: int = 3,
        auth_token: str = "",
    ) -> dict[str, list[ChunkRef]]:
        self.call_count += 1
        out: dict[str, list[ChunkRef]] = {}
        for skill_id in skill_ids:
            chunks: list[ChunkRef] = []
            for idx in range(min(limit_per_skill, 2)):
                chunks.append(
                    ChunkRef(
                        chunk_id=f"chunk-{skill_id}-{idx + 1}",
                        document_id=f"doc-{skill_id}",
                        document_title=f"{skill_id.title()} Official Guide",
                        heading_path=f"{skill_id} > Core Concepts > Part {idx + 1}",
                        text=f"Reference study material for {skill_id} (part {idx + 1}).",
                        skill_ids=[skill_id],
                        source_url=f"https://docs.example.org/{skill_id}/part-{idx + 1}",
                        license="CC-BY-SA-4.0",
                        attribution="Knowledge Base Contributors",
                    )
                )
            out[skill_id] = chunks
        return out
