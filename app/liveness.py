"""Keep listings honest: drop jobs whose posting is gone, and jobs nobody has confirmed lately.

Two rules, run at the end of every sync:

1. Link check (up to LINKCHECK_PER_NIGHT postings a night). Each source is asked in the one way
   that tells a closed posting from a live one (measured 2026-12-15):
     greenhouse  closed postings redirect to the board with ?error=true (or 404)
     lever, ashby, netflix, apple   closed postings return 404 / 410
     workday     the posting's JSON endpoint (/wday/cxs/...) returns 404 / 410
     amazon      amazon.jobs/en/jobs/<id>.json redirects (302) while the job exists, 404 after
     microsoft   pages render in the browser and always return 200: not checkable, rule 2 only.
   Postings this run's feed did not confirm go first, then the least recently checked, newest
   first. Requests go through sourcer._send (per-host pacing and retries); a bot challenge or five
   inconclusive answers in a row stop checks for that host for the night. Page text is never used:
   live Apple pages contain "no longer available" in their template.
   A posting found gone is removed (tombstoned, so it keeps its first_seen if it comes back).

2. Expiry: a posting that neither its board's feed nor the link check has confirmed within
   STALE_DAYS is removed. A board that fails for a night keeps its jobs; one that fails for
   three nights stops vouching for them. Skipped if it would remove more than EXPIRE_MAX_SHARE
   of all jobs (then something is wrong on our side, and the pipeline's drop check reports it).
"""
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import requests

from . import sourcer

PER_NIGHT = int(os.environ.get("LINKCHECK_PER_NIGHT", "0"))  # nightly.sh sets it; 0 = no link checks
WORKERS = int(os.environ.get("LINKCHECK_WORKERS", "8"))
HOST_MAX_INCONCLUSIVE = 5
EXPIRE_MAX_SHARE = 0.25
HTTP_SOURCES = ("greenhouse", "lever", "ashby", "netflix", "apple")
CHECKABLE = HTTP_SOURCES + ("workday", "amazon")
AMAZON_ID = re.compile(r"amazon\.jobs/[a-z-]+/jobs/(\d+)")

SCHEMA = """CREATE TABLE IF NOT EXISTS link_checks (
    id TEXT PRIMARY KEY, checked_at TEXT NOT NULL, status TEXT NOT NULL)"""


def classify(source, status_code, final_url):
    """live / gone / unknown for one HTTP answer from a checkable source."""
    if status_code in (404, 410):
        return "gone"
    if source == "greenhouse" and "error=true" in (final_url or ""):
        return "gone"
    if status_code == 200:
        return "live"
    return "unknown"


def check(job, cfg):
    """live / gone / unknown / challenged for one posting."""
    if job["source"] == "workday":
        if not cfg:
            return "unknown"
        _, status = sourcer._workday_detail(job["url"], cfg)
        return {"ok": "live", "gone": "gone", "challenged": "challenged"}.get(status, "unknown")
    if job["source"] == "amazon":
        m = AMAZON_ID.search(job["url"])
        if not m:
            return "unknown"
        try:
            resp = sourcer._send("GET", f"https://www.amazon.jobs/en/jobs/{m.group(1)}.json",
                                 allow_redirects=False, stream=True)
        except requests.RequestException:
            return "unknown"
        resp.close()
        return {200: "live", 301: "live", 302: "live", 404: "gone", 410: "gone"}.get(resp.status_code, "unknown")
    try:
        resp = sourcer._send("GET", job["url"], headers={"Accept": "text/html"}, stream=True)
    except requests.RequestException:
        return "unknown"
    try:
        if sourcer._challenged(resp):
            return "challenged"
        return classify(job["source"], resp.status_code, resp.url)
    finally:
        resp.close()


def candidates(conn, now, limit):
    conn.execute(SCHEMA)
    marks = ",".join("?" * len(CHECKABLE))
    rows = conn.execute(f"""
        SELECT j.id, j.company, j.source, j.url FROM jobs j LEFT JOIN link_checks c ON c.id = j.id
        WHERE j.source IN ({marks}) AND j.url LIKE 'http%'
        ORDER BY j.last_seen < ? DESC, c.checked_at IS NOT NULL, c.checked_at,
                 COALESCE(j.posted, j.first_seen) DESC
        LIMIT ?""", (*CHECKABLE, now, limit)).fetchall()
    return [dict(zip(("id", "company", "source", "url"), r)) for r in rows]


def run_checks(conn, companies, now, limit=None, workers=None):
    """Check up to `limit` postings; remove the gone ones. Returns counts by outcome."""
    limit = PER_NIGHT if limit is None else limit
    conn.execute(SCHEMA)
    if limit <= 0:
        return {}
    by_name = {(c["name"], c.get("ats")): c for c in companies.values()}
    todo = candidates(conn, now, limit)
    stopped, misses, lock = set(), {}, threading.Lock()

    def one(job):
        host = urlsplit(job["url"]).hostname or ""
        with lock:
            if host in stopped:
                return job, "skipped"
        result = check(job, by_name.get((job["company"], job["source"])))
        with lock:
            if result == "challenged":
                stopped.add(host)
            elif result == "unknown":
                misses[host] = misses.get(host, 0) + 1
                if misses[host] >= HOST_MAX_INCONCLUSIVE:
                    stopped.add(host)
            else:
                misses[host] = 0
        return job, result

    stats, gone = {}, []
    with ThreadPoolExecutor(max_workers=workers or WORKERS) as pool:
        for job, result in pool.map(one, todo):
            stats[result] = stats.get(result, 0) + 1
            if result == "skipped":
                continue
            conn.execute("INSERT OR REPLACE INTO link_checks (id, checked_at, status) VALUES (?, ?, ?)",
                         (job["id"], now, result))
            if result == "gone":
                gone.append(job["id"])
    stats["removed"] = sourcer.remove_jobs(conn, gone, now)
    conn.commit()
    return stats


def expire(conn, now, days=None):
    """Remove postings unconfirmed (by feed or link check) for `days`. Returns how many, or None
    when skipped because it would remove too much."""
    conn.execute(SCHEMA)
    days = sourcer.STALE_DAYS if days is None else days
    cutoff = (datetime.fromisoformat(now) - timedelta(days=days)).isoformat(timespec="seconds")
    ids = [r[0] for r in conn.execute("""
        SELECT j.id FROM jobs j LEFT JOIN link_checks c ON c.id = j.id
        WHERE j.last_seen < ? AND NOT (c.status IS 'live' AND c.checked_at >= ?)""", (cutoff, cutoff))]
    total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    if ids and len(ids) > total * EXPIRE_MAX_SHARE:
        print(f"liveness: {len(ids)} of {total} postings unconfirmed for {days} days; not expiring them")
        return None
    removed = sourcer.remove_jobs(conn, ids, now)
    conn.execute("DELETE FROM link_checks WHERE id NOT IN (SELECT id FROM jobs)")
    conn.commit()
    return removed
