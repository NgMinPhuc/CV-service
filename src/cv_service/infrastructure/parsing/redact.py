"""PII redaction before passage storage and before sending text to Bedrock (NFR6)."""

from __future__ import annotations

import re
import unicodedata

# Bounded quantifiers throughout to guarantee linear-time matching on adversarial inputs (S1).
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,4}\.[A-Za-z]{2,16}\b"
)
_OBFUSCATED_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]{1,64}\s*(?:\(at\)|\[at\]|@)\s*"
    r"[A-Za-z0-9-]{1,63}(?:\s*(?:\.|\[dot\]|\(dot\))\s*[A-Za-z0-9-]{1,63}){0,3}"
    r"\s*(?:\.|\[dot\]|\(dot\))\s*[A-Za-z]{2,16}\b",
    re.IGNORECASE,
)

# Schemes, www, personal hosting, and social/profile platforms (bounded to prevent ReDoS).
# Generic domain.com/path is intentionally excluded so product names (Booking.com/partner,
# Amazon.com/aws, docker.com/compose, Cake.vn/loans) remain intact in experience text (M4).
_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s,;)\]>]{1,200}|"
    r"\b[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,3}\."
    r"(?:github\.io|gitlab\.io|bitbucket\.io|vercel\.app|netlify\.app|pages\.dev|"
    r"herokuapp\.com|web\.app|firebaseapp\.com|onrender\.com|railway\.app|surge\.sh|"
    r"fly\.dev|notion\.site|carrd\.co)"
    r"(?:/[^\s,;)\]>]{0,120})?|"
    r"\b(?:[A-Za-z0-9-]{1,63}\.){0,2}(?:linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|"
    r"twitter\.com|x\.com|medium\.com|dev\.to|behance\.net|dribbble\.com|"
    r"facebook\.com|fb\.com|t\.me|leetcode\.com|kaggle\.com|instagram\.com)"
    r"/[^\s,;)\]>]{1,120}|"
    r"\b(?:[A-Za-z0-9-]{1,63}\.){0,2}stackoverflow\.com/users/[^\s,;)\]>]{1,120}|"
    r"\b(?:[A-Za-z0-9-]{1,63}\.){0,2}youtube\.com/@[^\s,;)\]>]{1,80}|"
    r"\b[A-Za-z0-9-]{1,63}\.(?:dev|me)/[^\s,;)\]>]{1,120}|"
    r"(?<![A-Za-z0-9/])in/[A-Za-z0-9._-]{2,60}\b",
    re.IGNORECASE,
)

# Bare personal domains (no scheme, no path) redacted only in contact-like lines/areas.
_BARE_PERSONAL_DOMAIN_RE = re.compile(
    r"\b([A-Za-z0-9-]{2,40})\.(?:dev|io|me|(?:co|com|org|net|me|id)\.[a-z]{2})\b(?!/[A-Za-z])",
    re.IGNORECASE,
)
# Standalone personal domain alone on a line (including inside a section, with optional bullet).
_STANDALONE_DOMAIN_LINE_RE = re.compile(
    r"^(?P<prefix>(?:[-•*]\s+)?)"
    r"(?P<domain>[A-Za-z0-9-]{2,40}(?:\.[A-Za-z0-9-]{1,40}){0,2}\."
    r"(?:com|net|org|dev|io|me|co|vn|xyz|site|tech|app|page|info|pro|online|ai|gg|sh|cc|"
    r"uk|de|fr|jp|kr|sg|au|ca|in|id)(?:\.[a-z]{2})?)"
    r"(?:/[^\s,;)\]>]{0,120})?$",
    re.IGNORECASE,
)
# Generic domain/path on a line that already contains a redacted email/phone/URL (contact line).
_CONTACT_DOMAIN_PATH_RE = re.compile(
    r"\b[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,3}\.[A-Za-z]{2,10}/[^\s,;)\]>]{1,120}",
    re.IGNORECASE,
)
_TECH_BARE_DOMAINS = frozenset(
    {
        "socket.io",
        "draw.io",
        "fly.io",
        "deno.dev",
        "web.dev",
        "expo.dev",
        "crates.io",
        "spring.io",
        "swagger.io",
        "cypress.io",
        "prisma.io",
        "elastic.co",
        "next.js",
        "node.js",
        "nuxt.js",
        "vue.js",
        "react.js",
        "express.js",
        "nest.js",
        "three.js",
        "chart.js",
        "asp.net",
        "vb.net",
    }
)

