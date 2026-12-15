"""Citeable hiring-data reports, open data files, hiring badges and widget feeds.

Everything here is computed from the job store at build time (the nightly static build), so every
number on /reports/* and in /data/v1/* is the same snapshot: the US postings on the board after the
last sync. Nothing is estimated: pay is what employers publish, visa status is what descriptions
say, remote is the board's own work-mode field or the location text.

    summary()            -> the full aggregate (cached per database state)
    open_data_files()    -> {"/data/v1/<name>": (mimetype, bytes)} for the static build
    bar_chart_svg(...)   -> a small static SVG bar chart (no JS)
    badge_svg(...)       -> a "Company is hiring: N US jobs" badge
    record_snapshot(...) -> appends today's counts to content/data/history.csv (daily_blog.py calls it)

History: closed postings leave the store, so past counts cannot be rebuilt from it. Each nightly run
appends a snapshot (date, dimension, key, jobs, with_pay) to HISTORY_FILE; the hiring index reads it
for week-over-week change once two snapshots seven days apart exist.
"""
import csv
import io
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from html import escape

from . import enrich, geo, jobdata, sourcer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_HISTORY = os.path.join(ROOT, "content", "data", "history.csv")
LICENSE_NAME = "CC BY 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
SITE_NAME = "Fortune 500 Job Board"
MIN_COMPANY_JOBS = 20      # company shares (pay %, remote %) are published from this many postings
MIN_PAY_N = 5              # a pay statistic needs this many postings with pay
WIDGET_JOBS = 10           # jobs in a widget feed
MIN_STATE_JOBS = 25        # states in the pay transparency table


def history_file():
    return os.environ.get("HISTORY_FILE", DEFAULT_HISTORY)


# ── Pay transparency laws (posting requirements) ───────────────────
# Compiled from the statutes' public summaries, December 2026. Not legal advice: thresholds and
# exemptions differ, and the methodology note on the report says so. (code, law, effective, who)
PAY_LAWS = {
    "CO": ("Equal Pay for Equal Work Act", "2021-01-01", "all employers with Colorado staff"),
    "CA": ("SB 1162", "2023-01-01", "15+ employees"),
    "WA": ("Equal Pay and Opportunities Act", "2023-01-01", "15+ employees"),
    "NY": ("Labor Law § 194-b", "2023-09-17", "4+ employees (New York City since Nov 1, 2022)"),
    "HI": ("SB 1057", "2024-01-01", "50+ employees"),
    "DC": ("Wage Transparency Omnibus Amendment Act", "2024-06-30", "all employers"),
    "MD": ("Wage Range Transparency Act", "2024-10-01", "all employers"),
    "IL": ("Equal Pay Act amendment (HB 3129)", "2025-01-01", "15+ employees"),
    "MN": ("Minn. Stat. § 181.173", "2025-01-01", "30+ employees"),
    "NJ": ("Pay Transparency Act (P.L. 2024, c.91)", "2025-06-01", "10+ employees"),
    "VT": ("Act 155 (H.704)", "2025-07-01", "5+ employees"),
    "MA": ("Wage Transparency Act", "2025-10-29", "25+ Massachusetts employees"),
    "VA": ("SB 215 / HB 636", "2026-07-01", "all employers"),
    "ME": ("LD 54", "2026-07-29", "10+ employees"),
    "CT": ("Public Act 26-12", "2026-10-01", "all employers"),
}
PAY_LAWS_UPCOMING = {"DE": ("HB 105", "2027-09-26", "26+ employees")}
PAY_LAW_CITIES = [("Jersey City, NJ", "2022-04-13"), ("Cleveland, OH", "2025-10-27"),
                  ("Columbus, OH", "2027-01-01 (upcoming)")]


def law_in_force(code, on):
    law = PAY_LAWS.get(code.upper())
    return bool(law) and law[1] <= on


# ── Job classification ──────────────────────────────────────────────

TEAMS = [  # title -> team, first match wins (daily_blog.py uses the same rules)
    ("Sales & GTM", r"(sales|solutions|presales|customer) (engineer|architect)|account (executive|manager|director)"),
    ("Design", r"designer|\bux\b|\bui\b|product design|design (lead|manager|director)"),
    ("Product Management", r"product manag|product lead|head of product|\bpm\b"),
    ("Research & ML", r"research|machine learning|\bml\b|scientist|\bai\b"),
    ("Data & Analytics", r"\bdata (?!center)|analytics|analyst"),
    ("Engineering", r"engineer|developer|\bsre\b|architect|devops"),
    ("Marketing", r"marketing|brand|communications"),
    ("Sales & GTM", r"sales|customer success|business development|partner|\bgtm\b|go to market|"
                    r"deployment strateg|account"),
    ("Operations, Finance & People", r"operations|finance|accounting|accountant|legal|counsel|recruit|"
                                     r"people|talent|\bhr\b|tax|payroll|compliance|policy"),
]
_TEAM_RX = [(name, re.compile(rx)) for name, rx in TEAMS]


def team(title):
    t = (title or "").lower()
    return next((name for name, rx in _TEAM_RX if rx.search(t)), "Other")


def role_of(job):
    title, func = (job["title"] or "").lower(), (job.get("function") or "").lower()
    return next((slug for slug, terms in jobdata.ROLE_TERMS.items()
                 if any(t in title or t in func for t in terms)), None)


def annual_range(job):
    """(low, high) yearly pay, or None when the posting states no pay."""
    if not job.get("salary_min") or not job.get("salary_unit"):
        return None
    return enrich.annual(job["salary_min"], job.get("salary_max") or job["salary_min"], job["salary_unit"])


def pct(n, total, digits=0):
    if not total:
        return 0
    v = 100 * n / total
    return round(v, digits) if digits else round(v)


