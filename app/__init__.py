"""Flask app for the US job board, backed by the local job store.

Production is a static build of this app (scripts/build_static.py) on Cloudflare
Pages; `./start.sh` runs it locally against whatever jobs.db holds.
"""
import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from flask import Flask, abort, jsonify, render_template, request, Response

from . import agents, blog, companies_meta, compare, jobdata, reports, sourcer, tech
from .jobdata import LOCATION_SLUGS, ROLE_SLUGS, ROLE_TERMS

POSTS_PER_PAGE = 20
ATS_NAMES = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workday": "Workday",
             "amazon": "careers site", "apple": "careers site", "microsoft": "careers site", "netflix": "careers site"}
PAGE_LIST_LIMIT = 200     # server-rendered company/role/location/weekly lists
WEEKLY_PAGES = 4          # weekly digests built: this week and the three before


@lru_cache(maxsize=None)
def asset_version(name):
    """Content hash for /static/<name>?v=..., so a deploy never pairs new HTML with a cached old asset."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", name)
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


WEEKLY_THIN_JOBS = 10     # weekly digests with fewer jobs are noindex and left out of the sitemap
COMPANY_THIN_JOBS = 3     # company pages with fewer jobs: same
# Job pages in sitemap-jobs.xml: a new domain that lists every job page at once gets most of them
# left "crawled, not indexed", so the sitemap carries the strongest ones (pay stated, newest first).
# Every job page is still built and still goes to IndexNow and the Indexing API (job-urls.txt).
SITEMAP_JOBS = 2000
VISA_MIN_STATEMENTS = 5   # postings that say yes or no before a company gets /visa-sponsorship/<key>
TOOLS = [("salary-check", "Salary and offer checker",
          "Type a role, metro and an offer: see how it compares with pay ranges that employers publish."),
         ("visa-sponsor-check", "Visa sponsor checker",
          "Does a company say it sponsors work visas? Check its current US postings."),
         ("resume-keyword-checker", "Resume keyword checker",
          "Paste your resume and a job description to see which key terms are missing.")]


def workers_dev_url():
    project = os.environ.get("CF_PAGES_PROJECT") or "fortune500-jobs"
    return f"https://{project}.loan-book.workers.dev"


def site_url():
    """Absolute base URL for canonical/OG/sitemap/JSON-LD.

    SITE_URL wins; else CANONICAL_HOST (a custom domain: https://<host>, see worker/canonical.js for the
    301 from workers.dev); else the workers.dev URL.
    """
    host = (os.environ.get("CANONICAL_HOST") or "").strip().strip("/")
    if host and "://" not in host:
        host = "https://" + host
    return (os.environ.get("SITE_URL") or host or workers_dev_url()).rstrip("/")


BLOG_POSTS = [
    {
        "slug": "apply-direct-greenhouse-linkedin",
        "title": "How to Apply Directly on Greenhouse (and Why It Beats LinkedIn)",
        "description": "Skip the middleman. Here's why applying directly through Greenhouse, Lever, and Ashby gets your resume seen faster.",
        "date": "2026-11-10",
        "category": "Job Search Tips",
    },
    {
        "slug": "openai-jobs-application-tips",
        "title": "OpenAI Jobs: Where to Find Them and How to Stand Out",
        "description": "A complete guide to finding live OpenAI openings and making your application competitive.",
        "date": "2026-11-08",
        "category": "Company Guides",
    },
    {
        "slug": "stripe-careers-application-guide",
        "title": "Stripe Careers: Application Tips + Live Openings",
        "description": "Everything you need to know about applying to Stripe — engineering, product, design, and operations roles.",
        "date": "2026-11-05",
        "category": "Company Guides",
    },
    {
        "slug": "remote-jobs-top-tech-companies",
        "title": "Remote Jobs at Top Tech Companies — November 2026",
        "description": "The best remote openings at Airbnb, Stripe, OpenAI, Datadog, and more. Updated weekly.",
        "date": "2026-11-01",
        "category": "Remote Work",
    },
    {
        "slug": "why-aggregators-show-dead-listings",
        "title": "Why Job Aggregators Show Dead Listings (and How We Fix It)",
        "description": "That perfect role you found on a job board? It might have closed weeks ago. Here's what aggregators won't tell you.",
        "date": "2026-10-28",
        "category": "Job Search Tips",
    },
    {
        "slug": "coinbase-jobs-engineering-product-design",
        "title": "Coinbase Jobs: Engineering, Product & Design Roles",
        "description": "A complete guide to Coinbase careers — engineering, product, and design openings with insider application tips.",
        "date": "2026-11-12",
        "category": "Company Guides",
    },
    {
        "slug": "palantir-careers-what-they-look-for",
        "title": "Palantir Careers: What They Look For + How to Apply",
        "description": "Insider tips on Palantir's unique hiring process — Forward Deployed Engineer, engineering, and BD roles.",
        "date": "2026-11-09",
        "category": "Company Guides",
    },
    {
        "slug": "datadog-jobs-engineering-data-science",
        "title": "Datadog Jobs: Engineering & Data Science Openings",
        "description": "A guide to Datadog careers — engineering, data science, and SRE roles at the cloud monitoring leader.",
        "date": "2026-11-06",
        "category": "Company Guides",
    },
    {
        "slug": "best-companies-work-2026-live-openings",
        "title": "Best Companies to Work for in 2026 — Live Openings",
        "description": "The best tech companies to work for in 2026, ranked by culture, growth, and hiring volume.",
        "date": "2026-11-03",
        "category": "Career Guide",
    },
    {
        "slug": "track-job-applications-favorites-tool",
        "title": "How to Track Job Applications: Our Free Favorites Tool",
        "description": "Stop losing track of your job applications. Save roles, track status, and email yourself a shortlist.",
        "date": "2026-10-25",
        "category": "Job Search Tips",
    },
]


def all_posts():
    """Hand-written template posts plus generated Markdown posts, newest first."""
    posts = [dict(p, kind="template", updated=p["date"], tags=[]) for p in BLOG_POSTS]
    posts += blog.markdown_posts()
    return sorted(posts, key=lambda p: (p["date"], p["slug"]), reverse=True)


def blog_pages(posts=None):
    return max(1, -(-len(posts if posts is not None else all_posts()) // POSTS_PER_PAGE))


def weekly_dates(today=None):
    """Mondays of the last WEEKLY_PAGES weeks, newest first."""
    monday = (today or date.today()) - timedelta(days=(today or date.today()).weekday())
    return [(monday - timedelta(weeks=i)).isoformat() for i in range(WEEKLY_PAGES)]


def live_company_keys():
    """Company pages worth building: boards with at least one US job right now."""
    live = {row["company"] for row in sourcer.counts()["by_company"] if row["jobs"]}
    return [key for key, cfg in sourcer.COMPANIES.items() if cfg["name"] in live]


def site_paths(today=None):
    """Every page of the site with its lastmod (or None). The sitemap and the static build use this."""
    posts = all_posts()
    paths = [("/", None), ("/about", None), ("/agents", None), ("/sourcer", None),
             ("/blog", posts[0]["updated"] if posts else None)]
    paths += [(f"/blog/page/{n}", None) for n in range(2, blog_pages(posts) + 1)]
    paths += [(f"/blog/{p['slug']}", p["updated"]) for p in posts]
    paths += [(f"/companies/{key}", None) for key in live_company_keys()]
    paths += [(f"/roles/{slug}", None) for slug in ROLE_SLUGS]
    paths += [(f"/locations/{slug}", None) for slug in jobdata.location_pages()]
    paths += [(f"/weekly/{d}", None) for d in weekly_dates(today)]
    paths += [("/reports", None)] + [(f"/reports/{r['slug']}", None) for r in reports.REPORTS]
    paths += [(f"/reports/salaries/{slug}", None) for slug in salary_role_pages()]
    paths += [("/open-data", None), ("/embed-jobs", None), ("/embed", None)]
    paths += [("/tools", None)] + [(f"/tools/{slug}", None) for slug, _, _ in TOOLS]
    paths += [(f"/visa-sponsorship/{key}", None) for key in visa_company_keys()]
    paths += [("/compare", None)] + [(f"/compare/{c['slug']}", None) for c in compare.COMPETITORS]
    live = set(live_company_keys())
    paths += [(f"/companies/{key}/{sub}", None) for key, subs in sorted(reports.company_subpages().items())
              if key in live for sub in subs]
    paths += [(p, None) for p in dev_paths()]
    return paths


def dev_paths():
    """/dev hub, family/stack/special pages, metro and remote combos, salary pages."""
    d = reports.dev_summary()
    out = ["/dev"] + [f"/dev/{slug}" for slug in d["page_slugs"]]
    out += [f"/dev/{k}/{p}" for k, p, _ in d["combos"]]
    out += [f"/dev/{slug}/salary" for slug in d["salary_pages"]]
    return out


def visa_company_keys():
    """Companies whose live postings say often enough whether they sponsor visas."""
    live = set(live_company_keys())
    return [c["key"] for c in reports.summary()["companies"]
            if c["key"] in live and c["visa_yes"] + c["visa_no"] >= VISA_MIN_STATEMENTS]


def salary_role_pages():
    """Roles with enough published pay for their own salary page."""
    return [r["role"] for r in reports.summary()["roles"] if r["pay"]]


def unlisted_paths(today=None):
    """Built pages that are noindex and stay out of the sitemap: thin pages and the embed frame."""
    out = {"/embed"}
    for d in weekly_dates(today):
        end = (date.fromisoformat(d) + timedelta(days=7)).isoformat()
        if sourcer.count_jobs(posted_from=d, posted_to=end) < WEEKLY_THIN_JOBS:
            out.add(f"/weekly/{d}")
    for row in sourcer.counts()["by_company"]:
        key = jobdata.company_keys().get(row["company"])
        if key and 0 < row["jobs"] < COMPANY_THIN_JOBS:
            out.add(f"/companies/{key}")
    return out


def extra_files():
    """Non-HTML files the static build writes besides sitemaps and shards: [(url path, file)]."""
    out = [(p, p.lstrip("/")) for p in reports.all_open_data_files(site_url())]
    out += [(f"/data/v1/jobs/{kind}/{slug}.json", f"data/v1/jobs/{kind}/{slug}.json")
            for kind, slug in reports.widget_targets()]
    out += [(f"/badges/{key}.svg", f"badges/{key}.svg") for key in live_company_keys()]
    out += [(f"/charts/{name}.svg", f"charts/{name}.svg") for name in reports.all_charts()]
    out += [(path, rel) for path, rel, _, _ in agents.files(site_url())]
    out += [(f"/feeds/{kind}/{slug}.xml", f"feeds/{kind}/{slug}.xml") for kind, slug in reports.widget_targets()]
    return out


def create_app(test_config=None):
    app = Flask(__name__, template_folder="templates", static_folder="../static")
    if test_config:
        app.config.update(test_config)

    app.jinja_env.filters["num"] = lambda n: f"{n:,}" if isinstance(n, (int, float)) else n
    app.jinja_env.filters["dev_label"] = reports.dev_label
    stats_cache = {}

    def stats():
        """sourcer.counts(), cached per database state (the static build renders ~15,000 pages)."""
        path = sourcer.db_path()
        stamp = (path, jobdata._db_stamp(path))
        if stamp not in stats_cache:
            stats_cache.clear()
            stats_cache[stamp] = sourcer.counts()
        return stats_cache[stamp]

    def live_company(key):
        """True when /companies/<key> exists: the board has US jobs right now."""
        cfg = sourcer.COMPANIES.get(key)
        return bool(cfg) and any(row["company"] == cfg["name"] and row["jobs"] for row in stats()["by_company"])

    @app.context_processor
    def seo_context():
        return {"site_url": site_url(), "asset_v": asset_version, "live_company": live_company,
                "noindex": False, "breadcrumb_items": breadcrumb_items}

    def breadcrumb_items(items):
        """schema.org ListItems for [(name, path or None)]; the current page gets its own URL."""
        base = site_url()
        return [{"@type": "ListItem", "position": i, "name": name,
                 "item": base + (path or request.path)} for i, (name, path) in enumerate(items, 1)]

    def with_views(jobs, now=None):
        """[(job, display fields)] for the job card macro."""
        now = now or int(time.time())
        paths = jobdata.detail_index()["paths"]
        return [(j, jobdata.view(j, now, paths)) for j in jobs]

    @app.route("/")
    def index():
        s = stats()
        live_names = {row["company"] for row in s["by_company"] if row["jobs"]}
        feed = dict(jobdata.manifest(), version=(s["last_sync"] or "0").replace(":", "").replace("+", ""),
                    pageSize=jobdata.HOME_PAGE_SIZE,
                    roles=jobdata.ROLE_GROUPS, locations=jobdata.LOCATION_GROUPS, usWide=sorted(jobdata.US_WIDE),
                    levels=jobdata.LEVEL_RULES, topCompanies=jobdata.top_companies(counts=s),
                    companyPages={c: k for c, k in jobdata.company_keys().items() if c in live_names},
                    newHist=jobdata.new_histogram())
        pages = jobdata.location_pages()
        d = reports.dev_summary()
        places = [LOCATION_SLUGS[slug][0] for slug in pages][:60]
        keys = jobdata.company_keys()
        company_links = [(keys[c], c) for c in jobdata.top_companies(counts=s, limit=48) if c in keys]
        return render_template("index.html", stats=s, feed=feed, levels=jobdata.LEVELS, modes=jobdata.MODES,
                               windows=jobdata.POSTED_WINDOWS, pay_steps=jobdata.PAY_STEPS, places=places,
                               place_links=[(slug, LOCATION_SLUGS[slug][0]) for slug in pages[:16]],
                               company_links=company_links, roles=list(ROLE_SLUGS.items()),
                               dev=d["totals"], dev_pages=d["page_slugs"], dev_families=[f for f in d["families"] if f["page"] or f["role_page"]][:8],
                               dev_stacks=[x for x in d["stacks"] if x["page"]][:8],
                               dev_stacks_all=[x for x in d["stacks"] if x["page"]][:16],
                               cards=with_views(sourcer.search_jobs(limit=jobdata.HOME_PAGE_SIZE)))

    @app.route("/jobs/<slug>")
    def job_page(slug):
        index = jobdata.detail_index()
        job = index["by_slug"].get(slug)
        if not job:
            abort(404)
        now = int(time.time())
        v = jobdata.view(job, now, index["paths"])
        # Byte-stable night to night unless the job changes: no sync time, no build date, no
        # relative dates, no lists of other jobs (wrangler then uploads only new/changed pages).
        desc = sourcer.description(job["id"])
        # Google's job posting guidelines want the full description: without one, no JobPosting
        # markup and noindex (the page stays useful for people and passes link equity).
        ld = jobdata.job_posting_ld(job, v, site_url(), desc, companies_meta.website(v["company_key"]))
        loc = jobdata.job_location_page(job)
        return render_template("pages/job.html", job=job, v=v, ld=ld if desc else None, desc=desc,
                               noindex=not desc, location_page=loc,
                               summary=jobdata.summary(job, v), meta=jobdata.meta_description(job, v, desc),
                               role_slug=job.get("_role"), role_name=ROLE_SLUGS.get(job.get("_role")),
                               salary_page=job.get("_role") if job.get("_role") in salary_role_pages() else None)

    @app.route("/data/jobs-<int:n>.json")
    @app.route("/data/dev-<int:n>.json", endpoint="dev_shard", defaults={"stream": "dev"})
    def job_shard(n, stream="jobs"):
        shards = jobdata.shards(stream=stream)
        if n >= len(shards):
            abort(404)
        return jsonify(shards[n])

    # ── SEO landing pages ────────────────────────────────────────────

    @app.route("/about")
    def about():
        return render_template("pages/about.html", stats=stats())

    @app.route("/agents")
    def agents_page():
        base = site_url()
        return render_template("pages/agents.html", stats=stats(), tools=agents.TOOLS_SUMMARY,
                               mcp_url=base + "/mcp", search_params=agents.SEARCH_PARAMS)

    @app.route("/llms.txt")
    @app.route("/llms-full.txt")
    @app.route("/openapi.json")
    @app.route("/agent/feed.json")
    @app.route("/agent/server-card.json")
    def agent_file():
        for path, _, mimetype, make in agents.files(site_url()):
            if path == request.path:
                return Response(make(), mimetype=mimetype)
        abort(404)

    @app.route("/sourcer")
    def sourcer_dashboard():
        s = stats()
        per_company = {row["company"]: row["jobs"] for row in s["by_company"]}
        companies_data = []
        for key, cfg in sourcer.COMPANIES.items():
            if not per_company.get(cfg["name"]):
                continue  # boards with no US jobs right now are not shown
            companies_data.append({
                "key": key,
                "name": cfg["name"],
                "ats": cfg["ats"],
                "slug": cfg["slug"],
                "fortune500": cfg.get("fortune500", False),
                "job_count": per_company.get(cfg["name"], 0),
                "board_url": sourcer.board_url(cfg),
            })
        # Sort by job count descending
        companies_data.sort(key=lambda x: x["job_count"], reverse=True)
        max_jobs = max([c["job_count"] for c in companies_data] + [1])
        return render_template("pages/sourcer.html",
                               stats=s,
                               companies=companies_data,
                               max_jobs=max_jobs)

    @app.route("/companies/<company_key>")
    def company_page(company_key):
        cfg = sourcer.COMPANIES.get(company_key)
        if not cfg:
            abort(404)
        total = sourcer.count_jobs(company=cfg["name"])
        if not total:
            abort(404)  # no US jobs: no page (a real 404, not an empty page)
        everything = sourcer.search_jobs(company=cfg["name"])
        jobs = everything[:PAGE_LIST_LIMIT]
        s = reports.summary()
        data = next((c for c in s["companies"] if c["company"] == cfg["name"]), None)
        return render_template("pages/company.html",
                               company=cfg,
                               company_key=company_key,
                               jobs=jobs, cards=with_views(jobs), total=total,
                               ats_name=ATS_NAMES.get(cfg["ats"], "careers site"),
                               data=data, as_of=s["totals"]["as_of"], min_share=reports.MIN_COMPANY_JOBS,
                               rss=f"/feeds/company/{company_key}.xml",
                               visa_page=company_key in visa_company_keys(),
                               profile=reports.company_profile(everything),
                               subs=reports.company_subpages().get(company_key, []), sub_label=sub_label,
                               website=companies_meta.website(company_key),
                               noindex=total < COMPANY_THIN_JOBS,
                               stats=stats())

    def sub_label(sub, name):
        if sub in ROLE_SLUGS:
            return f"{name} {ROLE_SLUGS[sub]} jobs"
        return {"remote": f"Remote jobs at {name}", "entry-level": f"Entry-level and intern jobs at {name}",
                "highest-paying": f"Highest-paying jobs at {name}"}[sub]

    @app.route("/companies/<company_key>/<sub>")
    def company_sub(company_key, sub):
        cfg = sourcer.COMPANIES.get(company_key)
        subs = reports.company_subpages().get(company_key, [])
        if not cfg or sub not in subs or not live_company(company_key):
            abort(404)
        everything = sourcer.search_jobs(company=cfg["name"])
        picked = reports.company_sub_jobs(everything, sub)
        ranges = [reports.annual_range(j) for j in picked if reports.annual_range(j)]
        s = reports.summary()
        shown = picked[:reports.SUB_LIST]
        return render_template("pages/company_sub.html", company=cfg, company_key=company_key, sub=sub,
                               heading=sub_label(sub, cfg["name"]), total=len(picked), all_jobs=len(everything),
                               pay=reports.pay_stats(ranges), with_pay=len(ranges), cards=with_views(shown),
                               role_name=ROLE_SLUGS.get(sub), siblings=[x for x in subs if x != sub],
                               sub_label=sub_label, as_of=s["totals"]["as_of"], stats=stats())

    @app.route("/compare")
    def compare_hub():
        s = reports.summary()
        return render_template("pages/compare_hub.html", competitors=compare.COMPETITORS, t=s["totals"],
                               checked=compare.CHECKED, ghost=compare.GHOST_SOURCES, stats=stats())

    @app.route("/compare/<slug>")
    def compare_page(slug):
        c = compare.SLUGS.get(slug)
        if not c:
            abort(404)
        s = reports.summary()
        return render_template("pages/compare.html", c=c, t=s["totals"], checked=compare.CHECKED,
                               others=[o for o in compare.COMPETITORS if o["slug"] != slug],
                               ghost=compare.GHOST_SOURCES, stats=stats())

    @app.route("/roles/<role_slug>")
    def role_page(role_slug):
        role_title = ROLE_SLUGS.get(role_slug)
        if not role_title:
            abort(404)
        terms = ROLE_TERMS.get(role_slug, [role_title])
        jobs = sourcer.search_jobs(function=terms, limit=PAGE_LIST_LIMIT)
        s = reports.summary()
        return render_template("pages/role.html",
                               facts=next((r for r in s["roles"] if r["role"] == role_slug), None),
                               as_of=s["totals"]["as_of"], rss=f"/feeds/role/{role_slug}.xml" if jobs else None,
                               role=role_title,
                               role_slug=role_slug,
                               jobs=jobs, cards=with_views(jobs),
                               total=sourcer.count_jobs(function=terms),
                               salary_page=role_slug in salary_role_pages(),
                               stats=stats())

    @app.route("/locations/<loc_slug>")
    def location_page(loc_slug):
        if loc_slug not in LOCATION_SLUGS:
            abort(404)
        location, tag = LOCATION_SLUGS[loc_slug]
        total = sourcer.count_jobs(geo_tag=tag)
        if total < jobdata.LOCATION_MIN_JOBS:
            abort(404)
        jobs = sourcer.search_jobs(geo_tag=tag, limit=PAGE_LIST_LIMIT)
        pages = jobdata.location_pages()
        kind = "remote" if tag == "remote" else "state" if len(tag) == 2 else "metro"
        others = [(s, LOCATION_SLUGS[s][0]) for s in pages if s != loc_slug and
                  (len(LOCATION_SLUGS[s][1]) == 2) == (kind == "state")][:12]
        s = reports.summary()
        facts = (next((m for m in s["metros"] if m["metro"] == tag), None) if kind == "metro" else
                 next((x for x in s["states"] if x["state"] == tag.upper()), None) if kind == "state" else None)
        return render_template("pages/location.html",
                               facts=facts, as_of=s["totals"]["as_of"], rss=f"/feeds/location/{loc_slug}.xml",
                               location=location, loc_slug=loc_slug, kind=kind,
                               jobs=jobs, cards=with_views(jobs), total=total, others=others,
                               stats=stats())

    # ── Blog ─────────────────────────────────────────────────────────

    def render_blog_index(page):
        posts = all_posts()
        pages = blog_pages(posts)
        if page < 1 or page > pages:
            abort(404)
        start = (page - 1) * POSTS_PER_PAGE
        return render_template("blog/index.html", posts=posts[start:start + POSTS_PER_PAGE],
                               page=page, pages=pages, total=len(posts), stats=stats())

    @app.route("/blog")
    def blog_index():
        return render_blog_index(1)

    @app.route("/blog/page/<int:page>")
    def blog_index_page(page):
        if page < 2:  # page 1 lives at /blog
            abort(404)
        return render_blog_index(page)

    @app.route("/blog/<slug>")
    def blog_post(slug):
        posts = all_posts()
        post = next((p for p in posts if p["slug"] == slug), None)
        if not post:
            abort(404)
        related = blog.related(post, posts)
        if post["kind"] == "markdown":
            return render_template("blog/post.html", post=post, article=post, related=related,
                                   body_html=blog.to_html(post["body"]), stats=stats())
        return render_template(f"blog/{slug}.html", post=post, article=post, posts=BLOG_POSTS,
                               related=related, stats=stats())

    # ── SEO utilities ────────────────────────────────────────────────

    # ── Reports, open data, widgets ──────────────────────────────────

    def report_context(slug):
        s = reports.summary()
        report = reports.REPORT_SLUGS[slug]
        base = site_url()
        return {"s": s, "t": s["totals"], "report": report, "reports": reports.REPORTS,
                "charts": reports.all_charts(), "d": reports.dev_summary(), "laws": reports.PAY_LAWS, "laws_upcoming": reports.PAY_LAWS_UPCOMING,
                "law_cities": reports.PAY_LAW_CITIES, "min_company": reports.MIN_COMPANY_JOBS,
                "min_pay": reports.MIN_PAY_N, "page_url": f"{base}/reports/{slug}", "stats": stats(),
                "us_states": jobdata.geo.US_STATES, "weekly_latest": weekly_dates(app.config.get("BUILD_TODAY"))[0],
                "dev_page_set": set(dev_paths())}

    def dataset(ctx, name, files, keywords, measured, description=None):
        return reports.dataset_ld(name, description or ctx["report"]["dek"], ctx["page_url"], ctx["t"]["as_of"],
                                  site_url(), files, keywords, measured)

    @app.route("/reports")
    def reports_index():
        s = reports.summary()
        return render_template("reports/index.html", s=s, t=s["totals"], reports=reports.REPORTS,
                               charts=reports.charts(s), stats=stats())

    @app.route("/reports/<slug>")
    def report_page(slug):
        if slug not in reports.REPORT_SLUGS:
            abort(404)
        ctx = report_context(slug)
        specs = {
            "pay-transparency": (["companies", "states"], ["pay transparency", "salary range", "job postings",
                                 "pay transparency law"], ["share of job postings with a pay range"]),
            "visa-sponsorship": (["companies"], ["visa sponsorship", "H-1B", "job postings"],
                                 ["postings that say the employer sponsors visas", "postings that say it does not"]),
            "hiring-index": (["companies", "metros", "teams", "history"], ["hiring", "job openings", "labor market"],
                             ["open job postings"]),
            "remote-work": (["companies", "teams"], ["remote work", "hybrid work", "job postings"],
                            ["share of postings that are remote", "hybrid", "on-site"]),
            "salaries": (["salaries"], ["salary", "pay range", "compensation"],
                         ["median yearly pay midpoint", "25th percentile", "75th percentile"]),
            "developer-pay": (["dev_companies", "dev_stacks"], ["software engineer salary", "developer pay",
                              "pay transparency"], ["share of postings with a pay range", "median yearly pay midpoint"]),
            "stack-demand": (["dev_stacks", "history"], ["programming languages", "tech stack", "developer jobs"],
                             ["postings naming each stack", "share of software postings"]),
            "dev-visa-sponsorship": (["dev_companies"], ["H-1B", "visa sponsorship", "software engineer jobs"],
                                     ["software postings that say the employer sponsors visas"]),
            "dev-remote": (["dev_companies", "dev_stacks"], ["remote software engineer jobs", "remote work"],
                           ["remote share of software postings"]),
        }
        names, keywords, measured = specs[slug]
        files = [f"/data/v1/{n}.{ext}" for n in names for ext in ("csv", "json")]
        ctx["files"] = files
        ctx["ld"] = dataset(ctx, f"{ctx['report']['title']} (US job postings)", files, keywords, measured)
        ctx["salary_pages"] = salary_role_pages()
        return render_template(f"reports/{slug.replace('-', '_')}.html", **ctx)

    @app.route("/reports/salaries/<role>")
    def salary_role_page(role):
        s = reports.summary()
        r = next((x for x in s["roles"] if x["role"] == role and x["pay"]), None)
        if not r:
            abort(404)
        ctx = report_context("salaries")
        ctx["page_url"] = f"{site_url()}/reports/salaries/{role}"
        ctx["r"] = r
        ctx["files"] = ["/data/v1/salaries.csv", "/data/v1/salaries.json"]
        ctx["ld"] = dataset(ctx, f"{r['name']} salary ranges by US metro", ctx["files"],
                            [f"{r['name']} salary", "pay range", "compensation"],
                            ["median yearly pay midpoint", "25th percentile", "75th percentile"],
                            description=f"Published pay ranges on {r['with_pay']:,} US {r['name']} job postings, "
                                        f"by metro and seniority.")
        ctx["others"] = [x for x in s["roles"] if x["pay"] and x["role"] != role]
        return render_template("reports/salary_role.html", **ctx)

    # ── Developer jobs ───────────────────────────────────────────────

    DEV_LIST = 100

    def dev_page_context(jobs, d):
        companies = Counter(j["company"] for j in jobs)
        stacks = Counter(s for j in jobs for s in j["_stacks"])
        rng = [r for r in map(reports.annual_range, jobs) if r]
        cards = with_views(jobs[:DEV_LIST])
        return {"total": len(jobs), "cards": cards, "jobs": jobs[:DEV_LIST], "companies": companies.most_common(8),
                "n_companies": len(companies), "top_stacks": [(s, tech.STACK_NAMES[s], c) for s, c in stacks.most_common(8)],
                "pay": reports.pay_stats(rng), "with_pay": len(rng),
                "remote": sum(j["_mode"] == "remote" for j in jobs), "visa_yes": sum(j.get("visa") == "yes" for j in jobs),
                "d": d, "stack_names": tech.STACK_NAMES, "family_names": tech.FAMILY_NAMES,
                "metro_names": jobdata.METRO_NAMES, "stats": stats(), "jobdata_keys": jobdata.company_keys(),
                "dev_page_set": set(dev_paths()),
                "dev_labels": {k: reports.dev_label(k) for k in list(tech.STACK_NAMES) + list(tech.FAMILY_NAMES)},
                "special_titles": {k: v[0] for k, v in reports.DEV_SPECIAL.items()}}

    @app.route("/dev")
    def dev_hub():
        d = reports.dev_summary()
        ctx = dev_page_context(d["jobs"], d)
        return render_template("dev/index.html", t=reports.summary()["totals"], **ctx)

    @app.route("/dev/<slug>")
    def dev_page(slug):
        d = reports.dev_summary()
        if slug not in d["page_slugs"]:
            abort(404)
        jobs = reports._dev_select(d["jobs"], slug)
        ctx = dev_page_context(jobs, d)
        place_links = [(p, c) for k, p, c in d["combos"] if k == slug]
        return render_template("dev/page.html", slug=slug, place=None, place_links=place_links,
                               special=reports.DEV_SPECIAL.get(slug), label=reports.dev_label(slug),
                               has_salary=slug in d["salary_pages"], **ctx)

    @app.route("/dev/<slug>/<place>")
    def dev_combo(slug, place):
        d = reports.dev_summary()
        if place == "salary":
            if slug not in d["salary_pages"]:
                abort(404)
            return dev_salary(slug, d)
        if not any(k == slug and p == place for k, p, _ in d["combos"]):
            abort(404)
        jobs = [j for j in reports._dev_select(d["jobs"], slug)
                if (j["_mode"] == "remote" if place == "remote" else place in (j.get("geo") or "").split())]
        ctx = dev_page_context(jobs, d)
        place_links = [(p, c) for k, p, c in d["combos"] if k == slug and p != place]
        return render_template("dev/page.html", slug=slug, place=place, place_links=place_links, special=None,
                               label=reports.dev_label(slug), has_salary=slug in d["salary_pages"], **ctx)

    def dev_salary(slug, d):
        jobs = reports._dev_select(d["jobs"], slug)
        rng = [(j, reports.annual_range(j)) for j in jobs]
        rng = [(j, r) for j, r in rng if r]
        by_metro, by_level = [], []
        for m, name in jobdata.METRO_NAMES.items():
            st = reports.pay_stats([r for j, r in rng if m in (j.get("geo") or "").split()])
            if st:
                by_metro.append({"metro": m, "name": name, **st})
        by_metro.sort(key=lambda r: -r["n"])
        for lvl, name in jobdata.LEVELS:
            st = reports.pay_stats([r for j, r in rng if jobdata.level(j["title"]) == lvl])
            if st:
                by_level.append({"name": name, **st})
        companies = []
        for c, _ in Counter(j["company"] for j, _ in rng).most_common():
            st = reports.pay_stats([r for j, r in rng if j["company"] == c])
            if st:
                companies.append({"company": c, "key": jobdata.company_keys().get(c), **st})
        t = reports.summary()["totals"]
        base = site_url()
        ld = reports.dataset_ld(f"{reports.dev_label(slug)} salary ranges in the US", f"Published pay ranges on "
                                f"{len(rng):,} US {reports.dev_label(slug)} postings, by metro, level and company.",
                                f"{base}/dev/{slug}/salary", t["as_of"], base,
                                ["/data/v1/dev_stacks.csv", "/data/v1/dev_stacks.json"],
                                [f"{reports.dev_label(slug)} salary", "software engineer salary"],
                                ["median yearly pay midpoint", "25th percentile", "75th percentile"])
        return render_template("dev/salary.html", slug=slug, label=reports.dev_label(slug), jobs_n=len(jobs),
                               pay=reports.pay_stats([r for _, r in rng]), by_metro=by_metro, by_level=by_level,
                               companies=companies[:25], t=t, ld=ld, d=d, page_url=f"{base}/dev/{slug}/salary",
                               min_pay=reports.MIN_PAY_N, stats=stats())

    @app.route("/open-data")
    def open_data():
        s = reports.summary()
        base = site_url()
        files = [f"/data/v1/{n}.{ext}" for n, _, _ in reports.DATASETS for ext in ("csv", "json")]
        ld = reports.dataset_ld("US job postings at Fortune 500 and top tech companies: aggregates",
                                "Nightly aggregates of US job postings read from employers' own careers pages: "
                                "counts, pay transparency, visa sponsorship mentions, work mode and pay quartiles "
                                "by company, state, metro, function and role.",
                                f"{base}/open-data", s["totals"]["as_of"], base, files,
                                ["job postings", "labor market", "pay transparency", "salaries", "open data"],
                                ["open job postings", "share with pay range", "visa sponsorship mentions",
                                 "remote share", "pay quartiles"])
        sample = next((c for c in s["companies"] if c["key"]), None)
        return render_template("pages/open_data.html", s=s, t=s["totals"], datasets=reports.DATASETS, ld=ld,
                               job_lists=reports.JOB_LISTS, job_list_max=reports.JOB_LIST_MAX,
                               sample=sample, license_name=reports.LICENSE_NAME, license_url=reports.LICENSE_URL,
                               stats=stats())

    @app.route("/tools")
    def tools_index():
        return render_template("tools/index.html", tools=TOOLS, t=reports.summary()["totals"], stats=stats())

    @app.route("/tools/salary-check")
    def salary_check():
        s = reports.summary()
        rows = reports.salary_rows(s)
        roles = sorted({(r["role"], r["role_name"]) for r in rows}, key=lambda x: x[1])
        return render_template("tools/salary_check.html", rows=rows, roles=roles, t=s["totals"], stats=stats())

    @app.route("/tools/resume-keyword-checker")
    def resume_check():
        return render_template("tools/resume_check.html", stats=stats())

    @app.route("/tools/visa-sponsor-check")
    def visa_check():
        s = reports.summary()
        live = set(live_company_keys())
        pages = set(visa_company_keys())
        companies = [{"name": c["company"], "key": c["key"] if c["key"] in live else None, "jobs": c["jobs"],
                      "yes": c["visa_yes"], "no": c["visa_no"], "f500": c["fortune500"],
                      "visa_page": c["key"] in pages} for c in s["companies"]]
        companies.sort(key=lambda c: c["name"].lower())
        sponsors = sorted((c for c in companies if c["yes"]), key=lambda c: (-c["yes"], c["name"]))
        return render_template("tools/visa_check.html", companies=companies, sponsors=sponsors[:25],
                               n_sponsors=len(sponsors), t=s["totals"], stats=stats())

    @app.route("/visa-sponsorship/<company_key>")
    def visa_company(company_key):
        if company_key not in sourcer.COMPANIES or company_key not in visa_company_keys():
            abort(404)
        cfg = sourcer.COMPANIES[company_key]
        s = reports.summary()
        c = next(x for x in s["companies"] if x["key"] == company_key)
        jobs = sourcer.search_jobs(company=cfg["name"])
        yes = [j for j in jobs if j.get("visa") == "yes"][:20]
        no = [j for j in jobs if j.get("visa") == "no"][:5]
        pages = set(visa_company_keys())
        others = [x for x in s["companies"] if x["key"] in pages and x["key"] != company_key and x["visa_yes"]][:12]
        return render_template("pages/visa_company.html", company=cfg, company_key=company_key, c=c,
                               yes_cards=with_views(yes), no_cards=with_views(no), others=others,
                               as_of=s["totals"]["as_of"], stats=stats())

    @app.route("/feeds/<kind>/<slug>.xml")
    def job_feed(kind, slug):
        xml = reports.rss_feed(kind, slug, site_url())
        if not xml:
            abort(404)
        return Response(xml, mimetype="application/rss+xml")

    @app.route("/embed-jobs")
    def embed_jobs():
        s = reports.summary()
        keys = live_company_keys()
        companies = sorted(((k, sourcer.COMPANIES[k]["name"]) for k in keys), key=lambda kv: kv[1].lower())
        return render_template("pages/embed_jobs.html", companies=companies, roles=list(ROLE_SLUGS.items()),
                               locations=[(sl, LOCATION_SLUGS[sl][0]) for sl in jobdata.location_pages()],
                               t=s["totals"], stats=stats())

    @app.route("/embed")
    def embed_frame():
        return render_template("pages/embed.html")

    @app.route("/data/v1/<path:name>")
    def open_data_file(name):
        m = re.fullmatch(r"jobs/(company|role|location)/([a-z0-9-]+)\.json", name)
        if m:
            feed = reports.widget_feed(m.group(1), m.group(2), site_url())
            if not feed:
                abort(404)
            return Response(json.dumps(feed, ensure_ascii=False, separators=(",", ":")), mimetype="application/json")
        files = reports.all_open_data_files(site_url())
        hit = files.get(f"/data/v1/{name}")
        if not hit:
            abort(404)
        return Response(hit[1], mimetype=hit[0])

    @app.route("/badges/<key>.svg")
    def badge(key):
        svg = reports.company_badge(key)
        if not svg:
            abort(404)
        return Response(svg, mimetype="image/svg+xml")

    @app.route("/charts/<name>.svg")
    def chart(name):
        svg = reports.all_charts().get(name)
        if not svg:
            abort(404)
        return Response(svg, mimetype="image/svg+xml")

    @app.route("/robots.txt")
    def robots():
        return Response(f"User-agent: *\nAllow: /\n\n# AI agents: {site_url()}/llms.txt (MCP server at {site_url()}/mcp)\n"
                        f"Sitemap: {site_url()}/sitemap.xml\n",
                        mimetype="text/plain")

    def _urlset(entries):
        base = site_url()
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        xml += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        for path, lastmod in entries:
            xml += f"  <url><loc>{base}{path}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "") + "</url>\n"
        return Response(xml + "</urlset>\n", mimetype="application/xml")

    def _split_paths():
        """(blog entries, other entries). Job pages change every nightly sync, so they carry its date."""
        synced = (stats()["last_sync"] or "")[:10] or None
        blog, pages = [], []
        hidden = unlisted_paths()
        for path, lastmod in site_paths():
            if path in hidden:
                continue
            (blog if path.startswith("/blog") else pages).append((path, lastmod or synced))
        return blog, pages

    @app.route("/sitemap.xml")
    def sitemap():
        """Sitemap index: blog posts and the rest are separate so Search Console reports them apart."""
        base = site_url()
        blog, pages = _split_paths()
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        xml += '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        for name, entries in (("sitemap-blog.xml", blog), ("sitemap-pages.xml", pages),
                              ("sitemap-jobs.xml", sitemap_job_entries())):
            dates = [d for _, d in entries if d]
            xml += f"  <sitemap><loc>{base}/{name}</loc>" + (f"<lastmod>{max(dates)}</lastmod>" if dates else "") + "</sitemap>\n"
        return Response(xml + "</sitemapindex>\n", mimetype="application/xml")

    @app.route("/feed.xml")
    def feed():
        """RSS 2.0 for the blog: the newest 50 posts."""
        from email.utils import format_datetime
        from xml.sax.saxutils import escape
        base = site_url()
        items = []
        for p in all_posts()[:50]:
            when = format_datetime(datetime.strptime(p["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc))
            link = f"{base}/blog/{p['slug']}"
            items.append(f"<item><title>{escape(p['title'])}</title><link>{link}</link>"
                         f"<guid isPermaLink=\"true\">{link}</guid><pubDate>{when}</pubDate>"
                         f"<description>{escape(p.get('description') or '')}</description></item>")
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" '
               'xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
               f"<title>Fortune 500 Job Board: US hiring data</title><link>{base}/blog</link>"
               f'<atom:link href="{base}/feed.xml" rel="self" type="application/rss+xml"/>'
               "<description>Daily posts on who is hiring in the US, built from live job listings.</description>"
               "<language>en-us</language>" + "".join(items) + "</channel></rss>\n")
        return Response(xml, mimetype="application/rss+xml")

    def job_entries():
        """Job detail pages, dated by their posting date (stable, so IndexNow only sends new ones)."""
        index = jobdata.detail_index()
        return [(index["paths"][j["id"]], (j.get("posted") or j.get("first_seen") or "")[:10] or None)
                for j in index["jobs"] if j.get("has_desc")]  # pages without a description are noindex

    def sitemap_job_entries():
        """The SITEMAP_JOBS strongest job pages: pay stated first, newest first within each group."""
        index = jobdata.detail_index()
        dated = dict(job_entries())
        ranked = sorted((j for j in index["jobs"] if index["paths"][j["id"]] in dated),
                        key=lambda j: not reports.annual_range(j))  # stable: keeps newest first
        return [(index["paths"][j["id"]], dated[index["paths"][j["id"]]]) for j in ranked[:SITEMAP_JOBS]]

    @app.route("/sitemap-jobs.xml")
    def sitemap_jobs():
        return _urlset(sitemap_job_entries())

    @app.route("/job-urls.txt")
    def job_urls():
        """Every indexable job page, `url<TAB>lastmod` per line: for IndexNow and the Indexing API,
        not served (the build lists it in .assetsignore)."""
        base = site_url()
        return Response("".join(f"{base}{p}\t{d or ''}\n" for p, d in job_entries()), mimetype="text/plain")

    @app.route("/sitemap-blog.xml")
    def sitemap_blog():
        return _urlset(_split_paths()[0])

    @app.route("/sitemap-pages.xml")
    def sitemap_pages():
        return _urlset(_split_paths()[1])

    # ── Weekly Digest ───────────────────────────────────────────────

    @app.route("/weekly/<date_str>")
    def weekly_digest(date_str):
        """Show jobs posted (or first seen) in the week starting date_str."""
        try:
            week_start = datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            abort(404)
        week_end = week_start + timedelta(days=7)
        week = dict(posted_from=week_start.strftime("%Y-%m-%d"), posted_to=week_end.strftime("%Y-%m-%d"))
        week_jobs = sourcer.search_jobs(limit=PAGE_LIST_LIMIT, **week)
        total = sourcer.count_jobs(**week)
        return render_template("pages/weekly.html",
                               total=total, noindex=total < WEEKLY_THIN_JOBS,
                               date_str=date_str,
                               week_start=week_start.strftime("%B %d, %Y"),
                               week_end=week_end.strftime("%B %d, %Y"),
                               jobs=week_jobs, cards=with_views(week_jobs),
                               stats=stats())

    @app.errorhandler(404)
    def not_found(e):
        return render_template("pages/404.html", stats=stats()), 404

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=5001, debug=True)
