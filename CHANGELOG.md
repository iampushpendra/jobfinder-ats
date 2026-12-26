# Changelog

## 5.7.0 (2026-12-26)
- Resume keyword checker (`/tools/resume-keyword-checker`): lists the key terms of a job description that a resume does not mention. Runs in the browser; nothing is uploaded.

## 5.6.1 (2026-12-26)
- Yandex Webmaster verification file, served at the root like the Google ones.

## 5.6.0 (2026-12-15)
### Closed listings come off the site
- **Nightly link check** (`app/liveness.py`, `LINKCHECK_PER_NIGHT`, 5,000 in the nightly job): asks each
  source whether a posting still exists, the one way that works for it (measured): Greenhouse redirects
  closed postings to `?error=true`; Lever, Ashby, Netflix and Apple return 404/410; Workday's posting
  endpoint (`/wday/cxs/...`) returns 404; Amazon's `/en/jobs/<id>.json` redirects while the job exists and
  404s after. Postings the feed did not confirm go first. A gone posting is removed (tombstoned). Page text
  is never used (live Apple pages say "no longer available" in their template). Paced per host through
  `sourcer._send`; a bot challenge or 5 inconclusive answers stop a host for the night.
- **Expiry**: a posting neither its feed nor the link check has confirmed for 3 days (`STALE_DAYS`) is
  removed; it comes back with its first_seen if the feed recovers. Skipped if it would remove over 25%
  of all postings.
- Workday postings whose detail endpoint says "gone" are now removed (they were only marked checked).
- Job pages: "closed or broken? Report it" link (prefilled GitHub issue). A removed job's URL shows
  "This job has closed" with a search for similar open roles. The nightly summary reports the check.
- Tried on a copy of the live database: 300 checks in 103 s; 166 Target / Northrop Grumman postings whose
  feeds failed were confirmed live; 2 closed Workday postings removed (verified by hand).

## 5.5.0 (2026-12-15)
- **Long-tail company pages** (~590): `/companies/<key>/<role>` (e.g. Amazon Software Engineer jobs),
  `/remote`, `/entry-level` and `/highest-paying`, each only where a company has at least 15 matching
  roles (30 postings with pay for highest-paying). Pay stats per page, links between siblings.
- **Richer company pages**: links to those pages, what the company is hiring for (by function), where
  (top metros), published pay by role, new in the last 7 days, and FAQPage markup (hiring now? pay?
  remote? visas?).
- **Comparison pages**: `/compare` (best job sites for big-company jobs) and `/compare/<site>` for
  Indeed, LinkedIn Jobs, Glassdoor, ZipRecruiter, Levels.fyi, Simplify, HiringCafe and Wellfound:
  when each is the better choice (theirs first), how each makes money, side-by-side table, dated
  sources (`app/compare.py`, checked 2026-12-15). Footer link "Compare job sites".

## 5.4.0 (2026-12-15)
- **"Does <company> sponsor H-1B visas?" pages** at `/visa-sponsorship/<key>` for every company whose
  live postings say yes or no at least 5 times (~87): a one-line verdict, counts, the postings that
  say they sponsor, FAQPage markup. Linked from company pages and the visa sponsor checker.
- `scripts/social_post.py`: a nightly new-jobs digest for Bluesky and a Telegram channel, posted only
  when `BLUESKY_*` / `TELEGRAM_*` settings exist; `--dry-run` prints it. Called by the nightly job.
- `server.json` on the current MCP Registry schema (2025-12-11).
- Distribution: public job list repo github.com/iampushpendra/fortune500-new-grad-jobs (refreshed
  nightly via `JOBLIST_REPO`), public-apis PR #10451, Bing Webmaster Tools (imported from Search Console).

## 5.3.0 (2026-12-15)
### Indexing
- **`sitemap-jobs.xml` lists the 2,000 strongest job pages** (pay stated first, newest first) instead
  of all 15,000: a new domain that lists every templated page at once gets most of them left
  "crawled, not indexed". Every job page is still built.
- **`job-urls.txt`**: the full list of indexable job pages, written by the build and kept off the
  site (`.assetsignore`). IndexNow and the Google Indexing API read it, so they still cover every job
  and the Indexing API does not send URL_DELETED for jobs that merely left the sitemap.
- **Company, role and location pages open with the answer**: open roles, share with pay, median
  published range, remote share, visa statements, biggest hirers, with the data date.
