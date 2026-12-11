"""Data-driven blog posts stored as Markdown files in content/blog/.

Each file is `YYYY-MM-DD-<slug>.md`: a front-matter block of `key: value` lines
(values are JSON when they start with `"` or `[`), then a Markdown body. Only
the small Markdown subset that scripts/daily_blog.py writes is supported:
## / ### headings, paragraphs, `- ` lists, pipe tables, [links](url), **bold**.
"""
import html
import json
import os
import re
from functools import lru_cache

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DIR = os.path.join(ROOT, "content", "blog")
FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-([a-z0-9-]+)\.md$")


def blog_dir() -> str:
    return os.environ.get("BLOG_DIR", DEFAULT_DIR)


# ── Front matter ────────────────────────────────────────────────────

def parse(text: str):
    """Split a post into (meta dict, markdown body)."""
    meta, body = {}, text
    if text.startswith("---\n"):
        head, _, body = text[4:].partition("\n---\n")
        for line in head.splitlines():
            key, sep, value = line.partition(":")
            if not sep:
                continue
            value = value.strip()
            if value[:1] in ('"', "["):
                value = json.loads(value)
            elif value.isdigit():
                value = int(value)
            meta[key.strip()] = value
    return meta, body.strip() + "\n"


def dump(meta: dict, body: str) -> str:
    lines = ["---"]
    for key, value in meta.items():
        lines.append(f"{key}: {value if isinstance(value, int) else json.dumps(value, ensure_ascii=False)}")
    return "\n".join(lines) + "\n---\n\n" + body.strip() + "\n"


# ── Markdown subset ─────────────────────────────────────────────────

def _inline(text: str) -> str:
    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)

    def link(m):
        label, url = m.group(1), html.escape(html.unescape(m.group(2)))
        if url.startswith("/"):
            return f'<a href="{url}">{label}</a>'
        return f'<a href="{url}" rel="nofollow noopener" target="_blank">{label}</a>'
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, out)


def to_html(md: str) -> str:
    out, para, items, rows = [], [], [], []

    def flush():
        if para:
            out.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + "</ul>")
            items.clear()
        if rows:
            cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
            body = [r for r in cells[1:] if not all(set(c) <= set("-: ") for c in r)]
            out.append('<div class="table-wrap"><table><thead><tr>'
                       + "".join(f"<th>{_inline(c)}</th>" for c in cells[0]) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in body)
                       + "</tbody></table></div>")
            rows.clear()

    for line in md.splitlines():
        s = line.strip()
        if not s:
            flush()
        elif s.startswith("### ") or s.startswith("## "):
            flush()
            level = 3 if s.startswith("### ") else 2
            out.append(f"<h{level}>{_inline(s[level + 1:])}</h{level}>")
        elif s.startswith("- "):
            if para or rows:
                flush()
            items.append(s[2:])
        elif s.startswith("|"):
            if para or items:
                flush()
            rows.append(s)
        else:
            if items or rows:
                flush()
            para.append(s)
    flush()
    return "\n".join(out)


# ── Loading ─────────────────────────────────────────────────────────

def _signature(path):
    try:
        names = sorted(n for n in os.listdir(path) if FILE_RE.match(n))
    except FileNotFoundError:
        return path, ()
    return path, tuple((n, os.path.getmtime(os.path.join(path, n))) for n in names)


@lru_cache(maxsize=4)
def _load(signature):
    path, files = signature
    posts = []
    for name, _ in files:
        date, slug = FILE_RE.match(name).groups()
        with open(os.path.join(path, name), encoding="utf-8") as f:
            meta, body = parse(f.read())
        tags = meta.get("tags") or []
        posts.append(dict(meta, slug=slug, file=name, date=str(meta.get("date") or date),
                          updated=str(meta.get("updated") or meta.get("date") or date),
                          tags=tags, category=meta.get("category") or "Hiring Data",
                          body=body, kind="markdown"))
    return posts


def markdown_posts(path=None):
    return _load(_signature(path or blog_dir()))


def find(slug, path=None):
    return next((p for p in markdown_posts(path) if p["slug"] == slug), None)


def related(post, posts, n=4):
    """Posts sharing the most tags, newest first; never the post itself."""
    tags = set(post.get("tags") or [])
    scored = [(len(tags & set(p.get("tags") or [])), p["date"], p) for p in posts
              if p["slug"] != post["slug"]]
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [p for score, _, p in scored if score][:n] or [p for _, _, p in scored][:n]
