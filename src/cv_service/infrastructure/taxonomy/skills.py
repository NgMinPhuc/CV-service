"""Skill taxonomy matching (208 skills + aliases), JD skill weighting, and level inference."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from cv_service.domain.models import JdSkill, SkillLevel, SkillRef

# Extra common surface aliases that frequently appear in CVs/JDs alongside taxonomy aliases.
_EXTRA_SURFACE_ALIASES: dict[str, list[str]] = {
    "cpp": ["c++", "c/c++"],
    "csharp": ["c#", "c-sharp"],
    "dotnet": [".net", ".net core", "dotnet", "asp.net"],
    "nodejs": ["node.js", "nodejs", "node js"],
    "nextjs": ["next.js", "nextjs"],
    "vuejs": ["vue.js", "vuejs"],
    "nuxtjs": ["nuxt.js", "nuxtjs"],
    "expressjs": ["express.js", "expressjs"],
    "nestjs": ["nest.js", "nestjs"],
    "reactjs": ["react.js", "reactjs"],
    "angularjs": ["angular.js", "angularjs"],
    "cicd": ["ci/cd", "ci-cd"],
    "postgresql": ["postgres", "postgresql"],
    "kubernetes": ["k8s", "kubernetes"],
    "javascript": ["javascript", "ecmascript"],
    "typescript": ["typescript"],
    "golang": ["golang"],
}

_NICE_TO_HAVE_HEADING_RE = re.compile(
    r"(?i)^(?:nice\s+to\s+have|preferred(?:\s+qualifications?|\s+skills?)?|"
    r"bonus(?:\s+skills?|\s+points?)?|optional|good\s+to\s+have|plus)\s*:?"
)
_REQUIRED_HEADING_RE = re.compile(
    r"(?i)^(?:requirements?|required(?:\s+qualifications?|\s+skills?)?|must\s+have|"
    r"qualifications?|responsibilities|what\s+you(?:'ll|\s+will)\s+do|about\s+the\s+role)\s*:?"
)
_INLINE_OPTIONAL_RE = re.compile(
    r"(?i)\b(?:nice\s+to\s+have|preferred|bonus|a\s+plus|optional|familiarity\s+with)\b"
)

_YEARS_EXP_RE = re.compile(
    r"(?i)\b(\d{1,2})\s*(?:\+|plus|\s*-\s*(\d{1,2})|\s+to\s+(\d{1,2}))?\s*"
    r"(?:years?|yrs?)\s+(?:of\s+)?(?:[\w/]+\s+){0,3}?(?:experience|exp)\b"
)
_SENIOR_KW_RE = re.compile(r"(?i)\b(?:senior|sr\.?|staff|principal|lead|architect)\b")
_MID_KW_RE = re.compile(r"(?i)\b(?:mid[\s-]?level|middle|intermediate)\b")
_JUNIOR_KW_RE = re.compile(r"(?i)\b(?:junior|jr\.?|entry[\s-]?level|intern|graduate|fresher)\b")


@dataclass(frozen=True)
class SkillEntry:
    skill_id: str
    name: str
    category: str
    aliases: tuple[str, ...]


def _build_term_pattern(term: str) -> re.Pattern[str]:
    """Build a case-insensitive boundary-aware regex handling C++, C#, Node.js, .NET, CI/CD."""
    escaped = re.escape(term)
    # Left boundary: not preceded by alphanumeric or underscore (or dot if term starts with alpha)
    left = r"(?<![A-Za-z0-9_])"
    # Right boundary: exclude alphanumeric, underscore, or +/# so 'c' won't match 'c++'/'c#'
    right = r"(?![A-Za-z0-9_+#])"
    # For very short alphanumeric tokens (e.g. "go", "c", "r"), also exclude hyphenated words
    if len(term) <= 2 and term.isalnum():
        left = r"(?<![A-Za-z0-9_\-./])"
        right = r"(?![A-Za-z0-9_+#\-./])"
    return re.compile(f"{left}{escaped}{right}", re.IGNORECASE)