- The home page links the top 48 companies (was 16).
### Tools and data
- **Free tools** at `/tools`: a salary and offer checker (role + metro + offer → percentile of
  published pay) and a visa sponsor checker (what a company's live postings say), both client-side.
- **Spreadsheet job lists**: `/data/v1/new_jobs_with_pay.csv` (postings from the last 7 days that
  state pay) and `/data/v1/visa_sponsor_jobs.csv`, with JSON twins and `=IMPORTDATA` formulas on
  `/open-data`.
- **RSS for every company, role and location page** (`/feeds/<kind>/<slug>.xml`, 30 newest jobs),
  linked from the page and its `<head>`.
### Distribution
- `scripts/github_list.py`: README job list of new grad, entry-level and intern roles for a public
  GitHub repo; the nightly job refreshes and pushes it when `JOBLIST_REPO` names a clone.
- `scripts/dataset_bundle.py`: the open data as a Kaggle / Hugging Face dataset (CSVs, metadata, card).
- `marketing/launch-drafts.md`: drafts for Show HN, Reddit, LinkedIn, Substack, journalists, PH.

## 5.2.0 (2026-12-15)
### Agents
- **MCP server at `/mcp`.** Stateless Streamable HTTP, no auth, five read-only tools: `search_jobs`
  (keyword, location, company, work mode, visa sponsorship, minimum pay, posting age, level, stack,
  Fortune 500; paging; a `see_all` link to the same search on the site), `get_job` (description, pay,
  apply link from the job page's JobPosting data), `list_companies`, `salary_data`, `market_summary`.
  Search reuses `static/jobs.js` over the JSON shards, so it answers exactly as the site does; it reads
  4 shards ahead in parallel, so a cold full scan takes about 1-2 s instead of 7-10 s.
- **JSON API** `/api/search` and `/api/job`, with an OpenAPI 3.1 spec at `/openapi.json` (GPT Actions,
  function calling). CORS open.
- **`llms.txt` and `llms-full.txt`**, generated nightly with live numbers (every company, location,
  state, function and report).
- **Markdown copy of every page** at `<path>.md` (`<link rel="alternate" type="text/markdown">` on
  each indexable page; `X-Robots-Tag: noindex` on the Markdown so it never competes with the HTML).
- **`/agents` page** with install steps for Claude, ChatGPT, Cursor and VS Code; footer link;
  robots.txt points agents at `llms.txt`. MCP server card at `/.well-known/mcp/server-card.json`;
  `server.json` for the official MCP Registry.
### Deploy
- `wrangler.jsonc` now has `main: worker/index.js` with `run_worker_first` limited to the agent routes,
  and Workers observability on (MCP client names and tool calls are logged; no personal data).
- The link checker skips Worker-served paths (`*.md`, `/mcp`, `/api/*`).

## 5.1.0 (2026-12-14)
### Pipeline
- **Google Indexing API.** `scripts/google_indexing.py` runs after IndexNow each night: URL_UPDATED for job
  pages Google hasn't been told about (newest first), URL_DELETED for job pages gone from the sitemap,
  within the default 200/day quota (`GOOGLE_INDEXING_DAILY`). Service account
  `indexing-bot@jobfinder-indexing-517618.iam.gserviceaccount.com` (key in
  `~/.config/jobfinder-ats/google-indexing-sa.json`, never committed) is a verified owner of the site through
  `static/google254757b2901b40c1.html`: keep that file, or Google stops accepting the notifications.
- **Higher caps, per source.** The flat 500-jobs-per-company cap is gone: `SOURCE_CAPS` in `app/sourcer.py`
  (Greenhouse/Lever/Ashby 5000, Workday 2000, Amazon 10000 (its search stops at offset 10000), Apple 6000,
  Microsoft 1500, Netflix 1000), `MAX_JOBS_<ATS>` to override one, `MAX_JOBS_PER_COMPANY` (now 10000) as
  the ceiling. The blog's "board truncated" check uses each company's own cap (`sourcer.company_cap`).
- **Retries and pacing.** Every request (lists and Workday details) goes through one layer: up to
  `HTTP_RETRIES` (4) retries on 429, 5xx and network errors with exponential backoff and jitter,
  Retry-After honoured (seconds or HTTP date; give up if it asks for more than 10 min), bot challenges
  never retried. Requests are paced per host (`PAGE_DELAY` 0.25 s, `HOST_CONCURRENCY` 2) and a 429 holds
  every thread bound for that host; `HOST_RULES` paces Microsoft and Netflix (Eightfold, 8 s, one at a
  time, 30 s backoff base) and Amazon/Apple (1 s).
- **Partial fetches count.** A paged board that is throttled part-way keeps what it fetched: those rows
  are upserted and nothing is pruned (rows unseen for `STALE_DAYS`, 3, still go).
- **Safety rails.** A company that had 200+ jobs and returns under 10% of them keeps its old rows (unless
  they are already stale). `scripts/pipeline.py check` refuses the deploy, and says why, when the total
  falls more than 25% from the last good run or under `NIGHTLY_MIN_JOBS`; `NIGHTLY_FORCE_DEPLOY=1`
  overrides once.
- **first_seen survives a missed night.** Removed postings go to a `removed` table for 30 days; one that
  comes back keeps its first_seen and any Workday description (so it is neither "new" nor refetched).
- **Run stats and visibility.** `sync()` stores per-company status (ok / partial / failed / suspect),
  error, jobs fetched, added and removed, durations and Workday detail outcomes (meta `last_run_stats`).
  `scripts/pipeline.py` keeps the last good run as JSON in `JOBFINDER_STATE_DIR`, writes a short run
  summary to `logs/last-run-summary.txt` and `logs/run-summaries.log`, posts a macOS notification when a
  run fails or is refused, and writes a public `dist/status.json` (last run, totals, sources ok/failed,
  failed companies; no paths or error texts).
- **Missed and stuck runs.** launchd also starts the job every 30 minutes and at login; `pipeline.py due`
  lets only the first start after a 22:30 slot run, so a slot missed while the Mac slept or was off runs
  once on return. `logs/.nightly.lock` records its owner; a dead owner's lock, or one older than
  `NIGHTLY_LOCK_MAX_AGE` (4 h, the stuck run is stopped), is taken over.
- **Faster sync.** 16 boards at once (per-host limits keep each site polite), slow paged boards start
  first, Workday descriptions 8 at a time with progress committed every 100.
- **83 more boards (250 -> 337), dev-first.** US tech employers with many engineering roles, each board
  probed first and kept only with 5+ US jobs and engineering openings: 38 Greenhouse (Braze, Zipline,
  Pure Storage, Astranis, Compass, Navan, Appian, Varda Space, DigitalOcean, Point72, Rubrik, SambaNova,
  Tailscale, C3 AI, Archer Aviation, Grafana Labs, SentinelOne, Hudson River Trading, Ripple, Addepar,
  Ping Identity, Harness, BILL, Fastly, Snorkel AI, Tower Research Capital, Alloy, Mozilla, Wiz,
  Wikimedia Foundation, Yext, Honeycomb, Labelbox, Fireblocks, Blend, Sourcegraph, Gemini, Warp),
  33 Ashby (Crusoe, Lambda, ClickHouse, Mercor, Cognition, LangChain, Temporal, Socure, Cohere (hq CA),
  Supabase, Zip, Cribl, Suno, Physical Intelligence, Render, Amplitude, Writer, Abridge, ElevenLabs
  (hq GB), Ironclad, NerdWallet, Strava, Anyscale, Webflow, Snyk, Character.AI, Airbyte, Pinecone, Dave,
  Redis, Acorns, Quora, Railway), 2 Lever (Veeva, Wealthfront) and 10 Workday (Leidos, GlobalFoundries,
  Cadence, NCR Voyix, Unisys, Trimble, PTC, eBay, Ciena, athenahealth): about 8,100 US jobs, ~3,400 of
  them engineering/developer titles, on 2026-12-13.
- `git pull` in nightly.sh only on master; `NIGHTLY_NO_DEPLOY` no longer pushes blog posts;
  `NIGHTLY_NO_BLOG=1` skips the blog. IndexNow retries 429/5xx and honours `JOBFINDER_STATE_DIR`.

### SEO
- **Dev-first site, nothing removed.** New `app/tech.py` classifies each job's role family (mobile,
  frontend, full-stack, backend, data engineering, ML/AI, DevOps/SRE, security, QA, embedded, software
  engineering) and the stacks its title and description name (about 30: Python, Go, Rust, React, AWS,
  Kubernetes, LLMs...). Word-boundary and context rules keep Go/Swift/Spark/React from matching plain
  English; bare C and R are never counted; sales/hardware/silicon/support titles are excluded. Home title,
  meta, OG and hero now lead with software jobs; nav has "Dev jobs" and "All jobs", and every non-dev job
  stays searchable on the home page.
- **Programmatic developer pages** (only where there are enough jobs, about 300 files): `/dev`,
  `/dev/<family>`, `/dev/<stack>`, `/dev/remote`, `/dev/visa-sponsorship`, `/dev/entry-level`,
  stack x metro and family x metro (`/dev/python/new-york`), remote by stack (`/dev/go/remote`) and
  stack salary pages (`/dev/python/salary`). Each shows real counts, pay, top companies and stacks.
- **Citeable reports** at `/reports`: Developer Pay Transparency Index, Stack Demand Index (Fortune 500
  vs tech, week over week), Visa-Sponsoring Tech Employers, Remote-Friendliness for Engineers, Pay
  Transparency Index (by state, with the pay-range law table), Visa Sponsorship Tracker, US Hiring
  Index, Remote Work, and Salaries (`/reports/salaries/<role>`). Static SVG charts (`/charts/*.svg`),
  methodology and "last updated" on every page, a "Cite or embed this" box, Dataset JSON-LD.
- **Open data and static JSON API** at `/open-data` and `/data/v1/` (CC BY 4.0): summary, companies,
  states, metros, teams, salaries, dev companies, dev stacks and history as CSV and JSON, plus per-company,
  role and location job feeds. CORS headers via `dist/_headers`.
- **Embeds:** `/embed-jobs` builder for career centers (script `static/widget.js` or iframe `/embed`),
  and a nightly "is hiring" SVG badge per company (`/badges/<company>.svg`).
- **Nightly history** `content/data/history.csv` (totals, companies, metros, teams, dev families and
  stacks), appended by `daily_blog.py`, drives week-over-week figures.
- **Technical SEO:** BreadcrumbList on detail pages; Organization + WebSite SearchAction; default OG
  image, logo and favicon; noindex (and out of the sitemap) for jobs without a description, companies
  with fewer than 3 jobs, thin weekly pages and `/embed`; JobPosting `hiringOrganization.sameAs` from a
  company-domain map and `employmentType` only when the description says full-time; fonts via `<link>`
  instead of CSS `@import`; distinct `/blog/page/N` descriptions; more internal links from job pages
  (location, salary, hiring data). The build prints an SEO audit (duplicate titles/descriptions,
  missing canonicals).
- **Blog:** varied, data-led intros compared with the board as a whole, pay-law context per state,
  links to the salary report and Hiring Index; topic rounds lead with developer topics (stack,
  stack x metro, family) and keep general ones.
- **Custom domain ready, off by default:** `CANONICAL_HOST` rewrites canonicals, sitemaps, feeds and
  JSON-LD to the custom host; `worker/canonical.js` + `wrangler.custom-domain.jsonc` 301 workers.dev to
  it. The default deploy is unchanged. See `marketing/backlinks.md`.
- `marketing/backlinks.md`: researched backlink targets with pitch drafts (nothing sent).
- **Lighter home feed (shard v4).** URLs are stored as templates (native id, title slug) on shared bases,
  ids as prefix + native id, first_seen as a per-shard table and posted as a delta: about 25% smaller raw
  (9.3 to 7.0 MB on the 44k-job store). Rows carry the software family and a stack bitmask, and the software
  jobs are also written alone as `data/dev-<n>.json`, so the new "Software jobs only", role and stack
  filters (`?dev=1&fam=&stack=`) download about a seventh of the data. Unfiltered views still load no
  shard until "Load more".

## 5.0.1 (2026-12-13)
- Jobs abroad no longer slip in through a board's US-only search. Amazon's `country=USA` filter still
  returned about 120 postings in India, the UK, Canada, Mexico and elsewhere ("Bengaluru, Karnataka, IND");
  a US search now decides only when the location names no other country. "La Canada, CA" is read as a US place.

## 5.0.0 (2026-12-12)
The site is now a US job board: only jobs located in the United States (including remote roles open to US
candidates), with real job descriptions, pay and visa sponsorship.
- **US only.** Every posting is classified at sync (`app/geo.py`) and only US jobs are stored. Structured data
  wins where the board has it (Greenhouse offices, Lever `country`/`allLocations`, Ashby postal addresses,
  Workday's US location facet, Amazon/Apple country fields); otherwise the location text (states, ZIPs,
  ~1,000 US and foreign cities, provinces, ISO codes, "Paris, TX" vs "Paris, France", "Perth, WA" in
  Australia). A job with any US location is kept. Plain "Remote" is kept only when the board is a US
  employer (new `hq` field marks foreign ones) and nothing names another country. Why a job was kept is
  stored in `country_source`; `SYNC_REPORT=<file>` writes every posting with its verdict.
  Existing rows are re-checked once on the first 5.0 sync; non-US rows are deleted.
- **Removed the jobfinder feed** (`data/jobfinder.json`, LinkedIn/Naukri/job-board rows, India city
  aliases, experience/LPA fields), the India location pages (`/locations/bengaluru`, `london`, `dublin`,
  `toronto` now 404) and the generated India blog posts (plus three posts whose job lists were mostly
  outside the US). Hand-written posts stay.
- **Job descriptions** on detail pages: Greenhouse (`content=true`), Lever, Ashby (`descriptionHtml`),
  Amazon and Apple from their list APIs; Workday from the per-job endpoint, a few thousand a night
  (`WORKDAY_DESC_PER_NIGHT`, default 3000, 4 at a time, Retry-After honoured, stops on a bot challenge,
  descriptions kept across syncs). HTML is cleaned to an allowlist with the standard library
  (`app/enrich.py`: p, br, lists, headings, bold/italic, http(s) links with `rel="nofollow noopener"`;
  scripts, styles, iframes, event handlers and `javascript:` URLs removed), capped at ~20,000 characters on
  a block boundary. The detail page shows "Job description", the source ("From <company>'s careers page"),
  and Apply above and below. JSON-LD `description` is the cleaned HTML; the meta description its first
  ~155 characters. Descriptions are never in the shards or on the home page.
- **Pay**: from Greenhouse pay-transparency ranges, Ashby compensation, Lever `salaryRange`, else from the
  description text ("$120,000 - $160,000 per year", "$45-$60/hour"; bonus, equity, 401(k), funding,
  stipend and per-month amounts ignored). Shown on cards and detail pages ("$120K–$160K a year"),
  `baseSalary` (USD, YEAR/HOUR) in JSON-LD, and a "Salary" filter ($50K+ … $200K+ a year; hourly × 2,080).
- **Visa sponsorship** from the description: "Sponsors visa" / "No visa sponsorship" tags and a
  "Sponsors visa" filter. Negations ("unable to sponsor", "without sponsorship now or in the future",
  citizens only) mean no; questions on application forms, export licences and event sponsors are ignored.
- **US filters**: the "where" box understands states (name or code), metros and aliases ("bay area", "sf",
  "nyc", "dc", "dfw", "twin cities"…) through per-job geo tags; work mode uses the board's own
  remote/hybrid/on-site field when it has one. New URL parameters `pay` and `visa`.
- **Location pages** for 34 US metros, every state and Remote (US), built only when they have at least
  `LOCATION_MIN_JOBS` (default 15) jobs; others are plain 404s and are not in the sitemap. Company pages
  exist only for boards with US jobs.
- Detail-page priority: newest US jobs with a description first, then other jobs with a usable location.
- US copy and SEO: titles, meta descriptions, hero, about page, `en-US` dates and numbers, `og:locale`.
- Daily blog topics are US: role × metro, tech jobs by metro, company roundups, remote (US) by team,
  salary roundups by role and new this week by role (same quality rules: ≥5 jobs, dedupe, 30-day cooldown).
- Shard format v3: geo tags table, work mode, visa and pay columns.
- `nightly.sh` no longer waits for the jobfinder run.

## 4.0.0 (2026-12-12)
Job search that holds up next to Indeed, LinkedIn Jobs, Naukri, iimjobs and Wellfound, built mobile-first.
- Every card shows when the job was posted, relative to the visitor's own clock ("Posted 3d ago", absolute date
  on hover). The label is honest about what the date is: **Posted** (ATS publish date; Greenhouse now reads
  `first_published`), **Updated** (Greenhouse rows from before this release, which hold `updated_at`),
  **Found** (LinkedIn/Naukri/job-board rows: the day jobfinder first saw them). Workday only says "30+ days".
  New `date_kind` column records which one a row has.