def quantile(values, q):
    v = sorted(values)
    if not v:
        return None
    pos = (len(v) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def pay_stats(ranges):
    """Pay statistics over [(low, high)] yearly ranges (None below MIN_PAY_N)."""
    if len(ranges) < MIN_PAY_N:
        return None
    mids = [(lo + hi) / 2 for lo, hi in ranges]
    k = lambda x: int(round(x / 1000.0))  # noqa: E731
    return {"n": len(ranges), "p25_k": k(quantile(mids, .25)), "median_k": k(quantile(mids, .5)),
            "p75_k": k(quantile(mids, .75)), "median_low_k": k(quantile([lo for lo, _ in ranges], .5)),
            "median_high_k": k(quantile([hi for _, hi in ranges], .5))}


def _date(iso):
    try:
        return datetime.fromisoformat((iso or "").replace("Z", "+00:00")).date()
    except ValueError:
        return None


# ── The aggregate ───────────────────────────────────────────────────

_CACHE = {}


def summary(path=None):
    """Every report's numbers for the current database (cached per database state)."""
    path = path or sourcer.db_path()
    stamp = (path, jobdata._db_stamp(path), history_file())
    if stamp not in _CACHE:
        _CACHE.clear()
        jobs = sourcer.search_jobs(path=path)
        last_sync = sourcer.counts(path)["last_sync"]
        _CACHE[stamp] = summarize(jobs, last_sync, read_history())
    return _CACHE[stamp]


def summarize(jobs, last_sync=None, history=None):
    as_of = (_date(last_sync) or date.today())
    week_ago = as_of - timedelta(days=7)
    keys = jobdata.company_keys()
    pages = set(jobdata.location_pages())
    tag_slug = {tag: slug for slug, (_, tag) in jobdata.LOCATION_SLUGS.items()}
    metro_names = jobdata.METRO_NAMES

    total = len(jobs)
    comp = defaultdict(lambda: Counter())
    comp_pay = defaultdict(list)
    comp_team, comp_metro = defaultdict(Counter), defaultdict(Counter)
    states, state_pay = Counter(), Counter()
    metros, metro_pay_ranges, metro_comp = Counter(), defaultdict(list), defaultdict(Counter)
    metro_remote = Counter()
    teams, team_pay, team_ranges, team_remote = Counter(), Counter(), defaultdict(list), Counter()
    role_ranges = defaultdict(list)
    role_metro_ranges = defaultdict(lambda: defaultdict(list))
    role_level_ranges = defaultdict(lambda: defaultdict(list))
    role_jobs = Counter()
    modes = Counter()
    law_jobs = Counter()   # "law" / "no-law" / "remote" -> postings, and pay
    law_pay = Counter()
    visa = Counter()
    posted_7d = dated = 0
    fortune = Counter()

    for j in jobs:
        rng = annual_range(j)
        mode = jobdata.work_mode(j["title"], j["location"], j.get("workplace")) or "unknown"
        tags = (j.get("geo") or "").split()
        tm = team(j["title"])
        role = role_of(j)
        c = comp[j["company"]]
        c["jobs"] += 1
        c["pay"] += bool(rng)
        c["visa_" + (j.get("visa") or "unknown")] += 1
        c["mode_" + mode] += 1
        c["f500"] = int(bool(j["fortune500"])) or c["f500"]
        modes[mode] += 1
        visa[j.get("visa") or "unknown"] += 1
        fortune["f500" if j["fortune500"] else "other"] += 1
        if rng:
            comp_pay[j["company"]].append(rng)
        comp_team[j["company"]][tm] += 1
        teams[tm] += 1
        team_pay[tm] += bool(rng)
        team_remote[tm] += mode == "remote"
        if rng:
            team_ranges[tm].append(rng)
        kind = j.get("date_kind") or "posted"
        d = _date(j.get("posted")) if kind == "posted" else None
        if d:
            dated += 1
            posted_7d += d > week_ago
            c["dated"] += 1
            c["posted_7d"] += d > week_ago
        st = [t for t in tags if len(t) == 2 and t.upper() in geo.US_STATES]
        for t in st:
            states[t] += 1
            state_pay[t] += bool(rng)
        in_law = any(law_in_force(t, as_of.isoformat()) for t in st)
        bucket = "law" if in_law else ("no-law" if st else ("remote" if mode == "remote" else "unknown"))
        law_jobs[bucket] += 1
        law_pay[bucket] += bool(rng)
        for t in tags:
            if t in metro_names:
                metros[t] += 1
                metro_comp[t][j["company"]] += 1
                metro_remote[t] += mode == "remote"
                comp_metro[j["company"]][t] += 1
                if rng:
                    metro_pay_ranges[t].append(rng)
                    if role:
                        role_metro_ranges[role][t].append(rng)
        if role:
            role_jobs[role] += 1
            if rng:
                role_ranges[role].append(rng)
                role_level_ranges[role][jobdata.level(j["title"])].append(rng)

    cap = sourcer.MAX_JOBS_PER_COMPANY
    companies = []
    for name, c in comp.items():
        n = c["jobs"]
        key = keys.get(name)
        cfg = sourcer.COMPANIES.get(key, {})
        companies.append({
            "company": name, "key": key, "fortune500": bool(c["f500"]), "ats": cfg.get("ats", ""),
            "jobs": n, "capped": n >= cap,
            "with_pay": c["pay"], "pay_pct": pct(c["pay"], n),
            "visa_yes": c["visa_yes"], "visa_no": c["visa_no"],
            "remote": c["mode_remote"], "hybrid": c["mode_hybrid"], "onsite": c["mode_onsite"],
            "remote_pct": pct(c["mode_remote"], n),
            "posted_7d": c["posted_7d"], "dated": c["dated"],
            "pay": pay_stats(comp_pay[name]),
            "top_team": comp_team[name].most_common(1)[0][0] if comp_team[name] else None,
            "top_metro": metro_names.get(comp_metro[name].most_common(1)[0][0]) if comp_metro[name] else None,
        })
    companies.sort(key=lambda r: (-r["jobs"], r["company"]))

    state_rows = []
    for code, n in states.items():
        up = code.upper()
        law = PAY_LAWS.get(up) or PAY_LAWS_UPCOMING.get(up)
        slug = tag_slug.get(code)
        state_rows.append({
            "state": up, "name": geo.US_STATES[up], "jobs": n, "with_pay": state_pay[code],
            "pay_pct": pct(state_pay[code], n), "page": f"/locations/{slug}" if slug in pages else None,
            "law": law[0] if law else None, "law_effective": law[1] if law else None,
            "law_covers": law[2] if law else None, "law_in_force": law_in_force(up, as_of.isoformat()),
        })
    state_rows.sort(key=lambda r: (-r["jobs"], r["state"]))

    metro_rows = []
    for slug, n in metros.items():
        metro_rows.append({
            "metro": slug, "name": metro_names[slug], "jobs": n,
            "with_pay": len(metro_pay_ranges[slug]), "pay_pct": pct(len(metro_pay_ranges[slug]), n),
            "remote": metro_remote[slug], "pay": pay_stats(metro_pay_ranges[slug]),
            "top_companies": [c for c, _ in metro_comp[slug].most_common(3)],
            "page": f"/locations/{slug}" if slug in pages else None,
        })
    metro_rows.sort(key=lambda r: (-r["jobs"], r["metro"]))

    team_rows = [{"team": t, "jobs": n, "with_pay": team_pay[t], "pay_pct": pct(team_pay[t], n),
                  "remote": team_remote[t], "remote_pct": pct(team_remote[t], n), "pay": pay_stats(team_ranges[t])}
                 for t, n in teams.most_common()]

    roles = []
    for slug, name in jobdata.ROLE_SLUGS.items():
        by_metro = []
        for m, rs in role_metro_ranges[slug].items():
            st = pay_stats(rs)
            if st:
                by_metro.append({"metro": m, "name": metro_names[m], **st})
        by_metro.sort(key=lambda r: (-r["n"], r["metro"]))
        by_level = []
        for lvl, label in jobdata.LEVELS:
            st = pay_stats(role_level_ranges[slug].get(lvl, []))
            if st:
                by_level.append({"level": lvl, "name": label, **st})
        roles.append({"role": slug, "name": name, "jobs": role_jobs[slug], "with_pay": len(role_ranges[slug]),
                      "pay_pct": pct(len(role_ranges[slug]), role_jobs[slug]), "pay": pay_stats(role_ranges[slug]),
                      "by_metro": by_metro, "by_level": by_level})

    with_pay = sum(c["with_pay"] for c in companies)
    totals = {
        "as_of": as_of.isoformat(), "last_sync": last_sync, "jobs": total, "companies": len(companies),
        "fortune500_jobs": fortune["f500"], "with_pay": with_pay, "pay_pct": pct(with_pay, total, 1),
        "visa_yes": visa["yes"], "visa_no": visa["no"], "visa_unknown": visa["unknown"],
        "remote": modes["remote"], "hybrid": modes["hybrid"], "onsite": modes["onsite"],
        "mode_unknown": modes["unknown"], "remote_pct": pct(modes["remote"], total, 1),
        "dated": dated, "posted_7d": posted_7d,
        "pay_in_law_states": {b: {"jobs": law_jobs[b], "with_pay": law_pay[b], "pay_pct": pct(law_pay[b], law_jobs[b])}
                              for b in ("law", "no-law", "remote")},
        "max_jobs_per_company": cap,
    }
    return {"totals": totals, "companies": companies, "states": state_rows, "metros": metro_rows,
            "teams": team_rows, "roles": roles, "trend": trend(history or [], as_of, companies, total)}


# ── History ─────────────────────────────────────────────────────────

HISTORY_FIELDS = ["date", "dimension", "key", "jobs", "with_pay"]


def read_history(path=None):
    path = path or history_file()
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [dict(r, jobs=int(r["jobs"]), with_pay=int(r["with_pay"] or 0)) for r in csv.DictReader(f)]


def snapshot_rows(s):
    """Today's counts as history rows (total, every company, metro and team)."""
    d, t = s["totals"]["as_of"], s["totals"]
    rows = [{"date": d, "dimension": "total", "key": "all", "jobs": t["jobs"], "with_pay": t["with_pay"]}]
    rows += [{"date": d, "dimension": "company", "key": c["company"], "jobs": c["jobs"], "with_pay": c["with_pay"]}
             for c in s["companies"]]
    rows += [{"date": d, "dimension": "metro", "key": m["metro"], "jobs": m["jobs"], "with_pay": m["with_pay"]}
             for m in s["metros"]]
    rows += [{"date": d, "dimension": "team", "key": r["team"], "jobs": r["jobs"], "with_pay": r["with_pay"]}
             for r in s["teams"]]
    return rows


def record_snapshot(path=None, db=None, history_path=None):
    """Append (or replace) today's snapshot in the history CSV. Returns the number of rows written."""
    history_path = history_path or history_file()
    s = summarize(sourcer.search_jobs(path=db), sourcer.counts(db)["last_sync"], [])
    new = snapshot_rows(s) + dev_snapshot_rows(dev_summary(db), s["totals"]["as_of"])
    day = new[0]["date"]
    old = [r for r in read_history(history_path) if r["date"] != day]
    os.makedirs(os.path.dirname(os.path.abspath(history_path)), exist_ok=True)
    with open(history_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS, lineterminator="\n")
        w.writeheader()
        for r in sorted(old + new, key=lambda r: (r["date"], r["dimension"], r["key"])):
            w.writerow({k: r[k] for k in HISTORY_FIELDS})
    return len(new)


def trend(history, as_of, companies, total):
    """Week-over-week change from the history file, when a snapshot 6-8 days old exists."""
    days = sorted({r["date"] for r in history if r["date"] <= as_of.isoformat()})
    series = [(d, next(r["jobs"] for r in history if r["date"] == d and r["dimension"] == "total"))
              for d in days if any(r["date"] == d and r["dimension"] == "total" for r in history)]
    out = {"first_snapshot": days[0] if days else None, "snapshots": len(days), "series": series[-90:],
           "base_date": None, "total_change": None, "companies": []}
    base = None
    for back in (7, 6, 8):
        d = (as_of - timedelta(days=back)).isoformat()
        if d in days:
            base = d
            break
    if not base:
        return out
    then = {(r["dimension"], r["key"]): r["jobs"] for r in history if r["date"] == base}
    out["base_date"] = base
    prev_total = then.get(("total", "all"))
    if prev_total:
        out["total_change"] = {"from": prev_total, "to": total, "pct": pct(total - prev_total, prev_total, 1)}
    rows = []
    for c in companies:
        prev = then.get(("company", c["company"]))
        if prev and c["jobs"] >= MIN_COMPANY_JOBS:
            rows.append({"company": c["company"], "key": c["key"], "from": prev, "to": c["jobs"],
                         "change": c["jobs"] - prev, "pct": pct(c["jobs"] - prev, prev, 1)})
    rows.sort(key=lambda r: (-r["pct"], r["company"]))
    out["companies"] = rows
    return out


# ── Report catalogue ────────────────────────────────────────────────

REPORTS = [
    {"slug": "pay-transparency", "title": "Pay Transparency Index",
     "dek": "Which employers publish salary ranges on US job postings, by company and state, next to the state laws that require them."},
    {"slug": "visa-sponsorship", "title": "Visa Sponsorship Tracker",
     "dek": "Which companies' US job descriptions say they sponsor work visas, and which say they don't."},
    {"slug": "hiring-index", "title": "US Hiring Index",
     "dek": "Open US roles by company, metro and function at Fortune 500 and top tech employers, tracked nightly."},
    {"slug": "remote-work", "title": "Remote Work Share by Company",
     "dek": "How many US openings are remote, hybrid or on-site, by company and by function."},
    {"slug": "salaries", "title": "Salary Ranges by Role and Metro",
     "dek": "Published pay ranges for ten common roles across US metros, from employers' own postings."},
]
REPORT_SLUGS = {r["slug"]: r for r in REPORTS}


# ── Open data files ─────────────────────────────────────────────────

def _csv(rows, fields):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(fields)
    for r in rows:
        w.writerow(["" if r.get(f) is None else r.get(f) for f in fields])
    return buf.getvalue()


def _flat_pay(r, prefix="pay"):
    p = r.get(prefix) or {}
    return {"pay_n": p.get("n"), "pay_p25_k": p.get("p25_k"), "pay_median_k": p.get("median_k"),
            "pay_p75_k": p.get("p75_k"), "pay_median_low_k": p.get("median_low_k"),
            "pay_median_high_k": p.get("median_high_k")}


COMPANY_FIELDS = ["company", "key", "fortune500", "jobs", "capped", "with_pay", "pay_pct", "visa_yes", "visa_no",
                  "remote", "hybrid", "onsite", "remote_pct", "posted_7d", "dated", "top_team", "top_metro",
                  "pay_n", "pay_p25_k", "pay_median_k", "pay_p75_k", "pay_median_low_k", "pay_median_high_k"]
STATE_FIELDS = ["state", "name", "jobs", "with_pay", "pay_pct", "law", "law_effective", "law_in_force"]
METRO_FIELDS = ["metro", "name", "jobs", "with_pay", "pay_pct", "remote", "pay_n", "pay_p25_k", "pay_median_k",
                "pay_p75_k", "pay_median_low_k", "pay_median_high_k"]
TEAM_FIELDS = ["team", "jobs", "with_pay", "pay_pct", "remote", "remote_pct", "pay_n", "pay_p25_k", "pay_median_k",
               "pay_p75_k"]
SALARY_FIELDS = ["role", "role_name", "metro", "metro_name", "n", "p25_k", "median_k", "p75_k", "median_low_k",
                 "median_high_k"]

DATASETS = [  # (file stem, title, description)
    ("summary", "Summary", "Totals: postings, companies, share with pay, visa mentions, work mode."),
    ("companies", "Companies", "One row per company: open US postings, pay transparency, visa mentions, work mode, pay quartiles."),
    ("states", "States", "Postings and share with a published pay range per state, with the state's pay transparency law."),
    ("metros", "Metros", "Postings, share with pay, remote count and pay quartiles per US metro."),
    ("teams", "Functions", "Postings, pay transparency and remote share per job function (from titles)."),
    ("salaries", "Salaries by role and metro", "Pay quartiles (yearly midpoints, $K) per role and metro, n >= 5."),
    ("history", "History", "Nightly snapshot counts per company, metro and function since tracking began."),
]


def salary_rows(s):
    rows = []
    for r in s["roles"]:
        if r["pay"]:
            rows.append({"role": r["role"], "role_name": r["name"], "metro": "us", "metro_name": "United States",
                         **{k: r["pay"][k] for k in ("n", "p25_k", "median_k", "p75_k", "median_low_k", "median_high_k")}})
        for m in r["by_metro"]:
            rows.append({"role": r["role"], "role_name": r["name"], "metro": m["metro"], "metro_name": m["name"],
                         **{k: m[k] for k in ("n", "p25_k", "median_k", "p75_k", "median_low_k", "median_high_k")}})
    return rows


def open_data_files(s, base_url):
    """{path: (mimetype, text)} for /data/v1/*: CSV + JSON per dataset, plus the API index."""
    meta = {"source": SITE_NAME, "source_url": base_url + "/", "documentation": base_url + "/open-data",
            "license": LICENSE_NAME, "license_url": LICENSE_URL,
            "attribution": f'Data: {SITE_NAME} ({base_url}/open-data), {LICENSE_NAME}. Please link back.',
            "as_of": s["totals"]["as_of"]}
    companies = [dict(c, **_flat_pay(c)) for c in s["companies"]]
    metros = [dict(m, **_flat_pay(m)) for m in s["metros"]]
    teams = [dict(t, **_flat_pay(t)) for t in s["teams"]]
    tables = {
        "companies": (companies, COMPANY_FIELDS), "states": (s["states"], STATE_FIELDS),
        "metros": (metros, METRO_FIELDS), "teams": (teams, TEAM_FIELDS),
        "salaries": (salary_rows(s), SALARY_FIELDS),
        "history": (read_history(), HISTORY_FIELDS),
    }
    files = {}
    for name, (rows, fields) in tables.items():
        files[f"/data/v1/{name}.csv"] = ("text/csv", _csv(rows, fields))
        files[f"/data/v1/{name}.json"] = ("application/json", json.dumps(
            dict(meta, fields=fields, rows=[{f: r.get(f) for f in fields} for r in rows]),
            ensure_ascii=False, separators=(",", ":")))
    t = {k: v for k, v in s["totals"].items() if k != "pay_in_law_states"}
    t["pay_by_law_status"] = s["totals"]["pay_in_law_states"]
    files["/data/v1/summary.json"] = ("application/json", json.dumps(dict(meta, totals=t, trend=s["trend"]),
                                                                       ensure_ascii=False, indent=1))
    files["/data/v1/summary.csv"] = ("text/csv", _csv([{"metric": k, "value": v} for k, v in t.items()
                                                       if not isinstance(v, dict)], ["metric", "value"]))
    files["/data/v1/index.json"] = ("application/json", json.dumps(dict(meta, datasets=[
        {"name": n, "title": title, "description": d, "csv": f"{base_url}/data/v1/{n}.csv",
         "json": f"{base_url}/data/v1/{n}.json"} for n, title, d in DATASETS],
        widgets={"company": f"{base_url}/data/v1/jobs/company/{{key}}.json",
                 "role": f"{base_url}/data/v1/jobs/role/{{slug}}.json",
                 "location": f"{base_url}/data/v1/jobs/location/{{slug}}.json",
                 "badge": f"{base_url}/badges/{{key}}.svg"}), ensure_ascii=False, indent=1))
    return files


# ── Widget feeds ────────────────────────────────────────────────────

def widget_feed(kind, slug, base_url, now=None, limit=WIDGET_JOBS):
    """Latest `limit` jobs for a company / role / location, or None if there is no such page."""
    if kind == "company":
        cfg = sourcer.COMPANIES.get(slug)
        if not cfg:
            return None
        title, page = f"{cfg['name']} jobs in the US", f"/companies/{slug}"
        crit = {"company": cfg["name"]}
    elif kind == "role":
        if slug not in jobdata.ROLE_SLUGS:
            return None
        title, page = f"{jobdata.ROLE_SLUGS[slug]} jobs in the US", f"/roles/{slug}"
        crit = {"function": jobdata.ROLE_TERMS[slug]}
    elif kind == "location":
        if slug not in jobdata.LOCATION_SLUGS or slug not in jobdata.location_pages():
            return None
        name, tag = jobdata.LOCATION_SLUGS[slug]
        title, page = f"Jobs in {name}" if tag != "remote" else "Remote jobs in the US", f"/locations/{slug}"
        crit = {"geo_tag": tag}
    else:
        return None
    total = sourcer.count_jobs(**crit)
    if not total:
        return None
    paths = jobdata.detail_index()["paths"]
    jobs = []
    for j in sourcer.search_jobs(limit=limit, **crit):
        ts = jobdata.to_ts(j.get("posted")) or jobdata.to_ts(j.get("first_seen"))
        jobs.append({"title": j["title"], "company": j["company"], "location": j["location"],
                     "pay": jobdata.pay_text(j) or None,
                     "date": datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat() if ts else None,
                     "url": base_url + (paths.get(j["id"]) or page)})
    return {"title": title, "total": total, "url": base_url + page, "jobs": jobs,
            "source": SITE_NAME, "source_url": base_url + "/", "license": LICENSE_NAME}


RSS_JOBS = 30             # items in a company / role / location RSS feed


def rss_feed(kind, slug, base_url):
    """RSS 2.0 of the newest RSS_JOBS jobs for a widget target, or None."""
    from email.utils import format_datetime
    feed = widget_feed(kind, slug, base_url, limit=RSS_JOBS)
    if not feed:
        return None
    items = []
    for j in feed["jobs"]:
        when = (f"<pubDate>{format_datetime(datetime.fromisoformat(j['date']).replace(tzinfo=timezone.utc))}</pubDate>"
                if j["date"] else "")
        about = " · ".join(x for x in (j["company"], j["location"], j["pay"]) if x)
        items.append(f"<item><title>{escape(j['title'])} at {escape(j['company'])}</title><link>{escape(j['url'])}</link>"
                     f"<guid isPermaLink=\"true\">{escape(j['url'])}</guid>{when}"
                     f"<description>{escape(about)}</description></item>")
    self_url = f"{base_url}/feeds/{kind}/{slug}.xml"
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f"<title>{escape(feed['title'])}: {SITE_NAME}</title><link>{escape(feed['url'])}</link>"
            f'<atom:link href="{self_url}" rel="self" type="application/rss+xml"/>'
            f"<description>New openings, read nightly from the employers' own careers pages. {feed['total']:,} open now.</description>"
            "<language>en-us</language><ttl>720</ttl>" + "".join(items) + "</channel></rss>\n")


