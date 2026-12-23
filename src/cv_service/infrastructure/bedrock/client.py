"""AWS Bedrock Converse adapter for L4 Claude CV rewrite suggestions."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import boto3

from cv_service.domain.errors import (
    CostCapExceededError,
    ExternalServiceError,
    PaidExternalServiceError,
)
from cv_service.domain.models import (
    CvPassageType,
    LLMRewriteResult,
    RewriteCandidateRequest,
    RewriteDraft,
    SuggestionKind,
)

logger = logging.getLogger(__name__)

# The G2 grounding guard withholds any rewrite that says more than its source, so the prompt
# asks for wording changes only.
_SYSTEM_PROMPT = (
    "You are a careful technical CV editor. Improve only the wording of each CV passage, using "
    "only facts stated in its original_text and evidence_quotes. "
    "RULES: "
    "1) Write suggested_text in the exact same language as original_text, regardless of the job "
    "description's language (if original_text is in Vietnamese, write suggested_text in "
    "Vietnamese; if in English, write in English). "
    "2) Every claim must be directly supported by the source text and keep the exact meaning: "
    "do not overstate or strengthen claims ('reduce' or 'giảm' must never become 'eliminate'), "
    "and do not add outcomes, benefits, purpose, scale, quality adjectives (scalable, robust, "
    "high-performance), methods or responsibilities that are not written there. "
    "3) Keep whole clauses, qualifiers, caveats (such as 'basic', 'not yet launched', 'in "
    "progress', 'cơ bản', 'chưa', 'đang'), proper names (organisations, products, titles), "
    "quoted titles, numbers, and versions; never drop a fact or alter published titles. "
    "4) Name only technologies, tools and technical concepts that appear in the source text; "
    "never add any skill outside allowed_skill_ids, and never delete a technology from "
    "original_text only because it is not in allowed_skill_ids. "
    "5) Copy numbers, versions, and units exactly; add none and drop none. "
    "6) Keep the stated level of involvement: 'involved in' or 'helped the team migrate' may "
    "become 'assisted in migrating', never 'migrated', 'developed', 'led' or 'drove'; "
    "similarly keep Vietnamese qualifiers like 'tham gia', 'hỗ trợ', 'phụ'. "
    "7) Use strong plain verbs, fix grammar, remove filler, keep all facts. "
    "8) Write rationale in English for the end user in plain language and never mention internal "
    "field names (such as allowed_skill_ids, skill_id, evidence_quotes, original_text, "
    "suggested_text). "
    "9) Return one rewrite per item, with its skill_id and kind unchanged, via the "
    "emit_cv_rewrites tool."
)

_TOOL_SPEC: dict[str, Any] = {
    "toolSpec": {
        "name": "emit_cv_rewrites",
        "description": "Return grounded CV rewrite suggestions matching the input items.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "rewrites": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "skill_id": {"type": "string"},
                                "kind": {
                                    "type": "string",
                                    "enum": ["REWRITE", "ADD_FROM_EVIDENCE"],
                                },
                                "section": {
                                    "type": "string",
                                    "enum": [
                                        "PROJECT",
                                        "EXPERIENCE",
                                        "SUMMARY",
                                        "EDUCATION",
                                        "OTHER",
                                    ],
                                },
                                "original_text": {"type": "string"},
                                "suggested_text": {"type": "string"},
                                "rationale": {"type": "string"},
                                "evidence_quotes": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                            "required": [
                                "skill_id",
                                "kind",
                                "section",
                                "original_text",
                                "suggested_text",
                                "rationale",
                            ],
                        },
                    }
                },
                "required": ["rewrites"],
            }
        },
    }
}


class BedrockLLMClient:
    """Calls AWS Bedrock Converse API once per SuggestImprovements request (L4)."""

    def __init__(
        self,
        *,
        region_name: str,
        model_id: str,
        max_cost_usd: float = 0.25,
        input_price_per_1k_usd: float = 0.0001,
        output_price_per_1k_usd: float = 0.0005,
        boto_client: Any | None = None,
    ) -> None:
        self._region_name = region_name
        self._model_id = model_id
        self._max_cost_usd = max_cost_usd
        self._input_price_per_1k_usd = input_price_per_1k_usd
        self._output_price_per_1k_usd = output_price_per_1k_usd
        self._client = boto_client or boto3.client("bedrock-runtime", region_name=region_name)

    async def generate_rewrites(
        self,
        items: list[RewriteCandidateRequest],
        *,
        target_level: str,
        allowed_skill_ids: list[str],
    ) -> LLMRewriteResult:
        if not items:
            return LLMRewriteResult(drafts=[])

        payload = {
            "target_level": target_level,
            "allowed_skill_ids": sorted(set(allowed_skill_ids)),
            "items": [
                {
                    "skill_id": it.skill_id,
                    "kind": it.kind.value,
                    "section": it.section.value,
                    "passage_id": it.passage_id,
                    "original_text": it.original_text,
                    "evidence_quotes": it.evidence_quotes,
                    "also_skill_ids": it.also_skill_ids,
                }
                for it in items
            ],
        }
        prompt_text = json.dumps(payload, ensure_ascii=False)

        # Pre-flight rough token/cost cap check (~4 chars/token)
        estimated_in_tokens = max(1, len(prompt_text) // 4)
        estimated_min_cost = (estimated_in_tokens / 1000.0) * self._input_price_per_1k_usd
        if estimated_min_cost > self._max_cost_usd:
            raise CostCapExceededError(
                f"Estimated L4 cost ${estimated_min_cost:.4f} exceeds cap ${self._max_cost_usd:.4f}"
            )

        def _invoke() -> dict[str, Any]:
            return dict(
                self._client.converse(
                    modelId=self._model_id,
                    system=[{"text": _SYSTEM_PROMPT}],
                    messages=[{"role": "user", "content": [{"text": prompt_text}]}],
                    toolConfig={
                        "tools": [_TOOL_SPEC],
                        "toolChoice": {"tool": {"name": "emit_cv_rewrites"}},
                    },
                    # Claude Haiku 5.5 rejects non-default sampling params, so no temperature.
                    inferenceConfig={"maxTokens": 4096},
                    # Forced tool use needs thinking off; Haiku 5.5 enables it by default
                    # and allows disabling it at the default (medium) effort.
                    additionalModelRequestFields={"thinking": {"type": "disabled"}},
                )
            )

        try:
            response = await asyncio.to_thread(_invoke)
        except Exception as exc:
            logger.error("bedrock_l4_call_failed", extra={"item_count": len(items)})
            raise ExternalServiceError("Bedrock L4 rewrite call failed") from exc

        usage = response.get("usage", {})
        input_tokens = int(usage.get("inputTokens", 0))
        output_tokens = int(usage.get("outputTokens", 0))
        cost_usd = (input_tokens / 1000.0) * self._input_price_per_1k_usd + (
            output_tokens / 1000.0
        ) * self._output_price_per_1k_usd
        logger.info(
            "bedrock_l4_call_completed",
            extra={
                "region": self._region_name,
                "model_id": self._model_id,
                "item_count": len(items),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "estimated_cost_usd": round(cost_usd, 6),
            },
        )
        if cost_usd > self._max_cost_usd:
            # The money is already spent: keep the result and surface the overrun in logs only.
            logger.warning(
                "bedrock_l4_cost_cap_exceeded_after_call",
                extra={
                    "estimated_cost_usd": round(cost_usd, 6),
                    "max_cost_usd": self._max_cost_usd,
                },
            )

        try:
            drafts = _parse_converse_response(response)
        except Exception as exc:
            # The call was billed: carry its cost so the caller still records it.
            logger.error("bedrock_l4_response_unparseable")
            raise PaidExternalServiceError(
                "Bedrock L4 response could not be parsed",
                cost_usd=cost_usd,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ) from exc
        return LLMRewriteResult(
            drafts=drafts,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=cost_usd,
        )


def _parse_converse_response(response: dict[str, Any]) -> list[RewriteDraft]:
    content_blocks = response.get("output", {}).get("message", {}).get("content", [])
    raw_rewrites: list[dict[str, Any]] = []
    for block in content_blocks:
        tool_use = block.get("toolUse")
        if tool_use and tool_use.get("name") == "emit_cv_rewrites":
            raw_rewrites = list(tool_use.get("input", {}).get("rewrites", []))
            break

    drafts: list[RewriteDraft] = []
    for item in raw_rewrites:
        kind_str = str(item.get("kind", "REWRITE")).upper()
        section_str = str(item.get("section", "EXPERIENCE")).upper()
        kind = (
            SuggestionKind[kind_str]
            if kind_str in SuggestionKind.__members__
            else SuggestionKind.REWRITE
        )
        section = (
            CvPassageType[section_str]
            if section_str in CvPassageType.__members__
            else CvPassageType.EXPERIENCE
        )
        drafts.append(
            RewriteDraft(
                skill_id=str(item.get("skill_id", "")),
                kind=kind,
                section=section,
                original_text=str(item.get("original_text", "")),
                suggested_text=str(item.get("suggested_text", "")),
                rationale=str(item.get("rationale", "")),
                evidence_quotes=[str(q) for q in item.get("evidence_quotes", [])],
            )
        )
    return drafts
