"""Tell IndexNow engines (Bing, Yandex, Seznam, Naver...) about new or changed pages.

Run after a deploy: python3 scripts/indexnow.py [--dist dist] [--all]
Compares every <loc>/<lastmod> in dist/sitemap-*.xml with what was sent last time
(~/.local/share/jobfinder-ats/indexnow.json) and submits only what changed.
The key is the public file static/<32 hex>.txt that the build copies to the site root.
"""
import argparse
import json
import os
import re
import time
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get("JOBFINDER_STATE_DIR") or Path.home() / ".local" / "share" / "jobfinder-ats") / "indexnow.json"
URL_RE = re.compile(r"<url><loc>([^<]+)</loc>(?:<lastmod>([^<]+)</lastmod>)?")
ENDPOINT = "https://api.indexnow.org/indexnow"


def key() -> str:
    keys = [f.stem for f in (ROOT / "static").glob("*.txt") if re.fullmatch(r"[0-9a-f]{32}", f.stem)]
    if len(keys) != 1:
        raise SystemExit(f"indexnow: expected one key file in static/, found {len(keys)}")
    return keys[0]


def pages(dist: Path) -> dict:
    """{url: lastmod}: every sitemap URL plus every job page in dist/job-urls.txt (the job sitemap
    holds only the strongest job pages; IndexNow gets all of them)."""
    found = {}
    for f in sorted(dist.glob("sitemap-*.xml")):
        found.update({loc: lastmod or "" for loc, lastmod in URL_RE.findall(f.read_text())})
    full = dist / "job-urls.txt"
    if full.exists():
        found.update(dict((line.split("\t") + [""])[:2] for line in full.read_text().splitlines() if line))
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default=str(ROOT / "dist"))
    ap.add_argument("--all", action="store_true", help="submit every URL, ignoring saved state")
    args = ap.parse_args()
    now = pages(Path(args.dist))
    if not now:
        raise SystemExit("indexnow: no URLs in dist/sitemap-*.xml")
    sent = {} if args.all or not STATE.exists() else json.loads(STATE.read_text())
    todo = [u for u, m in now.items() if sent.get(u) != m]
    if not todo:
        print("indexnow: nothing changed")
        return 0
    host = urlparse(next(iter(now))).netloc
    k = key()
    for i in range(0, len(todo), 10000):  # protocol limit per request
        body = json.dumps({"host": host, "key": k, "keyLocation": f"https://{host}/{k}.txt",
                           "urlList": todo[i:i + 10000]}).encode()
        req = urllib.request.Request(ENDPOINT, body, {"Content-Type": "application/json; charset=utf-8"})
        for attempt in range(3):  # 429 / 5xx: back off and retry; anything else is final
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    status = r.status
                break
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(30 * (attempt + 1))
                    continue
                print(f"indexnow: HTTP {e.code} {e.read()[:200]!r}", file=sys.stderr)
                return 1
        print(f"indexnow: submitted {len(todo[i:i + 10000])} URLs -> HTTP {status}")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(now, indent=0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
