"""Shared pytest fixtures for CV-service tests."""

from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from docx import Document

from cv_service.domain.models import AuthContext, Role
from cv_service.infrastructure.ai_client.fake import FakeEmbedder, FakeKnowledgeClient
from cv_service.infrastructure.auth import JwtVerifier
from cv_service.infrastructure.bedrock.fake import FakeLLMClient
from cv_service.infrastructure.crypto import AesGcmEncryptor
from cv_service.infrastructure.jev.fake import FakeGuardClient
from cv_service.infrastructure.postgres.memory_repositories import InMemoryStore
from cv_service.infrastructure.taxonomy.skills import SkillTaxonomy

REPO_ROOT = Path(__file__).resolve().parent.parent
TAXONOMY_PATH = REPO_ROOT / "taxonomy" / "skills.yaml"
MIGRATIONS_DIR = REPO_ROOT / "migrations"


def _int_to_b64url(value: int) -> str:
    length = (value.bit_length() + 7) // 8
    return base64.urlsafe_b64encode(value.to_bytes(length, "big")).rstrip(b"=").decode("ascii")


class FakeJwksProvider:
    def __init__(self, keys: list[dict[str, str]]) -> None:
        self.keys = list(keys)
        self.fetch_count = 0

    async def fetch_jwks(self) -> list[dict[str, str]]:
        self.fetch_count += 1
        return list(self.keys)


class RsaKeyHelper:
    def __init__(self, kid: str = "test-key-1") -> None:
        self.kid = kid
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub_nums = self.private_key.public_key().public_numbers()
        self.jwk = {
            "kty": "RSA",
            "kid": kid,
            "use": "sig",
            "alg": "RS256",
            "n": _int_to_b64url(pub_nums.n),
            "e": _int_to_b64url(pub_nums.e),
        }

    def mint_token(
        self,
        *,
        user_id: str = "user-1",
        roles: list[str] | None = None,
        expires_in_seconds: int = 3600,
        kid: str | None = None,
        extra_claims: dict[str, Any] | None = None,
    ) -> str:
        now = datetime.now(UTC)
        payload: dict[str, Any] = {
            "sub": user_id,
            "userId": user_id,
            "roles": roles if roles is not None else ["CANDIDATE"],
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=expires_in_seconds)).timestamp()),
        }
        if extra_claims:
            payload.update(extra_claims)
        return jwt.encode(
            payload,
            self.private_key,
            algorithm="RS256",
            headers={"kid": kid or self.kid},
        )


def make_synthetic_pdf(text: str) -> bytes:
    """Create a minimal valid single-page PDF containing the given ASCII text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    lines = escaped.splitlines()
    stream_cmds = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
    for idx, line in enumerate(lines):
        if idx == 0:
            stream_cmds.append(f"({line}) Tj")
        else:
            stream_cmds.append(f"T* ({line}) Tj")
    stream_cmds.append("ET")
    stream_bytes = "\n".join(stream_cmds).encode("latin-1")

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream endobj\n"
        ),
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return buf.getvalue()


def make_synthetic_docx(lines: list[str]) -> bytes:
    """Create a synthetic in-memory DOCX document."""
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture(scope="session")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_yaml(TAXONOMY_PATH)


@pytest.fixture
def encryptor() -> AesGcmEncryptor:
    return AesGcmEncryptor("test-encryption-key-32-bytes-ok!")


@pytest.fixture
def memory_store(encryptor: AesGcmEncryptor) -> InMemoryStore:
    return InMemoryStore(encryptor)


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder(dimension=32)


@pytest.fixture
def fake_knowledge() -> FakeKnowledgeClient:
    return FakeKnowledgeClient()


@pytest.fixture
def fake_llm() -> FakeLLMClient:
    return FakeLLMClient()


@pytest.fixture
def fake_guard() -> FakeGuardClient:
    return FakeGuardClient()


@pytest.fixture
def rsa_key() -> RsaKeyHelper:
    return RsaKeyHelper(kid="kid-primary")


@pytest.fixture
def jwks_provider(rsa_key: RsaKeyHelper) -> FakeJwksProvider:
    return FakeJwksProvider([rsa_key.jwk])


@pytest.fixture
def jwt_verifier(jwks_provider: FakeJwksProvider) -> JwtVerifier:
    return JwtVerifier(jwks_provider=jwks_provider)


@pytest.fixture
def user_a_auth() -> AuthContext:
    return AuthContext(user_id="user-a", roles=frozenset({Role.CANDIDATE}), raw_token="tok-a")


@pytest.fixture
def user_b_auth() -> AuthContext:
    return AuthContext(user_id="user-b", roles=frozenset({Role.CANDIDATE}), raw_token="tok-b")


@pytest.fixture
def service_auth() -> AuthContext:
    return AuthContext(user_id="interview-svc", roles=frozenset({Role.SERVICE}), raw_token="tok-s")


def parse_json_log(line: str) -> dict[str, Any]:
    return dict(json.loads(line))
