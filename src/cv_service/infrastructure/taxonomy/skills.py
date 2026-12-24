"""Skill taxonomy matching (225 skills + aliases), JD skill weighting, and level inference."""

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


# Skills whose short/common surface forms are ambiguous in ordinary prose and require
# technical company (another taxonomy skill or a nearby technical keyword) to match.
_AMBIGUOUS_SURFACE_TERMS: dict[str, frozenset[str]] = {
    "r-lang": frozenset({"r"}),
    "go": frozenset({"go"}),
    "spring": frozenset({"spring"}),
    "spark": frozenset({"spark"}),
    "ruby-on-rails": frozenset({"rails"}),
    "maven": frozenset({"maven"}),
    "express": frozenset({"express"}),
    "networking": frozenset({"networking"}),
    "swift": frozenset({"swift"}),
    "react": frozenset({"react"}),
    "boost": frozenset({"boost"}),
    "backbone": frozenset({"backbone"}),
    "beam": frozenset({"beam"}),
    "ray": frozenset({"ray"}),
    "c": frozenset({"c"}),
    "helm": frozenset({"helm"}),
    "llm": frozenset({"rag"}),
}

_COMPETENCE_BEFORE_RE = re.compile(
    r"(?i)\b(?:experience\s+(?:with|in)|years?\s+of(?:\s+[\w/]+){0,2}|"
    r"proficient\s+(?:in|with)|skilled\s+(?:in|with)|knowledge\s+of|"
    r"strong(?:\s+[\w/]+)?|familiar(?:ity)?\s+with|hands-on(?:\s+experience)?\s+(?:in|with)|"
    r"exposure\s+to|using|written\s+in|built\s+(?:with|in)|developed\s+(?:with|in)|"
    r"kinh\s+nghiệm(?:\s+sử\s+dụng|\s+với|\s+làm\s+việc\s+với)?|"
    r"biết(?:\s+dùng|\s+sử\s+dụng)?|thành\s+thạo|sử\s+dụng|nắm\s+vững)\s+(?:[\w/+.#-]+\s+){0,2}$"
)
_TIGHT_TECH_ADJACENT_RE = re.compile(
    r"(?i)(?:^|\b)(?:developer|engineer|programming|languages?|framework|library|"
    r"backend|frontend|components?|microservices?|etl|ios|android|dashboard|stack|skills?|"
    r"cloud|vpc|vpcs|compute|storage|infrastructure|private|tcp|udp|dns|vpn|firewall|routing|"
    r"giao\s+diện|lập\s+trình|ngôn\s+ngữ)\b"
)
_VERSION_AFTER_RE = re.compile(r"^\s+[1-9]\d?(?:\.\d+)*\b")
_GENERAL_CATEGORIES: frozenset[str] = frozenset({"fundamentals", "testing", "security"})
_SPACED_SINGLE_LETTER_BEFORE_RE = re.compile(r"(?:^|\s)[^\W\d_]\s+$", re.UNICODE)
_SPACED_SINGLE_LETTER_AFTER_RE = re.compile(r"^\s+[^\W\d_](?:\s|$)", re.UNICODE)
# A middle initial, as in "John C. Smith".
_NAME_BEFORE_RE = re.compile(r"\b[A-Z][a-z]+ $")
_NAME_AFTER_RE = re.compile(r"^\. [A-Z][a-z]+\b")
_SENTENCE_START_SKILL_RE = re.compile(r"(?:^|[\n.!?:•*▪◦–—|(/])\s*$")
_BULLET_STRIP_RE = re.compile(r"^[\s\-*•▪◦–—]+|[\s:;,.]+$")


