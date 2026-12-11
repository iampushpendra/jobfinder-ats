#!/bin/zsh
# Daily hiring-data blog run. launchd calls it at 22:30 (see com.pushpendra.jobfinder-blog.plist),
# after jobfinder publishes data/jobfinder.json at 22:00. Safe to run by hand.
set -eu
export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin
cd "$(dirname "$0")/.."
mkdir -p logs

# Optional OPENROUTER_API_KEY=... (and BLOG_DAILY_TARGET=...) kept outside the repo.
if [ -f ~/.config/jobfinder-ats/env ]; then
    set -a; source ~/.config/jobfinder-ats/env; set +a
fi

if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
    .venv/bin/pip install -q -r requirements.txt
fi

# Let jobfinder's 22:00 run finish first (it commits in this same checkout). Give up after an hour.
for _ in {1..60}; do
    pgrep -f "projects/jobfinder/run.sh" >/dev/null || break
    sleep 60
done

echo "=== $(date '+%Y-%m-%d %H:%M:%S') ===" >> logs/blog.log
.venv/bin/python scripts/daily_blog.py --publish >> logs/blog.log 2>&1