# Candidate phone patterns (validated by _is_valid_phone to avoid false positives like years/ports).
_PHONE_LABEL_PREFIX = (
    r"(?:phone|mobile|tel|telephone|sđt|số\s+điện\s+thoại|điện\s+thoại|zalo|whatsapp|viber|hotline)"
)
_LABELED_PHONE_RE = re.compile(
    rf"(?i)\b({_PHONE_LABEL_PREFIX})\s*[:.\-]?\s*(\(?\+?\d[\d\s().\-]{{6,20}}\d)(?!\w)"
)
_PHONE_CANDIDATE_RE = re.compile(
    r"(?<![\w.])(?:"
    r"\(\+\d{1,3}\)[\s.\-]?\d[\d\s().\-]{5,18}\d|"
    r"\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?[\d\s().\-]{5,18}\d|"
    r"\(0\d{1,3}\)[\s.\-]?\d[\d\s().\-]{5,14}\d|"
    r"\(\d{3}\)[\s.\-]?\d{3}[\s.\-]\d{4}|"
    r"0\d{1,3}[\s.\-]?\d{2,4}[\s.\-]?\d{2,4}(?:[\s.\-]?\d{2,4})?|"
    r"84[\s.\-]\d{2,3}[\s.\-]\d{3}[\s.\-]\d{3,4}|"
    r"\d{3}[.\-]\d{3}[.\-]\d{4}|"
    r"1[3-9]\d[\s\-]\d{4}[\s\-]\d{4}|"
    r"[2-9]\d{9}"
    r")(?!\w)"
)
_PHONE_RE = _PHONE_CANDIDATE_RE
_NON_PHONE_BEFORE_RE = re.compile(
    r"(?i)(?:iso|rfc|ports?|order\s+id|budget|commit|sla|cuda|v|version|id|#)\s*[:.\-]?\s*$"
)
_NON_PHONE_AFTER_RE = re.compile(
    r"(?i)^\s*(?:vnd|usd|eur|gbp|jpy|%|users|requests|records|rows|ms|px|mb|gb|kb)\b"
)
_YEAR_SEQ_RE = re.compile(r"^(?:19|20)\d{2}[\s.\-–—]+(?:19|20)\d{2}")

_LABELED_LINE_RE = re.compile(
    r"^\s*(?:-\s+)?(?P<label>"
    r"full\s+name|name|candidate\s+name|address|home\s+address|location|"
    r"date\s+of\s+birth|d\.o\.b\.?|dob|birth\s*date|born(?:\s+on)?|age|gender|sex|"
    r"nationality|marital\s+status|phone|mobile|tel|telephone|email|e-mail|"
    r"portfolio|website|linkedin|github|facebook|telegram|skype|zalo|"
    r"passport(?:\s+no\.?)?|cccd|cmnd|"
    r"họ\s*(?:và\s*)?tên|ngày\s+(?:tháng\s+năm\s+)?sinh|năm\s+sinh|sinh\s+ngày|"
    r"quê\s+quán|nơi\s+sinh|địa\s+chỉ(?:\s+liên\s+hệ)?|chỗ\s+ở(?:\s+hiện\s+tại)?|"
    r"giới\s+tính|số\s+điện\s+thoại|điện\s+thoại|sđt|quốc\s+tịch|tình\s+trạng\s+hôn\s+nhân|"
    r"tuổi|氏名|名前|姓名|фио|ф\.и\.о\.?|имя|이름|성명"
    r")(?:\s*[:：]\s*|\s+[-–—]\s+)(?P<val>[^\n]{1,200})$",
    re.IGNORECASE,
)
_LABELED_NAME_EXTRACT_RE = re.compile(
    r"(?im)^\s*(?:-\s+)?(?:full\s+name|name|candidate\s+name|họ\s*(?:và\s*)?tên|"
    r"氏名|名前|姓名|фио|ф\.и\.о\.?|имя|이름|성명)"
    r"(?:\s*[:：]\s*|\s+[-–—]\s+)(.{1,100}?)\s*$"
)
_ADDRESS_VALUE_THEN_LABEL_RE = re.compile(
    r"(?i)^(?P<val>[^\n]{4,100}?)\s*(?:[-–—:,|(]\s*|\s+)"
    r"(?:home\s+address|address|địa\s+chỉ(?:\s+liên\s+hệ)?|chỗ\s+ở(?:\s+hiện\s+tại)?)\)?\s*$"
)

