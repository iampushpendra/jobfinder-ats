"""The home page's job feed as static JSON shards, the filter rules it uses, and job detail pages.

No server answers job queries: the home page embeds the first page of jobs, and
"Load more" / filters read `data/jobs-<n>.json`. Shard 0 is small so the first
fetch is quick; later shards hold SHARD_ROWS jobs each. Each shard is
self-contained, with its own string tables:

    {"v": 2, "c": [companies], "l": [locations], "f": [functions], "s": [sources],
     "u": [url prefixes], "j": [row, ...]}

    row = [id, title, c, l, f, s, u, url_rest, fortune500, posted, first_seen, kind, key,
           (exp_min, exp_max, lpa_min, lpa_max)]

c/l/f/s/u are indexes into the tables and url = u[i] + url_rest. posted and
first_seen are Unix seconds (posted falls back to first_seen), kind indexes
DATE_KINDS, key is the detail page key ("" when the job has no page), and the
four optional numbers (years of experience, salary in INR lakhs) are present only
when the source had them.

static/jobs.js decodes shards and applies filter_rows() below in the browser;
test_static.py checks the two give the same answers.
"""
import hashlib
import os
import re
from functools import lru_cache
from datetime import datetime, timedelta, timezone

from . import sourcer

FIRST_SHARD_ROWS = 1000
SHARD_ROWS = 5000
HOME_PAGE_SIZE = 50
SHARD_VERSION = 2

# Job detail pages (/jobs/<slug>-<key>) are written for a capped, prioritised
# subset: Cloudflare's free plan allows 20,000 static files and the rest of the
# site needs a few hundred. scripts/build_static.py fails if the total would pass
# its own limit.
JOB_PAGE_CAP = int(os.environ.get("JOB_PAGE_CAP", "15000"))
VALID_DAYS = 30           # JobPosting validThrough: build date + this

# Substrings a role page matches in job titles or functions ("product manag" also
# catches the "Product Management" function jobfinder rows carry).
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

LOCATION_SLUGS = {
    "remote": "Remote",
    "san-francisco": "San Francisco, CA",
    "new-york": "New York, NY",
    "seattle": "Seattle, WA",
    "austin": "Austin, TX",
    "london": "London",
    "bengaluru": "Bengaluru, India",
    "dublin": "Dublin",
    "toronto": "Toronto",
}
# City-name substrings (plus aliases) a location page matches.
LOCATION_TERMS = {
    "remote": ["remote"],
    "san-francisco": ["san francisco"],
    "new-york": ["new york"],
    "seattle": ["seattle"],
    "austin": ["austin"],
    "london": ["london"],
    "bengaluru": ["bengaluru", "bangalore"],
    "dublin": ["dublin"],
    "toronto": ["toronto"],
}
# Aliases the home page's "where" box knows beyond the location pages: (keys typed, terms searched).
EXTRA_LOCATION_ALIASES = [
    (["gurugram", "gurgaon"], ["gurugram", "gurgaon"]),
    (["mumbai", "bombay"], ["mumbai", "bombay"]),
    (["chennai", "madras"], ["chennai", "madras"]),
    (["delhi ncr", "ncr", "delhi"], ["delhi", "gurugram", "gurgaon", "noida"]),
    (["india"], ["india", "bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "gurugram", "gurgaon",
                 "noida", "delhi", "chennai", "kolkata", "ahmedabad"]),
]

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
    ["intern", r"\b(intern|internship|graduate|new grad|entry|junior|jr|trainee|apprentice|associate|apm|fresher|campus)\b"],
]
MODES = [("remote", "Remote"), ("hybrid", "Hybrid"), ("onsite", "On-site")]
POSTED_WINDOWS = [1, 3, 7, 30]   # days; 1 = last 24 hours


def norm(text):
    return " ".join((text or "").lower().replace("-", " ").split())


def _groups(names, terms):
    """[{"keys": [...], "terms": [...]}]: typing any key also searches every term."""
    return [{"keys": sorted({norm(slug), norm(names[slug]), *(norm(t) for t in alts)}), "terms": alts}
            for slug, alts in terms.items()]


