#!/usr/bin/env python3
"""Freeze the Flask site into a static directory for Cloudflare Pages.

    JOBS_DB=/path/to/jobs.db python3 scripts/build_static.py [--out dist]
    python3 scripts/build_static.py --serve 8000 [--out dist]   # preview with Pages' URL rules

Every page from app.site_paths(), plus a detail page for each job in
jobdata.detail_index() (capped by JOB_PAGE_CAP), is rendered with Flask's test client and written
as `<path>.html` (index.html for /): Pages serves /about from about.html with no
redirect, so internal links like /about and /companies/stripe resolve directly.
Also written: 404.html (Pages serves it for unknown paths), robots.txt,
sitemap.xml and its parts (blog, pages, jobs), the job shards data/jobs-<n>.json and data/dev-<n>.json (software jobs only), static/*, and the Google
verification file at the root. Pages redirects /x.html to /x, so a `_redirects`
rewrite keeps /google<token>.html answering 200 itself. The build stops before
writing anything if it would produce more than MAX_FILES files.

SITE_URL (or CF_PAGES_PROJECT -> https://<project>.loan-book.workers.dev) sets canonical,
OG, sitemap and JSON-LD URLs. The build goes to <out>.tmp and replaces <out>
only once every page rendered and every internal link resolved.
"""
import argparse
import gzip
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_app, extra_files, jobdata, site_paths, site_url  # noqa: E402

PAGES_MAX_FILES = 20000   # Cloudflare's free-plan limit on static asset files
MAX_FILES = 19000         # our own ceiling, leaving headroom under PAGES_MAX_FILES
PAGES_MAX_FILE_BYTES = 25 * 1024 * 1024
# Cloudflare static-asset headers: the open data, widget feeds, badges and widget script are
# fetched cross-origin by other sites; /embed is meant to be framed.
HEADERS = """/data/v1/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=3600
/badges/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=3600
/charts/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=3600
/static/widget.js
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=3600
/embed
  Content-Security-Policy: frame-ancestors *
/llms.txt
  Content-Type: text/plain; charset=utf-8
  Access-Control-Allow-Origin: *
/llms-full.txt
  Content-Type: text/plain; charset=utf-8
  Access-Control-Allow-Origin: *
/openapi.json
  Access-Control-Allow-Origin: *
/agent/*
  Access-Control-Allow-Origin: *
/feeds/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=3600
"""
# Built for scripts/indexnow.py and scripts/google_indexing.py, never uploaded (.assetsignore).
PRIVATE_FILES = ["job-urls.txt"]
LINK_RE = re.compile(r'(?:href|src)="([^"]+)"')
# Served by the Worker (worker/agent.js), not by a file in the build.
WORKER_ROUTE = re.compile(r"^/(?:mcp|api/.*|\.well-known/mcp.*|.*\.md)$")
LOC_RE = re.compile(r"<loc>([^<]+)</loc>")


def page_file(path):
    """Where a URL path lives in the build: / -> index.html, /a/b -> a/b.html."""
    return "index.html" if path == "/" else path.lstrip("/") + ".html"