class SkillTaxonomy:
    """In-memory taxonomy loaded from skills.yaml with compiled matchers."""

    def __init__(self, entries: list[SkillEntry]) -> None:
        self._entries = {e.skill_id: e for e in entries}
        self._compiled: list[tuple[str, list[re.Pattern[str]]]] = []
        for entry in entries:
            terms: set[str] = {entry.skill_id, entry.name}
            terms.update(entry.aliases)
            for extra in _EXTRA_SURFACE_ALIASES.get(entry.skill_id, []):
                terms.add(extra)
            # Add space-separated variants for hyphenated aliases ("spring-boot" -> "spring boot")
            expanded: set[str] = set()
            for t in terms:
                cleaned = t.strip()
                if not cleaned:
                    continue
                expanded.add(cleaned)
                if "-" in cleaned and len(cleaned) >= 4:
                    expanded.add(cleaned.replace("-", " "))
            patterns = [_build_term_pattern(t) for t in sorted(expanded, key=len, reverse=True)]
            self._compiled.append((entry.skill_id, patterns))

    @classmethod
    def from_yaml(cls, path: Path) -> SkillTaxonomy:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        entries: list[SkillEntry] = []
        for item in raw.get("skills", []):
            entries.append(
                SkillEntry(
                    skill_id=str(item["id"]),
                    name=str(item["name"]),
                    category=str(item.get("category", "")),
                    aliases=tuple(str(a) for a in item.get("aliases", []) if a),
                )
            )
        return cls(entries)

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, skill_id: str) -> SkillEntry | None:
        return self._entries.get(skill_id)

    def to_skill_ref(self, skill_id: str) -> SkillRef:
        entry = self._entries.get(skill_id)
        return SkillRef(skill_id=skill_id, name=entry.name if entry else skill_id)

    def extract_skill_ids(self, text: str) -> list[str]:
        """Extract sorted, deduplicated canonical skill IDs mentioned in text."""
        if not text:
            return []
        found: list[str] = []
        for skill_id, patterns in self._compiled:
            if any(p.search(text) for p in patterns):
                found.append(skill_id)
        return sorted(set(found))

    def infer_jd_level(
        self,
        *,
        title: str,
        raw_text: str,
        requested_level: SkillLevel,
    ) -> SkillLevel:
        """Infer seniority level from JD years of experience / keywords; request level wins."""
        if requested_level != SkillLevel.UNSPECIFIED:
            return requested_level

        years_candidates: list[int] = []
        for match in _YEARS_EXP_RE.finditer(raw_text):
            low = int(match.group(1))
            high = int(match.group(2) or match.group(3) or low)
            years_candidates.append(max(low, high))

        if years_candidates:
            max_years = max(years_candidates)
            if max_years >= 5:
                return SkillLevel.SENIOR
            if max_years >= 2:
                return SkillLevel.MID
            return SkillLevel.JUNIOR

        combined_title = title.strip()
        if _SENIOR_KW_RE.search(combined_title):
            return SkillLevel.SENIOR
        if _JUNIOR_KW_RE.search(combined_title):
            return SkillLevel.JUNIOR
        if _MID_KW_RE.search(combined_title):
            return SkillLevel.MID

        if _SENIOR_KW_RE.search(raw_text):
            return SkillLevel.SENIOR
        if _JUNIOR_KW_RE.search(raw_text):
            return SkillLevel.JUNIOR
        return SkillLevel.MID

    def extract_jd_skills(
        self,
        *,
        title: str,
        raw_text: str,
        target_level: SkillLevel,
    ) -> list[JdSkill]:
        """Extract JD skills with section-aware weights (required=1.0, nice-to-have=0.5)."""
        weights: dict[str, float] = {}
        in_optional_section = False

        # Title mentions are always required (weight=1.0)
        for skill_id in self.extract_skill_ids(title):
            weights[skill_id] = 1.0

        for raw_line in raw_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if _NICE_TO_HAVE_HEADING_RE.match(line):
                in_optional_section = True
            elif _REQUIRED_HEADING_RE.match(line):
                in_optional_section = False

            line_weight = 0.5 if (in_optional_section or _INLINE_OPTIONAL_RE.search(line)) else 1.0
            for skill_id in self.extract_skill_ids(line):
                existing = weights.get(skill_id, 0.0)
                weights[skill_id] = max(existing, line_weight)

        return [
            JdSkill(skill_id=skill_id, required_level=target_level, weight=weight)
            for skill_id, weight in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