_DOB_LABEL = (
    r"(?:date\s+of\s+birth|birth\s*date|d\.o\.b\.?|dob|born(?:\s+on)?|"
    r"ngày\s+(?:tháng\s+năm\s+)?sinh|năm\s+sinh|sinh\s+ngày)"
)
_DOB_DATE = (
    r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]{0,6}\.?\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]{0,6}\.?,?\s+\d{4})"
)
# Matches inline labeled DOB (e.g. "Sinh ngày 15/08/2001", "Born on 15/08/2001", "| DOB: ...")
_DOB_INLINE_LABEL_RE = re.compile(rf"(?i)(?:^|(?<=[\s|,])){_DOB_LABEL}\s*[:\-–—]?\s*{_DOB_DATE}")
# Matches birth dates where the label follows the value or sits on an adjacent line
_DOB_VALUE_THEN_LABEL_RE = re.compile(
    rf"(?i)(?:^|(?<=\s)){_DOB_DATE}\s{{0,3}}(?:[-–—:,|()]|\n)?\s{{0,3}}{_DOB_LABEL}\b[)\s]{{0,3}}"
)
_DOB_LABEL_THEN_NEXT_LINE_RE = re.compile(
    rf"(?im)^\s*{_DOB_LABEL}\s*[:\-–—]?\s*\n\s*{_DOB_DATE}\s*$"
)
_DOB_DATE_RE = re.compile(rf"(?i)(?:{_DOB_DATE}|^(?:19|20)\d{{2}}$)")
_INLINE_AGE_RE = re.compile(
    r"(?i)(?:(?<![A-Za-z0-9\-])\b(?:age|tuổi)\s*[:：]\s*\d{1,2}(?:\s*(?:years?\s+old|y/?o|tuổi))?\b|"
    r"(?<![A-Za-z0-9\-])\bage\s+\d{1,2}\b|"
    r"\b(?:i\s+am|i['’]m)\s+\d{1,2}\s*(?:years?\s+old|y/?o)\b|"
    r"\btôi\s+(?:năm\s+nay\s+)?\d{1,2}\s+tuổi\b)"
)
_STANDALONE_AGE_LINE_RE = re.compile(r"(?i)^\s*\d{1,2}\s*(?:years?\s+old|y/?o|tuổi)\s*$")
_CONTACT_AGE_SEGMENT_RE = re.compile(
    r"(?i)(?:(?<=^)|(?<=[|,•·]\s))\d{1,2}\s*(?:years?\s+old|y/?o|tuổi)(?=\s*(?:$|[|,•·]))"
)
_INLINE_GENDER_RE = re.compile(
    r"(?i)\b(?:gender|sex|giới\s+tính)\s*[:\-]?\s*(?:male|female|man|woman|non-?binary|other|nam|nữ)\b|"
    r"\b(?:male|female)\s*,\s*\d{2}\b"
)
_INLINE_ID_RE = re.compile(
    r"(?i)\b(?:cccd|cmnd)\s*[:\-]?\s*\d{9,12}\b|"
    r"\bpassport(?:\s+no\.?)?\s*[:\-]?\s*[A-Za-z0-9]{6,12}\b"
)
_INLINE_IM_RE = re.compile(
    r"(?i)\b(?:telegram|tg|twitter|skype|zalo|linkedin|github|facebook|instagram|ig|discord)"
    r"(?:\s*[:：\-]\s*|\s+)@?[A-Za-z0-9._:/-]{2,80}"
)
_CONTACT_HANDLE_RE = re.compile(r"(?<![\w.])@[A-Za-z][A-Za-z0-9_]{2,31}\b(?!/|\(|\.)")

# Strict street address: house number + 1-3 capitalized name-like words + street suffix (M3).
# Avoids matching prose like "Built 3 services the team drive to adoption".
_STREET_ADDRESS_RE = re.compile(
    r"\b\d{1,5}[A-Za-z]?\s+(?:[A-Z][A-Za-z0-9.\-]{1,20}\s+){1,3}"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Lane|Ln\.?|Drive|Dr\.?|"
    r"Way|Court|Ct\.?|Plaza|Ward|District)\b(?:,\s*[A-Z][A-Za-z0-9.\- ]{1,25}){0,2}"
)
# Vietnamese street/ward address patterns
_VN_ADDRESS_RE = re.compile(
    r"(?i)\b(?:số\s+\d{1,5}[A-Za-z]?(?:/\d{1,4})?\s+)?(?:ngõ\s+\d{1,4}\s+)?"
    r"(?:đường|phố)\s+[^\n,;]{2,35}(?:,\s*[^\n,;]{2,25}){0,3}|"
    r"\b\d{1,5}[A-Za-z]?\s+[A-Z\u00C0-\u024F\u1E00-\u1EFF][^\n,;]{2,30},\s*"
    r"(?:quận|q\.|huyện|phường|p\.|tp\.?\s*hcm|hà\s+nội|đà\s+nẵng)\b[^\n]{0,40}"
)

_BODY_SECTION_HEADINGS = frozenset(
    {
        "summary",
        "profile",
        "experience",
        "work",
        "employment",
        "projects",
        "project",
        "skills",
        "technical",
        "education",
        "certifications",
        "awards",
        "publications",
        "languages",
        "interests",
        "research",
        "objective",
        "about",
        "contact",
    }
)

_SECTION_HEADING_KEYWORDS = _BODY_SECTION_HEADINGS | frozenset(
    {
        "resume",
        "curriculum",
        "vitae",
        "engineer",
        "developer",
        "architect",
        "manager",
        "director",
        "analyst",
        "designer",
        "specialist",
        "consultant",
        "scientist",
        "intern",
        "fresher",
        "student",
        "backend",
        "frontend",
        "fullstack",
        "full",
        "stack",
        "software",
        "senior",
        "junior",
        "lead",
        "devops",
        "sre",
        "ios",
        "android",
        "mobile",
        "data",
        "web",
        "cloud",
        "service",
        "gateway",
        "system",
        "platform",
        "application",
        "university",
        "college",
        "institute",
        "company",
        "corp",
        "inc",
        "ltd",
        "llc",
        "tnhh",
        "react",
        "native",
        "visual",
        "studio",
        "code",
        "payment",
        "hub",
        "building",
        "things",
        "ai",
    }
)

_TITLE_STOP_WORDS = frozenset(
    {
        "senior",
        "junior",
        "lead",
        "staff",
        "principal",
        "backend",
        "frontend",
        "fullstack",
        "full",
        "software",
        "engineer",
        "developer",
        "architect",
        "manager",
        "analyst",
        "designer",
        "scientist",
        "intern",
        "fresher",
        "ios",
        "android",
        "devops",
        "data",
        "web",
        "mobile",
        "cloud",
        "qa",
        "tester",
        "phd",
        "msc",
        "bsc",
    }
)

_NAME_PARTICLES = frozenset(
    {"de", "la", "del", "da", "di", "du", "van", "von", "der", "den", "al", "el", "bin", "binti"}
)

