"""Flask app for the Fortune 500 job board, backed by the local job store."""
import os
from urllib.parse import quote, urlencode

from flask import Flask, abort, jsonify, render_template, request, session, Response

from . import blog, sourcer

SITE_URL = os.environ.get("SITE_URL", "https://fortune-500-job-board.onrender.com").rstrip("/")
POSTS_PER_PAGE = 20

DEMO_JOBS = [
    {"id": "1", "title": "Senior Product Manager", "company": "Google",
     "location": "Bengaluru, India", "function": "Product",
     "url": "https://careers.google.com/roles/product-senior-product-manager",
     "source": "demo", "fortune500": False},
    {"id": "2", "title": "Software Engineer", "company": "Amazon",
     "location": "Seattle, WA", "function": "Engineering",
     "url": "https://careers.amazon.com/software-engineer",
     "source": "demo", "fortune500": False},
    {"id": "3", "title": "Product Designer", "company": "Microsoft",
     "location": "Bengaluru, India", "function": "Design",
     "url": "https://careers.microsoft.com/product-designer",
     "source": "demo", "fortune500": False},
    {"id": "4", "title": "Data Scientist", "company": "Swiggy",
     "location": "Bengaluru, India", "function": "Data",
     "url": "https://careers.swiggy.com/data-scientist",
     "source": "demo", "fortune500": False},
    {"id": "5", "title": "Backend Engineer", "company": "Razorpay",
     "location": "Bengaluru, India", "function": "Engineering",
     "url": "https://careers.razorpay.com/backend-engineer",
     "source": "demo", "fortune500": False},
    {"id": "6", "title": "Program Manager", "company": "Palantir",
     "location": "Bengaluru, India", "function": "Program Management",
     "url": "https://jobs.palantir.com/program-manager",
     "source": "demo", "fortune500": False},
    {"id": "7", "title": "Marketing Lead", "company": "Flipkart",
     "location": "Bengaluru, India", "function": "Marketing",
     "url": "https://careers.flipkart.com/marketing-lead",
     "source": "demo", "fortune500": False},
]

# ── Content & SEO data ─────────────────────────────────────────────────────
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

# Substrings a role page matches in job titles or functions ("product manag" also
# catches the "Product Management" function jobfinder rows carry).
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


API_PAGE_SIZE = 50        # /api/jobs default page
API_MAX_PAGE_SIZE = 200
PAGE_LIST_LIMIT = 200     # server-rendered company/role/location/weekly lists


def _int_arg(name, default, lo, hi):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    value = max(lo, value)
    return min(hi, value) if hi is not None else value