def widget_targets():
    """[(kind, slug)] for every widget feed the build writes."""
    out = [("company", k) for k in sorted(sourcer.COMPANIES) if sourcer.count_jobs(company=sourcer.COMPANIES[k]["name"])]
    out += [("role", s) for s in jobdata.ROLE_SLUGS if sourcer.count_jobs(function=jobdata.ROLE_TERMS[s])]
    out += [("location", s) for s in jobdata.location_pages()]
    return out


# ── SVG: badges and charts ──────────────────────────────────────────

def _text_width(text, size=11):
    """Rough Verdana/DejaVu width: good enough to size a badge."""
    wide = sum(1 for ch in text if ch in "MWmw@%")
    narrow = sum(1 for ch in text if ch in "il.,:;|!'1 ")
    return int(size * (0.62 * (len(text) - wide - narrow) + 0.9 * wide + 0.33 * narrow)) + 1


def badge_svg(label, value):
    """A flat two-part badge: label | value (shields.io style), plain SVG, no external fonts."""
    lw, vw = _text_width(label) + 12, _text_width(value) + 12
    w = lw + vw
    title = escape(f"{label}: {value}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" aria-label="{title}">'
            f"<title>{title}</title>"
            f'<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
            f'<stop offset="1" stop-opacity=".1"/></linearGradient>'
            f'<clipPath id="r"><rect width="{w}" height="20" rx="3" fill="#fff"/></clipPath>'
            f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#1a1a1e"/>'
            f'<rect x="{lw}" width="{vw}" height="20" fill="#0d8a3e"/><rect width="{w}" height="20" fill="url(#s)"/></g>'
            f'<g fill="#fff" text-anchor="middle" font-family="Verdana,DejaVu Sans,Geneva,sans-serif" font-size="11">'
            f'<text x="{lw / 2:.1f}" y="14">{escape(label)}</text>'
            f'<text x="{lw + vw / 2:.1f}" y="14">{escape(value)}</text></g></svg>')


