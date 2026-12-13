"""The home page's job feed as static JSON shards, the filter rules it uses, and job detail pages.

No server answers job queries: the home page embeds the first page of jobs, and
"Load more" / filters read `data/jobs-<n>.json`. Shard 0 is small so the first
fetch is quick; later shards hold SHARD_ROWS jobs each. The software jobs alone
are also written as `data/dev-<n>.json` (same format), so the "Software jobs" and
stack filters download only those. Each shard is self-contained, with its own
string tables:

    {"v": 4, "c": [companies], "l": [locations], "f": [functions], "s": [sources],
     "u": [[b, segment], ...] (url template heads = b[i] + segment), "b": [url bases], "g": [geo tags],
     "p": [id prefixes], "t": [first_seen],
     "d": [dev families], "k": [stack slugs], "j": [row, ...]}

    row = [p, native_id, title, c, l, f, s, u, url_rest, fortune500, t, posted_delta, kind, key,
           g, mode, visa, d, stacks, (pay_min, pay_max, pay_unit)]

id = p[i] + native_id. url = u[i] + url_rest, then "`" becomes the native id, "^" the
title in Workday's slug style and "|" in lowercase-slug style (Amazon, Apple); u = -1 means
url_rest is the whole URL as is. first_seen = t[i] (Unix seconds; each sync stamps its rows
with one time) and posted = first_seen - posted_delta. kind indexes DATE_KINDS, key is the
detail page key ("" when the job has no page), g the job's state/metro tags
(" ca san-francisco "), mode indexes MODE_CODES, visa VISA_CODES, d is 1 + the index of the
job's software family in "d" (0: not a software job) and stacks a bitmask over "k". The three
pay numbers (pay_unit indexes PAY_UNITS) are present only when the posting states pay.
Descriptions are never in shards.

static/jobs.js decodes shards and applies filter_rows() below in the browser;
test_static.py checks the two give the same answers.
"""
import hashlib
import os
import re
from functools import lru_cache
from datetime import datetime, timezone

from . import enrich, geo, sourcer

FIRST_SHARD_ROWS = 1000
SHARD_ROWS = 5000
HOME_PAGE_SIZE = 50
SHARD_VERSION = 4

# Job detail pages (/jobs/<slug>-<key>) are written for a capped, prioritised
# subset: Cloudflare's free plan allows 20,000 static files and the rest of the
# site needs a few hundred. scripts/build_static.py fails if the total would pass
# its own limit.
JOB_PAGE_CAP = int(os.environ.get("JOB_PAGE_CAP", "15000"))
LOCATION_MIN_JOBS = int(os.environ.get("LOCATION_MIN_JOBS", "15"))  # a location page needs this many jobs

# Substrings a role page matches in job titles or functions ("product manag" also
# catches the "Product Management" function).
ROLE_SLUGS = {
    "software-engineer": "Software Engineer",
    "product-manager": "Product Manager",
    "data-scientist": "Data Scientist",
    "product-designer": "Product Designer",
    "backend-engineer": "Backend Engineer",
    "frontend-engineer": "Frontend Engineer",
    "devops-engineer": "DevOps Engineer",
    "program-manager": "Program Manager",
    "marketing-manager": "Marketing Manager",
    "sales-representative": "Sales Representative",
}
ROLE_TERMS = {
    "software-engineer": ["software engineer", "software development engineer", "software developer"],
    "product-manager": ["product manag"],
    "data-scientist": ["data scien"],
    "product-designer": ["product design"],
    "backend-engineer": ["backend", "back-end", "back end"],
    "frontend-engineer": ["frontend", "front-end", "front end"],
    "devops-engineer": ["devops", "site reliability"],
    "program-manager": ["program manag"],
    "marketing-manager": ["marketing manag"],
    "sales-representative": ["sales rep", "account executive"],
}

