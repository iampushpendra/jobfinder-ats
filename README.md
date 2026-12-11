# jobfinder-ats

Current version: **2.1.0** (2026-12-11), see [CHANGELOG.md](CHANGELOG.md).

Flask job board (deployed on Render as `fortune-500-job-board`). Jobs come from two places:

- Public Greenhouse / Lever / Ashby boards, fetched by `app/sourcer.py`.
- `data/jobfinder.json`, the daily export from the `jobfinder` project (LinkedIn, Naukri, job boards).
  `jobfinder/publish.py` rewrites and pushes it after each 22:00 run; Render redeploys on push.

Run locally: `./start.sh`. Tests: `python3 -m pytest test_app.py`.
