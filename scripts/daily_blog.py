#!/usr/bin/env python3
"""Write today's data-driven blog posts about US hiring from the job store, optionally publish them.

Every post is built from the US jobs we hold right now (a fresh sync of the company
careers pages): real counts, who is hiring, pay ranges where employers publish them,
seniority/team mix and a list of live openings. An LLM (OpenRouter, app/openrouter.py)
only writes the short intro, and only from the computed numbers; without a key, or when
its answer cites numbers we did not give it, a deterministic intro is used instead.

Topic picking:
  * candidate topics = role x US metro, tech jobs by metro, company roundups, remote (US)
    by team, salary roundups by role, and new this week by role;
  * skip a topic with fewer than --min-jobs distinct jobs;
  * skip a topic published within --cooldown-days, or whose slug already exists;
  * skip near-duplicates: job sets overlapping (Jaccard >= 0.5) with a post picked
    today or a recent post (its topic is re-run on today's data);
  * round-robin across topic families, biggest first, at most --target posts.

    python3 scripts/daily_blog.py                # write today's posts into content/blog
    python3 scripts/daily_blog.py --plan         # show what would be written
    python3 scripts/daily_blog.py --publish      # write, then commit + push on master
    python3 scripts/daily_blog.py --db jobs.db   # use an already-synced DB (the nightly run does)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import blog, enrich, geo, jobdata, reports, sourcer, tech  # noqa: E402

COMPANY_KEYS = {cfg["name"].lower(): key for key, cfg in sourcer.COMPANIES.items()}
JACCARD_LIMIT = 0.5
LIST_LIMIT = 25
METROS = [(slug, name) for slug, name, _ in geo.METROS]
METRO_NAMES = dict(METROS)
ROLE_PHRASES = {slug: name for slug, name in jobdata.ROLE_SLUGS.items()}
LEVELS = [  # (label, slug, plural phrase, test) — first match wins
    ("Director / Head", "director-head-of-product", "Director and Head of Product",
     r"\b(director|head|vp|vice president|chief|cpo)\b"),
    ("Lead / Principal / Group", "lead-principal-group-product-manager",
     "Lead, Principal and Group Product Manager", r"\b(principal|group|lead|staff)\b"),
    ("Senior", "senior-product-manager", "Senior Product Manager", r"\b(senior|sr)\b"),
    ("Associate / Entry", "associate-product-manager", "Associate and Entry-Level Product Manager",
     r"\b(associate|apm|junior|jr|intern|trainee|entry)\b"),
    ("Mid-level", "mid-level-product-manager", "Mid-Level Product Manager", r""),
]
SPECIALTIES = [
    ("AI Product Manager", "ai", r"\b(ai|genai|gen ai|ml|machine learning|llm|generative)\b"),
    ("Technical Product Manager", "technical", r"\b(technical|tpm)\b"),
    ("Platform Product Manager", "platform", r"\bplatform\b"),
    ("Data and Analytics Product Manager", "data", r"\b(data|analytics)\b"),
    ("Growth Product Manager", "growth", r"\bgrowth\b"),
    ("Payments and Fintech Product Manager", "fintech",
     r"payment|fintech|lending|\bloans?\b|credit|banking|\bcards?\b|wealth|insurance"),
    ("B2B and SaaS Product Manager", "b2b-saas", r"\bb2b\b|saas|enterprise"),
]
TEAMS = reports.TEAMS  # title -> team, first match wins (shared with the reports)
TEAM_ROLE_PAGES = {"Engineering": "software-engineer", "Product Management": "product-manager",
                   "Design": "product-designer", "Data & Analytics": "data-scientist",
                   "Marketing": "marketing-manager", "Sales & GTM": "sales-representative"}


# ── Job helpers ─────────────────────────────────────────────────────

def has(pattern, text):
    return bool(pattern) and re.search(pattern, (text or "").lower()) is not None


def level(title):
    return next(label for label, _, _, rx in LEVELS if not rx or has(rx, title))


def team(title):
    return reports.team(title)


def role_of(job):
    """The role page slug a job belongs to (jobdata.ROLE_TERMS), or None."""
    title, func = (job["title"] or "").lower(), (job.get("function") or "").lower()
    return next((slug for slug, terms in jobdata.ROLE_TERMS.items()
                 if any(t in title or t in func for t in terms)), None)


def is_remote(job):
    return jobdata.work_mode(job["title"], job.get("location"), job.get("workplace")) == "remote"


def geo_tags(job):
    return (job.get("geo") or "").split()


def metro_of(job):
    return next((METRO_NAMES[t] for t in geo_tags(job) if t in METRO_NAMES), None)


def annual_mid(job):
    """Midpoint of the stated pay range as a yearly amount, or None."""
    if not job.get("salary_min") or not job.get("salary_unit"):
        return None
    lo, hi = enrich.annual(job["salary_min"], job.get("salary_max") or job["salary_min"], job["salary_unit"])
    return (lo + hi) / 2


def median(values):
    v = sorted(values)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def money_k(x):
    return f"${round(x / 1000):,}K"


def posted(job):
    """The posting date, when the board gives one (Greenhouse only says when a job was last edited)."""
    if (job.get("date_kind") or "posted") != "posted":
        return None
    try:
        return datetime.fromisoformat((job.get("posted") or "").replace("Z", "+00:00")).date()
    except ValueError:
        return None


def dedupe(jobs):
    """One row per (company, title, location): the same role is often listed on several sites."""
    seen, out = set(), []
    for j in jobs:
        k = (j["company"].strip().lower(), j["title"].strip().lower(), (j.get("location") or "").lower())
        if k not in seen:
            seen.add(k)
            out.append(j)
    return out


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ── Topics ──────────────────────────────────────────────────────────

def location_pages(jobs):
    """Location page slugs that will exist for this job set (same rule as jobdata.location_pages)."""
    tally = Counter(t for j in jobs for t in set(geo_tags(j)))
    return {slug for slug, (_, tag) in jobdata.LOCATION_SLUGS.items() if tally[tag] >= jobdata.LOCATION_MIN_JOBS}


DEV_INDEX = {}   # job id -> (family, stacks) from tech.dev_jobs(db); main() fills it (titles only otherwise)
DEV_LINK_MIN = 40   # link /dev/<slug> only when it is far above the page threshold (it must still exist at build)
# Round-robin order of topic families: developer topics interleaved with the general ones.
FAMILY_ORDER = ["dev-stack", "role-metro", "dev-family", "company", "dev-stack-metro", "metro", "salary",
                "remote-us", "new-week"]


def dev_info(job):
    if job["id"] in DEV_INDEX:
        return DEV_INDEX[job["id"]]
    fam = tech.family(job["title"])
    return (fam, tech.stacks(job["title"]) if fam else [])


def topics(jobs, today):
    """Every candidate topic for today's data, developer families first in each round."""
    out = general_topics(jobs, today) + dev_topics(jobs, today)
    rank = {f: i for i, f in enumerate(FAMILY_ORDER)}
    return sorted(out, key=lambda t: rank.get(t["family"], len(rank)))  # stable within a family


