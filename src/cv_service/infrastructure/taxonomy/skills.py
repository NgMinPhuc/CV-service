"""Skill taxonomy matching (208 skills + aliases), JD skill weighting, and level inference."""

from __future__ import annotations

import re
import unicodedata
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
    "langchain": ["langchainjs", "langchain.js", "langchain-js"],
}

# Over-generic one-word aliases in taxonomy/skills.yaml that match ordinary prose
# or unrelated tools (e.g. "Apache Airflow" -> apache-httpd, "failure patterns" -> design-patterns).
_IGNORED_ALIASES: dict[str, frozenset[str]] = {
    "apache-httpd": frozenset({"apache"}),
    "authentication": frozenset({"auth", "authenticate", "login", "logon"}),
    "azure": frozenset({"az"}),
    "design-patterns": frozenset({"pattern", "patterns"}),
    "elasticsearch": frozenset({"elastic"}),
    "entity-framework": frozenset({"ef"}),
    "html": frozenset({"span", "div", "divs"}),
    "http-rest": frozenset({"rest"}),
    "oop": frozenset({"oo", "oops"}),
    "openai-api": frozenset({"chatgpt"}),
}


@dataclass(frozen=True)
class _ProseRejectRule:
    term: str
    before: re.Pattern[str] | None = None
    after: re.Pattern[str] | None = None
    lowercase_only: bool = False
    lowercase_after: re.Pattern[str] | None = None
    reject_lowercase_non_list: bool = False


# Reject clear ordinary-English prose uses of skill names while matching by default.
_PROSE_REJECT_RULES: dict[str, _ProseRejectRule] = {
    "go": _ProseRejectRule(
        term="go",
        before=re.compile(r"(?i)\b(?:to|will|can|you|we|as\s+you|let['’]s|on\s+the|good\s+to)\s+$"),
        after=re.compile(
            r"(?i)^\s+(?:above|ahead|beyond|back|deep|deeper|further|live|through|"
            r"the\s+extra|wrong|for\s+it)\b"
        ),
        lowercase_after=re.compile(r"(?i)^\s+to\b"),
    ),
    "react": _ProseRejectRule(
        term="react",
        before=re.compile(r"(?i)\b(?:we|they|you|to|will|can|should|must)\s+$"),
        after=re.compile(r"(?i)^\s+(?:to|quickly|fast|rapidly|immediately)\b"),
        lowercase_only=True,
    ),
    "express": _ProseRejectRule(
        term="express",
        after=re.compile(
            r"(?i)^\s+(?:interest|your(?:self)?|their|our|his|her|my|written|consent|"
            r"opinions?|views?|ideas?|concerns?|gratitude|thanks|feelings?)\b"
        ),
    ),
    "spring": _ProseRejectRule(
        term="spring",
        before=re.compile(r"(?i)\b(?:in\s+the|this|next|last|every|during)\s+$"),
        after=re.compile(
            r"(?i)^\s+(?:20\d{2}|semester|internship|term|quarter|break|cohort|class)\b"
        ),
    ),
    "swift": _ProseRejectRule(
        term="swift",
        after=re.compile(
            r"(?i)^\s+(?:response|action|resolution|delivery|decisions?|execution|"
            r"turnaround|recovery)\b"
        ),
    ),
    "spark": _ProseRejectRule(
        term="spark",
        after=re.compile(
            r"(?i)^\s+(?:joy|curiosity|interest|change|innovation|creativity|"
            r"ideas?|conversations?|discussions?)\b"
        ),
    ),
    "boost": _ProseRejectRule(
        term="boost",
        before=re.compile(r"(?i)\b(?:a|to|will|can)\s+$"),
        after=re.compile(
            r"(?i)^\s+(?:productivity|performance|efficiency|growth|revenue|"
            r"engagement|morale|your|our|the)\b"
        ),
    ),
    "backbone": _ProseRejectRule(
        term="backbone",
        before=re.compile(r"(?i)\b(?:the|a|our|as\s+the)\s+$"),
        after=re.compile(r"(?i)^\s+of\b"),
    ),
    "beam": _ProseRejectRule(
        term="beam",
        reject_lowercase_non_list=True,
    ),
    "r-lang": _ProseRejectRule(
        term="r",
        after=re.compile(
            r"^(?:\s*&\s*[Dd]\b|"
            r"\.?\s+(?!(?:Programming|Language|Studio|Shiny|Markdown|Packages?|Scripts?|"
            r"Core|Data|Statistics|Analytics|SQL|Python)\b)[A-Z][a-z]{2,}\b)"
        ),
    ),
}

_LIST_ADJACENT_BEFORE_RE = re.compile(r"[,/;|(][ \t]*$")
_LIST_ADJACENT_AFTER_RE = re.compile(r"^[ \t]*[,/;|)]")