def company_badge(key):
    cfg = sourcer.COMPANIES.get(key)
    if not cfg:
        return None
    n = sourcer.count_jobs(company=cfg["name"])
    if not n:
        return None
    return badge_svg(f"{cfg['name']} is hiring", f"{n:,} open US role{'s' if n != 1 else ''}")


CHART_CSS = (".bg{fill:#fff}.t{fill:#0c0c0e}.m{fill:#4a4a52}.bar{fill:#1a1a1e}.bar2{fill:#0d8a3e}.grid{stroke:#e6e6e2}"
             "@media (prefers-color-scheme:dark){.bg{fill:#141416}.t{fill:#f2f2f0}.m{fill:#a0a0a8}"
             ".bar{fill:#f2f2f0}.bar2{fill:#3fbf73}.grid{stroke:#303036}}")


def bar_chart_svg(rows, title, caption, max_value=None, width=720, highlight=None):
    """Horizontal bar chart. rows: [(label, value, value text)]; highlight: labels drawn in the 2nd colour."""
    bar_h, gap, top, label_w = 18, 8, 46, 190
    h = top + len(rows) * (bar_h + gap) + 34
    mx = max_value or max([v for _, v, _ in rows] + [1])
    plot = width - label_w - 70
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {h}" width="{width}" height="{h}" '
             f'role="img" aria-labelledby="ct cd" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif">',
             f"<style>{CHART_CSS}</style>", f'<title id="ct">{escape(title)}</title>',
             f'<desc id="cd">{escape(caption)}</desc>',
             f'<rect class="bg" width="{width}" height="{h}" rx="10"/>',
             f'<text class="t" x="16" y="28" font-size="16" font-weight="700">{escape(title)}</text>']
    for i, (label, value, text) in enumerate(rows):
        y = top + i * (bar_h + gap)
        bw = max(1, plot * (value / mx)) if mx else 1
        cls = "bar2" if highlight and label in highlight else "bar"
        short = label if len(label) <= 28 else label[:27] + "…"
        parts.append(f'<text class="m" x="{label_w - 8}" y="{y + 13}" font-size="12" text-anchor="end">{escape(short)}</text>'
                     f'<rect class="{cls}" x="{label_w}" y="{y}" width="{bw:.1f}" height="{bar_h}" rx="3"/>'
                     f'<text class="t" x="{label_w + bw + 6:.1f}" y="{y + 13}" font-size="12">{escape(text)}</text>')
    parts.append(f'<text class="m" x="16" y="{h - 12}" font-size="11">{escape(caption)}</text></svg>')
    return "".join(parts)


