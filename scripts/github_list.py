"""Write a README.md job list for a public GitHub repo: new grad, entry-level and intern roles at
Fortune 500 and top tech companies, newest first (the format of SimplifyJobs/New-Grad-Positions).

Usage: python3 scripts/github_list.py --out DIR [--push]
DIR is a git clone of the list repo. With --push the script commits README.md and pushes when it
changed. The nightly job runs it when $JOBLIST_REPO names such a clone; without it, nothing runs.
"""
import argparse
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import jobdata, site_url, sourcer  # noqa: E402

MAX_ROWS = 400
INTERN = re.compile(r"\b(intern|internship|co-?op)\b", re.I)


def cell(text):
    return str(text or "").replace("|", "/").replace("\n", " ").strip()


def rows(jobs, paths, base):
    out = []
    for j in jobs:
        if jobdata.level(j["title"]) != "intern":
            continue
        url = base + paths[j["id"]] if j["id"] in paths else j["url"]
        out.append({"company": j["company"], "title": j["title"], "location": j["location"],
                    "pay": jobdata.pay_text(j), "posted": (j.get("posted") or j.get("first_seen") or "")[:10],
                    "url": url, "intern": bool(INTERN.search(j["title"]))})
    return out


def table(items):
    lines = ["| Company | Role | Location | Pay | Posted | Apply |", "|---|---|---|---|---|---|"]
    lines += [f"| **{cell(r['company'])}** | {cell(r['title'])} | {cell(r['location'])} | {cell(r['pay']) or '-'} | "
              f"{r['posted']} | [Apply]({r['url']}) |" for r in items[:MAX_ROWS]]
    return "\n".join(lines)


def readme(items, base, today):
    grad = [r for r in items if not r["intern"]]
    interns = [r for r in items if r["intern"]]
    return f"""# Fortune 500 new grad, entry-level and internship jobs (US)

Every new grad, entry-level, junior and intern role currently open in the US at Fortune 500 and top
tech companies, read every night from the employers' own careers pages. Newest first.
**Updated {today}** · {len(grad):,} entry-level roles · {len(interns):,} internships.

Search all {sourcer.count_jobs():,} roles (with pay, visa sponsorship and remote filters) at
**[{base.split('//')[1]}]({base}/?exp=intern)**. Get alerts: an RSS feed for any
[company]({base}/feeds/company/amazon.xml), [role]({base}/feeds/role/software-engineer.xml) or
[city]({base}/feeds/location/new-york.xml).

Contents: [New grad and entry-level](#new-grad-and-entry-level) · [Internships](#internships)

## New grad and entry-level

{table(grad)}

## Internships

{table(interns)}

---

Built by the [Fortune 500 Job Board]({base}/) ([open data]({base}/open-data), CC BY 4.0).
Links go to each job's page with the employer's official apply link. Spotted a closed role? Open an issue.
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--push", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out)
    base = site_url()
    items = rows(sourcer.search_jobs(), jobdata.detail_index()["paths"], base)
    (out / "README.md").write_text(readme(items, base, date.today().isoformat()))
    print(f"github-list: {len(items)} roles -> {out / 'README.md'}")
    if a.push:
        git = ["git", "-C", str(out)]
        if not subprocess.run(git + ["status", "--porcelain", "README.md"], capture_output=True, text=True).stdout:
            print("github-list: no change")
            return 0
        subprocess.run(git + ["add", "README.md"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", f"Jobs for {date.today().isoformat()}"], check=True)
        subprocess.run(git + ["push", "-q"], check=True)
        print("github-list: pushed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