_NAME_WORD_RE = re.compile(
    r"^[A-Za-z\u00C0-\u024F\u1E00-\u1EFF\u0400-\u04FF]"
    r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF\u0400-\u04FF'’\-\.]{0,30}$"
)
_CJK_CHAR_RE = re.compile(r"[\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FF]")
_HANGUL_CHAR_RE = re.compile(r"[\uAC00-\uD7AF]")
_CJK_NAME_RE = re.compile(
    r"^[\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FF]{1,4}"
    r"(?:\s+[\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FF]{1,4})?$"
)
_HANGUL_NAME_RE = re.compile(r"^[\uAC00-\uD7AF]{1,3}(?:\s+[\uAC00-\uD7AF]{1,3}){0,2}$")
# After a name label a longer Korean name needs no other proof ("氏名 : 김조르바").
_LABELED_HANGUL_NAME_RE = re.compile(r"^[\uAC00-\uD7AF]{2,5}$")
_NON_LATIN_HEADINGS = frozenset(
    {
        "氏名",
        "名前",
        "姓名",
        "이름",
        "성명",
        "履歴書",
        "職務経歴書",
        "職歴",
        "学歴",
        "スキル",
        "概要",
        "連絡先",
        "自己紹介",
        "个人简历",
        "简历",
        "工作经历",
        "教育背景",
        "项目经验",
        "专业技能",
        "联系方式",
        "이력서",
        "경력",
        "학력",
        "기술",
        "소개",
        "프로젝트",
        "연락처",
        "резюме",
        "опыт",
        "образование",
        "навыки",
        "контакты",
        "проекты",
    }
)
# Words that mark a CJK / Hangul / Cyrillic line as a heading, job title, school or place.
_CJK_NOT_NAME_RE = re.compile(
    r"经验|經驗|经历|經歷|技能|教育|项目|項目|專案|工程|开发|開發|開発|简历|簡歷|履歴|履历|"
    r"联系|聯絡|大学|大學|公司|电话|電話|邮箱|技术|技術|语言|語言|证书|證書|资格|資格|自我|"
    r"评价|求职|目标|经理|設計|设计|エンジニア|プロジェクト|スキル|東京|东京|北京|上海|深圳|"
    r"개발|경험|대학|학교|기술|교육|자격|엔지니어|서울"
)
_CYRILLIC_CHAR_RE = re.compile(r"[\u0400-\u04FF]")
_CYRILLIC_NOT_NAME_RE = re.compile(
    r"(?i)\b(?:разработчик|инженер|программист|менеджер|аналитик|архитектор|дизайнер|"
    r"тестировщик|руководитель|специалист|старший|младший|ведущий|работы|университет|"
    r"институт|языки|сертификаты|о\s+себе|москва|санкт-петербург|киев)\b"
)
_SPACED_NAME_RE = re.compile(
    r"^(?:[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]\s+){3,}[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]$"
)
_HONORIFIC_PREFIX_RE = re.compile(r"^(?:dr|mr|mrs|ms|prof)\.?\s+", re.IGNORECASE)
_CREDENTIAL_SUFFIX_RE = re.compile(
    r",?\s*\b(?:phd|ph\.d\.?|msc|m\.sc\.?|bsc|mba|md)\b\.?$", re.IGNORECASE
)
_NICKNAME_PARENS_RE = re.compile(r"\s*\(([^)]{1,25})\)\s*")
_PRONOUNS_SET = frozenset({"she/her", "he/him", "they/them", "she/they", "he/they"})


def _strip_diacritics(text: str) -> str:
    """Return an ASCII-folded version of text (including Vietnamese đ/Đ -> d/D)."""
    nfd = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in nfd if not unicodedata.combining(ch))
    return stripped.replace("đ", "d").replace("Đ", "D")


def _is_name_word(word: str, *, allow_particle: bool = False) -> bool:
    if not _NAME_WORD_RE.fullmatch(word):
        return False
    if allow_particle and word.lower() in _NAME_PARTICLES:
        return True
    if word.isupper():
        return True
    # Allow hyphenated or apostrophe Title-Case ("Mary-Jane", "O'Neil", "Zor'vath")
    hyphen_parts = word.split("-")
    for hp in hyphen_parts:
        if not hp:
            continue
        apos_parts = re.split(r"['’]", hp)
        first = apos_parts[0]
        if not first or not first[0].isupper() or any(ch.isupper() for ch in first[1:]):
            return False
        for tail in apos_parts[1:]:
            if tail and any(ch.isupper() for ch in tail[1:]):
                return False
    return True


# Common Vietnamese family names (without diacritics), used to accept a name line that would
# otherwise look like any other capitalised line.
_VN_SURNAMES = frozenset(
    {
        "nguyen",
        "tran",
        "le",
        "pham",
        "hoang",
        "huynh",
        "phan",
        "vu",
        "vo",
        "dang",
        "bui",
        "do",
        "ho",
        "ngo",
        "duong",
        "ly",
        "trinh",
        "dinh",
        "truong",
        "lam",
        "mai",
        "cao",
        "luong",
        "luu",
        "ta",
        "to",
        "ha",
        "chau",
        "quach",
        "thai",
        "doan",
        "phung",
        "trieu",
    }
)
_VN_PLACE_RE = re.compile(
    r"^(?:tp\.?\s*|thanh pho\s+)?(?:ho chi minh|ha noi|hanoi|da nang|can tho|hai phong|hue|"
    r"ha nam|ha tinh|ha giang|thai nguyen|thai binh|binh duong|dong nai|viet nam|vietnam)"
    r"(?:\s+(?:city|viet nam|vietnam))*$"
)
_CONTACT_CUT_RE = re.compile(
    r"(?i)(?:\s*[|,•·/]\s*|\s+[-–—:]\s+|\s+\b(?:e-?mail|mobile|phone|tel|linkedin|github|"
    r"curriculum|resume|cv)\b|\s+\S{1,64}@\S{1,64}|\s+\+?\d).*$"
)
_MAX_HEADER_LINES = 15