def line_chart_svg(series, title, caption, width=720, height=220):
    """A simple line chart for [(date, value)]; a note instead of a line when there are < 2 points."""
    pad_l, pad_r, top, bottom = 60, 20, 46, 40
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
             f'height="{height}" role="img" aria-labelledby="lt ld" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif">',
             f"<style>{CHART_CSS}</style>", f'<title id="lt">{escape(title)}</title>',
             f'<desc id="ld">{escape(caption)}</desc>', f'<rect class="bg" width="{width}" height="{height}" rx="10"/>',
             f'<text class="t" x="16" y="28" font-size="16" font-weight="700">{escape(title)}</text>']
    if len(series) < 2:
        parts.append(f'<text class="m" x="{width / 2}" y="{height / 2 + 6}" font-size="13" text-anchor="middle">'
                     f'Tracking started {escape(series[0][0] if series else "recently")}: the line appears after the second nightly snapshot.</text>')
    else:
        vals = [v for _, v in series]
        lo, hi = min(vals), max(vals)
        lo, hi = (lo * 0.95, hi * 1.05) if hi > lo else (lo * 0.9, hi * 1.1 + 1)
        pw, ph = width - pad_l - pad_r, height - top - bottom
        pts = [(pad_l + pw * i / (len(series) - 1), top + ph * (1 - (v - lo) / (hi - lo))) for i, (_, v) in enumerate(series)]
        for frac in (0, .5, 1):
            y = top + ph * (1 - frac)
            parts.append(f'<line class="grid" x1="{pad_l}" x2="{width - pad_r}" y1="{y:.1f}" y2="{y:.1f}"/>'
                         f'<text class="m" x="{pad_l - 6}" y="{y + 4:.1f}" font-size="11" text-anchor="end">'
                         f'{int(lo + (hi - lo) * frac):,}</text>')
        parts.append('<polyline fill="none" stroke-width="2.5" class="grid" style="stroke:#0d8a3e" points="'
                     + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '"/>')
        parts.append(f'<text class="m" x="{pad_l}" y="{height - 16}" font-size="11">{escape(series[0][0])}</text>'
                     f'<text class="m" x="{width - pad_r}" y="{height - 16}" font-size="11" text-anchor="end">{escape(series[-1][0])}</text>')
    parts.append(f'<text class="m" x="16" y="{height - 4}" font-size="10">{escape(caption)}</text></svg>')
    return "".join(parts)


def charts(s):
    """{name: svg} for every report chart (inline on the page and served at /charts/<name>.svg)."""
    t = s["totals"]
    big = [c for c in s["companies"] if c["jobs"] >= MIN_COMPANY_JOBS]
    src = f"Source: {SITE_NAME}, US postings as of {t['as_of']}. {LICENSE_NAME}."
    out = {}
    states = [r for r in s["states"] if r["jobs"] >= MIN_STATE_JOBS][:20]
    states.sort(key=lambda r: -r["pay_pct"])
    out["pay-transparency-by-state"] = bar_chart_svg(
        [(r["name"], r["pay_pct"], f"{r['pay_pct']}%") for r in states],
        "Share of US job postings with a pay range, by state", src + " Green: pay transparency law in force.",
        max_value=100, highlight={r["name"] for r in states if r["law_in_force"]})
    top = sorted(big, key=lambda c: (-c["pay_pct"], -c["jobs"]))[:15]
    out["pay-transparency-top-companies"] = bar_chart_svg(
        [(c["company"], c["pay_pct"], f"{c['pay_pct']}% of {c['jobs']:,}") for c in top],
        "Companies that publish pay on the most US postings", src, max_value=100)
    vy = sorted([c for c in s["companies"] if c["visa_yes"]], key=lambda c: (-c["visa_yes"], c["company"]))[:15]
    out["visa-sponsorship-companies"] = bar_chart_svg(
        [(c["company"], c["visa_yes"], f"{c['visa_yes']:,}") for c in vy],
        "US postings that say the employer sponsors visas", src)
    hi = s["companies"][:15]
    out["hiring-index-companies"] = bar_chart_svg(
        [(c["company"], c["jobs"], f"{c['jobs']:,}" + ("+" if c["capped"] else "")) for c in hi],
        "Most open US roles by company", src + " + = board read up to the per-company cap.")
    out["hiring-index-metros"] = bar_chart_svg(
        [(m["name"], m["jobs"], f"{m['jobs']:,}") for m in s["metros"][:15]], "Open roles by US metro", src)
    out["hiring-index-trend"] = line_chart_svg(s["trend"]["series"], "Open US roles tracked, nightly", src)
    rm = sorted(big, key=lambda c: (-c["remote_pct"], -c["jobs"]))[:15]
    out["remote-share-companies"] = bar_chart_svg(
        [(c["company"], c["remote_pct"], f"{c['remote_pct']}% of {c['jobs']:,}") for c in rm],
        "Companies with the highest remote share of US postings", src, max_value=100)
    out["remote-share-functions"] = bar_chart_svg(
        [(r["team"], r["remote_pct"], f"{r['remote_pct']}%") for r in s["teams"]],
        "Remote share of US postings by function", src, max_value=100)
    rp = [r for r in s["roles"] if r["pay"]]
    rp.sort(key=lambda r: -r["pay"]["median_k"])
    out["salaries-by-role"] = bar_chart_svg(
        [(r["name"], r["pay"]["median_k"], f"${r['pay']['median_k']}K (n={r['pay']['n']:,})") for r in rp],
        "Median published pay by role (yearly midpoint)", src)
    for r in s["roles"]:
        if len(r["by_metro"]) >= 2:
            ms = sorted(r["by_metro"], key=lambda m: -m["median_k"])[:12]
            out[f"salaries-{r['role']}"] = bar_chart_svg(
                [(m["name"], m["median_k"], f"${m['median_k']}K (n={m['n']})") for m in ms],
                f"{r['name']}: median published pay by metro", src)
    return out


# ── Structured data ─────────────────────────────────────────────────

