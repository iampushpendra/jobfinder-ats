#!/usr/bin/env python3
"""Freeze the Flask site into a static directory for Cloudflare Pages.

    JOBS_DB=/path/to/jobs.db python3 scripts/build_static.py [--out dist]
    python3 scripts/build_static.py --serve 8000 [--out dist]   # preview with Pages' URL rules

Every page from app.site_paths() is rendered with Flask's test client and written
as `<path>.html` (index.html for /): Pages serves /about from about.html with no
redirect, so internal links like /about and /companies/stripe resolve directly.
Also written: 404.html (Pages serves it for unknown paths), robots.txt,
sitemap.xml, the job shards data/jobs-<n>.json, static/*, and the Google
verification file at the root. Pages redirects /x.html to /x, so a `_redirects`
rewrite keeps /google<token>.html answering 200 itself.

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

from app import create_app, jobdata, site_paths, site_url  # noqa: E402

PAGES_MAX_FILES = 20000
PAGES_MAX_FILE_BYTES = 25 * 1024 * 1024
LINK_RE = re.compile(r'(?:href|src)="([^"]+)"')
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
    client = create_app().test_client()

    def get(path, status=200):
        resp = client.get(path)
        if resp.status_code != status:
            raise SystemExit(f"build: {path} returned {resp.status_code}, expected {status}")
        return resp.get_data()

    paths = site_paths(today)
    for path, _ in paths:
        write(tmp, page_file(path), get(path))
    write(tmp, "404.html", get("/__no_such_page__", 404))
    write(tmp, "robots.txt", get("/robots.txt"))
    for name in ("sitemap.xml", "sitemap-blog.xml", "sitemap-pages.xml", "feed.xml"):
        write(tmp, name, get(f"/{name}"))

    shards, manifest = jobdata.shards(), jobdata.manifest()
    if [len(s["j"]) for s in shards] != manifest["shards"]:
        raise SystemExit("build: job shards do not match the manifest the home page embeds")
    for i, shard in enumerate(shards):
        write(tmp, f"data/jobs-{i}.json", json.dumps(shard, ensure_ascii=False, separators=(",", ":")))

    redirects = []
    for f in sorted((ROOT / "static").iterdir()):
        if f.name.startswith("."):
            continue
        if re.fullmatch(r"google[0-9a-f]+\.html", f.name):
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


def resolve(dist, path):
    """The file Pages would serve for a site path with a 200 (no redirect), or None."""
    dist, path = Path(dist), unquote(urlsplit(path).path)
    path = rewrites(dist).get(path, path)
    if path == "/":
        return dist / "index.html"
    if path.endswith("/") or path.endswith(".html"):
        return None  # Pages redirects /x/ and /x.html to /x
    for candidate in (dist / path.lstrip("/"), dist / (path.lstrip("/") + ".html")):
        if candidate.is_file():
            return candidate
    return None


def internal_links(dist):
    """(file, link) for every same-site href/src in the HTML and every sitemap <loc>."""
    base = site_url()
    for f in sorted(dist.rglob("*.html")):
        for link in LINK_RE.findall(f.read_text(encoding="utf-8", errors="replace")):
            link = link.replace("&amp;", "&")
            if link.startswith(base):
                link = link[len(base):] or "/"
            if link.startswith("/") and not link.startswith("//"):
                yield f.relative_to(dist), link
    for sitemap in sorted(dist.glob("sitemap*.xml")):
        for loc in LOC_RE.findall(sitemap.read_text()):
            yield sitemap.relative_to(dist), (loc[len(base):] or "/") if loc.startswith(base) else loc


def check(dist):
    dist = Path(dist)
    problems = [f"{src}: {link}" for src, link in internal_links(dist) if not resolve(dist, link)]
    files = [f for f in dist.rglob("*") if f.is_file()]
    if len(files) > PAGES_MAX_FILES:
        problems.append(f"{len(files)} files, Pages allows {PAGES_MAX_FILES}")
    problems += [f"{f}: {f.stat().st_size} bytes, over the Pages per-file limit"
                 for f in files if f.stat().st_size > PAGES_MAX_FILE_BYTES]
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
    shards = sorted((dist / "data").glob("jobs-*.json"))
    lines.append(f"{len(shards)} job shards, {sum(f.stat().st_size for f in shards) / 1e6:.1f} MB raw")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
