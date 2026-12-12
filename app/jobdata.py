"""The home page's job feed as static JSON shards, plus the filter rules it uses.

No server answers job queries any more: the home page embeds the first page of
jobs, and "Load more" / filters read `data/jobs-<n>.json`. Shard 0 is small so
the first fetch is quick; later shards hold SHARD_ROWS jobs each. Each shard is
self-contained, with its own string tables:

    {"v": 1, "c": [companies], "l": [locations], "f": [functions], "s": [sources],
     "u": [url prefixes], "j": [[id, title, c, l, f, s, u, url_rest, fortune500], ...]}

where c/l/f/s/u are indexes into the tables and url = u[i] + url_rest.
static/jobs.js decodes shards and applies the same filters as filter_jobs() here.
"""
from . import sourcer

FIRST_SHARD_ROWS = 1000
SHARD_ROWS = 5000
HOME_PAGE_SIZE = 50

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


def norm(text):
    return " ".join((text or "").lower().replace("-", " ").split())


def _groups(names, terms):
    """[{"keys": [...], "terms": [...]}]: typing any key also searches every term."""
    return [{"keys": sorted({norm(slug), norm(names[slug]), *(norm(t) for t in alts)}), "terms": alts}
            for slug, alts in terms.items()]


ROLE_GROUPS = _groups(ROLE_SLUGS, ROLE_TERMS)
LOCATION_GROUPS = _groups(LOCATION_SLUGS, LOCATION_TERMS)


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
    """The home page filters, answered from SQLite (the reference for static/jobs.js)."""
    return sourcer.search_jobs(function=expand(function, ROLE_GROUPS),
                               location=expand(location, LOCATION_GROUPS), path=path)


def _split_url(url):
    cut = url.rfind("/") + 1
    return url[:cut], url[cut:]


def encode(jobs):
    tables = {k: {} for k in "clfsu"}

    def idx(table, value):
        return tables[table].setdefault(value or "", len(tables[table]))

    rows = []
    for j in jobs:
        prefix, rest = _split_url(j["url"])
        rows.append([j["id"], j["title"], idx("c", j["company"]), idx("l", j["location"]),
                     idx("f", j["function"]), idx("s", j["source"]), idx("u", prefix), rest,
                     1 if j["fortune500"] else 0])
    return {"v": 1, **{k: list(t) for k, t in tables.items()}, "j": rows}


def decode(shard):
    """Inverse of encode() (used by tests; static/jobs.js does the same in the browser)."""
    c, l, f, s, u = (shard[k] for k in "clfsu")
    return [{"id": r[0], "title": r[1], "company": c[r[2]], "location": l[r[3]], "function": f[r[4]],
             "source": s[r[5]], "url": u[r[6]] + r[7], "fortune500": bool(r[8])} for r in shard["j"]]


def shards(path=None):
    """Every job, newest first (the home page order), split into encoded shards."""
    jobs = sourcer.search_jobs(path=path)
    out, start, size = [], 0, FIRST_SHARD_ROWS
    while start < len(jobs) or not out:
        out.append(encode(jobs[start:start + size]))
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
