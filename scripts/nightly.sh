#!/bin/zsh
# Nightly rebuild of the static site: one sync -> blog posts -> static build -> Cloudflare Pages.
# launchd runs it at 22:30 (scripts/com.pushpendra.jobfinder-nightly.plist), after jobfinder
# publishes data/jobfinder.json at 22:00. Safe to run by hand; output also goes to logs/nightly.log.
#
# ~/.config/jobfinder-ats/env (chmod 600, never committed), all optional:
#   CLOUDFLARE_API_TOKEN=...   CLOUDFLARE_ACCOUNT_ID=...   (else wrangler's own `wrangler login`)
#   CF_PAGES_PROJECT=fortune500-jobs    SITE_URL=https://jobs.example.com (custom domain)
#   OPENROUTER_API_KEY=...     BLOG_DAILY_TARGET=10        NIGHTLY_MIN_JOBS=1000
#   JOBS_DB=~/.local/share/jobfinder-ats/jobs.db           NIGHTLY_NO_DEPLOY=1 (build only)
set -eu
setopt pipefail
export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin
cd "$(dirname "$0")/.."
mkdir -p logs
exec > >(tee -a logs/nightly.log) 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') nightly ==="

if [ -f ~/.config/jobfinder-ats/env ]; then
    set -a; source ~/.config/jobfinder-ats/env; set +a
fi
PROJECT=${CF_PAGES_PROJECT:-fortune500-jobs}
# Kept between nights so first_seen dates (weekly pages, "new this week") survive and a board
# that fails tonight keeps yesterday's rows instead of vanishing from the site.
DB=${JOBS_DB:-$HOME/.local/share/jobfinder-ats/jobs.db}
mkdir -p "$(dirname "$DB")"
export JOBS_DB=$DB

if ! mkdir logs/.nightly.lock 2>/dev/null; then
    echo "another nightly run holds logs/.nightly.lock; exiting"; exit 1
fi
trap 'rmdir logs/.nightly.lock' EXIT

if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt

# Let jobfinder's 22:00 run finish first (it commits in this same checkout). Give up after an hour.
for _ in {1..60}; do
    pgrep -f "projects/jobfinder/run.sh" >/dev/null || break
    sleep 60
done

# Pick up merged code and jobfinder's data push; never fatal (daily_blog refuses to push if behind).
git pull --ff-only --quiet origin master || echo "warning: git pull --ff-only failed; building from local checkout"

echo "--- sync into $DB"
.venv/bin/python -m app.sourcer
total=$(.venv/bin/python -c 'from app import sourcer; print(sourcer.counts()["total"])')
if [ "$total" -lt "${NIGHTLY_MIN_JOBS:-1000}" ]; then
    echo "error: only $total jobs after sync (< ${NIGHTLY_MIN_JOBS:-1000}); not deploying"; exit 1
fi

echo "--- blog"
.venv/bin/python scripts/daily_blog.py --db "$DB" --publish \
    || echo "warning: blog step failed; building with the posts already in content/blog"

echo "--- build"
.venv/bin/python scripts/build_static.py --out dist

if [ -n "${NIGHTLY_NO_DEPLOY:-}" ]; then
    echo "NIGHTLY_NO_DEPLOY set; built dist/, not deploying"; exit 0
fi

echo "--- deploy to Cloudflare Pages project $PROJECT"
export WRANGLER_SEND_METRICS=false
wrangler() { npx -y wrangler@4 "$@"; }
if [ -n "${CLOUDFLARE_API_TOKEN:-}" ] && [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
    echo "error: CLOUDFLARE_API_TOKEN is set but CLOUDFLARE_ACCOUNT_ID is not"; exit 1
fi
projects=$(wrangler pages project list) || { echo "error: wrangler cannot list projects (not logged in?)"; exit 1; }
if ! print -r -- "$projects" | grep -qE "(^|[^A-Za-z0-9-])${PROJECT}([^A-Za-z0-9-]|$)"; then
    echo "creating Pages project $PROJECT"
    wrangler pages project create "$PROJECT" --production-branch main
fi
# A Pages deploy is atomic: the old version stays live unless the whole upload succeeds.
wrangler pages deploy dist --project-name "$PROJECT" --branch main --commit-dirty=true \
    --commit-message "nightly $(date +%F): $total jobs"
echo "=== done $(date '+%H:%M:%S'): $total jobs deployed to $PROJECT ==="
