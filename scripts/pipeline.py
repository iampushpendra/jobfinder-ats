#!/usr/bin/env python3
"""Bookkeeping around the nightly run (scripts/nightly.sh): run guard, lock, safety rails,
public status, run summary and failure notification.

    pipeline.py due                  exit 0 if a scheduled run is due (else 1, quietly)
    pipeline.py lock acquire|release --pid PID
    pipeline.py start                record the attempt (the due guard reads it)
    pipeline.py stats                this run's numbers from the DB -> STATE/run_current.json
    pipeline.py check                exit 2 (and say why) if the run must not be deployed
    pipeline.py status --out dist    write dist/status.json (public: no paths, no secrets)
    pipeline.py finish --result ok|failed|refused [--step S] [--code N] [--deployed]

State lives in JOBFINDER_STATE_DIR (default ~/.local/share/jobfinder-ats):
  last_run.json      stats of the last run that passed the rails (the baseline)
  run_current.json   stats of the run in progress
  nightly_state.json last attempt / last success times
Summaries go to logs/last-run-summary.txt (overwritten) and logs/run-summaries.log (appended).

Only `stats` and `status` import the app; `due` and `lock` need nothing but the stdlib,
so they run before the venv is checked.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_DROP = float(os.environ.get("NIGHTLY_MAX_DROP", "0.25"))      # refuse a total drop over this
MIN_JOBS = int(os.environ.get("NIGHTLY_MIN_JOBS", "1000"))
LOCK_MAX_AGE = int(os.environ.get("NIGHTLY_LOCK_MAX_AGE", str(4 * 3600)))  # seconds
SLOT = os.environ.get("NIGHTLY_SLOT", "22:30")                     # local time of the nightly run


def state_dir() -> Path:
    return Path(os.environ.get("JOBFINDER_STATE_DIR") or Path.home() / ".local" / "share" / "jobfinder-ats")


def logs_dir() -> Path:
    return Path(os.environ.get("NIGHTLY_LOGS") or ROOT / "logs")


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    tmp.replace(path)


def _now():
    return datetime.now().astimezone()


# ── due: one run per slot, catching up a slot missed while the Mac slept or was off ──

def last_slot(now=None, slot=SLOT) -> datetime:
    """The most recent scheduled time at or before now (local time)."""
    now = now or _now()
    hour, minute = (int(x) for x in slot.split(":"))
    today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return today if now >= today else today - timedelta(days=1)


def is_due(now=None, state=None, slot=SLOT) -> bool:
    state = _read(state_dir() / "nightly_state.json", {}) if state is None else state
    last = state.get("last_attempt")
    if not last:
        return True
    return datetime.fromisoformat(last) < last_slot(now, slot)


def start():
    path = state_dir() / "nightly_state.json"
    state = _read(path, {})
    state["last_attempt"] = _now().isoformat(timespec="seconds")
    _write(path, state)
    (state_dir() / "run_current.json").unlink(missing_ok=True)  # never report an older run's stats


# ── lock: a directory holding the owner's pid; stale when the owner died or ran too long ──

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_nightly(pid: int) -> bool:
    out = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    return "nightly" in out


def acquire(lock: Path, pid: int, max_age=LOCK_MAX_AGE, now=None) -> tuple[bool, str]:
    """Take the lock for pid. A lock whose owner is gone (or is not a nightly run: pid reuse)
    is stale; one older than max_age is stale too, and its owner is stopped."""
    now = time.time() if now is None else now
    for _ in range(2):
        try:
            lock.mkdir(parents=True)
        except FileExistsError:
            owner = _read(lock / "owner.json", {})
            started = owner.get("started") or lock.stat().st_mtime
            other = int(owner.get("pid") or 0)
            age = now - started
            if other and _alive(other) and _is_nightly(other) and age <= max_age:
                return False, f"another nightly run (pid {other}) holds {lock} since {age / 60:.0f} min"
            why = (f"owner pid {other} is gone" if other and not _alive(other) else
                   f"held for {age / 3600:.1f} h (> {max_age / 3600:.1f} h)" if age > max_age else
                   "owner unknown")
            if other and _alive(other) and _is_nightly(other):
                _stop(other)
            _clear(lock)
            print(f"pipeline: removed stale lock {lock}: {why}")
            continue
        _write(lock / "owner.json", {"pid": pid, "started": now})
        return True, "acquired"
    return False, f"could not take {lock}"


def _stop(pid: int):
    """Stop a stuck run and everything it started (its process group, unless it is ours)."""
    try:
        pgid = os.getpgid(pid)
        if pgid != os.getpgid(0):
            os.killpg(pgid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def _clear(lock: Path):
    for f in lock.glob("*"):
        f.unlink(missing_ok=True)
    try:
        lock.rmdir()
    except OSError:
        pass


def release(lock: Path, pid: int):
    owner = _read(lock / "owner.json", {})
    if not lock.exists() or (owner.get("pid") and int(owner["pid"]) != pid):
        return  # someone else's lock now (ours was found stale)
    _clear(lock)


# ── stats / rails ───────────────────────────────────────────────────────

def collect(db=None) -> dict:
    """This run's numbers: DB totals plus what sync() recorded about the fetch."""
    sys.path.insert(0, str(ROOT))
    from app import sourcer
    c = sourcer.counts(db)
    run = sourcer.last_run_stats(db)
    per = run.get("companies", {})
    sources = {}
    for key, s in per.items():
        src = sources.setdefault(s["source"], {"jobs": 0, "companies_ok": 0, "companies_failed": 0})
        src["companies_failed" if s["status"] in ("failed", "suspect") else "companies_ok"] += 1
    for src, n in c["by_source"].items():
        sources.setdefault(src, {"jobs": 0, "companies_ok": 0, "companies_failed": 0})["jobs"] = n
    return {
        "started": run.get("started") or c["last_sync"], "sync_s": run.get("duration_s"),
        "fetch_s": run.get("fetch_s"), "total": c["total"], "companies": c["companies"],
        "by_source": c["by_source"], "by_company": {r["company"]: r["jobs"] for r in c["by_company"]},
        "sources": sources, "added": run.get("added", 0), "removed": run.get("removed", 0),
        "failed": {k: {"name": s["name"], "source": s["source"], "status": s["status"], "error": s.get("error")}
                   for k, s in per.items() if s["status"] != "ok"},
        "workday_details": run.get("workday_details", {}),
        "liveness": run.get("liveness", {}),
    }