_NICE_TO_HAVE_HEADING_RE = re.compile(
    r"(?i)^(?:nice\s+to\s+haves?|preferred(?:\s+(?:qualifications?|skills?|experience))?|"
    r"bonus(?:\s+(?:skills?|points?))?|optional|good\s+to\s+have|plus|"
    r"(?:while\s+)?not\s+required|added\s+plus|"
    r"ưu\s+tiên|điểm\s+cộng)\b"
)
_ABOUT_COMPANY_HEADING_RE = re.compile(
    r"(?i)^(?:about\s+(?:us|the\s+company|our\s+company|the\s+team)|who\s+we\s+are|"
    r"our\s+mission|company\s+overview|giới\s+thiệu(?:\s+(?:chung|công\s+ty))?)\b"
)
_REQUIRED_HEADING_RE = re.compile(
    r"(?i)^(?:(?:(?:minimum|basic|key|core|essential)\s+)?(?:requirements?|qualifications?)|"
    r"required(?:\s+(?:qualifications?|skills?|experience|skills?\s+and\s+experience))?|"
    r"must\s+have|"
    r"(?:(?:key|core|job|role)\s+)?responsibilities|"
    r"what\s+you(?:'ll|\s+will)\s+(?:do|be\s+doing|own|build|bring)|"
    r"you\s+will|"
    r"ideally\s+you(?:'d|\s+would)\s+have|"
    r"what\s+you\s+(?:need|bring)|"
    r"what\s+we(?:'re|\s+are)\s+looking\s+for|"
    r"who\s+you\s+are|"
    r"you\s+(?:might|may)\s+be\s+a\s+(?:good\s+)?fit\s+if|"
    r"we(?:'d|\s+would)\s+love\s+to\s+hear\s+from\s+you\s+if|"
    r"about\s+the\s+role|"
    r"yêu\s+cầu(?:\s+(?:công\s+việc|ứng\s+viên|chuyên\s+môn))?|"
    r"mô\s+tả\s+công\s+việc|nhiệm\s+vụ|trách\s+nhiệm)\b"
)
_INLINE_OPTIONAL_RE = re.compile(
    r"(?i)\b(?:nice\s+to\s+have|preferred|bonus|a\s+plus|optional|familiarity\s+with|"
    r"exposure\s+to|ưu\s+tiên)\b"
)
_EXPLICIT_NOT_REQUIRED_RE = re.compile(
    r"(?i)\b(?:not\s+(?:required|needed|necessary|mandatory)|"
    r"no\s+(?:prior\s+|direct\s+)?(?:experience|expertise|background|knowledge)\s+"
    r"(?:is\s+)?(?:required|needed|necessary)|"
    r"không\s+(?:yêu\s+cầu|bắt\s+buộc|cần))\b"
)
_INTRO_SECTION_WEIGHT = 0.3
_NOT_REQUIRED_WEIGHT = 0.2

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


def _normalize_heading(line: str) -> str:
    """Normalize markdown decorations and curly apostrophes for heading matching."""
    cleaned = line.strip().lstrip("#").strip().strip("*_").strip()
    return cleaned.replace("\u2019", "'").replace("\u2018", "'")


def _build_term_pattern(term: str) -> re.Pattern[str]:
    """Build a Unicode boundary-aware regex handling C++, C#, Node.js, .NET, CI/CD."""
    escaped = re.escape(term)
    # Left boundary: not preceded by any Unicode word char, combining mark, or word-glued hyphen
    # (so "acme-bootstrap" does not match "bootstrap", while "Python-based" still matches "Python").
    left = r"(?<![\w\u0300-\u036f])(?<![\w\u0300-\u036f]-)"
    # Right boundary: exclude Unicode word char, combining mark, or +/# (so 'c' != 'c++'/'c#')
    right = r"(?![\w\u0300-\u036f+#])"
    # For very short tokens (e.g. "go", "c", "r"), also exclude hyphenated/dotted names
    # (allow "/" so "python/go" matches, and allow sentence-ending "." when not followed by \w).
    if len(term) <= 2 and term.isalnum():
        left = r"(?<![\w\u0300-\u036f\-.])"
        right = r"(?![\w\u0300-\u036f+#\-])(?!\.\w)"
    return re.compile(f"{left}{escaped}{right}", re.IGNORECASE)


def _is_prose_false_positive(skill_id: str, text: str, match: re.Match[str]) -> bool:
    """Return True when a match is a clear ordinary-English prose use of a skill name."""
    rule = _PROSE_REJECT_RULES.get(skill_id)
    if rule is None:
        return False
    token = match.group(0)
    if token.lower() != rule.term:
        return False

    before = text[: match.start()]
    after = text[match.end() :]
    if _LIST_ADJACENT_BEFORE_RE.search(before) or _LIST_ADJACENT_AFTER_RE.match(after):
        return False
    if rule.reject_lowercase_non_list and token.islower():
        return not bool(re.search(r"(?i)\bapache\s+$", before))
    if rule.lowercase_only and not token.islower():
        return False
    if rule.before is not None and rule.before.search(before):
        return True
    if rule.after is not None and rule.after.match(after):
        return True
    return bool(
        token.islower() and rule.lowercase_after is not None and rule.lowercase_after.match(after)
    )