def dataset_ld(name, description, url, as_of, base_url, files, keywords, measured):
    return {
        "@context": "https://schema.org", "@type": "Dataset", "name": name, "description": description,
        "url": url, "sameAs": url, "license": LICENSE_URL, "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": SITE_NAME, "url": base_url + "/"},
        "publisher": {"@type": "Organization", "name": SITE_NAME, "url": base_url + "/"},
        "dateModified": as_of, "temporalCoverage": as_of, "spatialCoverage": {"@type": "Place", "name": "United States"},
        "keywords": keywords, "variableMeasured": measured,
        "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv" if f.endswith(".csv") else "application/json",
                          "contentUrl": base_url + f} for f in files],
    }


# ── Developer jobs (app/tech.py) ────────────────────────────────────

DEV_MIN_JOBS = 15          # a /dev page needs this many jobs
DEV_MIN_COMBO = 15         # stack x metro, family x metro, stack x remote
DEV_MAX_COMBOS = 220       # cap on combo pages (file budget)
DEV_MIN_SALARY = 20        # postings with pay for a /dev/<slug>/salary page
DEV_MIN_COMPANY = 10       # company rows in the developer reports
# Families with an existing /roles page are not duplicated under /dev.
FAMILY_ROLE_PAGE = {"frontend": "/roles/frontend-engineer", "backend": "/roles/backend-engineer",
                    "software-engineering": "/roles/software-engineer"}
FAMILY_NOUN = {"mobile": "Mobile Engineer", "frontend": "Frontend Engineer", "full-stack": "Full Stack Engineer",
               "backend": "Backend Engineer", "data-engineering": "Data Engineer",
               "ml-ai": "Machine Learning & AI Engineer", "devops-sre": "DevOps, SRE & Platform Engineer",
               "security": "Security Engineer", "qa": "QA & Test Automation Engineer",
               "embedded": "Embedded & Firmware Engineer", "software-engineering": "Software Engineer"}
DEV_SPECIAL = {
    "remote": ("Remote Software Engineering Jobs in the US", "remote software engineering roles open to US candidates"),
    "visa-sponsorship": ("Software Engineer Jobs with Visa Sponsorship",
                         "software engineering roles whose description says the employer sponsors work visas"),
    "entry-level": ("Entry-Level & New Grad Software Engineer Jobs",
                    "intern, new grad, junior and associate software engineering roles"),
}
DEV_REPORTS = [
    {"slug": "developer-pay", "title": "Developer Pay Transparency Index",
     "dek": "Published pay for US software engineering roles by company, level, metro and stack."},
    {"slug": "stack-demand", "title": "Stack Demand Index",
     "dek": "Which languages, frameworks and clouds Fortune 500 and top tech companies hire for in the US."},
    {"slug": "dev-visa-sponsorship", "title": "Visa-Sponsoring Tech Employers",
     "dek": "Which employers' US software engineering postings say they sponsor work visas, and which say they don't."},
    {"slug": "dev-remote", "title": "Remote-Friendliness for Engineers",
     "dek": "Remote, hybrid and on-site share of US software engineering roles, by company, role family and stack."},
]
REPORTS[:0] = DEV_REPORTS
REPORT_SLUGS.update({r["slug"]: r for r in DEV_REPORTS})


def dev_label(slug):
    from . import tech
    if slug == "llm":
        return "LLM Engineer"
    if slug in tech.STACK_NAMES:
        kind = next(k for sl, _, k, *_ in tech.STACKS if sl == slug)
        return f"{tech.STACK_NAMES[slug]} {'Developer' if kind in ('language', 'framework') else 'Engineer'}"
    return FAMILY_NOUN.get(slug, slug)


def _dev_select(jobs, slug):
    """The dev jobs a /dev/<slug> page covers."""
    if slug == "remote":
        return [j for j in jobs if j["_mode"] == "remote"]
    if slug == "visa-sponsorship":
        return [j for j in jobs if j.get("visa") == "yes"]
    if slug == "entry-level":
        return [j for j in jobs if jobdata.level(j["title"]) == "intern"]
    return [j for j in jobs if j["_family"] == slug or slug in j["_stacks"]]


def _company_rows(jobs, min_jobs):
    by = defaultdict(list)
    for j in jobs:
        by[j["company"]].append(j)
    keys = jobdata.company_keys()
    rows = []
    for name, js in by.items():
        if len(js) < min_jobs:
            continue
        rng = [r for r in map(annual_range, js) if r]
        rows.append({"company": name, "key": keys.get(name), "jobs": len(js), "with_pay": len(rng),
                     "pay_pct": pct(len(rng), len(js)), "pay": pay_stats(rng),
                     "visa_yes": sum(j.get("visa") == "yes" for j in js), "visa_no": sum(j.get("visa") == "no" for j in js),
                     "remote": sum(j["_mode"] == "remote" for j in js), "hybrid": sum(j["_mode"] == "hybrid" for j in js),
                     "remote_pct": pct(sum(j["_mode"] == "remote" for j in js), len(js)),
                     "fortune500": any(j["fortune500"] for j in js)})
    rows.sort(key=lambda r: (-r["jobs"], r["company"]))
    return rows


_DEV_CACHE = {}


def dev_summary(path=None):
    """Aggregates over software jobs: pages to build, report tables. Cached per database state."""
    from . import tech
    path = path or sourcer.db_path()
    stamp = (path, jobdata._db_stamp(path), history_file())
    if stamp in _DEV_CACHE:
        return _DEV_CACHE[stamp]
    jobs = tech.dev_jobs(path)
    for j in jobs:
        j["_mode"] = jobdata.work_mode(j["title"], j["location"], j.get("workplace")) or "unknown"
    pages = set(jobdata.location_pages(path))
    metro_names = jobdata.METRO_NAMES
    n = len(jobs)

    def group_stats(js):
        rng = [r for r in map(annual_range, js) if r]
        return {"jobs": len(js), "with_pay": len(rng), "pay_pct": pct(len(rng), len(js)), "pay": pay_stats(rng),
                "remote": sum(j["_mode"] == "remote" for j in js), "remote_pct": pct(sum(j["_mode"] == "remote" for j in js), len(js)),
                "hybrid_pct": pct(sum(j["_mode"] == "hybrid" for j in js), len(js)),
                "visa_yes": sum(j.get("visa") == "yes" for j in js), "visa_no": sum(j.get("visa") == "no" for j in js),
                "companies": len({j["company"] for j in js}),
                "f500_jobs": sum(1 for j in js if j["fortune500"])}

    families = []
    for slug, name, _ in tech.FAMILIES:
        js = [j for j in jobs if j["_family"] == slug]
        families.append({"slug": slug, "name": name, "noun": FAMILY_NOUN[slug], **group_stats(js),
                         "page": None if slug in FAMILY_ROLE_PAGE or len(js) < DEV_MIN_JOBS else f"/dev/{slug}",
                         "role_page": FAMILY_ROLE_PAGE.get(slug)})
    stack_rows = []
    f500_total = sum(1 for j in jobs if j["fortune500"])
    for slug, name, kind, *_ in tech.STACKS:
        js = [j for j in jobs if slug in j["_stacks"]]
        st = group_stats(js)
        stack_rows.append({"slug": slug, "name": name, "kind": kind, **st, "share_pct": pct(len(js), n, 1),
                           "f500_share_pct": pct(st["f500_jobs"], f500_total, 1),
                           "other_share_pct": pct(len(js) - st["f500_jobs"], n - f500_total, 1),
                           "top_companies": [c for c, _ in Counter(j["company"] for j in js).most_common(3)],
                           "page": f"/dev/{slug}" if len(js) >= DEV_MIN_JOBS else None})
    stack_rows.sort(key=lambda r: (-r["jobs"], r["slug"]))

    page_slugs = [f["slug"] for f in families if f["page"]] + [s["slug"] for s in stack_rows if s["page"]]
    special = {k: len(_dev_select(jobs, k)) for k in DEV_SPECIAL}
    page_slugs += [k for k, c in special.items() if c >= DEV_MIN_JOBS]

    combos = Counter()
    for j in jobs:
        keys = [j["_family"]] if j["_family"] not in FAMILY_ROLE_PAGE else []
        keys += j["_stacks"]
        places = [t for t in (j.get("geo") or "").split() if t in metro_names and t in pages]
        if j["_mode"] == "remote":
            places.append("remote")
        for k in keys:
            if k in page_slugs:
                for p in places:
                    combos[(k, p)] += 1
    combo_list = sorted(((k, p, c) for (k, p), c in combos.items() if c >= DEV_MIN_COMBO), key=lambda x: (-x[2], x[0], x[1]))
    combo_list = combo_list[:DEV_MAX_COMBOS]

    salary_pages = []
    for slug in page_slugs:
        if slug in DEV_SPECIAL:
            continue
        rng = [r for r in map(annual_range, _dev_select(jobs, slug)) if r]
        if len(rng) >= max(DEV_MIN_SALARY, MIN_PAY_N):
            salary_pages.append(slug)

    levels = []
    for lvl, label in jobdata.LEVELS:
        js = [j for j in jobs if jobdata.level(j["title"]) == lvl]
        levels.append({"level": lvl, "name": label, **group_stats(js)})
    metros = []
    for slug, name in metro_names.items():
        js = [j for j in jobs if slug in (j.get("geo") or "").split()]
        if len(js) >= DEV_MIN_JOBS:
            metros.append({"metro": slug, "name": name, "page": f"/locations/{slug}" if slug in pages else None,
                           **group_stats(js)})
    metros.sort(key=lambda r: (-r["jobs"], r["metro"]))

    out = {"jobs": jobs, "totals": {"jobs": n, **group_stats(jobs), "share_of_board_pct": None},
           "families": families, "stacks": stack_rows, "levels": levels, "metros": metros,
           "companies": _company_rows(jobs, DEV_MIN_COMPANY), "page_slugs": page_slugs, "special": special,
           "combos": combo_list, "salary_pages": salary_pages,
           "stack_trend": stack_trend(read_history(), stack_rows)}
    _DEV_CACHE.clear()
    _DEV_CACHE[stamp] = out
    return out


