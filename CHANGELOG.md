# Changelog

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