def create_app(test_config=None):
    app = Flask(__name__, template_folder="templates", static_folder="../static")
    app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24)
    app.config["AUTO_SYNC"] = os.environ.get("AUTO_SYNC", "1") == "1"

    if test_config:
        app.config.update(test_config)

    def stats():
        return sourcer.counts()

    @app.context_processor
    def seo_context():
        return {"site_url": SITE_URL}

    def all_posts():
        """Hand-written template posts plus generated Markdown posts, newest first."""
        posts = [dict(p, kind="template", updated=p["date"], tags=[]) for p in BLOG_POSTS]
        posts += blog.markdown_posts()
        return sorted(posts, key=lambda p: (p["date"], p["slug"]), reverse=True)

    # Sync in a background thread, never on a request: a full sync takes
    # minutes and gunicorn kills requests after 30s. Pages serve whatever the
    # DB holds meanwhile (boards are saved as they finish).
    if app.config["AUTO_SYNC"]:
        sourcer.start_background_sync(loop=True)

    @app.route("/")
    def index():
        return render_template("index.html",
                               favorites=session.get("favorites", []),
                               stats=stats())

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
            return render_template("pages/404.html", stats=stats()), 404
        jobs = sourcer.search_jobs(company=cfg["name"], limit=PAGE_LIST_LIMIT)
        return render_template("pages/company.html",
                                 company=cfg,
                                 company_key=company_key,
                                 jobs=jobs,
                                 total=sourcer.count_jobs(company=cfg["name"]),
                                 stats=stats())

    @app.route("/roles/<role_slug>")
    def role_page(role_slug):
        role_title = ROLE_SLUGS.get(role_slug)
        if not role_title:
            return render_template("pages/404.html", stats=stats()), 404
        terms = ROLE_TERMS.get(role_slug, [role_title])
        jobs = sourcer.search_jobs(function=terms, limit=PAGE_LIST_LIMIT)
        return render_template("pages/role.html",
                               role=role_title,
                               role_slug=role_slug,
                               jobs=jobs,
                               total=sourcer.count_jobs(function=terms),
                               stats=stats())

    @app.route("/locations/<loc_slug>")
    def location_page(loc_slug):
        location = LOCATION_SLUGS.get(loc_slug)
        if not location:
            return render_template("pages/404.html", stats=stats()), 404
        terms = LOCATION_TERMS.get(loc_slug, [location])
        jobs = sourcer.search_jobs(location=terms, limit=PAGE_LIST_LIMIT)
        return render_template("pages/location.html",
                               location=location,
                               loc_slug=loc_slug,
                               jobs=jobs,
                               total=sourcer.count_jobs(location=terms),
                               stats=stats())

    # ── Blog ─────────────────────────────────────────────────────────

    @app.route("/blog")
    def blog_index():
        posts = all_posts()
        pages = max(1, -(-len(posts) // POSTS_PER_PAGE))
        page = request.args.get("page", 1, type=int)
        if page < 1 or page > pages:
            abort(404)
        start = (page - 1) * POSTS_PER_PAGE
        return render_template("blog/index.html", posts=posts[start:start + POSTS_PER_PAGE],
                               page=page, pages=pages, total=len(posts), stats=stats())

    @app.route("/blog/<slug>")
    def blog_post(slug):
        posts = all_posts()
        post = next((p for p in posts if p["slug"] == slug), None)
        if not post:
            return render_template("pages/404.html", stats=stats()), 404
        related = blog.related(post, posts)
        if post["kind"] == "markdown":
            return render_template("blog/post.html", post=post, article=post, related=related,
                                   body_html=blog.to_html(post["body"]), stats=stats())
        return render_template(f"blog/{slug}.html", post=post, article=post, posts=BLOG_POSTS,
                               related=related, stats=stats())

    # ── AI Content Generator (Admin) ──────────────────────────────────

    @app.route("/admin/ai")
    def ai_generator():
        """Admin page for AI-powered content generation using free OpenRouter models."""
        api_key_set = bool(os.environ.get("OPENROUTER_API_KEY", ""))
        # Build list of companies with job counts for the generator
        companies_data = []
        per_company = {row["company"]: row["jobs"] for row in stats()["by_company"]}
        for key, cfg in sourcer.COMPANIES.items():
            company_jobs = sourcer.search_jobs(company=cfg["name"], limit=30)
            titles = list(dict.fromkeys([j["title"] for j in company_jobs]))[:6]
            companies_data.append({
                "key": key,
                "name": cfg["name"],
                "ats": cfg["ats"],
                "job_count": per_company.get(cfg["name"], 0),
                "top_titles": titles,
            })
        companies_data.sort(key=lambda x: x["job_count"], reverse=True)

        # Available free models
        from .openrouter import DEFAULT_FREE_MODELS
        return render_template("pages/ai-generator.html",
                               api_key_set=api_key_set,
                               models=DEFAULT_FREE_MODELS,
                               companies=companies_data,
                               stats=stats())

    @app.route("/admin/ai/generate", methods=["POST"])
    def ai_generate():
        """AJAX endpoint to generate content."""
        data = request.get_json(silent=True) or {}
        content_type = data.get("type", "blog")
        company_key = data.get("company_key", "")
        role_title = data.get("role", "")

        if content_type == "blog" and company_key in sourcer.COMPANIES:
            cfg = sourcer.COMPANIES[company_key]
            company_jobs = sourcer.search_jobs(company=cfg["name"], limit=PAGE_LIST_LIMIT)
            from . import openrouter as or_api
            result = or_api.generate_for_company(company_key, cfg, company_jobs)
            return jsonify({"success": True, **result})

        if content_type == "meta" and company_key in sourcer.COMPANIES:
            cfg = sourcer.COMPANIES[company_key]
            company_jobs = sourcer.search_jobs(company=cfg["name"], limit=PAGE_LIST_LIMIT)
            titles = [j["title"] for j in company_jobs]
            from . import openrouter as or_api
            meta = or_api.generate_company_meta_description(
                company_name=cfg["name"],
                job_count=len(company_jobs),
                top_roles=titles[:6],
            )
            return jsonify({"success": True, "meta_description": meta})

        if content_type == "role_guide" and role_title:
            role_jobs = sourcer.search_jobs(function=role_title, limit=PAGE_LIST_LIMIT)
            companies = list(dict.fromkeys([j["company"] for j in role_jobs]))[:8]
            from . import openrouter as or_api
            guide = or_api.generate_role_guide(
                role_title=role_title,
                companies_hiring=companies,
                total_openings=sourcer.count_jobs(function=role_title),
            )
            return jsonify({"success": True, "guide_html": guide})

        return jsonify({"success": False, "error": "Invalid parameters"}), 400

    # ── SEO utilities ────────────────────────────────────────────────

    @app.route("/robots.txt")
    def robots():
        return Response("""User-agent: *
Allow: /
Sitemap: {SITE_URL}/sitemap.xml
""".replace("{SITE_URL}", SITE_URL), mimetype="text/plain")

    @app.route("/sitemap.xml")
    def sitemap():
        base = SITE_URL
        posts = all_posts()
        urls = [(f"{base}/", None), (f"{base}/about", None),
                (f"{base}/blog", posts[0]["updated"] if posts else None)]
        urls += [(f"{base}/companies/{key}", None) for key in sourcer.COMPANIES]
        urls += [(f"{base}/roles/{slug}", None) for slug in ROLE_SLUGS]
        urls += [(f"{base}/locations/{slug}", None) for slug in LOCATION_SLUGS]
        urls += [(f"{base}/blog/{p['slug']}", p["updated"]) for p in posts]

        xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        xml += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        for u, lastmod in urls:
            xml += f"  <url><loc>{u}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "") + "</url>\n"
        xml += "</urlset>\n"
        return Response(xml, mimetype="application/xml")

    # ── Weekly Digest ───────────────────────────────────────────────

    @app.route("/weekly/<date_str>")
    def weekly_digest(date_str):
        """Show jobs posted (or first seen) in the week starting date_str."""
        from datetime import datetime, timedelta
        try:
            week_start = datetime.strptime(date_str, "%Y-%m-%d")
            week_end = week_start + timedelta(days=7)
        except ValueError:
            return render_template("pages/404.html", stats=stats()), 404

        week = dict(posted_from=week_start.strftime("%Y-%m-%d"), posted_to=week_end.strftime("%Y-%m-%d"))
        week_jobs = sourcer.search_jobs(limit=PAGE_LIST_LIMIT, **week)
        return render_template("pages/weekly.html",
                               total=sourcer.count_jobs(**week),
                               date_str=date_str,
                               week_start=week_start.strftime("%B %d, %Y"),
                               week_end=week_end.strftime("%B %d, %Y"),
                               jobs=week_jobs,
                               stats=stats())

    # ── API routes (unchanged) ──────────────────────────────────────

    @app.route("/api/stats")
    def api_stats():
        return jsonify(stats())

    @app.route("/api/sync", methods=["POST"])
    def api_sync():
        started = not sourcer.sync_running()
        if started:
            sourcer.start_background_sync(force=True)
        return jsonify({"started": started, **stats()}), 202

    @app.route("/api/companies")
    def api_companies():
        return jsonify({"companies": sourcer.COMPANIES})

    @app.route("/api/jobs")
    def api_jobs():
        function_filter = request.args.get("function", "").strip()
        location_filter = request.args.get("location", "").strip()
        favorite_only = request.args.get("favorite", "false") == "true"
        use_demo = request.args.get("demo", "false") == "true"
        limit = _int_arg("limit", API_PAGE_SIZE, 1, API_MAX_PAGE_SIZE)
        offset = _int_arg("offset", 0, 0, None)
        ids = session.get("favorites", []) if favorite_only else None

        if use_demo:
            matches = [j for j in DEMO_JOBS
                       if function_filter.lower() in j["function"].lower()
                       and location_filter.lower() in j["location"].lower()
                       and (ids is None or j["id"] in ids)]
            total, jobs = len(matches), matches[offset:offset + limit]
        else:
            jobs = sourcer.search_jobs(function_filter, location_filter, ids=ids,
                                       limit=limit, offset=offset)
            total = sourcer.count_jobs(function_filter, location_filter, ids=ids)

        return jsonify({
            "jobs": jobs,
            "count": len(jobs),
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(jobs) < total,
            "filters": {
                "function": function_filter,
                "location": location_filter,
                "favorite": favorite_only,
                "demo": use_demo,
            }
        })

    @app.route("/api/toggle-favorite", methods=["POST"])
    def toggle_favorite():
        job_id = str((request.get_json(silent=True) or {}).get("job_id") or "")
        if not job_id:
            return jsonify({"error": "job_id required"}), 400

        favorites = session.get("favorites", [])
        if job_id in favorites:
            favorites.remove(job_id)
            is_fav = False
        else:
            favorites.append(job_id)
            is_fav = True
        session["favorites"] = favorites

        return jsonify({"favorite": is_fav, "favorites": favorites})

    @app.route("/api/email-jobs", methods=["POST"])
    def email_jobs():
        data = request.get_json(silent=True) or {}
        job_ids = {str(i) for i in data.get("job_ids") or []}
        recipient = data.get("recipient") or ""

        if not job_ids:
            return jsonify({"error": "job_ids required"}), 400

        jobs = sourcer.search_jobs(ids=sorted(job_ids))
        jobs += [j for j in DEMO_JOBS if j["id"] in job_ids]

        subject = "Job Recommendations from Fortune 500 Companies"
        body = "\n".join(
            f"{j['title']} at {j['company']} - {j['location']} - {j['url']}"
            for j in jobs
        )
        query = urlencode({"subject": subject, "body": body}, quote_via=quote)
        return jsonify({"jobs": len(jobs), "mailto": f"mailto:{recipient}?{query}"})

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not found"}), 404
        return render_template("pages/404.html", stats=stats()), 404

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=5001, debug=True)
