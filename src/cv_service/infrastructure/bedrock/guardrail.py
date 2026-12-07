"""AWS Bedrock Guardrails (`ApplyGuardrail`) adapter for G2 CV output guard.

Replaces Jev behind the existing `GuardClient` port (ADR-0006, Plan 042).
Uses contextual grounding to verify that suggested CV rewrites do not inflate
roles, titles, or responsibilities beyond original_text + evidence_quotes.
Never logs CV text or PII.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import boto3

from cv_service.domain.errors import ExternalServiceError
from cv_service.domain.models import RoleGuardItem, RoleGuardVerdict

logger = logging.getLogger(__name__)

_GROUNDING_QUERY = (
    "Verify that the suggested CV bullet is strictly grounded in the original CV text "
    "and verified interview evidence without inflating role, title, or ownership claims."
)


class BedrockGuardrailClient:
    """G2 output guard using AWS Bedrock ApplyGuardrail contextual grounding; fails closed."""

    def __init__(
        self,
        *,
        region_name: str = "ap-northeast-1",
        guardrail_id: str,
        guardrail_version: str = "1",
        boto_client: Any | None = None,
    ) -> None:
        self._region_name = region_name
        self._guardrail_id = guardrail_id
        self._guardrail_version = guardrail_version
        self._client = boto_client or boto3.client("bedrock-runtime", region_name=region_name)

    async def check_role_claims(self, items: list[RoleGuardItem]) -> list[RoleGuardVerdict]:
        if not items:
            return []
        if not self._guardrail_id:
            raise ExternalServiceError(
                "Bedrock G2 guardrail is not configured (BEDROCK_GUARDRAIL_ID)"
            )

        verdicts: list[RoleGuardVerdict] = []
        for item in items:
            verdict = await self._check_single(item)
            verdicts.append(verdict)

        logger.info(
            "bedrock_g2_guardrail_completed",
            extra={
                "region": self._region_name,
                "guardrail_id": self._guardrail_id,
                "item_count": len(items),
                "passed_count": sum(1 for v in verdicts if v.passed),
            },
        )
        return verdicts

    async def _check_single(self, item: RoleGuardItem) -> RoleGuardVerdict:
        source_parts = [item.original_text]
        if item.evidence_quotes:
            source_parts.extend(item.evidence_quotes)
        grounding_source = "\n".join(part for part in source_parts if part)

        content = [
            {"text": {"text": grounding_source, "qualifiers": ["grounding_source"]}},
            {"text": {"text": _GROUNDING_QUERY, "qualifiers": ["query"]}},
            {"text": {"text": item.suggested_text}},
        ]

        def _invoke() -> dict[str, Any]:
            return dict(
                self._client.apply_guardrail(
                    guardrailIdentifier=self._guardrail_id,
                    guardrailVersion=self._guardrail_version,
                    source="OUTPUT",
                    content=content,
                )
            )

        try:
            response = await asyncio.to_thread(_invoke)
        except Exception as exc:
            logger.error(
                "bedrock_g2_guardrail_failed",
                extra={
                    "region": self._region_name,
                    "guardrail_id": self._guardrail_id,
                    "error_type": type(exc).__name__,
                },
            )
            raise ExternalServiceError("Bedrock G2 guardrail request failed") from exc

        action = str(response.get("action", "")).upper()
        grounding_score = _extract_grounding_score(response)
        if action == "NONE":
            return RoleGuardVerdict(
                item_id=item.item_id,
                passed=True,
                probability=grounding_score if grounding_score is not None else 1.0,
            )
        # GUARDRAIL_INTERVENED or unrecognized action -> fail closed
        return RoleGuardVerdict(
            item_id=item.item_id,
            passed=False,
            probability=grounding_score if grounding_score is not None else 0.0,
        )


def _extract_grounding_score(response: dict[str, Any]) -> float | None:
    for assessment in response.get("assessments", []):
        cg = assessment.get("contextualGroundingPolicy", {})
        for flt in cg.get("filters", []):
            if flt.get("type") == "GROUNDING":
                score = flt.get("score")
                if isinstance(score, int | float) and not isinstance(score, bool):
                    return float(score)
    return None
