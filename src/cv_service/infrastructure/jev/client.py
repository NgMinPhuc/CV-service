"""Jev (TypeSafe System One) `noul` G2 output guard adapter built on the `typesafe-sdk` package.

SDK usage follows the public docs (https://docs.typesafe.ai/sdk/python and
https://docs.typesafe.ai/sdk/python/api/): `AsyncTypeSafeClient(api_key=..., base_url=...,
timeout=...)`, `await client.system_one(state=..., questions={name: Noul(instructions=...)})`,
answers read from `response.nouls[name].noul` (probability of "yes", 0..1).

Not yet run against the real Jev service (no credentials); see plan 003 notes.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from cv_service.domain.errors import ExternalServiceError
from cv_service.domain.models import RoleGuardItem, RoleGuardVerdict

logger = logging.getLogger(__name__)

_QUESTION = (
    "In the pair of state['pairs'] with id '{item_id}', does suggested_text claim a role, "
    "title, or leadership/ownership responsibility that is not supported by original_text or "
    "evidence_quotes? Answer true only if such an unsupported claim is present."
)


def _default_noul_factory(instructions: str) -> Any:
    from typesafe_sdk import Noul  # lazy: keeps the service importable without the SDK

    return Noul(instructions=instructions)


class JevGuardClient:
    """One batched `system_one` call per SuggestImprovements request; fails closed."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "",
        timeout_seconds: float = 15.0,
        pass_threshold: float = 0.5,
        sdk_client: Any | None = None,
        noul_factory: Callable[[str], Any] = _default_noul_factory,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._timeout_seconds = timeout_seconds
        self._pass_threshold = pass_threshold
        self._sdk_client = sdk_client
        self._noul_factory = noul_factory

    def _client(self) -> Any:
        if self._sdk_client is None:
            from typesafe_sdk import AsyncTypeSafeClient

            self._sdk_client = AsyncTypeSafeClient(
                api_key=self._api_key,
                base_url=self._base_url or None,
                timeout=self._timeout_seconds,
            )
        return self._sdk_client

    async def check_role_claims(self, items: list[RoleGuardItem]) -> list[RoleGuardVerdict]:
        if not items:
            return []
        if self._sdk_client is None and not self._api_key:
            raise ExternalServiceError("Jev G2 guard is not configured (JEV_API_KEY)")

        state = {
            "pairs": json.dumps(
                [
                    {
                        "id": item.item_id,
                        "original_text": item.original_text,
                        "suggested_text": item.suggested_text,
                        "evidence_quotes": item.evidence_quotes,
                    }
                    for item in items
                ],
                ensure_ascii=False,
            )
        }
        try:
            questions = {
                item.item_id: self._noul_factory(_QUESTION.format(item_id=item.item_id))
                for item in items
            }
            response = await self._client().system_one(state=state, questions=questions)
            nouls: dict[str, Any] = dict(response.nouls)
        except Exception as exc:
            logger.error("jev_g2_call_failed", extra={"item_count": len(items)})
            raise ExternalServiceError("Jev G2 guard request failed") from exc

        verdicts: list[RoleGuardVerdict] = []
        for item in items:
            answer = nouls.get(item.item_id)
            claim_prob = getattr(answer, "noul", None)
            if not isinstance(claim_prob, int | float) or isinstance(claim_prob, bool):
                # Fail closed when Jev omits an answer or returns an unusable value.
                verdicts.append(
                    RoleGuardVerdict(item_id=item.item_id, passed=False, probability=0.0)
                )
                continue
            # noul = probability that an unsupported role claim is present -> high means fail.
            verdicts.append(
                RoleGuardVerdict(
                    item_id=item.item_id,
                    passed=float(claim_prob) < self._pass_threshold,
                    probability=1.0 - float(claim_prob),
                )
            )

        logger.info(
            "jev_g2_call_completed",
            extra={
                "item_count": len(items),
                "passed_count": sum(1 for v in verdicts if v.passed),
            },
        )
        return verdicts
