"""Unit tests for CV-service Settings region/profile validation and BedrockGuardrailClient (G2)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from cv_service.domain.errors import ExternalServiceError
from cv_service.domain.models import RoleGuardItem
from cv_service.infrastructure.bedrock.guardrail import BedrockGuardrailClient
from cv_service.infrastructure.config import Settings


def test_claude_fast_model_default_and_alias() -> None:
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    assert cfg.claude_fast_model_id == "global.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert cfg.bedrock_model_id == cfg.claude_fast_model_id
    assert cfg.aws_region == "ap-southeast-2"

    cfg_au = Settings(
        _env_file=None,  # type: ignore[call-arg]
        CLAUDE_FAST_MODEL_ID="au.anthropic.claude-haiku-4-5-20251001-v1:0",
    )
    assert cfg_au.claude_fast_model_id == "au.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert cfg_au.aws_region == "ap-southeast-2"

    cfg_alias = Settings(
        _env_file=None,  # type: ignore[call-arg]
        BEDROCK_MODEL_ID="apac.anthropic.claude-haiku-4-5-20251001-v1:0",
    )
    assert cfg_alias.claude_fast_model_id == "apac.anthropic.claude-haiku-4-5-20251001-v1:0"


@pytest.mark.parametrize("region", ["us-east-1", "eu-west-1", "ap-southeast-1", "ap-northeast-1"])
def test_unsupported_region_rejected(region: str) -> None:
    with pytest.raises(ValidationError, match="AWS_REGION must be one of"):
        Settings(_env_file=None, AWS_REGION=region)  # type: ignore[call-arg]


def test_sydney_region_with_au_profile_accepted() -> None:
    cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        AWS_REGION="ap-southeast-2",
        CLAUDE_FAST_MODEL_ID="au.anthropic.claude-haiku-4-5-20251001-v1:0",
    )
    assert cfg.aws_region == "ap-southeast-2"


@pytest.mark.parametrize(
    "model_id",
    [
        "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
    ],
)
def test_us_eu_model_prefixes_rejected(model_id: str) -> None:
    with pytest.raises(ValidationError, match="forbidden cross-region prefix"):
        Settings(_env_file=None, CLAUDE_FAST_MODEL_ID=model_id)  # type: ignore[call-arg]


def _make_client(response: dict[str, Any]) -> tuple[BedrockGuardrailClient, MagicMock]:
    boto = MagicMock()
    boto.apply_guardrail.return_value = response
    client = BedrockGuardrailClient(
        region_name="ap-southeast-2",
        guardrail_id="czkd5q80xx8j",
        guardrail_version="1",
        boto_client=boto,
    )
    return client, boto


@pytest.mark.asyncio
async def test_g2_pass_when_action_none() -> None:
    client, _ = _make_client(
        {
            "action": "NONE",
            "assessments": [
                {
                    "contextualGroundingPolicy": {
                        "filters": [{"type": "GROUNDING", "score": 0.92, "action": "NONE"}]
                    }
                }
            ],
        }
    )
    verdicts = await client.check_role_claims(
        [
            RoleGuardItem(
                item_id="i1",
                original_text="Wrote unit tests for the payment service in Python.",
                suggested_text="Wrote Python unit tests for the payment service.",
                evidence_quotes=[],
            )
        ]
    )
    assert len(verdicts) == 1
    assert verdicts[0].passed is True
    assert verdicts[0].probability == pytest.approx(0.92)


@pytest.mark.asyncio
async def test_g2_fail_when_guardrail_intervened() -> None:
    client, _ = _make_client(
        {
            "action": "GUARDRAIL_INTERVENED",
            "assessments": [
                {
                    "contextualGroundingPolicy": {
                        "filters": [{"type": "GROUNDING", "score": 0.1, "action": "BLOCKED"}]
                    }
                }
            ],
        }
    )
    verdicts = await client.check_role_claims(
        [
            RoleGuardItem(
                item_id="i2",
                original_text="Assisted with unit tests.",
                suggested_text="Architected and led the entire platform migration.",
                evidence_quotes=[],
            )
        ]
    )
    assert len(verdicts) == 1
    assert verdicts[0].passed is False
    assert verdicts[0].probability == pytest.approx(0.1)


@pytest.mark.asyncio
async def test_g2_missing_guardrail_id_raises() -> None:
    client = BedrockGuardrailClient(
        region_name="ap-southeast-2",
        guardrail_id="",
        boto_client=MagicMock(),
    )
    with pytest.raises(ExternalServiceError, match="BEDROCK_GUARDRAIL_ID"):
        await client.check_role_claims(
            [
                RoleGuardItem(
                    item_id="i3",
                    original_text="a",
                    suggested_text="b",
                    evidence_quotes=[],
                )
            ]
        )