def stack_trend(history, stack_rows):
    """Week-over-week change per stack from history rows with dimension "stack"."""
    days = sorted({r["date"] for r in history if r["dimension"] == "stack"})
    if len(days) < 2:
        return {"base_date": None, "rows": []}
    last = date.fromisoformat(days[-1])
    base = next((d for d in ((last - timedelta(days=b)).isoformat() for b in (7, 6, 8)) if d in days), None)
    if not base:
        return {"base_date": None, "rows": []}
    then = {r["key"]: r["jobs"] for r in history if r["date"] == base and r["dimension"] == "stack"}
    rows = [{"slug": s["slug"], "name": s["name"], "from": then[s["slug"]], "to": s["jobs"],
             "pct": pct(s["jobs"] - then[s["slug"]], then[s["slug"]], 1)}
            for s in stack_rows if then.get(s["slug"]) and s["jobs"] >= DEV_MIN_JOBS]
    rows.sort(key=lambda r: -r["pct"])
    return {"base_date": base, "rows": rows}


def dev_snapshot_rows(d, day):
    rows = [{"date": day, "dimension": "dev", "key": "all", "jobs": d["totals"]["jobs"], "with_pay": d["totals"]["with_pay"]}]
    rows += [{"date": day, "dimension": "family", "key": f["slug"], "jobs": f["jobs"], "with_pay": f["with_pay"]}
             for f in d["families"]]
    rows += [{"date": day, "dimension": "stack", "key": s["slug"], "jobs": s["jobs"], "with_pay": s["with_pay"]}
             for s in d["stacks"]]
    return rows


def dev_charts(d, as_of):
    src = f"Source: {SITE_NAME}, US software engineering postings as of {as_of}. {LICENSE_NAME}."
    out = {}
    st = [s for s in d["stacks"] if s["jobs"]][:20]
    out["stack-demand"] = bar_chart_svg([(s["name"], s["jobs"], f"{s['jobs']:,} ({s['share_pct']}%)") for s in st],
                                        "Stacks named in US software engineering postings", src)
    paid = sorted([s for s in d["stacks"] if s["pay"] and s["pay"]["n"] >= DEV_MIN_SALARY], key=lambda s: -s["pay"]["median_k"])[:20]
    out["developer-pay-by-stack"] = bar_chart_svg(
        [(s["name"], s["pay"]["median_k"], f"${s['pay']['median_k']}K (n={s['pay']['n']:,})") for s in paid],
        "Median published pay by stack, software roles", src)
    lv = [lvl for lvl in d["levels"] if lvl["pay"]]
    out["developer-pay-by-level"] = bar_chart_svg(
        [(lvl["name"], lvl["pay"]["median_k"], f"${lvl['pay']['median_k']}K (n={lvl['pay']['n']:,})") for lvl in lv],
        "Median published pay by level, software roles", src)
    top = sorted([c for c in d["companies"] if c["jobs"] >= 20], key=lambda c: (-c["pay_pct"], -c["jobs"]))[:15]
    out["developer-pay-transparency-companies"] = bar_chart_svg(
        [(c["company"], c["pay_pct"], f"{c['pay_pct']}% of {c['jobs']:,}") for c in top],
        "Share of software postings with a pay range, by company", src, max_value=100)
    vy = sorted([c for c in d["companies"] if c["visa_yes"]], key=lambda c: -c["visa_yes"])[:15]
    out["dev-visa-sponsorship"] = bar_chart_svg([(c["company"], c["visa_yes"], f"{c['visa_yes']:,}") for c in vy],
                                                "Software postings that say the employer sponsors visas", src)
    rm = sorted([c for c in d["companies"] if c["jobs"] >= 20], key=lambda c: (-c["remote_pct"], -c["jobs"]))[:15]
    out["dev-remote-companies"] = bar_chart_svg([(c["company"], c["remote_pct"], f"{c['remote_pct']}% of {c['jobs']:,}") for c in rm],
                                                "Remote share of software postings, by company", src, max_value=100)
    fam = [f for f in d["families"] if f["jobs"] >= DEV_MIN_JOBS]
    out["dev-remote-families"] = bar_chart_svg([(f["name"], f["remote_pct"], f"{f['remote_pct']}%") for f in fam],
                                               "Remote share by software role family", src, max_value=100)
    return out


def all_charts():
    s = summary()
    out = charts(s)
    out.update(dev_charts(dev_summary(), s["totals"]["as_of"]))
    return out


DEV_COMPANY_FIELDS = ["company", "key", "fortune500", "jobs", "with_pay", "pay_pct", "visa_yes", "visa_no", "remote",
                      "hybrid", "remote_pct", "pay_n", "pay_p25_k", "pay_median_k", "pay_p75_k", "pay_median_low_k",
                      "pay_median_high_k"]
DEV_STACK_FIELDS = ["slug", "name", "kind", "jobs", "share_pct", "f500_share_pct", "other_share_pct", "companies",
                    "with_pay", "pay_pct", "remote_pct", "visa_yes", "pay_n", "pay_p25_k", "pay_median_k", "pay_p75_k"]
DATASETS += [
    ("dev_companies", "Developer jobs by company", "Software engineering postings per company: pay transparency, pay quartiles, visa mentions, remote share."),
    ("dev_stacks", "Stack demand", "Postings naming each language/framework/cloud, share of software postings, Fortune 500 vs other, pay."),
]