def _collapse_spaced_letters(text: str) -> str:
    if _SPACED_NAME_RE.match(text):
        groups = re.split(r"\s{2,}", text)
        return " ".join("".join(g.split()) for g in groups)
    return text


def _name_candidate(line: str) -> str | None:
    """Return the part of a line that has the shape of a person's name, if any."""
    if len(line) > 200:
        return None
    # Cut at emoji / symbol characters (e.g. "Jane Doe 📧 jane@x.com")
    cleaned = "".join("\x00" if unicodedata.category(c) == "So" else c for c in line).split(
        "\x00", 1
    )[0]
    cleaned = cleaned.lstrip("#*_ \t")
    cleaned = _HONORIFIC_PREFIX_RE.sub("", cleaned)
    cleaned = _CREDENTIAL_SUFFIX_RE.sub("", cleaned)
    # Strip parenthetical nicknames/pronouns like "JOHN (JOSH) DOE" or "Jane Doe (she/her)"
    cleaned = _NICKNAME_PARENS_RE.sub(" ", cleaned)
    cleaned = _CONTACT_CUT_RE.sub("", cleaned).strip(" *_:：")
    cleaned = _collapse_spaced_letters(cleaned)
    if not cleaned:
        return None

    # Non-Latin CJK / Korean names (2-6 chars for CJK, 2-4 chars for Hangul)
    compact_non_latin = re.sub(r"\s+", "", cleaned)
    if compact_non_latin.lower() in _NON_LATIN_HEADINGS:
        return None
    if _CJK_NOT_NAME_RE.search(compact_non_latin) or _CYRILLIC_NOT_NAME_RE.search(cleaned):
        return None
    if _CYRILLIC_CHAR_RE.search(cleaned) and re.search(r"[A-Za-z]", cleaned):
        return None
    if _CJK_NAME_RE.fullmatch(cleaned) and 2 <= len(compact_non_latin) <= 6:
        return cleaned
    if _HANGUL_NAME_RE.fullmatch(cleaned) and 2 <= len(compact_non_latin) <= 4:
        return cleaned

    words = cleaned.split()
    if not words:
        return None
    if any(w.lower() in _NON_LATIN_HEADINGS for w in words):
        return None
    # Trim trailing job title words on the same line (e.g. "Nguyễn Văn An Backend Developer")
    trimmed: list[str] = []
    for idx, w in enumerate(words):
        if idx >= 2 and _strip_diacritics(w).lower().rstrip(".") in _TITLE_STOP_WORDS:
            break
        trimmed.append(w)
    words = trimmed
    if 2 <= len(words) <= 5 and all(
        _is_name_word(w, allow_particle=(0 < i < len(words) - 1)) for i, w in enumerate(words)
    ):
        return " ".join(words)
    return None


def _labeled_name(value: str) -> str | None:
    """Return the name written after an explicit name label, if the value looks like one."""
    v = value.strip()
    return v if _LABELED_HANGUL_NAME_RE.fullmatch(v) else _name_candidate(v)


def _matches_email(name: str, email_users: list[str]) -> bool:
    """Return True if an e-mail address in the CV is built from this name."""
    words = [re.sub(r"[^a-z]", "", w) for w in _strip_diacritics(name).lower().split()]
    words = [w for w in words if w]
    if not words:
        return False
    return any(
        sum(1 for w in words if len(w) >= 3 and w in user) >= 2
        or any(len(w) >= 4 and w in user and w in (words[0], words[-1]) for w in words)
        for user in email_users
    )


def _is_body_section_heading(line: str) -> bool:
    words = [w.lower().rstrip(":.") for w in line.split()]
    return bool(words) and all(w in _BODY_SECTION_HEADINGS for w in words)


