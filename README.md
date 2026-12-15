# jobfinder-ats

Current version: **5.6.0** (2026-12-15), see [CHANGELOG.md](CHANGELOG.md).

US job board for Fortune 500 and top tech companies, published as a **static site on Cloudflare Pages**
(project `fortune500-jobs`, https://fortune500-jobs.loan-book.workers.dev). This Mac rebuilds and deploys it every
night; there is no server. The Flask app in `app/` renders the pages, both for local development and for
the static build.

Jobs come from public job-board APIs, fetched by `app/sourcer.py`: Greenhouse boards, Lever, Ashby,
~80 Workday tenants (public CXS search endpoint), and the Amazon, Apple, Microsoft and Netflix
careers-site APIs. Meta and Google are not sourced (no permitted public JSON API). Only endpoints that
robots.txt allows are used, and a sync stops calling a host that answers with a bot challenge.

**US only.** `app/geo.py` classifies every posting at sync and only US jobs are stored (any US location
is enough; structured country data first, then the location text; plain "Remote" only for US
employers). `country_source` records why. `SYNC_REPORT=<file>` writes every posting with its verdict.

Each stored job also carries (`app/enrich.py`): a cleaned HTML description (allowlist sanitizer, ~20k
characters), pay (min/max, YEAR or HOUR, from structured fields or the text), visa sponsorship
(yes/no/unknown, from the text) and geo tags (state codes, metro slugs, `remote`) for the filters and
location pages. Workday descriptions come from the per-job endpoint, `WORKDAY_DESC_PER_NIGHT` per sync.

Tunables (env): per-source caps on stored US jobs per company (`SOURCE_CAPS` in `app/sourcer.py`:
Greenhouse/Lever/Ashby 5000, Workday 2000, Amazon 10000, Apple 6000, Microsoft 1500, Netflix 1000;
override one with `MAX_JOBS_<ATS>`, all with the ceiling `MAX_JOBS_PER_COMPANY`, default 10000),
`SYNC_WORKERS` (default 16 boards at once), `PAGE_DELAY` / `HOST_CONCURRENCY` (default 0.25 s between
requests and 2 in flight per host; `HOST_RULES` slows Amazon, Apple, Microsoft and Netflix further),
`HTTP_RETRIES` (default 4, exponential backoff, Retry-After honoured), `JOB_PAGE_CAP`
(default 15000 job detail pages), `LOCATION_MIN_JOBS` (default 15 jobs for a location page),
`WORKDAY_DESC_PER_NIGHT` (default 3000), `WORKDAY_DESC_WORKERS` (default 8).

## For AI agents

The Worker (`worker/index.js`, `main` in `wrangler.jsonc`) runs first only for agent routes; every
other request is a plain static-asset hit:

- `/mcp`: a stateless MCP server (Streamable HTTP, JSON responses, no auth) with five read-only tools:
  `search_jobs`, `get_job`, `list_companies`, `salary_data`, `market_summary` (`worker/mcp.js`).
- `/api/search`, `/api/job`: the same search and job lookup as JSON over GET, described by `/openapi.json`.
- `<page>.md`: a Markdown copy of any page (`/index.md` for home), converted from the built HTML
  (`worker/markdown.js`); job cards become one line each.
- `/.well-known/mcp/server-card.json`: served from `/agent/server-card.json`.

Search runs the browser's own filter code (`static/jobs.js` `filterJobs`) over the same JSON shards,
newest first, stopping once it has the requested page, so agents get the site's answers
(`worker/search.js`). The build writes `llms.txt`, `llms-full.txt`, `openapi.json` and
`agent/feed.json` (shard sizes plus the role/location/level rules) from `app/agents.py`, and the human
docs page `/agents`. `server.json` is the MCP Registry manifest. Listings and launch drafts:
`marketing/agent-distribution.md`. Tests: `test_agents.py` runs the Worker under node against a small
build (`worker/fake-assets.mjs` stands in for the static assets).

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
`.html` URL is not redirected), and the job feed in `data/jobs-<n>.json` (plus `data/dev-<n>.json`, the software jobs alone). The build fails, leaving the
previous `dist/` in place, if any internal link or sitemap URL does not resolve.