# Reject clear ordinary-English prose uses of skill names while matching by default.
_PROSE_REJECT_RULES: dict[str, _ProseRejectRule] = {
    "scrum": _ProseRejectRule(
        term="scrum",
        before=re.compile(r"(?i)\brugby\W+(?:\w+\W+){0,3}$"),
        after=re.compile(r"(?i)\W+(?:half\b|(?:\w+\W+){0,3}rugby\b)"),
    ),
    "go": _ProseRejectRule(
        term="go",
        before=re.compile(r"(?i)\b(?:to|will|can|you|we|as\s+you|let['’]s|on\s+the|good\s+to)\s+$"),
        after=re.compile(
            r"(?i)^\s+(?:above|ahead|beyond|back|deep|deeper|further|live|through|"
            r"the\s+extra|wrong|for\s+it|to\s+market)\b"
        ),
        lowercase_after=re.compile(r"(?i)^\s+to\b"),
    ),
    "react": _ProseRejectRule(
        term="react",
        before=re.compile(r"(?i)\b(?:we|they|you|to|will|can|should|must)\s+$"),
        after=re.compile(r"(?i)^\s+(?:quickly|fast|rapidly|immediately)\b"),
        lowercase_after=re.compile(r"(?i)^\s+to\b"),
    ),
    "express": _ProseRejectRule(
        term="express",
        after=re.compile(
            r"(?i)^\s+(?:interest|your(?:self)?|their|our|his|her|my|written|consent|"
            r"opinions?|views?|ideas?|concerns?|gratitude|thanks|feelings?|who|what|how)\b"
        ),
    ),
    "spring": _ProseRejectRule(
        term="spring",
        before=re.compile(
            r"(?i)(?:\b(?:in\s+the|this|next|last|every|during)\s+|"
            r"\b(?:summer|fall|autumn|winter)(?:\s+20\d{2})?\s*(?:/|&|and|or)\s*)$"
        ),
        after=re.compile(
            r"(?i)^(?:\s*(?:/|&|and|or)\s*(?:summer|fall|autumn|winter)\b|"
            r"\s+(?:20\d{2}|semester|intern(?:ship)?|term|quarter|break|cohort|class|start|intake|"
            r"season)\b|\s+['’]\d{2}\b)"
        ),
    ),
    "swift": _ProseRejectRule(
        term="swift",
        after=re.compile(
            r"(?i)^(?:,?\s+(?:decisive|response|action|resolution|delivery|decisions?|execution|"
            r"turnaround|recovery))\b"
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
    "maven": _ProseRejectRule(
        term="maven",
        after=re.compile(r"(?i)^\s+and\s+parental\s+leave\b"),
    ),
    "networking": _ProseRejectRule(
        term="networking",
        after=re.compile(r"(?i)^\s+(?:events?|opportunities?|sessions?|groups?|mixers?|with)\b"),
    ),
    "ray": _ProseRejectRule(
        term="ray",
        after=re.compile(r"(?i)^\s+of\b"),
    ),
    "r-lang": _ProseRejectRule(
        term="r",
        before=re.compile(r"(?i)\b(?:nhóm|group|team|vitamin|class|type|grade|category)\s+$"),
        after=re.compile(
            r"^(?:\s*&\s*[Dd]\b|"
            r"\.?\s+(?!(?:Programming|Language|Studio|Shiny|Markdown|Packages?|Scripts?|"
            r"Core|Data|Statistics|Analytics|SQL|Python)\b)[A-Z][a-z]{2,}\b)"
        ),
    ),
}

_PROSE_REJECT_RULES["c"] = _ProseRejectRule(
    term="c",
    before=re.compile(
        r"(?i)\b(?:nhóm|group|team|vitamin|class|type|grade|category|series|plan|option|part|"
        r"section|level|hepatitis|usb|appendix|phase|objective)\s+$|(?:\w&|['’.$°])\s*$"
    ),
    after=re.compile(
        r"(?i)^(?:&\w|\s*(?:suite\b|level\b|corp\b|\.\s?[a-z]\.)|['’]"
        # An author's initial ("C. Rott, et al.") or a letter-spaced heading ("C AT I O N").
        r"|(?-i:\.\s?[A-Z][a-z]+,|\s[A-Z]{1,2}\s[A-Z]\b))"
    ),
)
_PROSE_REJECT_RULES["helm"] = _ProseRejectRule(
    term="helm",
    before=re.compile(r"(?i)\b(?:at|take|took|taking|takes)\s+(?:the\s+)?$"),
    after=re.compile(r"(?i)^\s+of\b"),
)
_PROSE_REJECT_RULES["llm"] = _ProseRejectRule(
    term="rag",
    before=re.compile(r"(?i)\bred\s+$"),
    after=re.compile(r"(?i)^\s+(?:status|ratings?|reports?)\b"),
)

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
_BENEFITS_HEADING_RE = re.compile(
    r"(?i)^(?:benefits(?:\s+and\s+perks)?|perks(?:\s+and\s+benefits)?|"
    r"what\s+we\s+offer|why\s+join\s+us|compensation(?:\s+and\s+benefits)?|"
    r"our\s+(?:benefits|perks)|employee\s+benefits|"
    r"quyền\s+lợi(?:\s+(?:ứng\s+viên|của\s+bạn|khi\s+gia\s+nhập))?|"
    r"phúc\s+lợi(?:\s+và\s+đãi\s+ngộ)?|chế\s+độ\s+đãi\s+ngộ)\b"
)
_INLINE_OPTIONAL_RE = re.compile(
    r"(?i)\b(?:nice\s+to\s+have|preferred|bonus|a\s+plus|optional|familiarity\s+with|"
    r"exposure\s+to|ưu\s+tiên|là\s+lợi\s+thế|lợi\s+thế)\b"
)
_EXPLICIT_NOT_REQUIRED_RE = re.compile(
    r"(?i)\b(?:not\s+(?:required|needed|necessary|mandatory)|"
    r"(?:you\s+)?do(?:n['’]t|\s+not)\s+need\b|"
    r"no\s+(?:prior\s+|direct\s+)?(?:experience|expertise|background|knowledge)\s+"
    r"(?:is\s+)?(?:required|needed|necessary)|"
    r"no\s+(?:[\w/+#.-]+\s+){1,4}?(?:needed|required|necessary|mandatory)|"
    r"không\s+(?:yêu\s+cầu|bắt\s+buộc|cần(?:\s+thiết)?|đòi\s+hỏi)|"
    r"(?:không|chưa)\s+(?:biết|có)\b[^.;!?\n]{0,40}\b(?:cũng\s+được|không\s+sao))\b"
)
_INTRO_SECTION_WEIGHT = 0.3
_NOT_REQUIRED_WEIGHT = 0.2

_YEARS_EXP_EN_RE = re.compile(
    r"(?i)\b(?:(?:at\s+least|minimum(?:\s+of)?|min\.?)\s+)?"
    r"(\d{1,2})\s*(?:\+|plus|\s*-\s*(\d{1,2})|\s+to\s+(\d{1,2}))?\s*"
    r"(?:years?|yrs?)\s+(?:of\s+)?(?:[\w/]+\s+){0,3}?(?:experience|exp)\b"
)
_YEARS_EXP_VN_RE = re.compile(
    r"(?i)(?:\b(?:tối\s+thiểu|ít\s+nhất|từ|trên)\s+)?"
    r"\b(\d{1,2})\s*(?:\+|\s*-\s*(\d{1,2})|\s+đến\s+(\d{1,2}))?\s*"
    r"năm(?:\s+\S+){0,3}?\s+kinh\s+nghiệm\b"
)
_COMPANY_AGE_CONTEXT_RE = re.compile(
    r"(?i)\b(?:(?:our|the)\s+(?:company|firm|organization|agency|business|team)\s+"
    r"(?:has|brings|boasts|with)|founded|established|in\s+business|"
    r"công\s+ty\s+(?:chúng\s+tôi\s+)?(?:có|đã\s+có|với))\b"
)
_OTHER_PERSON_SENIORITY_RE = re.compile(
    r"(?i)(?:(?:mentored|coached|guided|supervised|managed|led)\s+by|"
    r"(?:report(?:s|ing)?|work(?:s|ing)?|collaborat(?:e|es|ing)|partner(?:s|ing)?|"
    r"pair(?:s|ing)?)\s+(?:directly\s+)?(?:to|with|alongside)|"
    r"(?:được\s+hướng\s+dẫn\s+bởi|báo\s+cáo\s+cho|làm\s+việc\s+cùng|phối\s+hợp\s+với))\s+"
    r"(?:(?:a|an|our|the|các)\s+)?(?:[\w-]+\s+){0,2}$"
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


_PROSE_WINDOW_CHARS = 200


def _is_prose_false_positive(skill_id: str, text: str, match: re.Match[str]) -> bool:
    """Return True when a match is a clear ordinary-English prose use of a skill name."""
    token = match.group(0)
    # A bounded window keeps long repetitive text linear; every rule only reads nearby words.
    before = text[max(0, match.start() - _PROSE_WINDOW_CHARS) : match.start()]
    after = text[match.end() : match.end() + _PROSE_WINDOW_CHARS]
    # Any single letter surrounded by other single letters is letter-spaced text, not a skill (C8).
    if (
        len(token) == 1
        and token.isalpha()
        and _SPACED_SINGLE_LETTER_BEFORE_RE.search(before)
        and _SPACED_SINGLE_LETTER_AFTER_RE.match(after)
    ):
        return True

    if len(token) == 1 and _NAME_BEFORE_RE.search(before) and _NAME_AFTER_RE.match(after):
        return True

    rule = _PROSE_REJECT_RULES.get(skill_id)
    if rule is None:
        return False
    if token.lower() != rule.term:
        return False
    if (
        rule.reject_lowercase_non_list
        and token.islower()
        and not (
            _LIST_ADJACENT_BEFORE_RE.search(before)
            or _LIST_ADJACENT_AFTER_RE.match(after)
            or re.search(r"(?i)\bapache\s+$", before)
        )
    ):
        return True
    if rule.lowercase_only and not token.islower():
        return False
    if rule.before is not None and rule.before.search(before):
        return True
    if rule.after is not None and rule.after.match(after):
        return True
    return bool(
        token.islower() and rule.lowercase_after is not None and rule.lowercase_after.match(after)
    )


# Subject names people type as an interview topic, written without diacritics. They are used only
# for topics: in a CV or a JD the same words are ordinary prose.
_TOPIC_PHRASES: dict[str, str] = {
    "co so du lieu": "sql",
    "csdl": "sql",
    "huong doi tuong": "oop",
    "mang may tinh": "networking",
    "lap trinh mang": "networking",
    "bao mat web": "web-security",
    "bao mat": "web-security",
    "security": "web-security",
    "xss": "web-security",
    "csrf": "web-security",
    "kiem thu": "unit-testing",
    "testing": "unit-testing",
    "thiet ke he thong": "system-design",
    "mau thiet ke": "design-patterns",
    "cau truc du lieu": "dsa",
    "giai thuat": "dsa",
    "thuat toan": "dsa",
    "da luong": "concurrency",
    "bieu thuc chinh quy": "regex",
    "xac thuc": "authentication",
    "bo nho dem": "caching",
}
_MAX_TOPIC_CHARS = 72
_MIN_TYPO_CHARS = 6
_MIN_SUBSTITUTION_CHARS = 8


def _fold(text: str) -> str:
    """Lowercase and drop Vietnamese diacritics."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _is_typo_of(typed: str, term: str) -> bool:
    """Return True for one added, missing or swapped letter, or one wrong letter in a long word.

    A wrong letter in a short word is too often another word ("string" / "spring").
    """
    if len(typed) == len(term):
        diffs = [i for i, (x, y) in enumerate(zip(typed, term, strict=True)) if x != y]
        if len(diffs) == 1:
            return len(typed) >= _MIN_SUBSTITUTION_CHARS
        return (
            len(diffs) == 2
            and diffs[1] == diffs[0] + 1
            and typed[diffs[0]] == term[diffs[1]]
            and typed[diffs[1]] == term[diffs[0]]
        )
    if abs(len(typed) - len(term)) != 1:
        return False
    longer, shorter = (typed, term) if len(typed) > len(term) else (term, typed)
    return any(longer[:i] + longer[i + 1 :] == shorter for i in range(len(longer)))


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

    def resolve_topic(self, text: str) -> list[str]:
        """Return skills for a short typed topic that `extract_skill_ids` did not recognise.

        Tries subject names first, then ambiguous surface terms (without requiring
        technical company, while still honouring prose-reject rules and uppercase
        single-letter terms), then a single typo that points to exactly one skill.
        """
        folded = " ".join(_fold(text).split())
        if not folded or len(folded) > _MAX_TOPIC_CHARS:
            return []
        found = [
            skill_id
            for phrase, skill_id in _TOPIC_PHRASES.items()
            if skill_id in self._entries and re.search(rf"\b{re.escape(phrase)}\b", folded)
        ]
        if found:
            return list(dict.fromkeys(found))
        normalized = unicodedata.normalize("NFC", text)
        for skill_id, pattern in self._compiled:
            if skill_id not in _AMBIGUOUS_SURFACE_TERMS:
                continue
            for match in pattern.finditer(normalized):
                token = match.group(0)
                if len(token) == 1 and not token.isupper():
                    continue
                if _is_prose_false_positive(skill_id, normalized, match):
                    continue
                found.append(skill_id)
                break
        if found:
            return list(dict.fromkeys(found))
        for word in re.findall(r"[a-z][a-z0-9.+#-]*", folded):
            if len(word) < _MIN_TYPO_CHARS:
                continue
            matches = {
                entry.skill_id
                for entry in self._entries.values()
                for term in (entry.skill_id, entry.name, *entry.aliases)
                if _is_typo_of(word, term.lower())
            }
            if len(matches) == 1:
                found.extend(matches)
        return list(dict.fromkeys(found))

    def _has_technical_company(
        self,
        skill_id: str,
        normalized_text: str,
        match: re.Match[str],
    ) -> bool:
        """Return True if an ambiguous skill token is standalone, capitalized mid-sentence,
        preceded by a competence phrase, or accompanied by another skill."""
        line_start = normalized_text.rfind("\n", 0, match.start()) + 1
        line_end = normalized_text.find("\n", match.end())
        if line_end == -1:
            line_end = len(normalized_text)
        line = normalized_text[line_start:line_end]

        token = match.group(0)
        # 1) Standalone line / bullet / short topic (e.g. "React", "- Go", "* Spring", "R")
        if _BULLET_STRIP_RE.sub("", line).lower() == token.lower():
            return True

        before_line = normalized_text[line_start : match.start()]
        after_line = normalized_text[match.end() : line_end]

        # 2) Competence phrase right before the token (EN + VN)
        if _COMPETENCE_BEFORE_RE.search(before_line[-45:]):
            return True

        # 3) Capitalized form in the middle of a sentence is mostly the skill
        if token[0].isupper() and not _SENTENCE_START_SKILL_RE.search(before_line):
            return True

        # 3b) Capitalized skill followed by a short version number (e.g. "Spring 5", "React 18")
        if token[0].isupper() and _VERSION_AFTER_RE.match(after_line):
            return True

        # 4) Tight tech-compound word immediately adjacent (e.g. "Go developer", "react components")
        tight_window = f"{before_line[-25:]} {after_line[:25]}"
        if _TIGHT_TECH_ADJACENT_RE.search(tight_window):
            return True

        # 5) Another taxonomy skill in the same list/window
        win_start = max(line_start, match.start() - 40)
        win_end = min(line_end, match.end() + 40)
        window = normalized_text[win_start:win_end]
        for other_id, other_pat in self._compiled:
            if other_id == skill_id:
                continue
            for other_m in other_pat.finditer(window):
                if not _is_prose_false_positive(other_id, window, other_m):
                    return True
        return False

    def _valid_matches(
        self,
        skill_id: str,
        pattern: re.Pattern[str],
        normalized_text: str,
    ) -> list[re.Match[str]]:
        ambiguous_terms = _AMBIGUOUS_SURFACE_TERMS.get(skill_id)
        valid: list[re.Match[str]] = []
        for m in pattern.finditer(normalized_text):
            if _is_prose_false_positive(skill_id, normalized_text, m):
                continue
            if (
                ambiguous_terms is not None
                and m.group(0).lower() in ambiguous_terms
                and not self._has_technical_company(skill_id, normalized_text, m)
            ):
                continue
            valid.append(m)
        return valid

    def extract_skill_ids(self, text: str) -> list[str]:
        """Extract sorted, deduplicated canonical skill IDs mentioned in text."""
        if not text:
            return []
        normalized = unicodedata.normalize("NFC", text)
        found: list[str] = []
        for skill_id, pattern in self._compiled:
            if (
                skill_id not in _PROSE_REJECT_RULES
                and skill_id not in _AMBIGUOUS_SURFACE_TERMS
                and skill_id != "c"
            ):
                if pattern.search(normalized):
                    found.append(skill_id)
            elif self._valid_matches(skill_id, pattern, normalized):
                found.append(skill_id)
        return sorted(set(found))

    def infer_jd_level(
        self,
        *,
        title: str,
        raw_text: str,
        requested_level: SkillLevel,
    ) -> SkillLevel:
        """Infer seniority level from JD title, years of experience, and keywords."""
        if requested_level != SkillLevel.UNSPECIFIED:
            return requested_level

        # 1) Explicit seniority keyword in the job title wins over years/body.
        combined_title = unicodedata.normalize("NFC", title.strip())
        if _SENIOR_KW_RE.search(combined_title):
            return SkillLevel.SENIOR
        if _JUNIOR_KW_RE.search(combined_title):
            return SkillLevel.JUNIOR
        if _MID_KW_RE.search(combined_title):
            return SkillLevel.MID

        normalized_text = unicodedata.normalize("NFC", raw_text)

        # 2) Applicant years of experience (English + Vietnamese), excluding company age.
        years_candidates: list[int] = []
        for years_re in (_YEARS_EXP_EN_RE, _YEARS_EXP_VN_RE):
            for match in years_re.finditer(normalized_text):
                sent_start = (
                    max(
                        normalized_text.rfind("\n", 0, match.start()),
                        normalized_text.rfind(".", 0, match.start()),
                    )
                    + 1
                )
                context = normalized_text[max(sent_start, match.start() - 100) : match.end()]
                if _COMPANY_AGE_CONTEXT_RE.search(context):
                    continue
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

        # 3) Body seniority keywords, ignoring references to other people's seniority.
        for m in _SENIOR_KW_RE.finditer(normalized_text):
            prefix = normalized_text[max(0, m.start() - 60) : m.start()]
            if not _OTHER_PERSON_SENIORITY_RE.search(prefix):
                return SkillLevel.SENIOR
        if _JUNIOR_KW_RE.search(normalized_text):
            return SkillLevel.JUNIOR
        return SkillLevel.MID

    def _is_general_category(self, skill_id: str) -> bool:
        entry = self._entries.get(skill_id)
        return entry is not None and entry.category in _GENERAL_CATEGORIES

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
        in_benefits_section = False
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
            if _BENEFITS_HEADING_RE.match(heading):
                in_benefits_section = True
                in_intro_section = False
                in_optional_section = False
                continue
            if _ABOUT_COMPANY_HEADING_RE.match(heading):
                in_benefits_section = False
                in_intro_section = True
                in_optional_section = False
            elif _NICE_TO_HAVE_HEADING_RE.match(heading):
                in_benefits_section = False
                in_intro_section = False
                in_optional_section = True
            elif _REQUIRED_HEADING_RE.match(heading):
                in_benefits_section = False
                in_intro_section = False
                in_optional_section = False

            if in_benefits_section:
                continue

            # Detect clauses that explicitly state a skill is not required.
            for clause in re.split(r"[.;!?,]+|\b(?:but|nhưng)\b", line):
                if _EXPLICIT_NOT_REQUIRED_RE.search(clause):
                    explicitly_not_required.update(self.extract_skill_ids(clause))
                    for acr, mapped_sid in inline_acronyms.items():
                        if re.search(rf"\b{re.escape(acr)}\b", clause):
                            explicitly_not_required.add(mapped_sid)

            if in_intro_section:
                for skill_id in self.extract_skill_ids(line):
                    weights[skill_id] = max(weights.get(skill_id, 0.0), _INTRO_SECTION_WEIGHT)
            elif in_optional_section:
                for skill_id in self.extract_skill_ids(line):
                    weights[skill_id] = max(weights.get(skill_id, 0.0), 0.5)
            elif _INLINE_OPTIONAL_RE.search(line):
                # Split into independent clauses so "X is a plus, Y and Z are must-have"
                # only lowers X to 0.5 while keeping Y and Z at 1.0.
                clauses = re.split(
                    r"(?:[.!?](?:\s+|$)|;+)|"
                    r",\s+(?=[^,]*\b(?:must|required|mandatory|essential|preferably|bắt\s+buộc)\b)|"
                    r"\b(?:but|while|whereas|nhưng|còn)\b",
                    line,
                    flags=re.IGNORECASE,
                )
                for clause in clauses:
                    clause_weight = 0.5 if _INLINE_OPTIONAL_RE.search(clause) else 1.0
                    for skill_id in self.extract_skill_ids(clause):
                        weights[skill_id] = max(weights.get(skill_id, 0.0), clause_weight)
            else:
                for skill_id in self.extract_skill_ids(line):
                    weights[skill_id] = max(weights.get(skill_id, 0.0), 1.0)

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
                    self._is_general_category(kv[0]),
                    -counts.get(kv[0], 0),
                    first_positions.get(kv[0], len(combined_text)),
                ),
            )
        ]