# Location pages: US metros, states and remote. slug -> (name, geo tag). A page is built
# only when it has LOCATION_MIN_JOBS jobs (else the URL is a plain 404).
METRO_NAMES = {slug: name for slug, name, _ in geo.METROS}
LOCATION_SLUGS = {"remote": ("Remote (US)", "remote")}
LOCATION_SLUGS.update({slug: (name, slug) for slug, name, _ in geo.METROS})
for _code, _name in geo.US_STATES.items():
    if _code == "DC":
        continue  # the Washington, D.C. area page covers it
    _slug = geo.STATE_SLUGS[_code] + ("-state" if geo.STATE_SLUGS[_code] in LOCATION_SLUGS else "")
    LOCATION_SLUGS[_slug] = (_name, _code.lower())
# What the "where" box understands besides plain text: typed names -> geo tags.
METRO_ALIASES = {
    "san-francisco": ["sf", "san francisco", "bay area", "sf bay area", "san francisco bay area",
                      "silicon valley", "south bay", "east bay", "peninsula"],
    "new-york": ["nyc", "new york", "new york city", "ny metro", "new york metro", "tri state"],
    "los-angeles": ["la", "los angeles", "socal", "southern california", "orange county", "oc"],
    "washington-dc": ["dc", "d c", "washington dc", "washington d c", "dmv", "northern virginia", "nova"],
    "dallas": ["dfw", "dallas fort worth", "dallas", "fort worth"],
    "minneapolis": ["twin cities", "msp", "minneapolis st paul", "st paul"],
    "raleigh": ["research triangle", "triangle", "rtp", "raleigh durham"],
    "salt-lake-city": ["slc", "silicon slopes", "salt lake"],
    "seattle": ["seattle", "puget sound", "greater seattle"],
    "boston": ["boston", "greater boston"],
    "st-louis": ["st louis", "saint louis", "stl"],
    "las-vegas": ["vegas", "las vegas"],
    "kansas-city": ["kc", "kansas city"],
}
US_WIDE = {"us", "usa", "u s", "u s a", "united states", "united states of america", "america",
           "nationwide", "anywhere in the us"}


def norm(text):
    return " ".join((text or "").lower().replace("-", " ").replace(".", " ").replace(",", " ").split())


def _location_groups():
    groups = []
    for slug, (name, tag) in LOCATION_SLUGS.items():
        keys = {norm(slug), norm(name)}
        if tag == "remote":
            keys |= {"remote", "remote us", "remote usa", "work from home", "wfh"}
        elif len(tag) == 2:  # a state: its name and two-letter code
            keys |= {tag, norm(name), f"{norm(name)} state"}
            if slug.endswith("-state"):
                keys.discard(norm(name))  # "new york" is the city; "ny" or "new york state" is the state
        else:
            keys |= {norm(a) for a in METRO_ALIASES.get(slug, [])}
            if slug != "washington-dc":
                keys.add(norm(name.split(",")[0].split("-")[0]))
        groups.append({"keys": sorted(keys), "geo": [tag]})
    return groups


def _groups(names, terms):
    """[{"keys": [...], "terms": [...]}]: typing any key also searches every term."""
    return [{"keys": sorted({norm(slug), norm(names[slug]), *(norm(t) for t in alts)}), "terms": alts}
            for slug, alts in terms.items()]


ROLE_GROUPS = _groups(ROLE_SLUGS, ROLE_TERMS)
LOCATION_GROUPS = _location_groups()

# What a job's date means, shown on cards as "<verb> 3d ago".
DATE_KINDS = ["posted", "updated", "found"]
DATE_VERBS = {"posted": "Posted", "updated": "Updated", "found": "Found"}

# Seniority from the title: first rule that matches wins, otherwise "mid".
LEVELS = [("intern", "Intern / Entry"), ("mid", "Mid level"), ("senior", "Senior"),
          ("lead", "Lead / Staff / Principal"), ("director", "Director+")]
