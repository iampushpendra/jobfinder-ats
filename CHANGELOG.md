# Changelog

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