def detect_header_name(text: str) -> str | None:
    """Heuristically detect the candidate's name in the full CV text.

    In order of confidence: a labelled name, a name-shaped line that matches an e-mail address
    (anywhere, since a two-column CV may put the contact block last), a Vietnamese full name near
    the top, then a name-shaped line near the top (skipping CV titles or job-title lines).
    """
    lines = [ln.strip() for ln in unicodedata.normalize("NFC", text).splitlines() if ln.strip()]
    for line in lines:
        labeled = _LABELED_NAME_EXTRACT_RE.match(line)
        if labeled and (candidate := _labeled_name(labeled.group(1))):
            return candidate

    candidates: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if c := _name_candidate(line):
            candidates.append((i, c))
        # Name split over two adjacent lines near the top (e.g. "Jane\nDoe\nEngineer")
        elif i < 4 and i + 1 < len(lines):
            w1 = line.strip("#*_ \t")
            w2 = lines[i + 1].strip("#*_ \t")
            if (
                len(w1.split()) == 1
                and 1 <= len(w2.split()) <= 2
                and _is_name_word(w1)
                and all(_is_name_word(w) for w in w2.split())
                and not _has_heading_word(w1)
                and not _has_heading_word(w2)
            ):
                candidates.append((i, f"{w1} {w2}"))

    email_users = [
        re.sub(r"[^a-z]", "", m.group(0).split("@")[0].lower()) for m in _EMAIL_RE.finditer(text)
    ]
    for _, candidate in candidates:
        if not _has_heading_word(candidate) and _matches_email(candidate, email_users):
            return candidate
    for i, candidate in candidates:
        folded = _strip_diacritics(candidate).lower()
        if (
            i < _MAX_HEADER_LINES
            and folded.split()[0] in _VN_SURNAMES
            and not _VN_PLACE_RE.match(folded)
        ):
            return candidate
    for i, candidate in candidates:
        below_body_heading = i >= 1 and _is_body_section_heading(lines[0])
        if (
            i < 3
            and not below_body_heading
            and not _has_heading_word(candidate)
            and not _VN_PLACE_RE.match(_strip_diacritics(candidate).lower())
        ):
            return candidate
    return None


def _has_heading_word(line: str) -> bool:
    return any(
        _strip_diacritics(w).lower().rstrip(".") in _SECTION_HEADING_KEYWORDS for w in line.split()
    )


def _is_valid_phone(raw: str, before: str, after: str) -> bool:
    digits = re.sub(r"\D", "", raw)
    if not (9 <= len(digits) <= 15):
        return False
    if _YEAR_SEQ_RE.match(raw):
        return False
    if _NON_PHONE_BEFORE_RE.search(before):
        return False
    if _NON_PHONE_AFTER_RE.search(after):
        return False
    # Reject space-separated 4-digit numbers like "8000 8080 9090" or "2018 2019 2020"
    parts = raw.strip().split()
    if len(parts) >= 3 and all(p.isdigit() and len(p) == 4 for p in parts):
        return False
    if raw.startswith(("+", "(+")):
        return 9 <= len(digits) <= 15
    if raw.startswith(("0", "(0")):
        return 9 <= len(digits) <= 11
    if raw.startswith("84"):
        return len(digits) in (10, 11)
    # Chinese mobile written in groups (138 0013 8000)
    if re.fullmatch(r"1[3-9]\d[\s\-]\d{4}[\s\-]\d{4}", raw):
        return True
    # US 10-digit (e.g. 415.555.0132, (555) 010-2296) or standalone 10-digit subscriber number
    return len(digits) == 10


_CONTACT_CONTEXT_RE = re.compile(
    r"(?i)\[REDACTED_(?:EMAIL|URL|ADDRESS|PHONE)\]|\b(?:email|e-mail|linkedin|github|contact|"
    r"portfolio|website|phone|mobile|tel)\b|@"
)
_BARE_INTL_PHONE_RE = re.compile(
    r"(?<![\w.])[1-9]\d{1,2}[\s.\-]\d{2,4}[\s.\-]\d{3,4}[\s.\-]\d{3,4}(?!\w)"
)


def _redact_phones(text: str) -> str:
    def _labeled_sub(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(2))
        if 8 <= len(digits) <= 15:
            return "[REDACTED_PHONE]"
        return m.group(0)

    text = _LABELED_PHONE_RE.sub(_labeled_sub, text)

    def _cand_sub(m: re.Match[str]) -> str:
        raw = m.group(0)
        start, end = m.span()
        before = text[max(0, start - 20) : start]
        after = text[end : min(len(text), end + 20)]
        if _is_valid_phone(raw, before, after):
            return "[REDACTED_PHONE]"
        return raw

    text = _PHONE_CANDIDATE_RE.sub(_cand_sub, text)

    def _bare_intl_sub(m: re.Match[str]) -> str:
        raw = m.group(0)
        start, end = m.span()
        before = text[max(0, start - 20) : start]
        after = text[end : min(len(text), end + 20)]
        if _YEAR_SEQ_RE.match(raw) or _NON_PHONE_BEFORE_RE.search(before):
            return raw
        if _NON_PHONE_AFTER_RE.search(after):
            return raw
        digits = re.sub(r"\D", "", raw)
        if not (10 <= len(digits) <= 14):
            return raw
        window = text[max(0, start - 300) : min(len(text), end + 300)]
        if _CONTACT_CONTEXT_RE.search(window):
            return "[REDACTED_PHONE]"
        return raw

    return _BARE_INTL_PHONE_RE.sub(_bare_intl_sub, text)


