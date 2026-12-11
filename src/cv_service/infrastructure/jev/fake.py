"""Deterministic fake G2 guard client for development and tests."""

from __future__ import annotations

import re

from cv_service.domain.models import RoleGuardItem, RoleGuardVerdict

_EXAGGERATED_ROLE_RE = re.compile(
    r"(?i)\b(?:led|managed|directed|owned\s+the\s+migration|drove\s+the\s+design|"
    r"spearheaded|architected|vp\s+of|cto|principal\s+architect|head\s+of)\b"
)


class FakeGuardClient:
    """Flags suggestions that introduce leadership/ownership claims absent from original text."""

    def __init__(self) -> None:
        self.call_count = 0
        self.last_items: list[RoleGuardItem] = []

    async def check_role_claims(self, items: list[RoleGuardItem]) -> list[RoleGuardVerdict]:
        self.call_count += 1
        self.last_items = list(items)
        verdicts: list[RoleGuardVerdict] = []
        for item in items:
            baseline = f"{item.original_text} {' '.join(item.evidence_quotes)}"
            baseline_claims = {m.group(0).lower() for m in _EXAGGERATED_ROLE_RE.finditer(baseline)}
            suggested_claims = {
                m.group(0).lower() for m in _EXAGGERATED_ROLE_RE.finditer(item.suggested_text)
            }
            unauthorized = suggested_claims - baseline_claims
            verdicts.append(
                RoleGuardVerdict(
                    item_id=item.item_id,
                    passed=len(unauthorized) == 0,
                    probability=1.0 if not unauthorized else 0.1,
                )
            )
        return verdicts