def dev_topics(jobs, today):
    info = {j["id"]: dev_info(j) for j in jobs}
    fam_n = Counter(info[j["id"]][0] for j in jobs if info[j["id"]][0])
    stack_n = Counter(s for j in jobs for s in info[j["id"]][1])
    out = []

    def add(family, ident, phrase, select, tags, links, slug, about, single_city=False):
        out.append({"key": f"{family}:{ident}", "family": family, "phrase": phrase, "select": select, "about": about,
                    "tags": tags, "links": links + [("All software engineering jobs", "/dev")],
                    "single_city": single_city, "mix": "level", "salary": False, "company": None,
                    "slug": f"{slug}-{today:%B-%Y}".lower()})

    for slug, name, *_ in tech.STACKS:
        label = reports.dev_label(slug)
        link = [(f"All {label} jobs", f"/dev/{slug}")] if stack_n[slug] >= DEV_LINK_MIN else []
        add("dev-stack", slug, f"{label} Jobs in the US", lambda j, s=slug: s in info[j["id"]][1],
            [slug, "software-engineering", "us-jobs"], link, slugify(f"{label} jobs in the us"), f"{label} roles in the US")
        for mslug, mname in METROS:
            add("dev-stack-metro", f"{slug}:{mslug}", f"{label} Jobs in {mname}",
                lambda j, s=slug, m=mslug: s in info[j["id"]][1] and m in geo_tags(j),
                [slug, mslug, "software-engineering"], link, slugify(f"{label} jobs in {mname}"),
                f"{label} roles in {mname}", single_city=True)
    for slug, name, _ in tech.FAMILIES:
        if slug in reports.FAMILY_ROLE_PAGE:
            continue
        noun = reports.FAMILY_NOUN[slug]
        link = [(f"All {noun} jobs", f"/dev/{slug}")] if fam_n[slug] >= DEV_LINK_MIN else []
        add("dev-family", slug, f"{noun} Jobs in the US", lambda j, f=slug: info[j["id"]][0] == f,
            [slug, "software-engineering", "us-jobs"], link, slugify(f"{noun} jobs in the us"), f"{noun} roles in the US")
    return out