LEVEL_RULES = [
    ["director", r"\b(director|head|vp|svp|evp|avp|vice president|chief|cto|cpo|ceo|cfo|coo|general manager)\b"],
    ["lead", r"\b(lead|principal|staff|architect|group product manager|gpm|distinguished|fellow)\b"],
    ["senior", r"\b(senior|sr|snr|iii)\b"],
    ["intern", r"\b(intern|internship|graduate|new grad|entry|junior|jr|trainee|apprentice|associate|apm|campus)\b"],
]
MODES = [("remote", "Remote (US)"), ("hybrid", "Hybrid"), ("onsite", "On-site")]
MODE_CODES = ["", "remote", "hybrid", "onsite"]
VISA_CODES = ["", "yes", "no"]
VISA_LABELS = {"yes": "Sponsors visa", "no": "No visa sponsorship"}
PAY_UNITS = ["", "YEAR", "HOUR"]
PAY_STEPS = [50, 75, 100, 125, 150, 200]   # salary filter: $K a year and up
POSTED_WINDOWS = [1, 3, 7, 30]   # days; 1 = last 24 hours


def expand(query, groups):
    """The substrings a role box searches for: the query itself plus its aliases."""
    q = (query or "").strip().lower()
    if not q:
        return []
    terms, key = [q], norm(q)
    for g in groups:
        if key in g["keys"]:
            terms += [t for t in g["terms"] if t not in terms]
    return terms


def where_tags(query, groups=LOCATION_GROUPS):
    """Geo tags a "where" query names ("bay area" -> ["san-francisco"], "tx" -> ["tx"]),
    [] for plain text (matched against the location), None for the whole US."""
    key = norm(query)
    if not key or key in US_WIDE:
        return None
    tags = []
    for g in groups:
        if key in g["keys"]:
            tags += [t for t in g["geo"] if t not in tags]
    return tags


def where_match(job, query, groups=LOCATION_GROUPS):
    tags = where_tags(query, groups)
    if tags is None:
        return True
    if tags:
        mine = (job.get("geo") or "").split()
        return any(t in mine for t in tags)
    return query.strip().lower() in (job["location"] or "").lower()


def filter_jobs(function="", location="", path=None):
    """Role + location filters answered from SQLite (the role and location page rules)."""
    tags = where_tags(location)
    return sourcer.search_jobs(function=expand(function, ROLE_GROUPS),
                               location="" if tags is None or tags else location,
                               geo_tag=tags or "", path=path)


# ── Per-job derived fields (static/jobs.js has the same functions) ──

def level(title):
    t = title or ""
    for name, pattern in LEVEL_RULES:
        if re.search(pattern, t, re.I | re.A):
            return name
    return "mid"


_MULTI_RE = re.compile(r"^\s*\d+\s+locations?\s*$", re.I)


def work_mode(title, location, workplace=None):
    """remote / hybrid / onsite: the board's own field when it has one, else from the location text."""
    if workplace in ("remote", "hybrid", "onsite"):
        return workplace
    text = f"{location or ''} {title or ''}".lower()
    if "hybrid" in text:
        return "hybrid"
    if re.search(r"remote|work from home|wfh|anywhere|telecommute", text):
        return "remote"
    loc = (location or "").strip().lower()
    if not loc or loc == "location not specified" or _MULTI_RE.match(loc):
        return ""  # "3 Locations": could be anything
    return "onsite"


def pay_text(job):
    return enrich.salary_text(job.get("salary_min"), job.get("salary_max"), job.get("salary_unit"))