def write(out, rel, data):
    target = out / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def build(out, today=None):
    out = Path(out)
    tmp = out.with_name(out.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    app = create_app()
    app.config["BUILD_TODAY"] = today   # pages that link a weekly digest link one this build writes
    client = app.test_client()

    def get(path, status=200):
        resp = client.get(path)
        if resp.status_code != status:
            raise SystemExit(f"build: {path} returned {resp.status_code}, expected {status}")
        return resp.get_data()

    paths = site_paths(today)
    shards, dev_shards, manifest = jobdata.shards(), jobdata.shards(stream="dev"), jobdata.manifest()
    job_paths = list(jobdata.detail_index()["paths"].values())
    static_files = [f for f in (ROOT / "static").iterdir() if not f.name.startswith(".")]
    extras = extra_files()   # open data, widget feeds, badges, charts
    # pages + 404 + robots + 4 sitemaps + feed + shards + static + extras (open data, agent files, feeds)
    # + _redirects + _headers + .assetsignore + private files
    planned = (len(paths) + len(job_paths) + 1 + 1 + 4 + 1 + len(shards) + len(dev_shards) + len(static_files) + len(extras)
               + 3 + len(PRIVATE_FILES))
    if planned > MAX_FILES:
        raise SystemExit(f"build: {planned} files planned ({len(job_paths)} job pages), over the {MAX_FILES} "
                         f"limit (Cloudflare allows {PAGES_MAX_FILES}); lower JOB_PAGE_CAP")

    for path, _ in paths:
        write(tmp, page_file(path), get(path))
    for path in job_paths:
        write(tmp, page_file(path), get(path))
    write(tmp, "404.html", get("/__no_such_page__", 404))
    write(tmp, "robots.txt", get("/robots.txt"))
    for name in ("sitemap.xml", "sitemap-blog.xml", "sitemap-pages.xml", "sitemap-jobs.xml", "feed.xml"):
        write(tmp, name, get(f"/{name}"))
    for path, rel in extras:
        write(tmp, rel, get(path))
    write(tmp, "_headers", HEADERS)
    for name in PRIVATE_FILES:
        write(tmp, name, get(f"/{name}"))
    write(tmp, ".assetsignore", "".join(n + "\n" for n in PRIVATE_FILES))

    if [len(s["j"]) for s in shards] != manifest["shards"] or \
            [len(s["j"]) for s in dev_shards] != manifest["devShards"]:
        raise SystemExit("build: job shards do not match the manifest the home page embeds")
    for name, stream in (("jobs", shards), ("dev", dev_shards)):
        for i, shard in enumerate(stream):
            write(tmp, f"data/{name}-{i}.json", json.dumps(shard, ensure_ascii=False, separators=(",", ":")))

    redirects = []
    for f in sorted(static_files):
        if re.fullmatch(r"(google|yandex_)[0-9a-f]+\.html", f.name):
            # Served at the root; the rewrite stops Pages' .html -> extensionless redirect.
            shutil.copy(f, tmp / f.name)
            redirects.append(f"/{f.name} /{f.stem} 200")
        elif re.fullmatch(r"[0-9a-f]{32}\.txt", f.name):
            shutil.copy(f, tmp / f.name)  # IndexNow key file, must sit at the root (scripts/indexnow.py)
        else:
            (tmp / "static").mkdir(exist_ok=True)
            shutil.copy(f, tmp / "static" / f.name)
    write(tmp, "_redirects", "".join(r + "\n" for r in redirects))

    problems = check(tmp)
    if problems:
        raise SystemExit("build: broken links:\n  " + "\n  ".join(problems[:50]))
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    return out


# ── Checks ─────────────────────────────────────────────────────────

def rewrites(dist):
    """`from to 200` rules in _redirects (the only kind this build writes)."""
    f = Path(dist) / "_redirects"
    lines = f.read_text().splitlines() if f.exists() else []
    return {parts[0]: parts[1] for parts in (line.split() for line in lines) if len(parts) >= 2}


def resolve(dist, path, rules=None, files=None):
    """The file Pages would serve for a site path with a 200 (no redirect), or None.

    rules (rewrites()) and files (relative paths in dist) can be passed in when checking many links.
    """
    dist, path = Path(dist), unquote(urlsplit(path).path)
    path = (rewrites(dist) if rules is None else rules).get(path, path)
    if path == "/":
        return dist / "index.html"
    if path.endswith("/") or path.endswith(".html"):
        return None  # Pages redirects /x/ and /x.html to /x
    for rel in (path.lstrip("/"), path.lstrip("/") + ".html"):
        if (rel in files) if files is not None else (dist / rel).is_file():
            return dist / rel
    return None


def internal_links(dist):
    """(file, link) for every same-site href/src in the HTML and every sitemap <loc>."""
    base = site_url()
    for f in sorted(dist.rglob("*.html")):
        for link in LINK_RE.findall(f.read_text(encoding="utf-8", errors="replace")):
            link = link.replace("&amp;", "&")
            if link.startswith(base):
                link = link[len(base):] or "/"
            if link.startswith("/") and not link.startswith("//") and not WORKER_ROUTE.match(urlsplit(link).path):
                yield f.relative_to(dist), link
    for sitemap in sorted(dist.glob("sitemap*.xml")):
        for loc in LOC_RE.findall(sitemap.read_text()):
            yield sitemap.relative_to(dist), (loc[len(base):] or "/") if loc.startswith(base) else loc


def check(dist):
    dist = Path(dist)
    files = [f for f in dist.rglob("*") if f.is_file()]
    rules, names = rewrites(dist), {f.relative_to(dist).as_posix() for f in files}
    problems = [f"{src}: {link}" for src, link in internal_links(dist) if not resolve(dist, link, rules, names)]
    if len(files) > MAX_FILES:
        problems.append(f"{len(files)} files, over our limit of {MAX_FILES} (Cloudflare allows {PAGES_MAX_FILES})")
    problems += [f"{f}: {f.stat().st_size} bytes, over the Pages per-file limit"
                 for f in files if f.stat().st_size > PAGES_MAX_FILE_BYTES]
    return problems


TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)
DESC_RE = re.compile(r'<meta name="description" content="([^"]*)"')
CANON_RE = re.compile(r'<link rel="canonical" href="([^"]+)"')
NOINDEX_RE = re.compile(r'<meta name="robots" content="noindex')