def general_topics(jobs, today):
    """The original topic families: role x metro, salary, new this week, metro, company, remote."""
    pages = location_pages(jobs)
    out = []

    def add(family, ident, phrase, select, tags, links, single_city=False, company=None, slug=None,
            about=None, mix="team", salary=False):
        out.append({"key": f"{family}:{ident}", "family": family, "phrase": phrase, "select": select,
                    "about": about or phrase.replace(" Jobs", " roles"),
                    "tags": tags, "links": links, "single_city": single_city, "mix": mix, "salary": salary,
                    "company": company, "slug": slug or f"{slugify(phrase)}-{today:%B-%Y}".lower()})

    def loc_link(slug, name):
        return [(f"All jobs in {name}", f"/locations/{slug}")] if slug in pages else []

    for rslug, rname in ROLE_PHRASES.items():
        role_link = [(f"All {rname} jobs in the US", f"/roles/{rslug}")]
        for mslug, mname in METROS:
            add("role-metro", f"{rslug}:{mslug}", f"{rname} Jobs in {mname}",
                lambda j, r=rslug, m=mslug: role_of(j) == r and m in geo_tags(j),
                [rslug, mslug, "us-jobs"], role_link + loc_link(mslug, mname), single_city=True,
                about=f"{rname} roles in {mname}", mix="level")
        add("salary", rslug, f"{rname} Salaries in the US",
            lambda j, r=rslug: role_of(j) == r and annual_mid(j),
            [rslug, "salary", "us-jobs"], role_link, about=f"{rname} roles with a published pay range",
            mix="level", salary=True, slug=f"{rslug}-salaries-in-the-us-{today:%B-%Y}".lower())
        week_start = today - timedelta(days=6)
        add("new-week", f"{rslug}:{today:%G-W%V}", f"New {rname} Jobs in the US This Week",
            lambda j, r=rslug: role_of(j) == r and (posted(j) or date.min) >= week_start,
            [rslug, "new-this-week", "us-jobs"], role_link, mix="level",
            slug=f"new-{rslug}-jobs-us-week-of-{week_start.isoformat()}",
            about=f"{rname} roles in the US first posted this week")
    for mslug, mname in METROS:
        add("metro", mslug, f"Tech Company Jobs in {mname}", lambda j, m=mslug: m in geo_tags(j),
            [mslug, "tech-companies", "us-jobs"], loc_link(mslug, mname), single_city=True,
            about=f"roles at top companies in {mname}")
    for key, cfg in sourcer.COMPANIES.items():
        add("company", key, f"{cfg['name']} Is Hiring in the US: Open Roles by Team",
            lambda j, c=cfg["name"]: j["company"] == c,
            [key, "tech-companies", "us-jobs"], [(f"All {cfg['name']} jobs in the US", f"/companies/{key}")],
            company=cfg["name"], slug=f"{key}-is-hiring-in-the-us-open-roles-by-team-{today:%B-%Y}".lower(),
            about=f"US roles at {cfg['name']}")
    remote_links = [("All remote (US) roles", "/locations/remote")]
    add("remote-us", "all", "Remote Jobs in the US at Top Companies", is_remote,
        ["remote", "us-jobs"], remote_links, about="remote roles open to US candidates", single_city=True)
    for team_name in ("Engineering", "Sales & GTM", "Product Management", "Research & ML", "Design",
                      "Data & Analytics", "Marketing"):
        add("remote-us", slugify(team_name), f"Remote {team_name} Jobs in the US",
            lambda j, t=team_name: is_remote(j) and team(j["title"]) == t,
            ["remote", slugify(team_name), "us-jobs"], remote_links,
            about=f"remote {team_name} roles open to US candidates", single_city=True)
    return out


def published(out_dir):
    """Posts already on disk: [{topic, date, slug}]."""
    return [{"topic": p.get("topic"), "date": p["date"], "slug": p["slug"]}
            for p in blog.markdown_posts(str(out_dir))]


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def plan(jobs, today, done, target=10, min_jobs=5, cooldown_days=30, per_family=2):
    """Pick today's topics. Returns (picked, skipped) where picked items carry their jobs."""
    candidates = topics(jobs, today)
    by_key = {t["key"]: t for t in candidates}
    since = (today - timedelta(days=cooldown_days)).isoformat()
    recent = {p["topic"] for p in done if p["topic"] and p["date"] >= since}
    slugs = {p["slug"] for p in done}
    ids = lambda t: {j["id"] for j in dedupe(filter(t["select"], jobs))}  # noqa: E731
    recent_sets = [ids(by_key[k]) for k in recent if k in by_key]

    skipped, families = [], {}
    for t in candidates:
        t["jobs"] = dedupe(filter(t["select"], jobs))
        if t["key"] in recent or t["slug"] in slugs:
            skipped.append((t["key"], "published recently"))
        elif t["company"] and sum(map(t["select"], jobs)) >= sourcer.company_cap(t["company"]):
            skipped.append((t["key"], "board truncated at the per-company fetch cap"))
        elif len(t["jobs"]) < min_jobs:
            skipped.append((t["key"], f"thin data ({len(t['jobs'])} jobs)"))
        else:
            families.setdefault(t["family"], []).append(t)
    for group in families.values():
        group.sort(key=lambda t: len(t["jobs"]), reverse=True)

    base = baseline(jobs)
    for group in families.values():
        for t in group:
            t["overall"] = base
    picked, taken = [], Counter()
    queues = list(families.values())
    while len(picked) < target and any(queues):
        for q in queues:
            while q and len(picked) < target:
                t = q.pop(0)
                if taken[t["family"]] >= per_family:
                    q.clear()
                    break
                s = {j["id"] for j in t["jobs"]}
                clash = next((r for r in recent_sets + [{j["id"] for j in p["jobs"]} for p in picked]
                              if jaccard(s, r) >= JACCARD_LIMIT), None)
                if clash is not None:
                    skipped.append((t["key"], "near-duplicate of another post"))
                    continue
                picked.append(t)
                taken[t["family"]] += 1
                break
    return picked, skipped