def problems(current: dict, baseline: dict | None) -> list[str]:
    """Why this run must not be deployed ([] when it may)."""
    out = []
    if current["total"] < MIN_JOBS:
        out.append(f"only {current['total']} jobs (< NIGHTLY_MIN_JOBS {MIN_JOBS})")
    if baseline and baseline.get("total"):
        drop = 1 - current["total"] / baseline["total"]
        if drop > MAX_DROP:
            out.append(f"total fell {drop:.0%} ({baseline['total']} -> {current['total']}) since the last good run "
                       f"{baseline.get('started', '?')}, over NIGHTLY_MAX_DROP {MAX_DROP:.0%}")
    return out


def check() -> int:
    cur_path = state_dir() / "run_current.json"
    current = _read(cur_path)
    if not current:
        print("pipeline check: no run_current.json (run `pipeline.py stats` first)")
        return 2
    found = problems(current, _read(state_dir() / "last_run.json"))
    if found and os.environ.get("NIGHTLY_FORCE_DEPLOY"):
        print("pipeline check: NIGHTLY_FORCE_DEPLOY set, deploying despite: " + "; ".join(found))
        found = []
    current["refused"] = found
    _write(cur_path, current)
    for p in found:
        print(f"pipeline check: refusing to deploy: {p}")
    if not found:
        print(f"pipeline check: ok ({current['total']} jobs)")
    return 2 if found else 0


def public_status(current: dict) -> dict:
    """What /status.json shows: counts and outcomes only, no paths, no error texts."""
    sources = {src: {**s, "status": "failed" if s["companies_failed"] and not s["companies_ok"]
                     else "degraded" if s["companies_failed"] else "ok"}
               for src, s in sorted(current.get("sources", {}).items())}
    return {
        "last_run": current.get("started"),
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_jobs": current.get("total"), "companies": current.get("companies"),
        "new_jobs": current.get("added"), "removed_jobs": current.get("removed"),
        "sources": sources,
        "sources_ok": [s for s, v in sources.items() if v["status"] == "ok"],
        "sources_failed": [s for s, v in sources.items() if v["status"] != "ok"],
        "failed_companies": sorted(f["name"] for f in current.get("failed", {}).values()
                                   if f.get("status") in ("failed", "suspect")),
    }


# ── finish: summary, baseline, notification ─────────────────────────────

def _mmss(seconds):
    if seconds is None:
        return "?"
    return f"{int(seconds) // 60}m{int(seconds) % 60:02d}s"