JOB_LIST_FIELDS = ["title", "company", "fortune500", "location", "pay", "pay_min_k", "pay_max_k", "posted", "visa", "url"]
JOB_LISTS = [  # (file stem, title, description)
    ("new_jobs_with_pay", "New jobs with pay (last 7 days)",
     "One row per posting dated in the last 7 days that states a pay range, newest first. Spreadsheet-friendly."),
    ("visa_sponsor_jobs", "Jobs that say they sponsor visas",
     "One row per current posting whose description says the employer sponsors work visas, newest first."),
]
JOB_LIST_MAX = 5000


def _job_row(j, paths, base_url):
    rng = annual_range(j)
    return {"title": j["title"], "company": j["company"], "fortune500": int(bool(j["fortune500"])),
            "location": j["location"], "pay": jobdata.pay_text(j) or "",
            "pay_min_k": round(rng[0] / 1000) if rng else "", "pay_max_k": round(rng[1] / 1000) if rng else "",
            "posted": (j.get("posted") or j.get("first_seen") or "")[:10], "visa": j.get("visa") or "",
            "url": base_url + paths[j["id"]] if j["id"] in paths else j["url"]}


def job_lists(base_url, as_of, jobs=None, paths=None):
    """{stem: rows} for the job-level lists (newest first, at most JOB_LIST_MAX rows each)."""
    jobs = sourcer.search_jobs() if jobs is None else jobs
    paths = jobdata.detail_index()["paths"] if paths is None else paths
    week_ago = (date.fromisoformat(as_of) - timedelta(days=7)).isoformat()
    new_pay = [j for j in jobs if annual_range(j) and (j.get("date_kind") or "posted") == "posted"
               and (j.get("posted") or "")[:10] > week_ago]
    visa = [j for j in jobs if j.get("visa") == "yes"]
    return {"new_jobs_with_pay": [_job_row(j, paths, base_url) for j in new_pay[:JOB_LIST_MAX]],
            "visa_sponsor_jobs": [_job_row(j, paths, base_url) for j in visa[:JOB_LIST_MAX]]}


_LIST_CACHE = {}


def job_list_files(base_url, as_of):
    """CSV + JSON per job list, cached per database state (the build asks once per file)."""
    path = sourcer.db_path()
    stamp = (path, jobdata._db_stamp(path), base_url, as_of)
    if stamp not in _LIST_CACHE:
        _LIST_CACHE.clear()
        _LIST_CACHE[stamp] = _job_list_files(base_url, as_of)
    return _LIST_CACHE[stamp]


def _job_list_files(base_url, as_of):
    meta = {"source": SITE_NAME, "source_url": base_url + "/", "documentation": base_url + "/open-data",
            "license": LICENSE_NAME, "license_url": LICENSE_URL,
            "attribution": f'Data: {SITE_NAME} ({base_url}/open-data), {LICENSE_NAME}. Please link back.', "as_of": as_of}
    files = {}
    for name, rows in job_lists(base_url, as_of).items():
        files[f"/data/v1/{name}.csv"] = ("text/csv", _csv(rows, JOB_LIST_FIELDS))
        files[f"/data/v1/{name}.json"] = ("application/json", json.dumps(
            dict(meta, fields=JOB_LIST_FIELDS, rows=rows), ensure_ascii=False, separators=(",", ":")))
    return files


def all_open_data_files(base_url):
    s = summary()
    files = open_data_files(s, base_url)
    files.update(dev_open_data_files(dev_summary(), base_url, s["totals"]["as_of"]))
    files.update(job_list_files(base_url, s["totals"]["as_of"]))
    return files


def dev_open_data_files(d, base_url, as_of):
    meta = {"source": SITE_NAME, "source_url": base_url + "/", "documentation": base_url + "/open-data",
            "license": LICENSE_NAME, "license_url": LICENSE_URL,
            "attribution": f'Data: {SITE_NAME} ({base_url}/open-data), {LICENSE_NAME}. Please link back.', "as_of": as_of}
    files = {}
    for name, rows, fields in (("dev_companies", [dict(c, **_flat_pay(c)) for c in d["companies"]], DEV_COMPANY_FIELDS),
                               ("dev_stacks", [dict(s, **_flat_pay(s)) for s in d["stacks"]], DEV_STACK_FIELDS)):
        files[f"/data/v1/{name}.csv"] = ("text/csv", _csv(rows, fields))
        files[f"/data/v1/{name}.json"] = ("application/json", json.dumps(
            dict(meta, fields=fields, rows=[{f: r.get(f) for f in fields} for r in rows]), ensure_ascii=False,
            separators=(",", ":")))
    return files


# ── Company profiles and long-tail company pages ────────────────────

SUB_MIN_JOBS = 15          # jobs a company sub-page needs (role, remote, entry-level)
SUB_MIN_PAY = 30           # postings with pay for a "highest-paying" page
SUB_LIST = 100             # jobs listed on a sub-page
SUB_KINDS = {"remote": "Remote", "entry-level": "Entry-level", "highest-paying": "Highest-paying"}


def _sub_kind(j):
    """The non-role sub-pages a job belongs to."""
    out = []
    if jobdata.work_mode(j["title"], j["location"], j.get("workplace")) == "remote":
        out.append("remote")
    if jobdata.level(j["title"]) == "intern":
        out.append("entry-level")
    return out


_SUB_CACHE = {}


def company_subpages(path=None):
    """{company key: [sub slug, ...]} for every company sub-page worth building (cached per DB state)."""
    path = path or sourcer.db_path()
    stamp = (path, jobdata._db_stamp(path))
    if stamp in _SUB_CACHE:
        return _SUB_CACHE[stamp]
    keys = jobdata.company_keys()
    counts, pay = defaultdict(Counter), Counter()
    for j in sourcer.search_jobs(path=path):
        key = keys.get(j["company"])
        if not key:
            continue
        role = role_of(j)
        if role:
            counts[key][role] += 1
        for k in _sub_kind(j):
            counts[key][k] += 1
        pay[key] += bool(annual_range(j))
    out = {}
    for key, c in counts.items():
        subs = [s for s in jobdata.ROLE_SLUGS if c[s] >= SUB_MIN_JOBS]
        subs += [k for k in ("remote", "entry-level") if c[k] >= SUB_MIN_JOBS]
        if pay[key] >= SUB_MIN_PAY:
            subs.append("highest-paying")
        if subs:
            out[key] = subs
    _SUB_CACHE.clear()
    _SUB_CACHE[stamp] = out
    return out


def company_sub_jobs(jobs, sub):
    """The jobs on a company sub-page, in display order."""
    if sub in jobdata.ROLE_SLUGS:
        return [j for j in jobs if role_of(j) == sub]
    if sub == "highest-paying":
        return sorted((j for j in jobs if annual_range(j)), key=lambda j: -annual_range(j)[1])
    return [j for j in jobs if sub in _sub_kind(j)]


def company_profile(jobs):
    """What a company is hiring for, where, and what it pays, from its current postings."""
    teams, metros, roles = Counter(), Counter(), defaultdict(list)
    role_n = Counter()
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    new_7d = remote = entry = 0
    for j in jobs:
        teams[team(j["title"])] += 1
        for t in (j.get("geo") or "").split():
            if t in jobdata.METRO_NAMES:
                metros[jobdata.METRO_NAMES[t]] += 1
        r = role_of(j)
        if r:
            role_n[r] += 1
            rng = annual_range(j)
            if rng:
                roles[r].append(rng)
        kinds = _sub_kind(j)
        remote += "remote" in kinds
        entry += "entry-level" in kinds
        new_7d += (j.get("posted") or "")[:10] > week_ago
    role_pay = [{"role": r, "name": jobdata.ROLE_SLUGS[r], "jobs": role_n[r], **pay_stats(roles[r])}
                for r in jobdata.ROLE_SLUGS if pay_stats(roles[r])]
    return {"teams": [(t, n) for t, n in teams.most_common(8) if t != "Other"][:6],
            "metros": metros.most_common(6), "role_pay": role_pay, "role_jobs": role_n,
            "new_7d": new_7d, "remote": remote, "entry": entry}