ROLE_GROUPS = _groups(ROLE_SLUGS, ROLE_TERMS)
LOCATION_GROUPS = _groups(LOCATION_SLUGS, LOCATION_TERMS) + [
    {"keys": sorted(norm(k) for k in keys), "terms": terms} for keys, terms in EXTRA_LOCATION_ALIASES]


def expand(query, groups):
    """The substrings a filter box searches for: the query itself plus its aliases.

    "bangalore" also finds Bengaluru, "product manager" also finds the
    "Product Management" function, as the role and location pages do.
    """
    q = (query or "").strip().lower()
    if not q:
        return []
    terms, key = [q], norm(q)
    for g in groups:
        if key in g["keys"]:
            terms += [t for t in g["terms"] if t not in terms]
    return terms


def filter_jobs(function="", location="", path=None):
    """Role + location filters answered from SQLite (the role and location page rules)."""
    return sourcer.search_jobs(function=expand(function, ROLE_GROUPS),
                               location=expand(location, LOCATION_GROUPS), path=path)


# ── Per-job derived fields (static/jobs.js has the same functions) ──

def level(title):
    t = title or ""
    for name, pattern in LEVEL_RULES:
        if re.search(pattern, t, re.I | re.A):
            return name
    return "mid"


def work_mode(title, location):
    """remote / hybrid / onsite from the location text (and the title), "" when unknown."""
    text = f"{location or ''} {title or ''}".lower()
    if "hybrid" in text:
        return "hybrid"
    if re.search(r"remote|work from home|wfh|anywhere|telecommute", text):
        return "remote"
    loc = (location or "").strip().lower()
    if not loc or loc == "location not specified" or _MULTI_RE.match(loc):
        return ""  # "3 Locations": could be anything
    return "onsite"


def _num_text(n):
    return str(int(n)) if float(n) == int(n) else f"{n:g}"


def exp_text(lo, hi):
    if not lo:
        return ""
    if not hi or hi == lo:
        return f"{_num_text(lo)}{'' if hi else '+'} yrs"
    return f"{_num_text(lo)}-{_num_text(hi)} yrs"


def lpa_text(lo, hi):
    if not lo:
        return ""
    if not hi or hi == lo:
        return f"₹{_num_text(lo)} LPA"
    return f"₹{_num_text(lo)}-{_num_text(hi)} LPA"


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
    """'Posted today', 'Updated 3d ago', 'Found 30+ days ago' (Workday says only "30+ days")."""
    verb = DATE_VERBS.get(kind, "Posted")
    if not ts:
        return ""
    d = age_days(ts, now)
    if d == 0:
        return f"{verb} today"
    return f"{verb} 30+ days ago" if d >= 30 else f"{verb} {d}d ago"