def seo_audit(dist, skip_jobs=True):
    """Problems with titles, descriptions and canonicals on indexable pages:
    missing, duplicated, or a canonical that is not the page's own URL."""
    dist, base = Path(dist), site_url()
    seen_t, seen_d, problems = {}, {}, []
    for f in sorted(dist.rglob("*.html")):
        rel = f.relative_to(dist).as_posix()
        if rel == "404.html" or (skip_jobs and rel.startswith("jobs/")) or rel.startswith(("google", "yandex_")):
            continue
        html = f.read_text(encoding="utf-8", errors="replace")
        if NOINDEX_RE.search(html):
            continue
        path = "/" if rel == "index.html" else "/" + rel[:-5]
        t, d, c = TITLE_RE.search(html), DESC_RE.search(html), CANON_RE.search(html)
        title = " ".join(t.group(1).split()) if t else ""
        desc = d.group(1).strip() if d else ""
        if not title:
            problems.append(f"{path}: no <title>")
        elif title in seen_t:
            problems.append(f"{path}: same title as {seen_t[title]}")
        if not desc:
            problems.append(f"{path}: no meta description")
        elif desc in seen_d:
            problems.append(f"{path}: same meta description as {seen_d[desc]}")
        if not c or c.group(1) != base + (path if path != "/" else "/"):
            problems.append(f"{path}: canonical {c.group(1) if c else None}")
        seen_t.setdefault(title, path)
        seen_d.setdefault(desc, path)
    return problems


def compressed_sizes(f):
    data = Path(f).read_bytes()
    sizes = {"raw": len(data), "gzip": len(gzip.compress(data, 9))}
    if shutil.which("brotli"):
        sizes["brotli"] = len(subprocess.run(["brotli", "-c", "-q", "11", str(f)],
                                             capture_output=True, check=True).stdout)
    return sizes


def report(dist):
    dist = Path(dist)
    files = [f for f in dist.rglob("*") if f.is_file()]
    biggest = max(files, key=lambda f: f.stat().st_size)
    total = sum(f.stat().st_size for f in files)
    lines = [f"{len(files)} files, {total / 1e6:.1f} MB; largest {biggest.relative_to(dist)} "
             f"({biggest.stat().st_size / 1e3:.0f} kB)"]
    for rel in ("index.html", "data/jobs-0.json"):
        s = compressed_sizes(dist / rel)
        lines.append(f"{rel}: " + ", ".join(f"{k} {v / 1e3:.0f} kB" for k, v in s.items()))
    for name in ("jobs", "dev"):
        shards = sorted((dist / "data").glob(f"{name}-*.json"))
        lines.append(f"{len(shards)} {name} shards, {sum(f.stat().st_size for f in shards) / 1e6:.1f} MB raw")
    pages = list((dist / "jobs").glob("*.html")) if (dist / "jobs").is_dir() else []
    if pages:
        lines.append(f"{len(pages)} job detail pages, {sum(f.stat().st_size for f in pages) / 1e6:.1f} MB raw")
    return "\n".join(lines)


# ── Preview server with Pages' routing rules ───────────────────────

def serve(dist, port):
    dist = Path(dist).resolve()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(dist), **kw)

        def send_head(self):
            path = unquote(urlsplit(self.path).path)
            if path not in rewrites(dist) and path != "/" and (path.endswith(".html") or path.endswith("/")):
                self.send_response(308)
                self.send_header("Location", re.sub(r"(/index)?\.html$|/$", "", path) or "/")
                self.end_headers()
                return None
            f = resolve(dist, path)
            if f is None:
                body = (dist / "404.html").read_bytes()
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return io.BytesIO(body)
            self.path = "/" + f.relative_to(dist).as_posix()
            return super().send_head()

    print(f"Serving {dist} on http://127.0.0.1:{port} (Pages URL rules)")
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", default=str(ROOT / "dist"))
    p.add_argument("--date", type=date.fromisoformat, default=None, help="build date (weekly pages)")
    p.add_argument("--serve", type=int, metavar="PORT", help="preview an existing build instead")
    a = p.parse_args(argv)
    if a.serve:
        serve(a.out, a.serve)
        return 0
    out = build(a.out, a.date)
    print(f"Built {out} for {site_url()}")
    print(report(out))
    for problem in seo_audit(out)[:30]:
        print(f"  seo: {problem}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
