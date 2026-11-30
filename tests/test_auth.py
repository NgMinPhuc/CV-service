"""Tests for JWT RS256 verification, JWKS caching/rotation, and RBAC."""

from __future__ import annotations

import jwt
import pytest

from cv_service.domain.errors import PermissionDeniedError, UnauthenticatedError
from cv_service.domain.models import Role
from cv_service.infrastructure.auth import JwtVerifier, _authorize_method
from tests.conftest import FakeJwksProvider, RsaKeyHelper


async def test_verify_valid_user_and_service_tokens(
    rsa_key: RsaKeyHelper,
    jwks_provider: FakeJwksProvider,
    jwt_verifier: JwtVerifier,
) -> None:
    user_token = rsa_key.mint_token(user_id="u-100", roles=["CANDIDATE"])
    ctx = await jwt_verifier.verify_token(user_token)
    assert ctx.user_id == "u-100"
    assert Role.CANDIDATE in ctx.roles
    assert not ctx.is_privileged

    svc_token = rsa_key.mint_token(
        user_id="interview-service",
        roles=["SERVICE"],
        extra_claims={"type": "service"},
    )
    svc_ctx = await jwt_verifier.verify_token(svc_token)
    assert svc_ctx.is_service
    assert svc_ctx.is_privileged
    # JWKS was cached (fetched only once)
    assert jwks_provider.fetch_count == 1


async def test_verify_refreshes_jwks_on_unknown_kid(
    rsa_key: RsaKeyHelper,
    jwks_provider: FakeJwksProvider,
    jwt_verifier: JwtVerifier,
) -> None:
    # Initial verify warms cache with kid-primary
    await jwt_verifier.verify_token(rsa_key.mint_token(user_id="u-1"))
    assert jwks_provider.fetch_count == 1

    # Rotate key in Identity JWKS
    rotated = RsaKeyHelper(kid="kid-rotated")
    jwks_provider.keys.append(rotated.jwk)

    rotated_token = rotated.mint_token(user_id="u-2")
    ctx = await jwt_verifier.verify_token(rotated_token)
    assert ctx.user_id == "u-2"
    assert jwks_provider.fetch_count == 2


async def test_verify_rejects_expired_missing_and_wrong_alg(
    rsa_key: RsaKeyHelper,
    jwt_verifier: JwtVerifier,
) -> None:
    with pytest.raises(UnauthenticatedError):
        await jwt_verifier.verify_token("")

    expired = rsa_key.mint_token(user_id="u-1", expires_in_seconds=-10)
    with pytest.raises(UnauthenticatedError, match="expired"):
        await jwt_verifier.verify_token(expired)

    hs256_token = jwt.encode(
        {"sub": "u-1"}, "a-32-byte-hmac-test-secret-key!!", algorithm="HS256"
    )
    with pytest.raises(UnauthenticatedError, match="algorithm"):
        await jwt_verifier.verify_token(hs256_token)


async def test_method_rbac_rules(rsa_key: RsaKeyHelper, jwt_verifier: JwtVerifier) -> None:
    candidate = await jwt_verifier.verify_token(rsa_key.mint_token(roles=["CANDIDATE"]))
    service = await jwt_verifier.verify_token(rsa_key.mint_token(roles=["SERVICE"]))
    admin = await jwt_verifier.verify_token(rsa_key.mint_token(roles=["ADMIN"]))

    # PurgeUser: SERVICE or ADMIN only
    with pytest.raises(PermissionDeniedError):
        _authorize_method("/cv.CvService/PurgeUser", candidate)
    _authorize_method("/cv.CvService/PurgeUser", service)
    _authorize_method("/cv.CvService/PurgeUser", admin)

    # GetProfile: user and SERVICE allowed
    _authorize_method("/cv.CvService/GetProfile", candidate)
    _authorize_method("/cv.CvService/GetProfile", service)
    # PushSessionEvidence: SERVICE only (a user JWT could forge COVERED evidence)
    with pytest.raises(PermissionDeniedError):
        _authorize_method("/cv.CvService/PushSessionEvidence", candidate)
    with pytest.raises(PermissionDeniedError):
        _authorize_method("/cv.CvService/PushSessionEvidence", admin)
    _authorize_method("/cv.CvService/PushSessionEvidence", service)


async def test_unknown_kid_forced_refresh_is_rate_limited(rsa_key: RsaKeyHelper) -> None:
    now = [1000.0]
    provider = FakeJwksProvider([rsa_key.jwk])
    verifier = JwtVerifier(provider, clock=lambda: now[0])

    other = RsaKeyHelper(kid="rotated-unknown")
    for i in range(20):
        token = other.mint_token(user_id=f"u-{i}")
        with pytest.raises(UnauthenticatedError):
            await verifier.verify_token(token)
    # 1 initial load + at most 1 forced refresh within 30 s
    assert provider.fetch_count <= 2

    now[0] += 31.0
    before = provider.fetch_count
    with pytest.raises(UnauthenticatedError):
        await verifier.verify_token(other.mint_token())
    assert provider.fetch_count == before + 1


async def test_stale_keys_served_when_identity_down_with_negative_cache(
    rsa_key: RsaKeyHelper,
) -> None:
    now = [1000.0]
    provider = FakeJwksProvider([rsa_key.jwk])
    verifier = JwtVerifier(provider, cache_ttl_seconds=300.0, clock=lambda: now[0])
    await verifier.verify_token(rsa_key.mint_token())
    assert provider.fetch_count == 1

    async def down() -> list[dict[str, str]]:
        provider.fetch_count += 1
        raise ConnectionError("identity down")

    provider.fetch_jwks = down  # type: ignore[method-assign]
    now[0] += 400.0  # cache expired
    for _ in range(5):
        ctx = await verifier.verify_token(rsa_key.mint_token())
        assert ctx.user_id
    assert provider.fetch_count == 2  # one failed attempt, then negative-cached

    now[0] += 11.0
    await verifier.verify_token(rsa_key.mint_token())
    assert provider.fetch_count == 3


async def test_failed_forced_refresh_does_not_start_30s_window(rsa_key: RsaKeyHelper) -> None:
    now = [1000.0]
    provider = FakeJwksProvider([rsa_key.jwk])
    verifier = JwtVerifier(provider, clock=lambda: now[0])
    other = RsaKeyHelper(kid="rotated")
    with pytest.raises(UnauthenticatedError):
        await verifier.verify_token(other.mint_token())  # load + forced (succeeds, kid absent)

    provider.keys = [rsa_key.jwk, other.jwk]
    now[0] += 31.0
    ctx = await verifier.verify_token(other.mint_token())  # forced refresh now finds the key
    assert ctx.user_id