def abs_date(ts):
    """'11 Dec 2026' (UTC), the tooltip next to the relative label."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%-d %b %Y") if ts else ""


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


def filter_rows(jobs, crit, now, roles=ROLE_GROUPS, locations=LOCATION_GROUPS):
    """Decoded shard jobs (newest first) matching crit, in display order.

    crit: q, loc, posted (days, 0 = any), exp [levels], mode [modes], co, f500, sort.
    """
    q, co = crit.get("q") or "", norm(crit.get("co"))
    loc_terms = expand(crit.get("loc"), locations)
    window = int(crit.get("posted") or 0) * 86400
    levels, modes = set(crit.get("exp") or []), set(crit.get("mode") or [])
    out = []
    for j in jobs:
        if window and now - j["posted"] > window:
            continue
        if crit.get("f500") and not j["fortune500"]:
            continue
        if co and co not in norm(j["company"]):
            continue
        if loc_terms and not any(t in (j["location"] or "").lower() for t in loc_terms):
            continue
        if levels and level(j["title"]) not in levels:
            continue
        if modes and work_mode(j["title"], j["location"]) not in modes:
            continue
        if not keyword_match(j, q, roles):
            continue
        out.append(j)
    if (crit.get("sort") or ("relevance" if q.strip() else "recent")) == "relevance" and q.strip():
        out.sort(key=lambda j: -relevance(j, q))  # stable: ties stay newest first
    return out


# ── Locations for JobPosting structured data ──────────────────────

_COUNTRIES = {  # code: [country names, then towns/states that imply it]
    "IN": ["india", "ind", "bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "gurugram", "gurgaon",
           "noida", "new delhi", "delhi", "chennai", "kolkata", "ahmedabad", "karnataka", "maharashtra",
           "telangana", "haryana", "tamil nadu"],
    "US": ["united states", "united states of america", "usa", "us", "u.s.", "california",
           "new york", "texas", "washington", "massachusetts", "illinois", "colorado", "florida",
           "virginia", "north carolina", "oregon", "michigan", "ohio", "pennsylvania", "new jersey", "arizona",
           "minnesota", "utah", "tennessee", "missouri", "wisconsin", "maryland", "connecticut",
           "san francisco", "seattle", "austin", "boston", "chicago", "los angeles", "denver", "atlanta",
           "dallas", "houston", "san jose", "san diego", "mountain view", "palo alto", "sunnyvale",
           "menlo park", "redmond", "cupertino", "san mateo", "nyc", "new york city", "brooklyn",
           "long beach", "costa mesa", "foster city", "beaverton", "pittsburgh", "philadelphia",
           "miami", "phoenix", "salt lake city", "raleigh", "detroit", "irvine", "nashville"],
    "GB": ["united kingdom", "uk", "england", "scotland", "london", "manchester", "edinburgh"],
    "IE": ["ireland", "dublin"],
    "CA": ["canada", "toronto", "vancouver", "montreal", "ontario", "british columbia", "quebec"],
    "SG": ["singapore"],
    "JP": ["japan", "tokyo"],
    "AU": ["australia", "sydney", "melbourne"],
    "DE": ["germany", "berlin", "munich"],
    "FR": ["france", "paris"],
    "NL": ["netherlands", "amsterdam"],
    "KR": ["south korea", "korea", "seoul"],
    "IL": ["israel", "tel aviv"],
    "BR": ["brazil", "sao paulo"],
    "MX": ["mexico", "mexico city"],
    "ES": ["spain", "madrid", "barcelona"],
    "PL": ["poland", "warsaw", "krakow"],
    "CH": ["switzerland", "zurich"],
    "SE": ["sweden", "stockholm"],
    "AE": ["united arab emirates", "uae", "dubai"],
    "PH": ["philippines", "manila"],
    "CN": ["china", "shanghai", "beijing"],
    "HK": ["hong kong"],
    "TW": ["taiwan", "taipei"],
    "CR": ["costa rica"],
}
# Segments that name only a country (dropped from addressLocality/addressRegion).
_COUNTRY_ONLY = {"india", "ind", "in", "united states", "united states of america", "usa", "us", "u.s.",
                 "united kingdom", "uk", "england", "scotland", "ireland", "canada", "japan", "australia",
                 "germany", "france", "netherlands", "south korea", "korea", "israel", "brazil", "mexico",
                 "spain", "poland", "switzerland", "sweden", "united arab emirates", "uae", "philippines",
                 "china", "taiwan", "costa rica"}
# ", IN" is left out: Indian boards use it for India, not Indiana.
_US_STATES = ("AL AK AZ AR CA CO CT DE FL GA HI ID IL IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
              "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC").split()
_COUNTRY_RE = [(code, re.compile(r"(?<![a-z])(" + "|".join(re.escape(w) for w in words) + r")(?![a-z])"))
               for code, words in _COUNTRIES.items()]
_STATE_RE = re.compile(r",\s*(" + "|".join(_US_STATES) + r")\b")
_MULTI_RE = re.compile(r"^\s*\d+\s+locations?\s*$", re.I)
_PART_SPLIT = re.compile(r"\s*(?:;|•|\|)\s*")
_SEGMENT_DROP = re.compile(r"^(remote|hybrid|on-?site|hq|\(hq\)|\d{4,6})$", re.I)


def countries(text):
    """ISO country codes a location string names, in order of first mention."""
    low = (text or "").lower()
    found = ["US"] if _STATE_RE.search(text or "") else []
    for code, rx in _COUNTRY_RE:
        if rx.search(low) and code not in found:
            found.append(code)
    return found


def is_india(location):
    return "IN" in countries(location)


def _place(part):
    """One schema.org Place from "Bengaluru, Karnataka, India", or None if it names nowhere."""
    segs = [re.sub(r"\s*\(hq\)$", "", s.strip(), flags=re.I) for s in re.split(r",|\s+-\s+", part)]
    segs = [s for s in segs if s and not _SEGMENT_DROP.match(s)]
    found = countries(part)
    named = [s for s in segs if s.lower() not in _COUNTRY_ONLY]
    if "," not in part and " - " in part:
        named.reverse()  # Workday writes "USA - California - Foster City"
    address = {"@type": "PostalAddress"}
    if named:
        address["addressLocality"] = named[0]
        if len(named) > 1:
            address["addressRegion"] = named[1]
    if len(found) == 1:
        address["addressCountry"] = found[0]
    return {"@type": "Place", "address": address} if len(address) > 1 else None


def job_location_ld(title, location):
    """The location part of a JobPosting, or None when Google's rules can't be met honestly.

    Remote jobs need a country (applicantLocationRequirements); others need a
    real place. "3 Locations" or "Location not specified" have neither.
    """
    loc = (location or "").strip()
    if not loc or loc.lower() == "location not specified" or _MULTI_RE.match(loc):
        return None
    if work_mode(title, loc) == "remote":
        found = countries(loc)
        if not found:
            return None
        return {"jobLocationType": "TELECOMMUTE",
                "applicantLocationRequirements": [{"@type": "Country", "name": c} for c in found]}
    places = [p for p in (_place(part) for part in _PART_SPLIT.split(loc)[:5]) if p]
    if not places:
        return None
    return {"jobLocation": places if len(places) > 1 else places[0]}


def employment_type(title):
    t = (title or "").lower()
    if re.search(r"\bintern(ship)?\b", t):
        return "INTERN"
    if re.search(r"\b(contract|contractor|freelance)\b", t):
        return "CONTRACTOR"
    if re.search(r"\bpart[- ]time\b", t):
        return "PART_TIME"
    return None  # unknown: omitted rather than guessed


# ── Detail pages ────────────────────────────────────────────────────

_ATS_NAMES = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workday": "Workday",
              "amazon": "Amazon careers", "apple": "Apple careers", "microsoft": "Microsoft careers",
              "netflix": "Netflix careers", "linkedin": "LinkedIn", "naukri": "Naukri"}


def apply_label(source):
    if source == "linkedin":
        return "Apply on LinkedIn"
    if source == "naukri":
        return "Apply on Naukri"
    if source in sourcer.FETCHERS:
        return "Apply on company site"
    return "Apply on job board"


@lru_cache(maxsize=1)
def company_keys():
    return {cfg["name"]: key for key, cfg in sourcer.COMPANIES.items()}


def view(job, now, paths=None):
    """Display fields for a job card (Jinja); static/jobs.js builds the same card in the browser."""
    ts = to_ts(job.get("posted")) or to_ts(job.get("first_seen"))
    kind = job.get("date_kind") or "posted"
    mode = work_mode(job["title"], job["location"])
    lvl = level(job["title"])
    return {
        "ts": ts, "kind": kind, "label": date_label(kind, ts, now), "date": abs_date(ts),
        "iso": datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat() if ts else "",
        "level": lvl, "level_label": dict(LEVELS)[lvl], "mode": mode, "mode_label": dict(MODES).get(mode, ""),
        "exp": exp_text(job.get("exp_min"), job.get("exp_max")),
        "salary": lpa_text(job.get("lpa_min"), job.get("lpa_max")),
        "detail": (paths or {}).get(job["id"]),
        "apply_label": apply_label(job["source"]),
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
    """Detail page priority: jobfinder rows and India PM roles, other India roles, the rest."""
    india = is_india(job["location"])
    pm = any(t in (job["title"] or "").lower() or t in (job["function"] or "").lower()
             for t in ROLE_TERMS["product-manager"])
    if job["source"] not in sourcer.FETCHERS or (india and pm):
        return 0
    if india:
        return 1
    return 2 if job_location_ld(job["title"], job["location"]) else 3


def detail_index(path=None, cap=None):
    """The jobs that get a detail page (newest first within each priority tier), with lookups.

    Cached per database state: the static build asks for it once per page.
    """
    path = path or sourcer.db_path()
    cap = JOB_PAGE_CAP if cap is None else cap
    stamp = (path, cap, _db_stamp(path))
    if stamp in _INDEX_CACHE:
        return _INDEX_CACHE[stamp]
    jobs = sourcer.search_jobs(path=path)  # newest first
    ranked = sorted(jobs, key=_tier)[:cap]  # stable sort keeps newest first per tier
    selected_ids = {j["id"] for j in ranked}
    picked = [j for j in jobs if j["id"] in selected_ids]
    paths, by_slug, by_company, by_role = {}, {}, {}, {}
    for j in picked:
        key = job_key(j["id"])
        p = detail_path(j["title"], j["company"], key)
        if p in by_slug:
            raise ValueError(f"detail page path collision: {p}")
        paths[j["id"]], by_slug[p[len("/jobs/"):]] = p, j
        by_company.setdefault(j["company"], []).append(j)
        role = next((slug for slug, terms in ROLE_TERMS.items()
                     if any(t in (j["title"] or "").lower() for t in terms)), None)
        j["_role"] = role
        if role:
            by_role.setdefault(role, []).append(j)
    index = {"jobs": picked, "paths": paths, "by_slug": by_slug, "by_company": by_company, "by_role": by_role}
    _INDEX_CACHE.clear()
    _INDEX_CACHE[stamp] = index
    return index


def similar(job, index, limit=4):
    """Up to `limit` newer-first jobs at the same company, then up to `limit` in the same role elsewhere."""
    same_co = [j for j in index["by_company"].get(job["company"], []) if j["id"] != job["id"]][:limit]
    same_role = [j for j in index["by_role"].get(job.get("_role"), []) if j["company"] != job["company"]][:limit]
    return same_co, same_role


def description(job, v):
    """A short, factual summary: we do not store the employer's full description."""
    bits = [f"{job['company']} is hiring a {job['title']}"]
    if job["location"] and job["location"] != "Location not specified":
        bits[0] += f" ({job['location']})"
    extra = [x for x in (v["mode_label"] if v["mode"] in ("remote", "hybrid") else "", v["exp"] and
                         f"{v['exp']} experience", v["salary"]) if x]
    src = _ATS_NAMES.get(job["source"], "a job board")
    when = {"posted": "posted", "updated": "last updated", "found": "first listed"}[v["kind"]]
    text = bits[0] + "." + (f" {', '.join(extra)}." if extra else "")
    text += f" This role was {when} on {v['date']} via {src}. The full job description and application are on the employer's posting."
    return text