def to_ts(iso):
    if not iso:
        return 0
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return 0
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def age_days(ts, now):
    return max(0, int((now - ts) // 86400))


def date_label(kind, ts, now):
    """'Posted today', 'Updated 3d ago', 'Posted 30+ days ago' (Workday says only "30+ days")."""
    verb = DATE_VERBS.get(kind, "Posted")
    if not ts:
        return ""
    d = age_days(ts, now)
    if d == 0:
        return f"{verb} today"
    return f"{verb} 30+ days ago" if d >= 30 else f"{verb} {d}d ago"


def abs_date(ts):
    """'Dec 11, 2026' (UTC), the tooltip next to the relative label."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%b %-d, %Y") if ts else ""


def slugify(text, limit=60):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:limit].strip("-")


def job_key(job_id):
    return hashlib.sha1(str(job_id).encode("utf-8")).hexdigest()[:10]


def detail_path(title, company, key):
    slug = slugify(f"{title} {company}")
    return f"/jobs/{slug}-{key}" if slug else f"/jobs/{key}"


# ── The filter pipeline (static/jobs.js filterJobs is the browser copy) ──

def keyword_match(job, q, roles=ROLE_GROUPS):
    """Indeed's "what" box: role aliases in title/function, or every word in title + company + function."""
    if not (q or "").strip():
        return True
    title, func = (job["title"] or "").lower(), (job["function"] or "").lower()
    if any(t in func or t in title for t in expand(q, roles)):
        return True
    hay = norm(f"{job['title']} {job['company']} {job['function']}")
    return all(tok in hay for tok in norm(q).split(" "))


def relevance(job, q):
    nq, title = norm(q), norm(job["title"])
    toks = nq.split(" ") if nq else []
    score = 0
    if nq and nq in title:
        score += 4
    if toks and all(t in title for t in toks):
        score += 2
    if nq and nq in norm(job["company"]):
        score += 1
    return score


def annual_max(job):
    """The top of the pay range as a yearly amount (hourly x 2080), 0 without pay."""
    if not job.get("pay_max") and not job.get("salary_max"):
        return 0
    hi = job.get("pay_max") or job.get("salary_max")
    unit = job.get("pay_unit") or job.get("salary_unit")
    return hi * (enrich.HOURS_PER_YEAR if unit == "HOUR" else 1)


def filter_rows(jobs, crit, now, roles=ROLE_GROUPS, locations=LOCATION_GROUPS):
    """Decoded shard jobs (newest first) matching crit, in display order.

    crit: q, loc, posted (days, 0 = any), exp [levels], mode [modes], co, f500, pay ($K a year),
    visa, dev (software jobs only), fam (software family slug), stack (stack slug), sort.
    """
    q, co = crit.get("q") or "", norm(crit.get("co"))
    window = int(crit.get("posted") or 0) * 86400
    levels, modes = set(crit.get("exp") or []), set(crit.get("mode") or [])
    pay = int(crit.get("pay") or 0) * 1000
    out = []
    for j in jobs:
        if window and now - j["posted"] > window:
            continue
        if crit.get("f500") and not j["fortune500"]:
            continue
        if crit.get("visa") and j.get("visa") != "yes":
            continue
        if crit.get("dev") and not j.get("family"):
            continue
        if crit.get("fam") and j.get("family") != crit["fam"]:
            continue
        if crit.get("stack") and crit["stack"] not in (j.get("stacks") or ()):
            continue
        if pay and annual_max(j) < pay:
            continue
        if co and co not in norm(j["company"]):
            continue
        if (crit.get("loc") or "").strip() and not where_match(j, crit["loc"], locations):
            continue
        if levels and level(j["title"]) not in levels:
            continue
        if modes and j["mode"] not in modes:
            continue
        if not keyword_match(j, q, roles):
            continue
        out.append(j)
    if (crit.get("sort") or ("relevance" if q.strip() else "recent")) == "relevance" and q.strip():
        out.sort(key=lambda j: -relevance(j, q))  # stable: ties stay newest first
    return out


# ── Locations for JobPosting structured data ──────────────────────

def job_location_ld(job, mode):
    """The location part of a US JobPosting (Google's rules: remote jobs name the country
    applicants must be in; other jobs a place, at least the country)."""
    if mode == "remote":
        return {"jobLocationType": "TELECOMMUTE",
                "applicantLocationRequirements": {"@type": "Country", "name": "US"}}
    found = geo.places(job["location"])
    places = []
    for locality, region in found or [(None, None)]:
        address = {"@type": "PostalAddress"}
        if locality:
            address["addressLocality"] = locality
        if region:
            address["addressRegion"] = region
        address["addressCountry"] = "US"
        places.append({"@type": "Place", "address": address})
    return {"jobLocation": places if len(places) > 1 else places[0]}


_FULL_TIME_RE = re.compile(r"\bfull[- ]time\b", re.I)
_PART_TIME_RE = re.compile(r"\bpart[- ]time\b", re.I)


def employment_type(title, desc=""):
    """INTERN / CONTRACTOR / PART_TIME from the title, else FULL_TIME when the description says
    "full-time" and never "part-time"; None (omitted, not guessed) otherwise."""
    t = (title or "").lower()
    if re.search(r"\bintern(ship)?\b", t):
        return "INTERN"
    if re.search(r"\b(contract|contractor|freelance)\b", t):
        return "CONTRACTOR"
    if _PART_TIME_RE.search(t):
        return "PART_TIME"
    if desc and _FULL_TIME_RE.search(desc) and not _PART_TIME_RE.search(desc):
        return "FULL_TIME"
    return None


# ── Detail pages ────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def company_keys():
    return {cfg["name"]: key for key, cfg in sourcer.COMPANIES.items()}


def view(job, now, paths=None):
    """Display fields for a job card (Jinja); static/jobs.js builds the same card in the browser."""
    ts = to_ts(job.get("posted")) or to_ts(job.get("first_seen"))
    kind = job.get("date_kind") or "posted"
    mode = work_mode(job["title"], job["location"], job.get("workplace"))
    lvl = level(job["title"])
    return {
        "ts": ts, "kind": kind, "label": date_label(kind, ts, now), "date": abs_date(ts),
        "abs_label": f"{DATE_VERBS.get(kind, 'Posted')} {abs_date(ts)}" if ts else "",
        "iso": datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat() if ts else "",
        "level": lvl, "level_label": dict(LEVELS)[lvl], "mode": mode, "mode_label": dict(MODES).get(mode, ""),
        "salary": pay_text(job),
        "visa": job.get("visa") or "", "visa_label": VISA_LABELS.get(job.get("visa"), ""),
        "detail": (paths or {}).get(job["id"]),
        "apply_label": "Apply on company site",
        "company_key": company_keys().get(job["company"]),
        "first_seen": to_ts(job.get("first_seen")),
        "host": _host(job["url"]),
    }


def _host(url):
    from urllib.parse import urlsplit
    h = urlsplit(url or "").hostname or ""
    return h[4:] if h.startswith("www.") else h


_INDEX_CACHE = {}


def _db_stamp(path):
    stamp = []
    for f in (path, path + "-wal"):
        try:
            st = os.stat(f)
            stamp.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append(None)
    return tuple(stamp)


def _tier(job):
    """Detail page priority: jobs with a description first, then ones whose place we know."""
    placed = bool(geo.places(job["location"])) or work_mode(job["title"], job["location"],
                                                            job.get("workplace")) == "remote"
    return (0 if job.get("has_desc") else 2) + (0 if placed else 1)


def detail_index(path=None, cap=None):
    """The jobs that get a detail page (newest first within each priority tier), with lookups.

    Cached per database state: the static build asks for it once per page.
    """
    path = path or sourcer.db_path()
    cap = JOB_PAGE_CAP if cap is None else cap
    stamp = (path, cap, _db_stamp(path))
    if stamp in _INDEX_CACHE:
        return _INDEX_CACHE[stamp]
    jobs = sourcer.search_jobs(path=path)  # newest first, ties by company, title, id
    ranked = sorted(jobs, key=_tier)[:cap]  # stable sort keeps newest first per tier
    selected_ids = {j["id"] for j in ranked}
    picked = [j for j in jobs if j["id"] in selected_ids]
    paths, by_slug = {}, {}
    for j in picked:
        key = job_key(j["id"])
        p = detail_path(j["title"], j["company"], key)
        if p in by_slug:
            raise ValueError(f"detail page path collision: {p}")
        paths[j["id"]], by_slug[p[len("/jobs/"):]] = p, j
        j["_role"] = next((slug for slug, terms in ROLE_TERMS.items()
                           if any(t in (j["title"] or "").lower() for t in terms)), None)
    index = {"jobs": picked, "paths": paths, "by_slug": by_slug}
    _INDEX_CACHE.clear()
    _INDEX_CACHE[stamp] = index
    return index


def summary(job, v):
    """A short, factual summary for jobs without a description (and the fallback meta description)."""
    text = f"{job['company']} is hiring a {job['title']}"
    if job["location"] and job["location"] != "Location not specified":
        text += f" ({job['location']})"
    extra = [x for x in (v["mode_label"] if v["mode"] in ("remote", "hybrid") else "", v["salary"],
                         v["visa_label"]) if x]
    when = {"posted": "posted", "updated": "last updated", "found": "first listed"}[v["kind"]]
    text += "." + (f" {', '.join(extra)}." if extra else "")
    return text + (f" This role was {when} on {v['date']}." if v["date"] else "") + \
        " The full job description and application are on the employer's careers page."


def meta_description(job, v, desc):
    if desc:
        return enrich.snippet(desc, 155)
    return summary(job, v)


def job_location_page(job):
    """(slug, name) of the location page a job links to: its metro if that page exists, else its state."""
    pages = set(location_pages())
    tags = (job.get("geo") or "").split()
    by_tag = {tag: slug for slug, (_, tag) in LOCATION_SLUGS.items()}
    for want_metro in (True, False):
        for t in tags:
            slug = by_tag.get(t)
            if slug and slug in pages and (t in METRO_NAMES) == want_metro and t != "remote":
                return slug, LOCATION_SLUGS[slug][0]
    if "remote" in tags and "remote" in pages:
        return "remote", LOCATION_SLUGS["remote"][0]
    return None


def job_posting_ld(job, v, base_url, desc="", website=None):
    """schema.org JobPosting for a detail page, or None if a required field is missing.

    Follows Google's guidelines: only facts we have. Depends only on the job, never on the
    build date, so detail pages stay byte-identical between nightly builds. No validThrough:
    we don't know closing dates, and the page is removed when the job leaves its board.
    """
    if not v["ts"]:
        return None
    # The earliest date we know: for Greenhouse rows still holding updated_at, our first sighting may be earlier.
    first = to_ts(job.get("first_seen"))
    posted = min(v["ts"], first) if v["kind"] == "updated" and first else v["ts"]
    ld = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": job["title"],
        "description": desc or f"<p>{_html_escape(summary(job, v))}</p>",
        "datePosted": datetime.fromtimestamp(posted, tz=timezone.utc).isoformat(timespec="seconds"),
        "hiringOrganization": {"@type": "Organization", "name": job["company"],
                               **({"sameAs": website, "url": website} if website else {})},
        "directApply": False,
        "identifier": {"@type": "PropertyValue", "name": job["company"], "value": str(job["id"])},
        "url": base_url + v["detail"],
        **job_location_ld(job, v["mode"]),
    }
    et = employment_type(job["title"], desc)
    if et:
        ld["employmentType"] = et
    if job.get("salary_min") and job.get("salary_unit"):
        value = {"@type": "QuantitativeValue", "unitText": job["salary_unit"]}
        lo, hi = job["salary_min"], job.get("salary_max") or job["salary_min"]
        if hi > lo:
            value.update(minValue=_num(lo), maxValue=_num(hi))
        else:
            value["value"] = _num(lo)
        ld["baseSalary"] = {"@type": "MonetaryAmount", "currency": "USD", "value": value}
    return ld


def _num(x):
    return int(x) if float(x) == int(x) else round(float(x), 2)


def _html_escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ── Shards ──────────────────────────────────────────────────────────

def _split_url(url):
    cut = url.rfind("/") + 1
    return url[:cut], url[cut:]


URL_MARKS = "`^|"   # native id, Workday title slug, lowercase title slug


def wd_slug(title):
    return re.sub(r"[^A-Za-z0-9]", "-", title or "")


def lower_slug(title):
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")


def _split_id(job_id, url):
    """(prefix, native): the shortest "xx-" prefix whose remainder appears in the URL."""
    job_id = str(job_id)
    cuts = [0] + [i + 1 for i, ch in enumerate(job_id) if ch == "-"]
    for cut in cuts:
        native = job_id[cut:]
        if len(native) >= 4 and native in url:
            return job_id[:cut], native
    return "", job_id


def _template(url, native, title):
    """url with the native id and title slugs replaced by marks, or None to store it as is."""
    if any(m in url for m in URL_MARKS) or not title.isascii():
        return None
    out = url
    if len(native) >= 4 and native in out:
        out = out.replace(native, "`")
    for mark, slug in (("^", wd_slug(title)), ("|", lower_slug(title))):
        if len(slug) >= 4 and slug in out:
            out = out.replace(slug, mark)
    return out


def _fill(url, native, title):
    return url.replace("`", native).replace("^", wd_slug(title)).replace("|", lower_slug(title))


def encode(jobs, paths=None, dev=None):
    """jobs -> one shard. dev: {id: (family, [stacks])} for software jobs (tech.dev_jobs)."""
    from . import tech
    families = [x[0] for x in tech.FAMILIES]
    stack_slugs = [x[0] for x in tech.STACKS]
    tables = {k: {} for k in "clfsugptb"}
    paths, dev = paths or {}, dev or {}

    def idx(table, value):
        return tables[table].setdefault(value if value is not None else "", len(tables[table]))

    rows = []
    for j in jobs:
        prefix, native = _split_id(j["id"], j["url"])
        templ = _template(j["url"], native, j["title"])
        if templ is not None and _fill(templ, native, j["title"]) != j["url"]:
            templ = None   # a mark would expand to something else: keep the URL as is
        if templ is None or "/" not in templ:
            u, rest = -1, j["url"]
        else:
            head, rest = _split_url(templ)
            base, seg = _split_url(head[:-1])   # url heads share a base: ".../job/" + "Austin-TX/"
            u = idx("u", (idx("b", base), seg + "/"))
        first = to_ts(j.get("first_seen"))
        posted = to_ts(j.get("posted")) or first
        p = paths.get(j["id"])
        mode = work_mode(j["title"], j["location"], j.get("workplace"))
        fam, stk = dev.get(j["id"], (None, ()))
        mask = sum(1 << stack_slugs.index(x) for x in stk if x in stack_slugs)
        row = [idx("p", prefix), native, j["title"], idx("c", j["company"]), idx("l", j["location"]),
               idx("f", j["function"]), idx("s", j["source"]), u, rest,
               1 if j["fortune500"] else 0, idx("t", first), (first or 0) - (posted or 0),
               DATE_KINDS.index(j.get("date_kind") or "posted"), p.rsplit("-", 1)[-1].rsplit("/", 1)[-1] if p else "",
               idx("g", (j.get("geo") or "").strip()), MODE_CODES.index(mode),
               VISA_CODES.index(j.get("visa") or ""), families.index(fam) + 1 if fam in families else 0, mask]
        if j.get("salary_min") and j.get("salary_unit"):
            row += [_num(j["salary_min"]), _num(j.get("salary_max") or j["salary_min"]),
                    PAY_UNITS.index(j["salary_unit"])]
        rows.append(row)
    tables["u"] = {(b, seg): i for (b, seg), i in tables["u"].items()}
    return {"v": SHARD_VERSION, **{k: [list(x) if k == "u" else x for x in t] for k, t in tables.items()},
            "d": families, "k": stack_slugs,
            "j": rows}


def decode(shard):
    """Inverse of encode() (static/jobs.js decodeShard does the same in the browser)."""
    c, l, f, s, g, p, t, d, k = (shard[x] for x in "clfsgptdk")
    u = [shard["b"][b] + seg for b, seg in shard["u"]]
    out = []
    for r in shard["j"]:
        pay = r[19:22] if len(r) > 19 else [None, None, 0]
        native, title = r[1], r[2]
        url = r[8] if r[7] < 0 else _fill(u[r[7]] + r[8], native, title)
        first = t[r[10]] or None
        out.append({"id": p[r[0]] + native, "title": title, "company": c[r[3]], "location": l[r[4]],
                    "function": f[r[5]], "source": s[r[6]], "url": url, "fortune500": bool(r[9]),
                    "posted": (first or 0) - r[11] or None, "first_seen": first, "kind": DATE_KINDS[r[12]],
                    "key": r[13], "geo": g[r[14]], "mode": MODE_CODES[r[15]], "visa": VISA_CODES[r[16]],
                    "family": d[r[17] - 1] if r[17] else "",
                    "stacks": [x for i, x in enumerate(k) if r[18] >> i & 1],
                    "pay_min": pay[0], "pay_max": pay[1], "pay_unit": PAY_UNITS[pay[2]]})
    return out


def _dev_rows(path=None):
    from . import tech
    return tech.dev_jobs(path)


def _split(rows, encode_rows):
    out, start, size = [], 0, FIRST_SHARD_ROWS
    while start < len(rows) or not out:
        out.append(encode_rows(rows[start:start + size]))
        start += size
        size = SHARD_ROWS
    return out


def shards(path=None, stream="jobs"):
    """Every job (stream "jobs") or every software job ("dev"), newest first, split into encoded shards."""
    paths = detail_index(path)["paths"]
    dev_rows = _dev_rows(path)
    dev = {j["id"]: (j["_family"], j["_stacks"]) for j in dev_rows}
    rows = dev_rows if stream == "dev" else sourcer.search_jobs(path=path)
    return _split(rows, lambda chunk: encode(chunk, paths, dev))


def _sizes(total):
    sizes, left, size = [], total, FIRST_SHARD_ROWS
    while left > 0 or not sizes:
        sizes.append(min(left, size))
        left -= size
        size = SHARD_ROWS
    return sizes


def manifest(path=None):
    """What the home page needs to find the shards: total and rows per shard, for all jobs and for software jobs."""
    from . import tech
    total = sourcer.count_jobs(path=path)
    dev_total = len(_dev_rows(path))
    return {"total": total, "shards": _sizes(total), "devTotal": dev_total, "devShards": _sizes(dev_total),
            "families": [[x[0], x[1]] for x in tech.FAMILIES],
            "stacks": [[x[0], x[1]] for x in tech.STACKS]}


def new_histogram(path=None, limit=60):
    """[[first_seen, jobs], ...] for the newest first_seen values: "N new since your last visit"
    without loading every shard (each nightly sync stamps its new rows with one time)."""
    conn = sourcer._connect(path or sourcer.db_path())
    rows = conn.execute("SELECT first_seen, COUNT(*) FROM jobs GROUP BY first_seen "
                        "ORDER BY first_seen DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [[to_ts(fs), n] for fs, n in rows if to_ts(fs)]


def top_companies(path=None, limit=10, counts=None):
    return [row["company"] for row in (counts or sourcer.counts(path))["by_company"][:limit]]


_LOC_CACHE = {}


def location_counts(path=None):
    """{slug: jobs} for every location page candidate (one pass over the geo column, cached per DB state:
    job pages link their location page, and the build renders ~15,000 of them)."""
    path = path or sourcer.db_path()
    stamp = (path, _db_stamp(path), tuple(LOCATION_SLUGS))
    if stamp not in _LOC_CACHE:
        _LOC_CACHE.clear()
        _LOC_CACHE[stamp] = _location_counts(path)
    return dict(_LOC_CACHE[stamp])


def _location_counts(path):
    conn = sourcer._connect(path)
    tally = {}
    for (g,) in conn.execute("SELECT geo FROM jobs WHERE geo IS NOT NULL"):
        for t in set(g.split()):
            tally[t] = tally.get(t, 0) + 1
    conn.close()
    return {slug: tally.get(tag, 0) for slug, (_, tag) in LOCATION_SLUGS.items()}


def location_pages(path=None):
    """Location page slugs with enough jobs, biggest first."""
    counts = location_counts(path)
    return sorted((s for s, n in counts.items() if n >= LOCATION_MIN_JOBS), key=lambda s: (-counts[s], s))