def summary(current: dict, baseline: dict | None, result: str, step: str = "", code=None,
            deployed=False, total_s=None) -> str:
    when = _now().strftime("%Y-%m-%d %H:%M %Z")
    head = {"ok": "OK" + (" (deployed)" if deployed else " (not deployed)"),
            "refused": "REFUSED: not deployed", "failed": f"FAILED at {step or '?'} (exit {code})"}[result]
    lines = [f"jobfinder nightly {when}: {head}"]
    if current:
        delta = ""
        if baseline and baseline.get("total") is not None:
            delta = f" ({current['total'] - baseline['total']:+d} vs last good run)"
        lines.append(f"total {current['total']} jobs{delta} from {current['companies']} companies; "
                     f"new {current.get('added', 0)}, removed {current.get('removed', 0)}")
        lines.append(f"duration: sync {_mmss(current.get('sync_s'))} (fetch {_mmss(current.get('fetch_s'))})"
                     + (f", whole run {_mmss(total_s)}" if total_s is not None else ""))
        srcs = []
        for src, s in sorted(current.get("sources", {}).items()):
            before = (baseline or {}).get("by_source", {}).get(src)
            flag = f" {s['companies_failed']} failed" if s["companies_failed"] else ""
            srcs.append(f"{src} {s['jobs']}" + (f" ({s['jobs'] - before:+d})" if before is not None else "") + flag)
        lines.append("sources: " + " | ".join(srcs))
        failed = current.get("failed", {})
        if failed:
            lines.append("not refreshed: " + "; ".join(
                f"{f['name']} [{f['status']}] {(f.get('error') or '')[:120]}" for f in failed.values()))
        if current.get("workday_details"):
            lines.append("workday descriptions: " + ", ".join(f"{k} {v}" for k, v in
                                                              sorted(current["workday_details"].items())))
        if current.get("liveness"):
            lines.append("closed-listing check: " + ", ".join(f"{k} {v}" for k, v in
                                                               sorted(current["liveness"].items()) if v is not None))
        for p in current.get("refused") or []:
            lines.append(f"refused: {p}")
    elif result != "ok":
        lines.append("no stats for this run (it stopped before the sync finished)")
    return "\n".join(lines) + "\n"


def notify(title: str, message: str):
    if os.environ.get("NIGHTLY_NOTIFY", "1") == "0" or sys.platform != "darwin":
        return
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    subprocess.run(["osascript", "-e", f'display notification "{esc(message[:240])}" with title "{esc(title)}"'],
                   capture_output=True, timeout=20)


def finish(result: str, step="", code=None, deployed=False) -> str:
    sd = state_dir()
    current = _read(sd / "run_current.json") if step != "setup" else None
    baseline = _read(sd / "last_run.json")
    state = _read(sd / "nightly_state.json", {})
    total_s = None
    if state.get("last_attempt"):
        total_s = (_now() - datetime.fromisoformat(state["last_attempt"])).total_seconds()
    text = summary(current, baseline, result, step, code, deployed, total_s)
    logs = logs_dir()
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "last-run-summary.txt").write_text(text)
    with open(logs / "run-summaries.log", "a") as f:
        f.write(text + "\n")
    print(text, end="")
    if result == "ok":
        if current:
            _write(sd / "last_run.json", current)
        state["last_success"] = _now().isoformat(timespec="seconds")
        _write(sd / "nightly_state.json", state)
    else:
        notify("jobfinder nightly " + ("refused" if result == "refused" else "failed"), text.split("\n", 1)[1] or text)
    (sd / "run_current.json").unlink(missing_ok=True)
    return text


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("due")
    lk = sub.add_parser("lock")
    lk.add_argument("action", choices=("acquire", "release"))
    lk.add_argument("--pid", type=int, required=True)
    lk.add_argument("--dir", default=str(ROOT / "logs" / ".nightly.lock"))
    sub.add_parser("start")
    st = sub.add_parser("stats")
    st.add_argument("--db")
    sub.add_parser("check")
    ss = sub.add_parser("status")
    ss.add_argument("--out", default=str(ROOT / "dist"))
    fi = sub.add_parser("finish")
    fi.add_argument("--result", choices=("ok", "failed", "refused"), required=True)
    fi.add_argument("--step", default="")
    fi.add_argument("--code", type=int)
    fi.add_argument("--deployed", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "due":
        return 0 if is_due() else 1
    if a.cmd == "lock":
        if a.action == "release":
            release(Path(a.dir), a.pid)
            return 0
        ok, why = acquire(Path(a.dir), a.pid)
        if not ok:
            print(f"pipeline: {why}; exiting")
        return 0 if ok else 1
    if a.cmd == "start":
        start()
        return 0
    if a.cmd == "stats":
        current = collect(a.db)
        _write(state_dir() / "run_current.json", current)
        print(f"pipeline stats: {current['total']} jobs, new {current['added']}, removed {current['removed']}, "
              f"{len(current['failed'])} boards not fully refreshed")
        return 0
    if a.cmd == "check":
        return check()
    if a.cmd == "status":
        current = _read(state_dir() / "run_current.json") or collect()
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "status.json").write_text(json.dumps(public_status(current), indent=1, sort_keys=True))
        print(f"pipeline status: wrote {out.name}/status.json")
        return 0
    if a.cmd == "finish":
        finish(a.result, a.step, a.code, a.deployed)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
