# jobfinder-ats

Current version: **4.0.0** (2026-12-12), see [CHANGELOG.md](CHANGELOG.md).

Job board for Fortune 500 and top tech companies, published as a **static site on Cloudflare Pages**
(project `fortune500-jobs`, https://fortune500-jobs.loan-book.workers.dev). This Mac rebuilds and deploys it every
night; there is no server. The Flask app in `app/` renders the pages, both for local development and for
the static build.

Jobs come from two places:

- Public job-board APIs, fetched by `app/sourcer.py`: ~126 Greenhouse boards, Lever, Ashby,
  ~80 Workday tenants (public CXS search endpoint), and the Amazon, Apple, Microsoft and Netflix
  careers-site APIs (US postings). Meta and Google are not sourced (no permitted public JSON API).
- `data/jobfinder.json`, the daily export from the `jobfinder` project (LinkedIn, Naukri, job boards).
  `jobfinder/publish.py` rewrites and pushes it after each 22:00 run; the nightly sync loads it.

Tunables (env): `MAX_JOBS_PER_COMPANY` (default 500), `SYNC_WORKERS` (default 8), `JOB_PAGE_CAP`
(default 15000 job detail pages).

## Local development

    python3 -m app.sourcer          # sync into ./jobs.db (6-11 min)
    ./start.sh                      # Flask on http://localhost:8080
    python3 -m pytest -q            # tests (no network; the static-build filter test needs node)

## Static build

    JOBS_DB=jobs.db python3 scripts/build_static.py            # writes dist/
    python3 scripts/build_static.py --serve 8000               # preview dist/ with Pages' URL rules

Every page in `app.site_paths()` (home, about, sourcer, blog index pages and posts, company, role,
location and weekly pages) and every job detail page is rendered with Flask's test client and written as `<path>.html`, which Pages
serves at the extensionless URL without a redirect. Also written: `404.html`, `robots.txt`,
`sitemap.xml` (+ `sitemap-blog.xml`, `sitemap-pages.xml`, `sitemap-jobs.xml`), `static/`, the Google verification file at the root (plus a `_redirects` rewrite so its
`.html` URL is not redirected), and the job feed in `data/jobs-<n>.json`. The build fails, leaving the
previous `dist/` in place, if any internal link or sitemap URL does not resolve.

The home page embeds the newest 50 jobs. "Load more" (or scrolling) and the filters read the JSON
shards (`app/jobdata.py`: string tables + array rows; shard 0 holds 1,000 jobs, later shards 5,000).
Search and filters run in the browser (`static/jobs.js`, a copy of `jobdata.filter_rows()`; tests run both
and compare): keyword (title, company, team, role aliases), where (city aliases: `bangalore` = Bengaluru,
`india`, `delhi ncr`), date posted, experience level (from the title), work mode (from the location),
company and Fortune 500. Every filter is in the query string, so links can be shared. Dates are labelled
relative to the visitor's clock: Posted (ATS publish date), Updated (old Greenhouse rows, `updated_at`)
or Found (jobfinder rows: first seen by its scraper). Save / Applied / Hide and the last-visit time are
kept in localStorage.

Job detail pages (`/jobs/<slug>-<key>`, JobPosting JSON-LD, `sitemap-jobs.xml`) are written for up to
`JOB_PAGE_CAP` (default 15,000) jobs: jobfinder and India PM rows first, then other India rows, then the
newest jobs with a location Google accepts. Nothing on a detail page depends on the build date or on
other jobs, so the nightly deploy uploads only new and changed pages. The build stops if the site would pass 19,000 files
(Cloudflare's free plan allows 20,000).

`SITE_URL` sets the absolute URLs (canonical, og:url, sitemap, JSON-LD). It defaults to
`https://$CF_PAGES_PROJECT.loan-book.workers.dev`; set it when a custom domain is attached.

## Nightly pipeline

`scripts/nightly.sh`, run by launchd at 22:30 (`scripts/com.pushpendra.jobfinder-nightly.plist`, wrapped in
`caffeinate -i`):

1. waits for jobfinder's 22:00 run, then `git pull --ff-only` (picks up its `data/jobfinder.json` push);
2. one full sync into `~/.local/share/jobfinder-ats/jobs.db` (kept between nights, so first-seen dates
   survive and a board that fails tonight keeps yesterday's rows); stops if fewer than `NIGHTLY_MIN_JOBS`
   (default 1000) jobs;
3. writes the day's blog posts from that DB and commits + pushes `content/blog` on master
   (`scripts/daily_blog.py --db ... --publish`; a failure here only skips the posts);
4. builds `dist/` and deploys it: `npx -y wrangler@4 pages deploy dist --project-name fortune500-jobs
   --branch main` (creates the project on first run). Pages deploys are atomic; any failure exits
   nonzero and the previous deploy stays live.

Log: `logs/nightly.log`. Settings go in `~/.config/jobfinder-ats/env` (chmod 600, never committed):

    CLOUDFLARE_API_TOKEN=...     # token with Account > Cloudflare Pages > Edit
    CLOUDFLARE_ACCOUNT_ID=...
    CF_PAGES_PROJECT=fortune500-jobs   # optional
    SITE_URL=https://...               # optional, custom domain
    OPENROUTER_API_KEY=...             # optional, LLM-written post intros

Without a token, wrangler uses its own login (`npx wrangler@4 login`). Install the schedule:

    cp scripts/com.pushpendra.jobfinder-nightly.plist ~/Library/LaunchAgents/
    launchctl load ~/Library/LaunchAgents/com.pushpendra.jobfinder-nightly.plist

Run once by hand: `scripts/nightly.sh` (`NIGHTLY_NO_DEPLOY=1` builds without deploying).

## Hiring-data blog

`scripts/daily_blog.py` writes up to 10 posts a day into `content/blog/YYYY-MM-DD-<slug>.md`, each built
from the jobs in the store (counts, who is hiring, seniority/team mix, latest openings). Topics that are
thin (< 5 jobs), published in the last 30 days, or near-duplicates of another post are skipped. An
OpenRouter model writes the intro when `OPENROUTER_API_KEY` is set (numbers it did not get are
rejected); otherwise a template intro is used.

    python3 scripts/daily_blog.py --db jobs.db --plan     # show today's picks
    python3 scripts/daily_blog.py --db jobs.db            # write them
    python3 scripts/daily_blog.py --db jobs.db --publish  # write, commit content/blog, push master (fast-forward only)

Without `--db` it syncs into a throwaway DB first.