- Search: a "what" box (title, company, team, with the role aliases) and a "where" box (city aliases, plus
  India, Delhi NCR, Gurgaon, Bombay, Madras). Sort: relevance when a keyword is typed, else most recent.
- Filters: date posted (24 hours / 3 / 7 / 30 days), experience level from the title (Intern/Entry, Mid,
  Senior, Lead/Staff/Principal, Director+), work mode (Remote / Hybrid / On-site from the location text),
  company (box + top-company chips that follow the results), Fortune 500 only. On phones they open in a
  bottom sheet; the search bar sticks to the top.
- Every filter is in the URL (`?q=&loc=&posted=7&exp=senior&mode=remote&co=&f500=1&sort=&view=`), so a
  shared link opens the same view; back/forward work. "Share this search" uses the phone's share sheet.
- Personal tracking in localStorage, no account: Save, Mark as applied, Hide (with Undo), views for
  Saved / Applied / Hidden, and "New since your last visit".
- Result count, "Clear filters", empty states per view, skeleton cards while shards load; filtered views
  render as soon as the newest shards have enough matches and finish the count in the background.
- Job detail pages `/jobs/<title-company>-<key>` for up to 15,000 jobs (`JOB_PAGE_CAP`; jobfinder and India
  PM roles first, then other India roles, then the newest jobs whose location Google can use), with
  schema.org JobPosting JSON-LD (datePosted, no validThrough (closing dates unknown), hiringOrganization,
  jobLocation or TELECOMMUTE + applicantLocationRequirements, directApply false, salary in INR only where
  known), "Apply on company site", Save/Applied/Share and links to the company and role pages. Detail
  pages are byte-identical from one nightly build to the next unless the job changed (no sync time, no
  build date, absolute dates relabelled by jobs.js, no lists of other jobs), so a deploy uploads only new
  and changed pages. Listed in
  `/sitemap-jobs.xml` (dated by posting date, so IndexNow only sends new pages). Cards link to the detail
  page when there is one, else straight to the posting.