def job_posting_ld(job, v, now, base_url):
    """schema.org JobPosting for a detail page, or None if a required field is missing.

    Follows Google's guidelines: only facts we have; validThrough is the build
    date + VALID_DAYS (pages are rebuilt nightly and removed when the job goes).
    """
    where = job_location_ld(job["title"], job["location"])
    if not where or not v["ts"]:
        return None
    # The earliest date we know: for Greenhouse rows still holding updated_at, our first sighting may be earlier.
    first = to_ts(job.get("first_seen"))
    posted = min(v["ts"], first) if v["kind"] == "updated" and first else v["ts"]
    ld = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": job["title"],
        "description": f"<p>{_html_escape(description(job, v))}</p>",
        "datePosted": datetime.fromtimestamp(posted, tz=timezone.utc).isoformat(timespec="seconds"),
        "validThrough": (datetime.fromtimestamp(now, tz=timezone.utc) + timedelta(days=VALID_DAYS))
        .isoformat(timespec="seconds"),
        "hiringOrganization": {"@type": "Organization", "name": job["company"]},
        "directApply": False,
        "identifier": {"@type": "PropertyValue", "name": job["company"], "value": str(job["id"])},
        "url": base_url + v["detail"],
        **where,
    }
    et = employment_type(job["title"])
    if et:
        ld["employmentType"] = et
    if job.get("lpa_min"):
        value = {"@type": "QuantitativeValue", "unitText": "YEAR", "minValue": round(job["lpa_min"] * 100000)}
        if job.get("lpa_max") and job["lpa_max"] > job["lpa_min"]:
            value["maxValue"] = round(job["lpa_max"] * 100000)
        else:
            value["value"] = value.pop("minValue")
        ld["baseSalary"] = {"@type": "MonetaryAmount", "currency": "INR", "value": value}
    if job.get("exp_min"):
        ld["experienceRequirements"] = {"@type": "OccupationalExperienceRequirements",
                                        "monthsOfExperience": int(job["exp_min"] * 12)}
    return ld