The home page embeds the newest 50 jobs. "Load more" (or scrolling) and the filters read the JSON
shards (`app/jobdata.py`: format v4, string tables + array rows with URL/id templates; shard 0 holds 1,000 jobs,
later shards 5,000). The "Software jobs only", role and stack filters (`?dev=1`, `?fam=`, `?stack=`) read only the
software-job stream, a fraction of the size.
Search and filters run in the browser (`static/jobs.js`, a copy of `jobdata.filter_rows()`; tests run both
and compare): keyword (title, company, team, role aliases), where (US states by name or code, metros and
aliases such as `bay area`, `sf`, `nyc`, `dc`, else a substring of the location), date posted, experience
level (from the title), work mode (the board's field, else the location), minimum salary, "Sponsors visa",
company and Fortune 500. Every filter is in the query string, so links can be shared. Dates are labelled
relative to the visitor's clock: Posted (ATS publish date) or Updated (old Greenhouse rows, `updated_at`).
Save / Applied / Hide and the last-visit time are kept in localStorage. Shards never carry descriptions.

Job detail pages (`/jobs/<slug>-<key>`, JobPosting JSON-LD, `sitemap-jobs.xml`) are written for up to
`JOB_PAGE_CAP` (default 15,000) jobs: the newest jobs with a description first, then other jobs with a
location Google can use. Each shows the job description, pay and visa tag when known, with Apply above and
below. Nothing on a detail page depends on the build date or on
other jobs, so the nightly deploy uploads only new and changed pages. The build stops if the site would pass 19,000 files
(Cloudflare's free plan allows 20,000).

`SITE_URL` sets the absolute URLs (canonical, og:url, sitemap, JSON-LD). It defaults to
`https://$CF_PAGES_PROJECT.loan-book.workers.dev`; set it when a custom domain is attached.

## Nightly pipeline

`scripts/nightly.sh`, run by launchd (`scripts/com.pushpendra.jobfinder-nightly.plist`, wrapped in
`caffeinate -i`) at 22:30, and also every 30 minutes and at login with `--scheduled`: only the first
start after a 22:30 slot does any work (`scripts/pipeline.py due`), so a run missed while the Mac slept
or was off happens once when it is back. A run holds `logs/.nightly.lock` (owner pid inside); a lock
whose owner died, or older than `NIGHTLY_LOCK_MAX_AGE` (4 h, the stuck owner is stopped), is taken over.

1. `git pull --ff-only` on master (picks up merged code);
2. one full sync into `~/.local/share/jobfinder-ats/jobs.db`, kept between nights. A board that fails
   tonight keeps yesterday's rows; one that pages part-way (throttled) has its rows upserted without
   pruning; a company that had 200+ jobs and returns under 10% of them is treated as failed (rows kept,
   unless they are already 3+ days stale). Removed postings are tombstoned for 30 days, so a job that
   comes back keeps its first-seen date (and any Workday description) instead of counting as new;
3. safety rails (`scripts/pipeline.py check`): no deploy if fewer than `NIGHTLY_MIN_JOBS` (1000) jobs or
   the total fell more than `NIGHTLY_MAX_DROP` (25%) since the last good run (`NIGHTLY_FORCE_DEPLOY=1`
   overrides once). Run stats (per source and company, new/removed, errors, duration) are kept as JSON
   in `JOBFINDER_STATE_DIR` (default `~/.local/share/jobfinder-ats`: `last_run.json` is the baseline);
4. writes the day's blog posts from that DB and commits + pushes `content/blog` on master
   (`scripts/daily_blog.py --db ... --publish`; a failure here only skips the posts);
5. builds `dist/`, adds `dist/status.json` (last run, totals, sources ok/failed; no paths or errors),
   and deploys it with `npx -y wrangler@4 deploy` (atomic: the previous version stays live on failure);
6. IndexNow for changed URLs.

Every run ends with a short summary (new and removed jobs, per-source counts, boards not refreshed,
duration) in `logs/last-run-summary.txt` and `logs/run-summaries.log`; a failed or refused run also
posts a macOS notification.

Log: `logs/nightly.log`. Settings go in `~/.config/jobfinder-ats/env` (chmod 600, never committed):

    CLOUDFLARE_API_TOKEN=...     # token with Account > Cloudflare Pages > Edit
    CLOUDFLARE_ACCOUNT_ID=...
    CF_PAGES_PROJECT=fortune500-jobs   # optional
    SITE_URL=https://...               # optional, custom domain
    OPENROUTER_API_KEY=...             # optional, LLM-written post intros

Without a token, wrangler uses its own login (`npx wrangler@4 login`). Install the schedule:

    cp scripts/com.pushpendra.jobfinder-nightly.plist ~/Library/LaunchAgents/
    launchctl bootout gui/$(id -u)/com.pushpendra.jobfinder-nightly 2>/dev/null
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.pushpendra.jobfinder-nightly.plist

Run once by hand: `scripts/nightly.sh` (`NIGHTLY_NO_DEPLOY=1` builds without deploying or pushing blog
posts, `NIGHTLY_NO_BLOG=1` skips the blog step).

## Hiring-data blog

`scripts/daily_blog.py` writes up to 10 posts a day into `content/blog/YYYY-MM-DD-<slug>.md`, each built
from the US jobs in the store (counts, who is hiring, pay where published, seniority/team mix, latest
openings). Topic families: role × US metro, tech jobs by metro, company roundups, remote (US) by team,
salary roundups by role, new this week by role. Topics that are
thin (< 5 jobs), published in the last 30 days, or near-duplicates of another post are skipped. An
OpenRouter model writes the intro when `OPENROUTER_API_KEY` is set (numbers it did not get are
rejected); otherwise a template intro is used.

    python3 scripts/daily_blog.py --db jobs.db --plan     # show today's picks
    python3 scripts/daily_blog.py --db jobs.db            # write them
    python3 scripts/daily_blog.py --db jobs.db --publish  # write, commit content/blog, push master (fast-forward only)

Without `--db` it syncs into a throwaway DB first.