def _redact_bare_personal_domains(text: str) -> str:
    """Redact bare personal domains on contact-like lines or alone on a line (M4, S3)."""
    out_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        standalone_m = _STANDALONE_DOMAIN_LINE_RE.fullmatch(stripped)
        if standalone_m:
            domain = standalone_m.group("domain").lower()
            if domain not in _TECH_BARE_DOMAINS:
                out_lines.append(f"{standalone_m.group('prefix')}[REDACTED_URL]")
                continue

        if "[REDACTED_EMAIL]" in line or "[REDACTED_PHONE]" in line or "[REDACTED_URL]" in line:

            def _sub_contact_url(m: re.Match[str]) -> str:
                host = m.group(0).split("/", 1)[0].lower()
                if host in _TECH_BARE_DOMAINS:
                    return m.group(0)
                return "[REDACTED_URL]"

            line = _CONTACT_DOMAIN_PATH_RE.sub(_sub_contact_url, line)

        words = line.split()
        is_contact_line = len(words) <= 5 or bool(
            re.search(r"(?i)\b(?:portfolio|website|site|blog|contact)\b|\|", line)
        )
        if is_contact_line:

            def _sub_domain(m: re.Match[str]) -> str:
                full = m.group(0).lower()
                if full in _TECH_BARE_DOMAINS:
                    return m.group(0)
                return "[REDACTED_URL]"

            line = _BARE_PERSONAL_DOMAIN_RE.sub(_sub_domain, line)
        out_lines.append(line)
    return "\n".join(out_lines)


_EXPLICIT_NAME_LABELS = frozenset(
    {
        "full name",
        "candidate name",
        "ho ten",
        "ho va ten",
        "氏名",
        "名前",
        "姓名",
        "фио",
        "ф.и.о",
        "ф.и.о.",
        "имя",
        "이름",
        "성명",
    }
)
_EXPLICIT_ADDRESS_LABELS = frozenset(
    {
        "home address",
        "que quan",
        "noi sinh",
        "dia chi",
        "dia chi lien he",
        "cho o",
        "cho o hien tai",
    }
)
_URL_OR_HANDLE_VALUE_RE = re.compile(
    r"(?i)^(?:https?://|www\.|@|[A-Za-z0-9._-]+\.(?:[a-z]{2,10})(?:/\S*)?|[A-Za-z0-9._/@+-]{2,60})$"
)


def _should_strip_labeled_pii(label_key: str, val: str, *, in_header: bool) -> bool:
    """Return True only when the value after a PII label actually looks like that PII."""
    v = val.strip()
    if not v:
        return False
    if label_key in {"email", "e-mail"}:
        return bool(_EMAIL_RE.search(v) or _OBFUSCATED_EMAIL_RE.search(v))
    if label_key in {"phone", "mobile", "tel", "telephone", "so dien thoai", "dien thoai", "sdt"}:
        digits = re.sub(r"\D", "", v)
        return 8 <= len(digits) <= 15 and len(v.split()) <= 6
    if label_key in {
        "website",
        "portfolio",
        "linkedin",
        "github",
        "facebook",
        "telegram",
        "skype",
        "zalo",
    }:
        if _URL_RE.search(v) or _BARE_PERSONAL_DOMAIN_RE.search(v):
            return True
        tokens = v.split()
        return len(tokens) == 1 and bool(_URL_OR_HANDLE_VALUE_RE.fullmatch(tokens[0]))
    if label_key in {
        "date of birth",
        "d.o.b",
        "d.o.b.",
        "dob",
        "birth date",
        "birthdate",
        "born",
        "born on",
        "ngay sinh",
        "ngay thang nam sinh",
        "nam sinh",
        "sinh ngay",
    }:
        return bool(_DOB_DATE_RE.search(v))
    if label_key in {"age", "tuoi"}:
        return bool(re.fullmatch(r"\d{1,2}(?:\s*(?:years?\s+old|y/?o|tuổi))?", v, re.IGNORECASE))
    if label_key in {"gender", "sex", "gioi tinh"}:
        return bool(
            re.fullmatch(r"(?:male|female|man|woman|non-?binary|other|nam|nữ)", v, re.IGNORECASE)
        )
    if label_key in {"nationality", "quoc tich", "marital status", "tinh trang hon nhan"}:
        return len(v.split()) <= 4
    if label_key in {"passport", "passport no", "passport no.", "cccd", "cmnd"}:
        digit_count = sum(1 for c in v if c.isdigit())
        return digit_count >= 5 and bool(re.fullmatch(r"[A-Za-z0-9\- ]{6,18}", v))
    if label_key in _EXPLICIT_NAME_LABELS:
        return _labeled_name(v) is not None
    if label_key == "name":
        return in_header and _name_candidate(v) is not None
    if label_key in _EXPLICIT_ADDRESS_LABELS or label_key in {"address", "location"}:
        if _STREET_ADDRESS_RE.search(v) or _VN_ADDRESS_RE.search(v):
            return True
        max_words = 25 if label_key in _EXPLICIT_ADDRESS_LABELS else 12
        if (in_header or label_key in _EXPLICIT_ADDRESS_LABELS) and len(v.split()) <= max_words:
            # Avoid deleting prose sentences like "Location: built a geo-search engine"
            return not v[0].islower()
        return False
    return False


def _redact_labeled_pii_lines(text: str) -> str:
    """Strip labeled PII lines only when the value matches that PII category (C2, C3)."""
    out_lines: list[str] = []
    in_header = True
    non_empty_count = 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            if _is_body_section_heading(stripped) or non_empty_count >= _MAX_HEADER_LINES:
                in_header = False
            non_empty_count += 1

        m = _LABELED_LINE_RE.match(line)
        if m:
            label_key = re.sub(r"\s+", " ", _strip_diacritics(m.group("label")).lower().strip())
            if _should_strip_labeled_pii(label_key, m.group("val"), in_header=in_header):
                # Dropped, not blanked: a blank line would split the CV entry around it.
                continue

        # Address value before its label (e.g. "45 Le Loi, Da Nang - Address")
        addr_m = _ADDRESS_VALUE_THEN_LABEL_RE.match(stripped)
        if addr_m and len(addr_m.group("val").split()) <= 12:
            out_lines.append("[REDACTED_ADDRESS]")
            continue

        out_lines.append(line)
    return "\n".join(out_lines)


