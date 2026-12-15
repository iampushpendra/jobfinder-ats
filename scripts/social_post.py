"""Post tonight's new-jobs digest to Bluesky and/or a Telegram channel.

Usage: python3 scripts/social_post.py [--dry-run]
Each network is used only when its settings are present (in ~/.config/jobfinder-ats/env):
  BLUESKY_HANDLE, BLUESKY_APP_PASSWORD     (an app password from Bluesky settings, not the login one)
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID     (a bot from @BotFather, added as admin of the channel;
                                            chat id like @yourchannel)
Posts at most once a day per network (state in $JOBFINDER_STATE_DIR/social.json).
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import jobdata, reports, site_url, sourcer  # noqa: E402

STATE = Path(os.environ.get("JOBFINDER_STATE_DIR") or Path.home() / ".local" / "share" / "jobfinder-ats") / "social.json"
PICKS = 3


def picks(jobs, since):
    """Up to PICKS new jobs that state pay, highest pay first, one per company."""
    seen, out = set(), []
    fresh = [j for j in jobs if (j.get("posted") or "")[:10] >= since and reports.annual_range(j)]
    for j in sorted(fresh, key=lambda j: -reports.annual_range(j)[1]):
        if j["company"] not in seen:
            seen.add(j["company"])
            out.append(j)
        if len(out) == PICKS:
            break
    return out, len(fresh)


def digest(today=None):
    """(text, link, items) for the post; items = [(label, url)]."""
    today = today or date.today()
    since = (today - timedelta(days=1)).isoformat()
    jobs = sourcer.search_jobs()
    base, paths = site_url(), jobdata.detail_index()["paths"]
    new = sum(1 for j in jobs if (j.get("posted") or "")[:10] >= since)
    top, with_pay = picks(jobs, since)
    items = [(f"{j['title']} at {j['company']} ({jobdata.pay_text(j)})",
              base + paths[j["id"]] if j["id"] in paths else j["url"]) for j in top]
    link = f"{base}/?posted=1"
    text = f"{new:,} new US jobs at Fortune 500 and top tech companies since yesterday, {with_pay:,} with pay listed."
    return text, link, items


def bluesky_text(text, link, items):
    """Text under 300 characters plus link facets (byte offsets) for each URL."""
    bullets = [f"• {label[:90]}" for label, _ in items]
    while True:  # drop job lines until it fits; never cut the link
        body = "\n".join([text] + bullets + [link])
        if len(body) <= 300 or not bullets:
            break
        bullets.pop()
    start = len(body.encode()) - len(link.encode())
    facets = [{"index": {"byteStart": start, "byteEnd": len(body.encode())},
               "features": [{"$type": "app.bsky.richtext.facet#link", "uri": link}]}]
    return body, facets


def post_bluesky(text, link, items, dry):
    handle, password = os.environ.get("BLUESKY_HANDLE"), os.environ.get("BLUESKY_APP_PASSWORD")
    body, facets = bluesky_text(text, link, items)
    if dry or not (handle and password):
        print(f"bluesky ({'dry run' if dry else 'not configured'}):\n{body}\n")
        return False
    api = "https://bsky.social/xrpc/"
    sess = _json(api + "com.atproto.server.createSession", {"identifier": handle, "password": password})
    from datetime import datetime, timezone
    _json(api + "com.atproto.repo.createRecord", {
        "repo": sess["did"], "collection": "app.bsky.feed.post",
        "record": {"$type": "app.bsky.feed.post", "text": body, "facets": facets, "langs": ["en"],
                   "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}},
        token=sess["accessJwt"])
    print("bluesky: posted")
    return True


def post_telegram(text, link, items, dry):
    from html import escape
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    html = f"<b>{escape(text)}</b>\n\n" + "\n".join(f'• <a href="{escape(u)}">{escape(label)}</a>' for label, u in items)
    html += f'\n\n<a href="{escape(link)}">See all new jobs</a>'
    if dry or not (token and chat):
        print(f"telegram ({'dry run' if dry else 'not configured'}):\n{html}\n")
        return False
    _json(f"https://api.telegram.org/bot{token}/sendMessage",
          {"chat_id": chat, "text": html, "parse_mode": "HTML", "disable_web_page_preview": True})
    print("telegram: posted")
    return True


def _json(url, payload, token=None):
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    today = date.today().isoformat()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    text, link, items = digest()
    for name, fn in (("bluesky", post_bluesky), ("telegram", post_telegram)):
        if state.get(name) == today and not a.dry_run:
            print(f"{name}: already posted today")
            continue
        try:
            if fn(text, link, items, a.dry_run):
                state[name] = today
        except Exception as e:  # one network failing must not stop the other or the nightly job
            print(f"{name}: failed: {e}")
    if not a.dry_run:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state))
    return 0


if __name__ == "__main__":
    sys.exit(main())
