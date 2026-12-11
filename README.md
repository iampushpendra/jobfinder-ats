# jobfinder-ats

Current version: **2.3.0** (2026-12-12), see [CHANGELOG.md](CHANGELOG.md).

Flask job board (deployed on Render as `fortune-500-job-board`). Jobs come from two places:

- Public job-board APIs, fetched by `app/sourcer.py`: ~126 Greenhouse boards, Lever, Ashby,
  ~80 Workday tenants (public CXS search endpoint), and the Amazon, Apple, Microsoft and Netflix
  careers-site APIs (US postings). Meta and Google are not sourced (no permitted public JSON API).
- `data/jobfinder.json`, the daily export from the `jobfinder` project (LinkedIn, Naukri, job boards).
  `jobfinder/publish.py` rewrites and pushes it after each 22:00 run; Render redeploys on push.

The sync runs in a background thread at app start (and every hour once data is older than
`SYNC_MAX_AGE_HOURS`, default 12); a file lock lets only one gunicorn worker sync. Boards are saved
as they finish, so pages serve partial data during the first sync after a deploy. Tunables (env):
`MAX_JOBS_PER_COMPANY` (default 500), `SYNC_WORKERS` (default 8), `SYNC_MAX_AGE_HOURS`, `AUTO_SYNC=0` to disable.

Run locally: `./start.sh`. Manual sync: `python3 -m app.sourcer`. Tests: `python3 -m pytest test_app.py`.

## Hiring-data blog

`scripts/daily_blog.py` writes up to 10 posts a day into `content/blog/YYYY-MM-DD-<slug>.md`, each built
from the jobs in the store at that moment (counts, who is hiring, seniority/team mix, latest openings).
Topics that are thin (< 5 jobs), published in the last 30 days, or near-duplicates of another post are
skipped, so some days produce fewer than 10. An OpenRouter model writes the intro when
`OPENROUTER_API_KEY` is set (numbers it did not get are rejected); otherwise a template intro is used.

    python3 scripts/daily_blog.py --plan        # show today's picks
    python3 scripts/daily_blog.py               # write them
    python3 scripts/daily_blog.py --publish     # write, commit content/blog, push master (fast-forward only)

Daily schedule (22:30, after jobfinder publishes): `scripts/daily_blog.sh` via launchd.
Put the key in `~/.config/jobfinder-ats/env` as `OPENROUTER_API_KEY=...` (optional), then:

    mkdir -p logs
    cp scripts/com.pushpendra.jobfinder-blog.plist ~/Library/LaunchAgents/
    launchctl load ~/Library/LaunchAgents/com.pushpendra.jobfinder-blog.plist
