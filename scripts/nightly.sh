#!/bin/zsh
# Nightly rebuild of the static site: one sync -> safety rails -> blog posts -> static build ->
# status.json -> Cloudflare (Worker with static assets, wrangler.jsonc) -> IndexNow.
#
# launchd (scripts/com.pushpendra.jobfinder-nightly.plist) starts it with --scheduled at 22:30,
# every 30 minutes and at login: `pipeline.py due` lets only the first start after a 22:30 slot
# do the work, so a run missed while the Mac slept or was off happens when it wakes, once.
# Safe to run by hand (no --scheduled: always runs). Output also goes to logs/nightly.log; a short
# summary to logs/last-run-summary.txt and logs/run-summaries.log; a macOS notification on failure.
#
# ~/.config/jobfinder-ats/env (chmod 600, never committed), all optional:
#   CLOUDFLARE_API_TOKEN=...   CLOUDFLARE_ACCOUNT_ID=...   (else wrangler's own `wrangler login`)
#   CF_PAGES_PROJECT=fortune500-jobs    SITE_URL=https://jobs.example.com (custom domain)
#   OPENROUTER_API_KEY=...     BLOG_DAILY_TARGET=10        NIGHTLY_MIN_JOBS=1000
#   JOBS_DB=~/.local/share/jobfinder-ats/jobs.db           NIGHTLY_NO_DEPLOY=1 (build only, no blog push)
#   NIGHTLY_NO_BLOG=1 (skip blog)   NIGHTLY_MAX_DROP=0.25   NIGHTLY_FORCE_DEPLOY=1 (override the rails once)
#   NIGHTLY_LOCK_MAX_AGE=14400 (s)  NIGHTLY_SLOT=22:30      JOBFINDER_STATE_DIR=~/.local/share/jobfinder-ats
#   WORKDAY_DESC_PER_NIGHT=3000  WORKDAY_DESC_WORKERS=8     SYNC_REPORT=logs/sync-report.jsonl
#   LINKCHECK_PER_NIGHT=5000   LINKCHECK_WORKERS=8   (app/liveness.py)
#   SYNC_WORKERS=16  MAX_JOBS_<ATS>=...  (per-source caps, see app/sourcer.py SOURCE_CAPS)
set -eu
setopt pipefail
export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin
export PYTHONUNBUFFERED=1   # log lines as they happen, not when a step ends
cd "$(dirname "$0")/.."
mkdir -p logs

if [ -f ~/.config/jobfinder-ats/env ]; then
    set -a; source ~/.config/jobfinder-ats/env; set +a
fi
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
PY=.venv/bin/python

# launchd's extra starts (every 30 min, login) end here quietly unless a slot is due.
if [ "${1:-}" = "--scheduled" ] && ! $PY scripts/pipeline.py due; then
    exit 0
fi

exec > >(tee -a logs/nightly.log) 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') nightly ==="

PROJECT=${CF_PAGES_PROJECT:-fortune500-jobs}
# Kept between nights so first_seen dates (weekly pages, "new this week") survive and a board
# that fails tonight keeps yesterday's rows instead of vanishing from the site.
DB=${JOBS_DB:-$HOME/.local/share/jobfinder-ats/jobs.db}
mkdir -p "$(dirname "$DB")"
export JOBS_DB=$DB
export LINKCHECK_PER_NIGHT=${LINKCHECK_PER_NIGHT:-5000}   # app/liveness.py: drop postings that are gone

# A lock whose owner died, or that is older than NIGHTLY_LOCK_MAX_AGE (the owner is then
# stopped), is taken over; a live run's lock makes this one exit.
$PY scripts/pipeline.py lock acquire --pid $$ || exit 1
STEP=setup
RESULT=failed
on_exit() {
    local code=$1
    if [ "$code" -ne 0 ]; then
        $PY scripts/pipeline.py finish --result "$RESULT" --step "$STEP" --code "$code" || true
    fi
    $PY scripts/pipeline.py lock release --pid $$ || true
}
trap 'on_exit $?' EXIT
$PY scripts/pipeline.py start

.venv/bin/pip install -q -r requirements.txt

# Pick up merged code; never fatal (daily_blog refuses to push if behind). Only on master,
# so a run from a feature worktree never merges anything.
if [ "$(git rev-parse --abbrev-ref HEAD)" = master ]; then
    git pull --ff-only --quiet origin master || echo "warning: git pull --ff-only failed; building from local checkout"
fi

STEP=sync
echo "--- sync into $DB"
$PY -m app.sourcer
$PY scripts/pipeline.py stats

STEP=check
if ! $PY scripts/pipeline.py check; then
    RESULT=refused
    exit 3
fi
total=$($PY -c 'from app import sourcer; print(sourcer.counts()["total"])')

STEP=blog
if [ -n "${NIGHTLY_NO_BLOG:-}" ]; then
    echo "--- blog: NIGHTLY_NO_BLOG set, skipped"
else
    echo "--- blog"
    publish=--publish
    [ -n "${NIGHTLY_NO_DEPLOY:-}" ] && publish=""
    $PY scripts/daily_blog.py --db "$DB" ${publish:+$publish} \
        || echo "warning: blog step failed; building with the posts already in content/blog"
fi

STEP=build
echo "--- build"
$PY scripts/build_static.py --out dist
$PY scripts/pipeline.py status --out dist

if [ -n "${NIGHTLY_NO_DEPLOY:-}" ]; then
    echo "NIGHTLY_NO_DEPLOY set; built dist/, not deploying"
    $PY scripts/pipeline.py finish --result ok
    exit 0
fi

STEP=deploy
echo "--- deploy to Cloudflare Worker $PROJECT (static assets, see wrangler.jsonc)"
export WRANGLER_SEND_METRICS=false WRANGLER_HIDE_BANNER=true CI=true
if [ -n "${CLOUDFLARE_API_TOKEN:-}" ] && [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
    echo "error: CLOUDFLARE_API_TOKEN is set but CLOUDFLARE_ACCOUNT_ID is not"; exit 1
fi
# Cloudflare Pages is now part of Workers; `pages deploy` no longer works for this project.
# A deploy is atomic: the old version stays live unless the whole upload succeeds.
npx -y wrangler@4 deploy --name "$PROJECT" --message "nightly $(date +%F): $total jobs"

STEP=indexnow
echo "--- IndexNow"
$PY scripts/indexnow.py || echo "warning: IndexNow submit failed; next night retries"
echo "--- Google Indexing API"
$PY scripts/google_indexing.py || echo "warning: Google Indexing API submit failed; next night retries"
if [ -n "${JOBLIST_REPO:-}" ]; then   # optional: a clone of the public GitHub job-list repo
    $PY scripts/github_list.py --out "$JOBLIST_REPO" --push || echo "warning: GitHub job list update failed"
fi
# Daily digest to Bluesky / Telegram: posts only where BLUESKY_* / TELEGRAM_* are set (scripts/social_post.py)
$PY scripts/social_post.py || echo "warning: social digest failed"
$PY scripts/pipeline.py finish --result ok --deployed
echo "=== done $(date '+%H:%M:%S'): $total jobs deployed to $PROJECT ==="