- Experience ("5-8 yrs") and salary ("₹25-40 LPA") on cards and detail pages when `data/jobfinder.json`
  carries `exp_min`/`exp_max`/`lpa_min`/`lpa_max` (new optional columns; nothing is shown without data).
- Company names on cards link to the company page.
- Removed JobPosting markup from the home, company and role pages (Google allows it only on a single
  job's page; those blocks also lacked required fields).
- Build fails if it would write more than 19,000 files (Cloudflare's free plan allows 20,000); link
  checking now uses a file index, so 15,000 extra pages check in seconds.
- `style.css` and `jobs.js` URLs carry a content hash, so a deploy never mixes new HTML with cached assets.
- Shard format v2 adds posted/first-seen times, date kind, detail key and the optional numbers.

## 3.2.1 (2026-12-12)
- Cloudflare Web Analytics beacon on every page (no cookies).

## 3.2.0 (2026-12-12)
- `/feed.xml`: RSS feed of the newest 50 blog posts, linked from every page.
- IndexNow: `scripts/indexnow.py` submits new or changed sitemap URLs to Bing, Yandex and others after each nightly deploy (key file in `static/`).

## 3.1.0 (2026-12-12)
- `/sitemap.xml` is now a sitemap index: `/sitemap-blog.xml` (every post, dated) and `/sitemap-pages.xml` (job pages, dated by the last sync). Rebuilt nightly, so new posts appear the night they're written.

## 3.0.1 (2026-12-12)
- Deploy with `wrangler deploy` (Cloudflare Pages projects are now Workers with static assets); add `wrangler.jsonc`.
- Live at https://fortune500-jobs.loan-book.workers.dev; canonical/sitemap default to that URL.

## 3.0.0 (2026-12-12)
- Hosting moved from Render to Cloudflare Pages as a static site (project `fortune500-jobs`), rebuilt and
  deployed every night from this Mac. Render never auto-deployed and wiped its disk on every wake, so the
  board was empty or partial and each cold start needed a 6-11 min sync.
- `scripts/build_static.py` freezes every page with Flask's test client into `dist/` (`<path>.html`,
  404.html, robots.txt, sitemap.xml, static assets, the Google verification file at the root with a
  `_redirects` rewrite), fails on any broken internal link or sitemap URL, and has a `--serve` preview
  that follows Pages' URL rules.
- Home page: the newest 50 jobs are in the HTML; "Load more", infinite scroll and filters read static
  JSON shards (`data/jobs-<n>.json`, string tables + array rows, small first shard) and filter in the
  browser with the role/location alias rules (Bangalore = Bengaluru, "product manager" matches
  "Product Management"). Favorites are stored in localStorage.
- `scripts/nightly.sh` replaces `scripts/daily_blog.sh`: one sync into a DB kept between nights, the
  day's blog posts from that DB (`daily_blog.py --db`), commit + push of the posts, static build, and
  `wrangler pages deploy` (creates the project if missing). launchd job renamed to
  `com.pushpendra.jobfinder-nightly`.
- Blog index pages moved from `/blog?page=N` to `/blog/page/N`; weekly digests for the last four weeks
  and `/sourcer` are now in the sitemap. `SITE_URL` defaults to `https://$CF_PAGES_PROJECT.pages.dev`.
- Removed: `render.yaml`, `Procfile`, `Dockerfile`, gunicorn, the background sync thread, `/api/sync`, `/api/jobs`,
  `/api/stats`, `/api/companies`, `/api/toggle-favorite`, `/api/email-jobs` (and the "Email favorites"
  button), the `/admin/ai` content generator and its OpenRouter prompt helpers, and the demo jobs.

## 2.3.0 (2026-12-12)
- Coverage: ~126 verified Greenhouse boards (up from 18), a Workday fetcher (public CXS endpoint) with ~80
  verified large US employers, and Amazon, Apple, Microsoft and Netflix careers-site APIs (US postings).
  Meta and Google skipped: Meta's robots.txt forbids automated collection; Google has no public JSON API.
- Per-company cap raised from 100 to 500, configurable with `MAX_JOBS_PER_COMPANY`; Fortune 500 flags reviewed.
- Sync moved off the request path: background thread at app start with a file lock (one worker syncs),
  hourly staleness check, boards saved as they finish, retries with backoff on 429/5xx, failed boards keep old rows.
  `POST /api/sync` now starts a background sync and returns 202.
- `/api/jobs` paginates (`limit`, default 50, max 200; `offset`; returns `total`, `has_more`); the home page
  loads more on demand. Function filter also matches job titles (Workday has no departments).
- Company, role, location, weekly, sourcer and admin pages query SQLite with limits instead of loading every job.
- Role pages match title/function substrings (`/roles/product-manager` also matches "Product Management");
  location pages match the city name with aliases (`/locations/bengaluru` also matches Bangalore).
- Microsoft is capped at its 100 newest US jobs (it throttles after ~10 pages).
- Fixed `/sourcer` crashing when no configured board had rows (the state right after a deploy).

## 2.2.0 (2026-12-12)
- Hiring-data blog: posts as Markdown files in `content/blog/`, rendered at `/blog/<slug>` next to the
  10 hand-written template posts. Blog index paginates (20 per page).
- `scripts/daily_blog.py`: picks up to 10 topics a day from the job store (PM jobs in India by city,
  level, specialty, company, new this week; ATS roles by company, remote, city, team), skips thin,
  recent and near-duplicate topics, writes posts with real counts and live job lists, optional
  OpenRouter intro with a number check, and `--publish` commits + pushes `content/blog` (fast-forward only).
- `scripts/daily_blog.sh` + `scripts/com.pushpendra.jobfinder-blog.plist`: daily 22:30 launchd run (not installed).
- SEO: canonical URLs, og:url and sitemap use `SITE_URL` (default the Render URL), Article JSON-LD and
  article meta on blog posts, `<lastmod>` for blog posts in sitemap.xml, absolute sitemap URL in robots.txt.
- Tests no longer load the committed `data/jobfinder.json` into their fixture store.

## 2.1.0 (2026-12-11)
- Load jobfinder's daily export (`data/jobfinder.json`) on every sync, replacing earlier jobfinder rows.
- ATS sync only prunes rows from its own source, so jobfinder rows for the same company survive.

## 2.0.0 (2026-11-17)
- 2,061 jobs from 23 companies, SEO articles, sourcer dashboard, weekly digest, Render deployment, OpenRouter content generator.
