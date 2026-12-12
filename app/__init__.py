"""Flask app for the US job board, backed by the local job store.

Production is a static build of this app (scripts/build_static.py) on Cloudflare
Pages; `./start.sh` runs it locally against whatever jobs.db holds.
"""
import hashlib
import os
import time
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from flask import Flask, abort, jsonify, render_template, request, Response

from . import blog, jobdata, sourcer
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


def site_url():
    """Absolute base URL for canonical/OG/sitemap/JSON-LD. SITE_URL wins, else the workers.dev URL."""
    project = os.environ.get("CF_PAGES_PROJECT") or "fortune500-jobs"
    return (os.environ.get("SITE_URL") or f"https://{project}.loan-book.workers.dev").rstrip("/")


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
    paths = [("/", None), ("/about", None), ("/sourcer", None),
             ("/blog", posts[0]["updated"] if posts else None)]
    paths += [(f"/blog/page/{n}", None) for n in range(2, blog_pages(posts) + 1)]
    paths += [(f"/blog/{p['slug']}", p["updated"]) for p in posts]
    paths += [(f"/companies/{key}", None) for key in live_company_keys()]
    paths += [(f"/roles/{slug}", None) for slug in ROLE_SLUGS]
    paths += [(f"/locations/{slug}", None) for slug in jobdata.location_pages()]
    paths += [(f"/weekly/{d}", None) for d in weekly_dates(today)]
    return paths


def create_app(test_config=None):
    app = Flask(__name__, template_folder="templates", static_folder="../static")
    if test_config:
        app.config.update(test_config)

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
        return {"site_url": site_url(), "asset_v": asset_version, "live_company": live_company}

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
        places = [LOCATION_SLUGS[slug][0] for slug in pages][:60]
        keys = jobdata.company_keys()
        company_links = [(keys[c], c) for c in jobdata.top_companies(counts=s, limit=16) if c in keys]
        return render_template("index.html", stats=s, feed=feed, levels=jobdata.LEVELS, modes=jobdata.MODES,
                               windows=jobdata.POSTED_WINDOWS, pay_steps=jobdata.PAY_STEPS, places=places,
                               place_links=[(slug, LOCATION_SLUGS[slug][0]) for slug in pages[:16]],
                               company_links=company_links, roles=list(ROLE_SLUGS.items()),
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
        ld = jobdata.job_posting_ld(job, v, site_url(), desc)
        return render_template("pages/job.html", job=job, v=v, ld=ld, desc=desc,
                               summary=jobdata.summary(job, v), meta=jobdata.meta_description(job, v, desc),
                               role_slug=job.get("_role"), role_name=ROLE_SLUGS.get(job.get("_role")))

    @app.route("/data/jobs-<int:n>.json")
    def job_shard(n):
        shards = jobdata.shards()
        if n >= len(shards):
            abort(404)
        return jsonify(shards[n])

    # ── SEO landing pages ────────────────────────────────────────────

    @app.route("/about")
    def about():
        return render_template("pages/about.html", stats=stats())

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
        jobs = sourcer.search_jobs(company=cfg["name"], limit=PAGE_LIST_LIMIT)
        return render_template("pages/company.html",
                               company=cfg,
                               company_key=company_key,
                               jobs=jobs, cards=with_views(jobs), total=total,
                               ats_name=ATS_NAMES.get(cfg["ats"], "careers site"),
                               stats=stats())

    @app.route("/roles/<role_slug>")
    def role_page(role_slug):
        role_title = ROLE_SLUGS.get(role_slug)
        if not role_title:
            abort(404)
        terms = ROLE_TERMS.get(role_slug, [role_title])
        jobs = sourcer.search_jobs(function=terms, limit=PAGE_LIST_LIMIT)
        return render_template("pages/role.html",
                               role=role_title,
                               role_slug=role_slug,
                               jobs=jobs, cards=with_views(jobs),
                               total=sourcer.count_jobs(function=terms),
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
        return render_template("pages/location.html",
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

    @app.route("/robots.txt")
    def robots():
        return Response(f"User-agent: *\nAllow: /\nSitemap: {site_url()}/sitemap.xml\n",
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
        for path, lastmod in site_paths():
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
                              ("sitemap-jobs.xml", job_entries())):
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
                for j in index["jobs"]]

    @app.route("/sitemap-jobs.xml")
    def sitemap_jobs():
        return _urlset(job_entries())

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
        return render_template("pages/weekly.html",
                               total=sourcer.count_jobs(**week),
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
