"""Software / developer job classification: role family from the title, tech stack from title + description.

Computed at read time (the sync stores nothing extra):

    family(title)            -> role family slug ("backend", "mobile", ...) or None (not a dev job)
    stacks(title, desc_html) -> sorted stack slugs ("python", "aws", ...)
    dev_jobs(path)           -> every dev job in the store, each with "_family" and "_stacks" (cached)

Word-boundary care: "Go", "Swift", "React", "Rust" and "Spark" are ordinary English words, so they
count only case-sensitively and, for Go and Swift, only next to other tech words. C and R alone are
never matched; "C/C++" counts as C++.
"""
import html
import re

from . import jobdata, sourcer

# ── Role families (first match wins: specific before general) ─────
FAMILIES = [
    ("mobile", "Mobile (iOS / Android)", r"\b(ios|android|mobile)\b.*\b(engineer|developer|dev)\b|\b(ios|android) (engineer|developer)"),
    ("frontend", "Frontend", r"\bfront[- ]?end\b|\bui engineer\b|\bweb (engineer|developer)\b"),
    ("full-stack", "Full Stack", r"\bfull[- ]?stack\b"),
    ("backend", "Backend", r"\bback[- ]?end\b|\bserver[- ]side\b|\bapi engineer\b"),
    ("data-engineering", "Data Engineering", r"\b(data|analytics|etl|big data) engineer|\bdata platform engineer"),
    ("ml-ai", "Machine Learning & AI",
     r"\bmachine learning\b|\bml (engineer|ops|infrastructure|platform|systems)\b|\bmlops\b|\b(ai|genai|llm) (engineer|developer)\b"
     r"|\bdeep learning\b|\bcomputer vision\b|\bnlp engineer\b|\bresearch engineer\b|\bapplied (ai|ml) engineer"),
    ("devops-sre", "DevOps, SRE & Platform",
     r"\bdevops\b|\bdevsecops\b|\bsite reliability\b|\bsre\b|\b(platform|infrastructure|infra|cloud|production|build|release) engineer|\bsoftware reliability"),
    ("security", "Security Engineering",
     r"\b(security|appsec|application security|product security|cloud security|detection|offensive security) (software )?(engineer|developer|architect)"
     r"|\bpenetration tester\b|\bred team"),
    ("qa", "QA & Test Automation", r"\bsdet\b|\bqa (engineer|automation|analyst)\b|\b(test|quality) automation\b"
     r"|\bsoftware (test|quality|qa) engineer|\bsoftware development engineer in test\b|\bquality assurance engineer"),
    ("embedded", "Embedded & Firmware", r"\bembedded (software|systems|engineer|developer|firmware|linux)\b|\bfirmware\b"),
    ("software-engineering", "Software Engineering",
     r"\bsoftware (engineer|developer|development engineer|engineering|architect)\b|\bswe\b|\bprogrammer\b"
     r"|\b(java|python|golang|\.net|c\+\+|c#|ruby|scala|rust|kotlin|node(\.js)?|react) (engineer|developer)\b"
     r"|\bdeveloper\b|\bengineering manager\b|\bstaff engineer\b|\bprincipal engineer\b|\bdistributed systems\b"),
]
FAMILY_NAMES = {slug: name for slug, name, _ in FAMILIES}
_FAMILY_RX = [(slug, re.compile(rx, re.I)) for slug, _, rx in FAMILIES]
# Titles that look technical but are not software jobs (checked before the families).
_NOT_DEV = re.compile(
    r"\b(sales|solutions?|presales|pre-sales|customer|field|support|success|recruit\w*|sourcer|talent|account|"
    r"business|real estate|property|land|mechanical|electrical|civil|chemical|structural|manufacturing|process|"
    r"hardware|facilities|maintenance|construction|environmental|nurse|pharmac\w*|sales engineer|marketing|"
    r"technician|clinical|biomedical|manufacturing|test technician|developer relations|devrel|advocate|"
    r"instructional|curriculum|course|content|community|business developer|product manager|program manager|"
    r"project manager|designer|counsel|attorney|analyst|asic|fpga|silicon|optics?|optical|photonics|rf|antenna|"
    r"mfg|analog|layout|packaging|physical design|design verification|validation engineer)\b", re.I)
_FIRMWARE_OK = re.compile(r"\b(firmware|embedded)\b", re.I)


def family(title):
    """Role family slug for a software job title, or None."""
    t = title or ""
    if _NOT_DEV.search(t) and not (_FIRMWARE_OK.search(t) and re.search(r"hardware|electrical", t, re.I)):
        return None
    return next((slug for slug, rx in _FAMILY_RX if rx.search(t)), None)


