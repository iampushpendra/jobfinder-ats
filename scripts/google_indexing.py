"""Tell Google about new and removed job pages through the Indexing API.

Google allows the Indexing API for pages with JobPosting markup, which is what /jobs/<id> is.
Run after a deploy: python3 scripts/google_indexing.py [--dist dist] [--limit 200] [--dry-run]

- New job URLs (in dist/job-urls.txt, never notified before) get URL_UPDATED, newest first.
- Job URLs notified before that are no longer built get URL_DELETED.
- The default quota is 200 notifications a day per project, so --limit (env GOOGLE_INDEXING_DAILY)
  defaults to 200; updates go first, deletions use what is left. A 429 stops the run; the rest
  goes out the next night.
State: $JOBFINDER_STATE_DIR/google-indexing.json (default ~/.local/share/jobfinder-ats).
Credentials: service-account JSON at $GOOGLE_INDEXING_KEY
(default ~/.config/jobfinder-ats/google-indexing-sa.json); the account must be an Owner of the
Search Console property. Without the file the script says so and exits 0.
"""
import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get("JOBFINDER_STATE_DIR") or Path.home() / ".local" / "share" / "jobfinder-ats") \
    / "google-indexing.json"
KEY = Path(os.environ.get("GOOGLE_INDEXING_KEY")
           or Path.home() / ".config" / "jobfinder-ats" / "google-indexing-sa.json")
ENDPOINT = "https://indexing.googleapis.com/v3/urlNotifications:publish"
SCOPE = "https://www.googleapis.com/auth/indexing"
URL_RE = re.compile(r"<url><loc>([^<]+)</loc>(?:<lastmod>([^<]+)</lastmod>)?")


def job_pages(dist: Path) -> dict:
    """{url: lastmod} for every job detail page: dist/job-urls.txt (the build's full list; the
    sitemap holds only the strongest SITEMAP_JOBS), or the job sitemaps from older builds."""
    full = dist / "job-urls.txt"
    if full.exists():
        return dict((line.split("\t") + [""])[:2] for line in full.read_text().splitlines() if line)
    found = {}
    for f in sorted(dist.glob("sitemap-jobs*.xml")):
        found.update({loc: lastmod or "" for loc, lastmod in URL_RE.findall(f.read_text())})
    return found


def plan(current: dict, state: dict, limit: int):
    """(updates, deletes) to send now, within limit."""
    sent = state.get("sent", {})
    new = sorted((u for u in current if u not in sent), key=lambda u: current[u], reverse=True)
    gone = sorted(u for u, kind in sent.items() if kind == "URL_UPDATED" and u not in current)
    updates = new[:limit]
    deletes = gone[:max(0, limit - len(updates))]
    return updates, deletes


def session():
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    creds = service_account.Credentials.from_service_account_file(str(KEY), scopes=[SCOPE])
    return AuthorizedSession(creds)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default=str(ROOT / "dist"))
    ap.add_argument("--limit", type=int, default=int(os.environ.get("GOOGLE_INDEXING_DAILY", "200")))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    current = job_pages(Path(args.dist))
    if not current:
        print("google-indexing: no job sitemap in dist; nothing to do")
        return 0
    state = json.loads(STATE.read_text()) if STATE.exists() else {"sent": {}}
    updates, deletes = plan(current, state, args.limit)
    print(f"google-indexing: {len(current)} job pages; sending {len(updates)} updates, {len(deletes)} deletions")
    if args.dry_run or not (updates or deletes):
        return 0
    if not KEY.exists():
        print(f"google-indexing: no service-account key at {KEY}; skipped")
        return 0

    http = session()
    ok = 0
    for url, kind in [(u, "URL_UPDATED") for u in updates] + [(u, "URL_DELETED") for u in deletes]:
        r = http.post(ENDPOINT, json={"url": url, "type": kind}, timeout=30)
        if r.status_code == 429:
            print("google-indexing: daily quota reached; the rest goes out tomorrow")
            break
        if r.status_code != 200:
            print(f"google-indexing: HTTP {r.status_code} for {url}: {r.text[:200]}")
            if r.status_code in (401, 403):  # not an owner / API disabled: stop, don't burn the list
                break
            continue
        ok += 1
        if kind == "URL_UPDATED":
            state["sent"][url] = kind
        else:
            state["sent"].pop(url, None)
    state["last_run"] = date.today().isoformat()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))
    print(f"google-indexing: {ok} notifications accepted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