# ── Facts and writing ───────────────────────────────────────────────

def pct(n, total):
    return round(100 * n / total) if total else 0


def baseline(jobs):
    """Board-wide shares a post compares its topic with (the whole US store tonight)."""
    jobs = dedupe(jobs)
    n = len(jobs)
    return {"jobs": n, "with_pay_pct": pct(sum(1 for j in jobs if annual_mid(j)), n),
            "remote_pct": pct(sum(map(is_remote, jobs)), n),
            "sponsors_pct": pct(sum(j.get("visa") == "yes" for j in jobs), n)}


def facts(topic, today):
    jobs = topic["jobs"]
    n = len(jobs)
    week = today - timedelta(days=6)
    companies = Counter(j["company"] for j in jobs)
    mix = Counter(level(j["title"]) if topic["mix"] == "level" else team(j["title"]) for j in jobs)
    where = Counter(metro_of(j) or ("Remote (US)" if is_remote(j) else "Elsewhere in the US") for j in jobs)
    dated = [j for j in jobs if posted(j)]
    paid = [m for m in map(annual_mid, jobs) if m]
    pay_by_level = {}
    for j in jobs:
        m = annual_mid(j)
        if m:
            pay_by_level.setdefault(level(j["title"]), []).append(m)
    return {
        "topic": topic["phrase"], "as_of": today.isoformat(), "open_roles": n,
        "companies": len(companies), "dated_listings": len(dated),
        "new_last_7_days": sum(posted(j) >= week for j in dated),
        "top_companies": companies.most_common(10),
        "top5_share_pct": pct(sum(c for _, c in companies.most_common(5)), n),
        "mix_label": topic["mix"], "mix": mix.most_common(),
        "locations": where.most_common(8), "remote": sum(map(is_remote, jobs)),
        "with_pay": len(paid), "with_pay_pct": pct(len(paid), n),
        "median_pay_k": round(median(paid) / 1000) if paid else None,
        "pay_p25_k": round(sorted(paid)[len(paid) // 4] / 1000) if len(paid) >= 4 else None,
        "pay_p75_k": round(sorted(paid)[(3 * len(paid)) // 4] / 1000) if len(paid) >= 4 else None,
        "median_pay_by_level_k": [(lvl, round(median(v) / 1000), len(v)) for lvl, v in
                                  sorted(pay_by_level.items(), key=lambda kv: -len(kv[1])) if len(v) >= 3],
        "sponsors": sum(j.get("visa") == "yes" for j in jobs),
        "senior_plus_pct": pct(sum(level(j["title"]) in ("Senior", "Lead / Principal / Group", "Director / Head")
                                   for j in jobs), n),
        "remote_pct": pct(sum(map(is_remote, jobs)), n),
        "sponsors_pct": pct(sum(j.get("visa") == "yes" for j in jobs), n),
        "pay_law": pay_law(topic, jobs, today),
    }


def pay_law(topic, jobs, today):
    """(state name, law, in force since) when a single-place post's jobs sit in one pay-law state."""
    if not topic["single_city"]:
        return None
    states = Counter(t for j in jobs for t in geo_tags(j) if len(t) == 2 and t.upper() in geo.US_STATES)
    if not states:
        return None
    code, m = states.most_common(1)[0]
    if m < len(jobs) * 0.8 or not reports.law_in_force(code, today.isoformat()):
        return None
    law = reports.PAY_LAWS[code.upper()]
    return geo.US_STATES[code.upper()], law[0], law[1]


def long_date(d):
    return f"{d:%B} {d.day}, {d.year}"


def variant(topic, today, k):
    """A stable choice among k phrasings: the same topic reads differently from day to day and from
    other topics, but a rebuild of the same post is identical."""
    return sum(map(ord, f"{topic['key']}|{today.isoformat()}")) % k


def angle(topic, f):
    """What leads the intro: the most distinctive fact this topic has."""
    o = topic.get("overall") or {}
    if topic["salary"] and f["median_pay_k"]:
        return "pay"
    if f["companies"] > 5 and f["top5_share_pct"] >= 60:
        return "concentration"
    if o and f["with_pay"] >= 5 and f["with_pay_pct"] >= o.get("with_pay_pct", 100) + 15:
        return "transparent"
    if o and "remote" not in topic["key"] and f["remote_pct"] >= max(20, o.get("remote_pct", 0) * 2):
        return "remote"
    if fresh(f) and f["new_last_7_days"] >= f["dated_listings"] * 0.4:
        return "fresh"
    return "count"


def template_intro(topic, f, today):
    n, k = f["open_roles"], f["companies"]
    top = f["top_companies"][:3]
    source = f" from {k} companies" if k > 1 else ""
    o = topic.get("overall") or {}
    v = variant(topic, today, 3)
    lead = angle(topic, f)
    count = [f"We count **{n}** open {topic['about']}{source} in our job store as of {long_date(today)}.",
             f"As of {long_date(today)}, employers' own careers pages list **{n}** open {topic['about']}{source}.",
             f"There are **{n}** open {topic['about']}{source} on the board on {long_date(today)}."][v]
    lines = []
    if lead == "pay":
        lines.append(f"Half of the {f['with_pay']} {topic['about']} that publish pay have a midpoint above "
                     f"**${f['median_pay_k']}K a year**" + (f", and the middle half sits between ${f['pay_p25_k']}K and "
                                                            f"${f['pay_p75_k']}K." if f["pay_p25_k"] else "."))
        lines.append(count)
    elif lead == "concentration":
        lines.append(count)
        lines.append(f"Five employers post {f['top5_share_pct']}% of them, led by {top[0][0]} with {top[0][1]}.")
    elif lead == "transparent":
        lines.append(count)
        lines.append(f"{f['with_pay_pct']}% of them state a pay range, against {o['with_pay_pct']}% across every US "
                     f"posting we track" + (f"; the median midpoint is ${f['median_pay_k']}K a year." if f["median_pay_k"] else "."))
    elif lead == "remote":
        lines.append(count)
        lines.append(f"{f['remote_pct']}% are remote within the US, compared with {o['remote_pct']}% of all postings on the board.")
    elif lead == "fresh":
        lines.append(count)
        lines.append(fresh(f)[0].upper() + fresh(f)[1:] + ", so this is a market that is posting now.")
    else:
        lines.append(count)
        if fresh(f):
            lines.append(fresh(f)[0].upper() + fresh(f)[1:] + ".")
    if k > 1 and lead != "concentration":
        names = ", ".join(f"{c} ({m})" for c, m in top)
        share = f"; the top five hold {f['top5_share_pct']}% of all listings" if f["companies"] > 5 else ""
        lines.append(["The busiest employers are", "Most of the hiring comes from", "Leading the list:"][v]
                     + f" {names}{share}.")
    if lead not in ("pay", "transparent") and f["median_pay_k"] and f["with_pay"] >= 5:
        lines.append(f"Of the {f['with_pay']} listings that state pay, the median midpoint is "
                     f"${f['median_pay_k']}K a year.")
    elif lead not in ("pay", "transparent") and f["mix"]:
        label, m = f["mix"][0]
        lines.append(f"By {f['mix_label']}, {label} is the largest group with {m} roles ({pct(m, n)}%).")
    return " ".join(lines)


def fresh(f):
    """Freshness sentence fragment, or None when no listing carries a real posting date."""
    d, new = f["dated_listings"], f["new_last_7_days"]
    if d < f["open_roles"] / 2 or new == f["open_roles"]:  # too few dates to say anything, or all new
        return None
    if d == f["open_roles"]:
        return f"{new} of them ({pct(new, d)}%) were first posted in the last seven days"
    return f"{new} of the {d} listings with a posting date ({pct(new, d)}%) went up in the last seven days"


def observations(topic, f):
    n, out = f["open_roles"], []
    o = topic.get("overall") or {}
    if f["companies"] > 5:
        out.append(f"Hiring is {'concentrated' if f['top5_share_pct'] >= 40 else 'spread out'}: the top five "
                   f"companies post {f['top5_share_pct']}% of roles, the other {f['companies'] - 5} share the rest.")
    if f["mix_label"] == "level":
        out.append(f"{f['senior_plus_pct']}% of roles are Senior or above (Senior, Lead/Principal/Group, "
                   f"Director/Head); titles without a seniority marker make up most of the rest.")
    if f["remote"] and "remote" not in topic["key"]:
        out.append(f"{f['remote']} roles ({pct(f['remote'], n)}%) are remote within the US.")
    if f["with_pay"] and not topic["salary"]:
        out.append(f"{f['with_pay']} listings ({f['with_pay_pct']}%) publish a pay range"
                   + (f"; their median midpoint is ${f['median_pay_k']}K a year." if f["with_pay"] >= 5 else "."))
    if f["sponsors"]:
        out.append(f"{f['sponsors']} descriptions say the employer sponsors work visas."
                   + (f" That is {f['sponsors_pct']}% of these roles, against {o['sponsors_pct']}% across the board "
                      "([Visa Sponsorship Tracker](/reports/visa-sponsorship))." if o and n >= 20 else ""))
    if o and f["with_pay"] and not topic["salary"] and n >= 20 and abs(f["with_pay_pct"] - o["with_pay_pct"]) >= 10:
        out.append(f"Pay transparency is {'higher' if f['with_pay_pct'] > o['with_pay_pct'] else 'lower'} than "
                   f"average: {f['with_pay_pct']}% of these listings state pay, against {o['with_pay_pct']}% of all "
                   "US postings we track ([Pay Transparency Index](/reports/pay-transparency)).")
    if f["pay_law"]:
        state, law, since = f["pay_law"]
        out.append(f"{state} requires pay ranges in job postings ({law}, in force since {since}), which is one "
                   "reason so many of these listings show pay.")
    if fresh(f):
        out.append(f"Freshness: {fresh(f)}. Newer listings usually have fewer applicants, so they are worth "
                   "checking first.")
    return out


def company_link(name):
    key = COMPANY_KEYS.get(name.lower())
    return f"[{name}](/companies/{key})" if key else name


def cell(text):
    return str(text).replace("|", "/")


def write_body(topic, f, intro, today):
    n = f["open_roles"]
    md = [intro, "", "## At a glance", "",
          f"- **{n}** open roles from **{f['companies']}** "
          f"{'company' if f['companies'] == 1 else 'companies'}, as of {long_date(today)}."]
    if fresh(f):
        md.append(f"- **{f['new_last_7_days']}** first posted in the last 7 days"
                  + ("." if f["dated_listings"] == n else f" (of {f['dated_listings']} with a posting date)."))
    if f["companies"] > 1:
        c, m = f["top_companies"][0]
        md.append(f"- Top hirer: **{c}** with {m} roles.")
    if f["mix"]:
        label, m = f["mix"][0]
        md.append(f"- Largest {f['mix_label']}: **{label}** ({pct(m, n)}%).")
    if not topic["single_city"] and f["locations"]:
        loc, m = f["locations"][0]
        md.append(f"- Top location: **{loc}** ({m} roles).")
    if f["median_pay_k"] and f["with_pay"] >= 5:
        md.append(f"- Median pay (midpoint of stated ranges): **${f['median_pay_k']}K a year** "
                  f"({f['with_pay']} listings with pay).")

    if topic["salary"] and f["pay_p25_k"]:
        md += ["", "## Pay at a glance", "",
               f"Employers state pay on {f['with_pay']} of these roles. Midpoints of the stated ranges, "
               "as yearly amounts (hourly rates x 2,080):", "",
               "| | Yearly pay |", "|---|---|",
               f"| 25th percentile | ${f['pay_p25_k']}K |", f"| Median | ${f['median_pay_k']}K |",
               f"| 75th percentile | ${f['pay_p75_k']}K |"]
        if f["median_pay_by_level_k"]:
            md += ["", "| Level | Median pay | Listings |", "|---|---|---|"]
            md += [f"| {cell(lvl)} | ${k}K | {m} |" for lvl, k, m in f["median_pay_by_level_k"]]

    if f["companies"] > 1:
        md += ["", "## Who is hiring", "", "| Company | Open roles | Share |", "|---|---|---|"]
        md += [f"| {cell(company_link(c))} | {m} | {pct(m, n)}% |" for c, m in f["top_companies"]]
    heading = "Seniority mix" if f["mix_label"] == "level" else "Roles by team"
    md += ["", f"## {heading}", "", f"| {f['mix_label'].title()} | Open roles | Share |", "|---|---|---|"]
    md += [f"| {cell(label)} | {m} | {pct(m, n)}% |" for label, m in f["mix"]]
    if not topic["single_city"]:
        md += ["", "## Where the roles are", "", "| Location | Open roles |", "|---|---|"]
        md += [f"| {cell(loc)} | {m} |" for loc, m in f["locations"]]
    md += ["", "## What stands out", ""] + [f"- {o}" for o in observations(topic, f)]

    md += ["", "## Highest-paying openings" if topic["salary"] else "## Latest openings", ""]
    order = (sorted(topic["jobs"], key=lambda j: -(annual_mid(j) or 0)) if topic["salary"] else
             sorted(topic["jobs"], key=lambda j: j.get("posted") or "", reverse=True))
    for j in order[:LIST_LIMIT]:
        when = posted(j)
        pay = jobdata.pay_text(j)
        md.append(f"- [{cell(j['title']).replace(']', ')').replace('[', '(')}]({j['url']}) at **{j['company']}**, "
                  f"{j.get('location') or 'location not given'}" + (f" · {pay}" if pay else "")
                  + (f" · {when.isoformat()}" if when else ""))
    if n > LIST_LIMIT:
        md += ["", f"Showing the {LIST_LIMIT} {'best-paid' if topic['salary'] else 'most recent'} of {n} roles."]

    md += ["", "## About this data", "",
           f"These numbers come from the US listings on this board on {long_date(today)}, read from the "
           "companies' own careers pages (Greenhouse, Lever, Ashby, Workday and company sites; we read up to "
           f"{sourcer.MAX_JOBS_PER_COMPANY} current US listings per company, so counts for the largest "
           "employers are lower bounds). The same role posted twice is counted once. Pay is only what "
           "employers publish; we never estimate it. Greenhouse boards publish no posting date, so those "
           "listings show none. Listings close often, so check the employer's page before applying."]
    role = next((t for t in topic["tags"] if t in jobdata.ROLE_SLUGS), None)
    links = topic["links"] + ([(f"{jobdata.ROLE_SLUGS[role]} salaries by metro", f"/reports/salaries/{role}")]
                              if role and topic["salary"] else [])
    links += [("US Hiring Index", "/reports/hiring-index"), ("All hiring data posts", "/blog")]
    if not topic["company"]:
        links = [(f"{c} jobs", f"/companies/{COMPANY_KEYS[c.lower()]}")
                 for c, _ in f["top_companies"][:3] if c.lower() in COMPANY_KEYS] + links
    md += ["", "## Explore more", ""] + [f"- [{label}]({url})" for label, url in links]
    return "\n".join(md) + "\n"


def numbers_ok(text, f):
    """True when every number in the LLM text is one we gave it (no invented stats)."""
    allowed = set(re.findall(r"\d+", json.dumps(f))) | {"7", "seven"}
    return all(num in allowed for num in re.findall(r"\d+", text.replace(",", "")))


def llm_intro(topic, f):
    """Two short paragraphs from OpenRouter, or (None, None) without a key / on any failure."""
    if not os.environ.get("OPENROUTER_API_KEY"):
        return None, None
    from app import openrouter
    prompt = (
        "You write the opening of a job-market data post for a job board. Facts (JSON):\n"
        f"{json.dumps(f, ensure_ascii=False)}\n\n"
        f"Write 2 short paragraphs (90-150 words total) introducing '{topic['phrase']}' for job seekers: "
        "what the numbers say about who is hiring in the US, which levels or teams dominate, pay where "
        "given, and one practical takeaway. Rules: use only numbers that appear in the facts, write them as "
        "digits; do not invent salaries, companies, trends or history; no headings, lists, markdown, links or emojis; plain, "
        "specific sentences, no hype words like 'exciting' or 'dynamic'.")
    models = list(dict.fromkeys([openrouter.DEFAULT_MODEL] + openrouter.DEFAULT_FREE_MODELS))
    for model in models:
        try:
            text = openrouter._call([{"role": "user", "content": prompt}], model=model,
                                    temperature=0.4, max_tokens=500).strip()
        except Exception as e:  # rate limit, bad key, model gone
            print(f"  llm {model}: {e}", file=sys.stderr)
            continue
        text = re.sub(r"[*#`<>\[\]]", "", text)
        words = len(text.split())
        if 50 <= words <= 220 and numbers_ok(text, f):
            return "\n\n".join(p.strip() for p in text.split("\n") if p.strip()), model
        print(f"  llm {model}: rejected ({words} words or unsupported numbers)", file=sys.stderr)
    return None, None


def build_post(topic, today, use_llm=True):
    f = facts(topic, today)
    intro, model = llm_intro(topic, f) if use_llm else (None, None)
    intro = intro or template_intro(topic, f, today)
    n = f["open_roles"]
    if topic["family"] == "new-week":
        start = today - timedelta(days=6)
        title = f"{topic['phrase'].replace('New ', f'{n} New ', 1)} ({start:%b} {start.day} to {today:%b} {today.day})"
    elif topic["family"] == "company":
        title = f"{topic['company']} Is Hiring in the US: {n} Open Roles by Team ({today:%B %Y})"
    elif topic["salary"]:
        title = f"{topic['phrase']}: Median ${f['median_pay_k']}K Across {n} Listings ({today:%B %Y})"
    else:
        title = f"{topic['phrase']}: {n} Openings ({today:%B %Y})"
    mix = "pay, seniority" if topic["salary"] else "seniority" if f["mix_label"] == "level" else "team"
    source = f" from {f['companies']} companies" if f["companies"] > 1 else ""
    desc = (f"{n} open {topic['about']}{source} as of {long_date(today)}: who is hiring, "
            f"{mix} mix and direct links to apply.")
    if len(desc) > 160:
        desc = f"{n} open {topic['about']} as of {long_date(today)}, with direct links to apply."
    meta = {"title": title, "description": desc[:160], "date": today.isoformat(),
            "updated": today.isoformat(), "category": "US Hiring Data", "tags": topic["tags"],
            "topic": topic["key"], "jobs": n, "companies": f["companies"], "intro": model or "template"}
    return meta, write_body(topic, f, intro, today)


def write_posts(picked, today, out_dir, use_llm=True):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for t in picked:
        meta, body = build_post(t, today, use_llm)
        path = out_dir / f"{today.isoformat()}-{t['slug']}.md"
        path.write_text(blog.dump(meta, body), encoding="utf-8")
        print(f"  wrote {path.name}  ({meta['jobs']} jobs, intro: {meta['intro']})")
        paths.append(path)
    return paths


# ── Data + publishing ───────────────────────────────────────────────

def load_jobs(sync=True, db=None):
    """Read an already-synced DB (db, or JOBS_DB with sync=False), else sync into a throwaway DB."""
    if db:
        return sourcer.search_jobs(path=db)
    if not sync:
        return sourcer.search_jobs()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["JOBS_DB"] = os.path.join(tmp, "jobs.db")
        sourcer.sync()
        return sourcer.search_jobs()


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def publish(repo, out_dir, today, branch="master", also=()):
    """Commit content/blog (and the `also` paths that exist, e.g. the hiring history CSV) and push,
    fast-forward only. Returns a process exit code."""
    rel = [os.path.relpath(out_dir, repo)] + [os.path.relpath(p, repo) for p in also if os.path.exists(p)]
    if not git(repo, "status", "--porcelain", "--", *rel):
        print("publish: no new posts, nothing pushed")
        return 0
    current = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if current != branch:
        print(f"publish: {repo} is on {current}, not {branch}; not pushing", file=sys.stderr)
        return 1
    git(repo, "fetch", "--quiet", "origin", branch)
    if git(repo, "rev-list", "--count", f"HEAD..origin/{branch}") != "0":
        print(f"publish: origin/{branch} has commits not in local; not pushing", file=sys.stderr)
        return 1
    if git(repo, "rev-list", "--count", f"origin/{branch}..HEAD") != "0":
        print(f"publish: local {branch} has unpushed commits that are not ours; not pushing", file=sys.stderr)
        return 1
    git(repo, "add", "--", *rel)
    count = len(git(repo, "diff", "--cached", "--name-only", "--", rel[0]).splitlines())
    git(repo, "commit", "--quiet", "-m", f"blog: {count} hiring data posts for {today.isoformat()}", "--", *rel)
    before = git(repo, "rev-parse", "--short", f"origin/{branch}")
    git(repo, "push", "--quiet", "origin", branch)
    print(f"publish: {count} post files pushed ({before}..{git(repo, 'rev-parse', '--short', 'HEAD')})")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--target", type=int, default=int(os.environ.get("BLOG_DAILY_TARGET", 10)),
                   help="most posts to write today (default 10, env BLOG_DAILY_TARGET)")
    p.add_argument("--min-jobs", type=int, default=5, help="skip topics with fewer distinct jobs")
    p.add_argument("--cooldown-days", type=int, default=30, help="don't repeat a topic within this many days")
    p.add_argument("--date", type=date.fromisoformat, default=date.today())
    p.add_argument("--out", default=blog.DEFAULT_DIR, help="posts directory (default content/blog)")
    p.add_argument("--db", help="read jobs from this synced SQLite DB (no sync); scripts/nightly.sh uses it")
    p.add_argument("--no-sync", action="store_true", help="use JOBS_DB as is instead of a fresh sync")
    p.add_argument("--no-llm", action="store_true", help="deterministic intros only")
    p.add_argument("--plan", action="store_true", help="print the plan, write nothing")
    p.add_argument("--publish", action="store_true", help="commit + push the posts on master")
    a = p.parse_args(argv)

    jobs = load_jobs(sync=not a.no_sync, db=a.db)
    if a.db or a.no_sync:  # stacks need descriptions: read them once from the store
        DEV_INDEX.update({j["id"]: (j["_family"], j["_stacks"]) for j in tech.dev_jobs(a.db)})
    print(f"{a.date}: {len(jobs)} jobs in store; LLM "
          f"{'off' if a.no_llm else 'on' if os.environ.get('OPENROUTER_API_KEY') else 'unavailable (no key)'}")
    picked, skipped = plan(jobs, a.date, published(a.out), a.target, a.min_jobs, a.cooldown_days)
    thin = [key for key, why in skipped if why.startswith("thin")]
    for key, why in skipped:
        if not why.startswith("thin"):
            print(f"  skip {key}: {why}")
    print(f"  skip {len(thin)} topics with thin data (< {a.min_jobs} jobs)")
    for t in picked:
        print(f"  pick {t['key']}: {len(t['jobs'])} jobs -> {t['slug']}")
    if a.plan:
        return 0
    write_posts(picked, a.date, a.out, use_llm=not a.no_llm)
    if a.db:  # tonight's counts for the hiring index's week-over-week change
        try:
            print(f"  history: {reports.record_snapshot(db=a.db)} rows for {a.date} -> {reports.history_file()}")
        except Exception as e:  # never lose the posts over the history file
            print(f"  history: not recorded ({e})", file=sys.stderr)
    if a.publish:
        return publish(ROOT, a.out, a.date, also=[reports.history_file()])
    return 0


if __name__ == "__main__":
    sys.exit(main())