def _redact_contact_handles_and_ages(text: str) -> str:
    """Redact @handles and standalone/contact-line ages only in contact/personal context."""
    out_lines: list[str] = []
    in_header = True
    non_empty_count = 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            if _is_body_section_heading(stripped) or non_empty_count >= _MAX_HEADER_LINES:
                in_header = False
            non_empty_count += 1

        if _STANDALONE_AGE_LINE_RE.match(stripped):
            out_lines.append("[REDACTED_AGE]")
            continue

        is_contact_line = (
            in_header
            or bool(
                re.search(
                    r"(?i)\[REDACTED_(?:EMAIL|URL|ADDRESS|PHONE)\]|"
                    r"\b(?:email|e-mail|linkedin|github|contact|portfolio|website|"
                    r"phone|mobile|tel|telegram|twitter|social|handle)\b",
                    line,
                )
            )
            or ("|" in line and len(stripped.split()) <= 12)
        )
        if is_contact_line:
            line = _CONTACT_AGE_SEGMENT_RE.sub("[REDACTED_AGE]", line)
            # Redact @handles in contact lines (never emails, @angular/core, or @Decorator())
            if "@" in line:
                line = _CONTACT_HANDLE_RE.sub("[REDACTED_URL]", line)
        out_lines.append(line)
    return "\n".join(out_lines)


def _build_name_variants(name: str) -> list[str]:
    """Return full-name variants (diacritics + ASCII) and initial forms like 'D. Surname'."""
    cleaned = unicodedata.normalize("NFC", name.strip())
    min_len = 2 if (_CJK_CHAR_RE.search(cleaned) or _HANGUL_CHAR_RE.search(cleaned)) else 3
    if len(cleaned) < min_len:
        return []
    variants: list[str] = []
    seen: set[str] = set()

    def _add(v: str) -> None:
        key = v.lower()
        if len(v) >= min_len and key not in seen:
            seen.add(key)
            variants.append(v)

    for base in (cleaned, _strip_diacritics(cleaned)):
        _add(base)
        parts = base.split()
        if len(parts) >= 2 and len(parts[-1]) >= 3:
            # Initial + Surname, e.g. "D. Surname"
            first_initial = parts[0][0]
            _add(f"{first_initial}. {parts[-1]}")
            if len(parts) >= 3:
                initials = " ".join(f"{p[0]}." for p in parts[:-1])
                _add(f"{initials} {parts[-1]}")
    return variants


def redact_pii(text: str, *, extra_names: list[str] | None = None) -> str:
    """Remove emails, phones, URLs, addresses, DOBs, age, gender and known names from text."""
    if not text:
        return ""

    result = unicodedata.normalize("NFC", text)

    # Strip explicit labeled PII lines only when the value looks like that PII (C2, C3)
    result = _redact_labeled_pii_lines(result)
    # Strip birth dates (inline, value-then-label, or adjacent line)
    result = _DOB_LABEL_THEN_NEXT_LINE_RE.sub("", result)
    result = _DOB_VALUE_THEN_LABEL_RE.sub("", result)
    result = _DOB_INLINE_LABEL_RE.sub("", result)

    # Strip emails (standard + obfuscated), URLs, bare personal domains in contact lines,
    # phones, street/VN addresses, IDs, IM handles, inline age/gender
    result = _EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _OBFUSCATED_EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _URL_RE.sub("[REDACTED_URL]", result)
    result = _redact_bare_personal_domains(result)
    result = _redact_phones(result)
    result = _VN_ADDRESS_RE.sub("[REDACTED_ADDRESS]", result)
    result = _STREET_ADDRESS_RE.sub("[REDACTED_ADDRESS]", result)
    result = _INLINE_ID_RE.sub("[REDACTED_ID]", result)
    result = _INLINE_IM_RE.sub("[REDACTED_URL]", result)
    result = _INLINE_AGE_RE.sub("[REDACTED_AGE]", result)
    result = _INLINE_GENDER_RE.sub("[REDACTED_GENDER]", result)
    result = _redact_contact_handles_and_ages(result)

    # Strip known candidate names (case-insensitive, diacritic-stripped, and initial forms).
    for name in extra_names or []:
        for variant in _build_name_variants(name):
            if _CJK_CHAR_RE.search(variant) or _HANGUL_CHAR_RE.search(variant):
                result = re.sub(re.escape(variant), "[REDACTED_NAME]", result)
            else:
                result = re.sub(
                    rf"(?i)(?<![\w\u0300-\u036f]){re.escape(variant)}(?![\w\u0300-\u036f])",
                    "[REDACTED_NAME]",
                    result,
                )

    # Collapse excessive blank lines and spaces
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in result.splitlines()]
    collapsed: list[str] = []
    prev_blank = False
    for line in lines:
        if not line:
            if not prev_blank and collapsed:
                collapsed.append("")
            prev_blank = True
        else:
            collapsed.append(line)
            prev_blank = False
    return "\n".join(collapsed).strip()