# ── Stacks ──────────────────────────────────────────────────────────
_LANGS = r"Python|Java|Rust|C\+\+|Ruby|Kotlin|Scala|TypeScript|JavaScript|Node(?:\.js)?|C#|Elixir|Haskell|Swift"
STACKS = [  # (slug, display name, kind, pattern, case-sensitive)
    ("python", "Python", "language", r"\bpython\b", False),
    ("java", "Java", "language", r"\bjava\b(?![- ]?script)", False),
    ("javascript", "JavaScript", "language", r"\bjavascript\b|\bES6\b", False),
    ("typescript", "TypeScript", "language", r"\btypescript\b", False),
    ("go", "Go", "language",
     r"\b[Gg]olang\b|\bGOLANG\b|\bGo (?:developer|engineer|programming|services|microservices|language)\b"
     r"|(?:" + _LANGS + r")[ ,/]+(?:and |or )?Go\b(?![-'])|\bGo[ ,/]+(?:and |or )?(?:" + _LANGS + r")\b", True),
    ("rust", "Rust", "language", r"\bRust\b(?!\s+Belt)", True),
    ("cpp", "C++", "language", r"c\+\+|\bC/C\+\+", False),
    ("csharp", "C# / .NET", "language", r"(?<![\w])c#|\.net\b(?! income)", False),
    ("ruby", "Ruby", "language", r"\bruby\b|\brails\b", False),
    ("kotlin", "Kotlin", "language", r"\bkotlin\b", False),
    ("swift", "Swift", "language", r"\bSwift(?:UI)?\b(?=.{0,80}\b(?:iOS|Xcode|Objective-C|Kotlin|UIKit|SwiftUI|Apple)\b)"
                                    r"|\b(?:iOS|Xcode|Objective-C|UIKit)\b.{0,80}\bSwift\b|\bSwiftUI\b", True),
    ("scala", "Scala", "language", r"\bscala\b", False),
    ("php", "PHP", "language", r"\bphp\b", False),
    ("sql", "SQL", "language", r"\bsql\b|\bpostgres(?:ql)?\b|\bmysql\b", False),
    ("react", "React", "framework", r"\bReact(?:\.js|JS)?\b(?! to\b)|\breact native\b", True),
    ("angular", "Angular", "framework", r"\bAngular(?:JS)?\b", True),
    ("vue", "Vue", "framework", r"\bVue(?:\.js)?\b", True),
    ("nodejs", "Node.js", "framework", r"\bnode\.?js\b", False),
    ("django", "Django", "framework", r"\bdjango\b", False),
    ("spring", "Spring", "framework", r"\bSpring (?:Boot|Framework|MVC|Cloud)\b", True),
    ("aws", "AWS", "cloud", r"\bAWS\b|amazon web services", False),
    ("gcp", "Google Cloud", "cloud", r"\bGCP\b|google cloud", False),
    ("azure", "Azure", "cloud", r"\bazure\b", False),
    ("kubernetes", "Kubernetes", "cloud", r"\bkubernetes\b|\bk8s\b", False),
    ("docker", "Docker", "cloud", r"\bdocker\b", False),
    ("terraform", "Terraform", "cloud", r"\bterraform\b", False),
    ("kafka", "Kafka", "data", r"\bkafka\b", False),
    ("spark", "Spark", "data", r"\bApache Spark\b|\bSpark\b(?=.{0,40}\b(?:Hadoop|Kafka|Scala|PySpark|Databricks|SQL|Flink|Airflow)\b)|\bPySpark\b", True),
    ("pytorch", "PyTorch", "ml", r"\bpytorch\b", False),
    ("tensorflow", "TensorFlow", "ml", r"\btensorflow\b", False),
    ("llm", "LLMs", "ml", r"\bLLMs?\b|large language models?", True),
]
STACK_NAMES = {slug: name for slug, name, *_ in STACKS}
_STACK_RX = [(slug, re.compile(rx, 0 if cs else re.I)) for slug, _, _, rx, cs in STACKS]
_TAGS = re.compile(r"<[^>]+>")


def plain(desc_html):
    return html.unescape(_TAGS.sub(" ", desc_html or ""))


def stacks(title, desc_html=""):
    text = f"{title or ''} . {plain(desc_html)}"
    return sorted(slug for slug, rx in _STACK_RX if rx.search(text))


# ── The dev job set ─────────────────────────────────────────────────

_CACHE = {}


def dev_jobs(path=None):
    """Every software job in the store (search_jobs rows, newest first) with "_family" and "_stacks"."""
    path = path or sourcer.db_path()
    stamp = (path, jobdata._db_stamp(path))
    if stamp in _CACHE:
        return _CACHE[stamp]
    out = []
    for j in sourcer.search_jobs(path=path):
        fam = family(j["title"])
        if fam:
            out.append(dict(j, _family=fam))
    descs = {}
    if out:
        conn = sourcer._connect(path)
        ids = [j["id"] for j in out]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            descs.update(conn.execute(f"SELECT id, description FROM jobs WHERE id IN ({','.join('?' * len(chunk))})",
                                      chunk).fetchall())
        conn.close()
    for j in out:
        j["_stacks"] = stacks(j["title"], descs.get(j["id"]) or "")
    _CACHE.clear()
    _CACHE[stamp] = out
    return out