class SkillTaxonomy:
    """In-memory taxonomy loaded from skills.yaml with compiled matchers."""

    def __init__(self, entries: list[SkillEntry]) -> None:
        self._entries = {e.skill_id: e for e in entries}
        self._compiled: list[tuple[str, re.Pattern[str]]] = []
        for entry in entries:
            ignored = _IGNORED_ALIASES.get(entry.skill_id, frozenset())
            terms: set[str] = {entry.skill_id, entry.name}
            terms.update(a for a in entry.aliases if a.strip().lower() not in ignored)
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
            combined = re.compile("|".join(p.pattern for p in patterns), re.IGNORECASE)
            self._compiled.append((entry.skill_id, combined))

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

    def _valid_matches(
        self,
        skill_id: str,
        pattern: re.Pattern[str],
        normalized_text: str,
    ) -> list[re.Match[str]]:
        if skill_id not in _PROSE_REJECT_RULES:
            return list(pattern.finditer(normalized_text))
        return [
            m
            for m in pattern.finditer(normalized_text)
            if not _is_prose_false_positive(skill_id, normalized_text, m)
        ]

    def extract_skill_ids(self, text: str) -> list[str]:
        """Extract sorted, deduplicated canonical skill IDs mentioned in text."""
        if not text:
            return []
        normalized = unicodedata.normalize("NFC", text)
        found: list[str] = []
        for skill_id, pattern in self._compiled:
            if skill_id not in _PROSE_REJECT_RULES:
                if pattern.search(normalized):
                    found.append(skill_id)
            elif any(
                not _is_prose_false_positive(skill_id, normalized, m)
                for m in pattern.finditer(normalized)
            ):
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
        """Extract JD skills with section-aware weights (required=1.0, optional=0.5, intro=0.3)."""
        weights: dict[str, float] = {}
        title_skills = set(self.extract_skill_ids(title))

        # Title mentions are always required (weight=1.0)
        for skill_id in title_skills:
            weights[skill_id] = 1.0

        lines = raw_text.splitlines()
        has_required_heading = any(
            _REQUIRED_HEADING_RE.match(_normalize_heading(line)) for line in lines if line.strip()
        )
        in_intro_section = has_required_heading
        in_optional_section = False
        explicitly_not_required: set[str] = set()
        # Track inline acronyms introduced in the JD, e.g. "machine learning (ML)".
        inline_acronyms: dict[str, str] = {}

        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            for m in re.finditer(r"\(([A-Z]{2,6})\)", line):
                prefix = line[max(0, m.start() - 40) : m.start()]
                prefix_skills = self.extract_skill_ids(prefix)
                if len(prefix_skills) == 1:
                    inline_acronyms[m.group(1)] = prefix_skills[0]

            heading = _normalize_heading(line)
            if _ABOUT_COMPANY_HEADING_RE.match(heading):
                in_intro_section = True
                in_optional_section = False
            elif _NICE_TO_HAVE_HEADING_RE.match(heading):
                in_intro_section = False
                in_optional_section = True
            elif _REQUIRED_HEADING_RE.match(heading):
                in_intro_section = False
                in_optional_section = False

            # Detect clauses that explicitly state a skill is not required.
            for clause in re.split(r"[.;!?,]+|\b(?:but|nhưng)\b", line):
                if _EXPLICIT_NOT_REQUIRED_RE.search(clause):
                    explicitly_not_required.update(self.extract_skill_ids(clause))
                    for acr, mapped_sid in inline_acronyms.items():
                        if re.search(rf"\b{re.escape(acr)}\b", clause):
                            explicitly_not_required.add(mapped_sid)

            if in_intro_section:
                line_weight = _INTRO_SECTION_WEIGHT
            elif in_optional_section or _INLINE_OPTIONAL_RE.search(line):
                line_weight = 0.5
            else:
                line_weight = 1.0

            for skill_id in self.extract_skill_ids(line):
                existing = weights.get(skill_id, 0.0)
                weights[skill_id] = max(existing, line_weight)

        # Skills explicitly marked as not required weigh least, even if mentioned elsewhere
        # (unless the skill is in the job title itself).
        for skill_id in explicitly_not_required:
            if skill_id in weights and skill_id not in title_skills:
                weights[skill_id] = min(weights[skill_id], _NOT_REQUIRED_WEIGHT)

        combined_text = unicodedata.normalize("NFC", f"{title}\n{raw_text}")
        counts: dict[str, int] = {}
        first_positions: dict[str, int] = {}
        for skill_id, pattern in self._compiled:
            if skill_id not in weights:
                continue
            matches = self._valid_matches(skill_id, pattern, combined_text)
            counts[skill_id] = len(matches)
            first_positions[skill_id] = matches[0].start() if matches else len(combined_text)

        return [
            JdSkill(skill_id=skill_id, required_level=target_level, weight=weight)
            for skill_id, weight in sorted(
                weights.items(),
                key=lambda kv: (
                    -kv[1],
                    kv[0] not in title_skills,
                    -counts.get(kv[0], 0),
                    first_positions.get(kv[0], len(combined_text)),
                ),
            )
        ]