def _html_escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ── Shards ──────────────────────────────────────────────────────────

def _split_url(url):
    cut = url.rfind("/") + 1
    return url[:cut], url[cut:]


def encode(jobs, paths=None):
    tables = {k: {} for k in "clfsu"}
    paths = paths or {}

    def idx(table, value):
        return tables[table].setdefault(value or "", len(tables[table]))

    rows = []
    for j in jobs:
        prefix, rest = _split_url(j["url"])
        first = to_ts(j.get("first_seen"))
        p = paths.get(j["id"])
        row = [j["id"], j["title"], idx("c", j["company"]), idx("l", j["location"]),
               idx("f", j["function"]), idx("s", j["source"]), idx("u", prefix), rest,
               1 if j["fortune500"] else 0, to_ts(j.get("posted")) or first, first,
               DATE_KINDS.index(j.get("date_kind") or "posted"), p.rsplit("-", 1)[-1].rsplit("/", 1)[-1] if p else ""]
        extra = [j.get(k) for k in ("exp_min", "exp_max", "lpa_min", "lpa_max")]
        if any(x is not None for x in extra):
            row += extra
        rows.append(row)
    return {"v": SHARD_VERSION, **{k: list(t) for k, t in tables.items()}, "j": rows}


def decode(shard):
    """Inverse of encode() (static/jobs.js decodeShard does the same in the browser)."""
    c, l, f, s, u = (shard[k] for k in "clfsu")
    out = []
    for r in shard["j"]:
        extra = r[13:17] if len(r) > 13 else [None] * 4
        out.append({"id": r[0], "title": r[1], "company": c[r[2]], "location": l[r[3]], "function": f[r[4]],
                    "source": s[r[5]], "url": u[r[6]] + r[7], "fortune500": bool(r[8]),
                    "posted": r[9], "first_seen": r[10], "kind": DATE_KINDS[r[11]], "key": r[12],
                    "exp_min": extra[0], "exp_max": extra[1], "lpa_min": extra[2], "lpa_max": extra[3]})
    return out


def shards(path=None):
    """Every job, newest first (the home page order), split into encoded shards."""
    jobs = sourcer.search_jobs(path=path)
    paths = detail_index(path)["paths"]
    out, start, size = [], 0, FIRST_SHARD_ROWS
    while start < len(jobs) or not out:
        out.append(encode(jobs[start:start + size], paths))
        start += size
        size = SHARD_ROWS
    return out


def manifest(path=None):
    """What the home page needs to find the shards: total and rows per shard."""
    total = sourcer.count_jobs(path=path)
    sizes, left, size = [], total, FIRST_SHARD_ROWS
    while left > 0 or not sizes:
        sizes.append(min(left, size))
        left -= size
        size = SHARD_ROWS
    return {"total": total, "shards": sizes}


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
