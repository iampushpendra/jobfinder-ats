"""Nightly pipeline: HTTP retries and pacing, partial fetches, safety rails, tombstones,
run stats, status.json, the stale lock and the due guard. No network."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ.setdefault("JOBS_DB", os.path.join(TMP, "unused.db"))
os.environ["WORKDAY_DESC_PER_NIGHT"] = "0"

from app import sourcer  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
import pipeline  # noqa: E402

sourcer.PAGE_DELAY = 0
sourcer.HOST_RULES = {}


class Resp:
    def __init__(self, data=None, status=200, headers=None):
        self.data, self.status_code, self.headers = data or {}, status, headers or {}

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise sourcer.requests.HTTPError(str(self.status_code))


def job(i, cfg, **kw):
    return {"id": str(i), "company": cfg["name"], "title": f"Role {i}", "location": "Austin, TX",
            "function": "", "url": f"https://x.example/{i}", "source": cfg["ats"], "fortune500": 0,
            "posted": "", **kw}


CO = {"co": {"name": "Co", "ats": "fakep", "slug": "co"}}


def run(path, rows):
    """sync() with the fake fetcher returning rows (a list, an exception, or a Fetched)."""
    def fetch(cfg):
        if isinstance(rows, Exception):
            raise rows
        return rows
    with mock.patch.dict(sourcer.FETCHERS, {"fakep": fetch}):
        return sourcer.sync(companies=CO, path=path)


def db(name):
    return os.path.join(TMP, name + ".db")


class HttpTest(unittest.TestCase):
    def setUp(self):
        sourcer._hosts.clear()

    def test_backoff_grows_exponentially_on_5xx(self):
        with mock.patch.object(sourcer.time, "sleep") as sleep, \
                mock.patch.object(sourcer.requests, "request",
                                  side_effect=[Resp(status=503), Resp(status=502), Resp(status=500), Resp({"ok": 1})]):
            self.assertEqual(sourcer._request("GET", "https://a.example/x"), {"ok": 1})
        waits = [c.args[0] for c in sleep.call_args_list if c.args[0] >= 1]
        self.assertEqual(len(waits), 3)
        self.assertTrue(2 <= waits[0] <= 2.5 and 4 <= waits[1] <= 5 and 8 <= waits[2] <= 10, waits)

    def test_retry_after_http_date_and_give_up_when_too_long(self):
        later = (datetime.now(timezone.utc) + timedelta(seconds=40)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        self.assertTrue(35 <= sourcer._retry_after(Resp(headers={"Retry-After": later})) <= 40)
        self.assertIsNone(sourcer._retry_after(Resp(headers={"Retry-After": "soon"})))
        huge = Resp(status=429, headers={"Retry-After": "3600"})
        with mock.patch.object(sourcer.time, "sleep") as sleep, \
                mock.patch.object(sourcer.requests, "request", return_value=huge) as req:
            with self.assertRaises(sourcer.requests.HTTPError):
                sourcer._request("GET", "https://b.example/x")
        self.assertEqual(req.call_count, 1)
        sleep.assert_not_called()

    def test_network_errors_are_retried_then_raised(self):
        err = sourcer.requests.ConnectionError("reset")
        with mock.patch.object(sourcer.time, "sleep"), \
                mock.patch.object(sourcer.requests, "request", side_effect=[err, Resp({"ok": 3})]):
            self.assertEqual(sourcer._request("GET", "https://c.example/x"), {"ok": 3})
        with mock.patch.object(sourcer.time, "sleep"), \
                mock.patch.object(sourcer.requests, "request", side_effect=err) as req:
            with self.assertRaises(sourcer.requests.ConnectionError):
                sourcer._request("GET", "https://c.example/x")
        self.assertEqual(req.call_count, sourcer.HTTP_RETRIES + 1)

    def test_4xx_and_challenges_are_not_retried(self):
        challenge = Resp(status=403, headers={"cf-mitigated": "challenge"})
        for resp in (Resp(status=404), challenge):
            with mock.patch.object(sourcer.time, "sleep"), \
                    mock.patch.object(sourcer.requests, "request", return_value=resp) as req:
                with self.assertRaises(sourcer.requests.HTTPError):
                    sourcer._request("GET", "https://d.example/x")
            self.assertEqual(req.call_count, 1)

    def test_per_host_pacing_and_shared_cool_down(self):
        clock = [100.0]
        with mock.patch.object(sourcer.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(sourcer.time, "sleep") as sleep, \
                mock.patch.dict(sourcer.HOST_RULES, {"slow.example": {"interval": 5.0}}):
            sourcer._pace("slow.example")
            sourcer._pace("slow.example")      # 5 s after the first
            sourcer._pace("other.example")     # other hosts are not held up
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [5.0])
            sourcer._cool_down("slow.example", 60)  # a 429 holds every thread on that host
            sleep.reset_mock()
            sourcer._pace("slow.example")
            self.assertEqual(sleep.call_args.args[0], 60)

    def test_eightfold_hosts_are_paced_hard(self):
        out = subprocess.run([sys.executable, "-c", "import json; from app import sourcer; "
                              "print(json.dumps(sourcer.HOST_RULES))"], capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.abspath(__file__)))
        rules = json.loads(out.stdout)  # the module's real defaults (this file blanks them)
        for host in ("apply.careers.microsoft.com", "explore.jobs.netflix.net"):
            self.assertGreaterEqual(rules[host]["interval"], 5)
            self.assertEqual(rules[host]["concurrency"], 1)


class CapsAndPartialTest(unittest.TestCase):
    def test_caps_per_source(self):
        self.assertGreaterEqual(sourcer.cap_for({"ats": "amazon"}), 5000)
        self.assertGreaterEqual(sourcer.cap_for({"ats": "apple"}), 3000)
        self.assertGreaterEqual(sourcer.cap_for({"ats": "microsoft"}), 1000)
        self.assertEqual(sourcer.cap_for({"ats": "workday", "max": 50}), 50)
        with mock.patch.object(sourcer, "MAX_JOBS_PER_COMPANY", 7):
            self.assertEqual(sourcer.cap_for({"ats": "amazon"}), 7)
        self.assertEqual(sourcer.company_cap("Amazon"), sourcer.cap_for(sourcer.COMPANIES["amazon"]))

    def test_paging_error_after_first_page_returns_partial_rows(self):
        def page(offset):
            if offset >= 20:
                raise sourcer.requests.HTTPError("429")
            return [{"n": offset + i} for i in range(10)], 100
        rows = sourcer._paged(page, 10, {"ats": "amazon"})
        self.assertEqual(len(rows), 20)
        self.assertIn("offset 20", rows.partial)
        with self.assertRaises(sourcer.requests.HTTPError):
            sourcer._paged(lambda off: (_ for _ in ()).throw(sourcer.requests.HTTPError("429")), 10, {"ats": "amazon"})

    def test_big_tech_partial_fetch_is_carried_to_fetch_company(self):
        calls = []

        def req(method, url, params=None, **kw):
            calls.append(params["offset"])
            if params["offset"] >= 100:
                return Resp(status=429)
            return Resp({"hits": 300, "jobs": [{"id_icims": f"{params['offset']}-{i}", "title": "SDE",
                                                "normalized_location": "Seattle, WA, USA", "country_code": "USA",
                                                "job_path": f"/en/jobs/{params['offset']}-{i}"} for i in range(100)]})
        with mock.patch.object(sourcer.time, "sleep"), mock.patch.object(sourcer.requests, "request", side_effect=req):
            out = sourcer.fetch_company("amazon", sourcer.COMPANIES["amazon"])
        self.assertEqual(len(out), 100)
        self.assertTrue(out.partial)

    def test_partial_fetch_upserts_without_pruning(self):
        path = db("partial")
        run(path, [job(i, CO["co"]) for i in range(5)])
        part = sourcer.Fetched([job(i, CO["co"]) for i in range(2)] + [job(9, CO["co"])])
        part.partial = "stopped at offset 2: 429"
        run(path, part)
        ids = sorted(j["id"] for j in sourcer.search_jobs(path=path))
        self.assertEqual(ids, ["0", "1", "2", "3", "4", "9"])
        stats = sourcer.last_run_stats(path)["companies"]["co"]
        self.assertEqual((stats["status"], stats["added"], stats["removed"]), ("partial", 1, 0))


class RailsInSyncTest(unittest.TestCase):
    def test_failed_board_keeps_rows_and_last_seen_and_records_error(self):
        path = db("failed")
        run(path, [job(i, CO["co"]) for i in range(3)])
        seen = {j["id"]: j for j in sourcer.search_jobs(path=path)}
        run(path, RuntimeError("HTTP 429 Too Many Requests"))
        self.assertEqual(sourcer.counts(path)["total"], 3)
        stats = sourcer.last_run_stats(path)["companies"]["co"]
        self.assertEqual(stats["status"], "failed")
        self.assertIn("429", stats["error"])
        conn = sourcer._connect(path)
        self.assertEqual(conn.execute("SELECT COUNT(DISTINCT last_seen) FROM jobs").fetchone()[0], 1)
        conn.close()
        self.assertEqual({j["id"]: j["first_seen"] for j in sourcer.search_jobs(path=path)},
                         {k: v["first_seen"] for k, v in seen.items()})

    def test_big_board_returning_nothing_keeps_old_rows(self):
        path = db("suspect")
        with mock.patch.object(sourcer, "SHRINK_MIN_PREV", 10):
            run(path, [job(i, CO["co"]) for i in range(12)])
            run(path, [])
            self.assertEqual(sourcer.counts(path)["total"], 12)
            self.assertEqual(sourcer.last_run_stats(path)["companies"]["co"]["status"], "suspect")
            run(path, [job(1, CO["co"])])          # 1 of 12: still under SHRINK_FLOOR
            self.assertEqual(sourcer.counts(path)["total"], 12)
            # Once the old rows are older than STALE_DAYS the drop is believed.
            conn = sourcer._connect(path)
            conn.execute("UPDATE jobs SET last_seen = '2026-01-01T00:00:00+00:00'")
            conn.commit()
            conn.close()
            run(path, [])
            self.assertEqual(sourcer.counts(path)["total"], 0)

    def test_small_board_may_shrink(self):
        path = db("small")
        run(path, [job(i, CO["co"]) for i in range(5)])
        run(path, [])
        self.assertEqual(sourcer.counts(path)["total"], 0)


class FirstSeenTest(unittest.TestCase):
    def test_returning_posting_keeps_first_seen_and_description(self):
        path = db("tomb")
        run(path, [job(i, CO["co"]) for i in range(3)])
        conn = sourcer._connect(path)
        conn.execute("UPDATE jobs SET first_seen = '2026-11-01T00:00:00+00:00'")
        conn.execute("UPDATE jobs SET description = '<p>fetched once</p>', visa = 'no' WHERE id = '2'")
        conn.commit()
        conn.close()
        run(path, [job(i, CO["co"]) for i in range(2)])      # 2 left the board for a night
        self.assertEqual(sourcer.last_run_stats(path)["removed"], 1)
        run(path, [job(i, CO["co"]) for i in range(3)] + [job(7, CO["co"])])  # 2 is back, 7 is new
        jobs = {j["id"]: j for j in sourcer.search_jobs(path=path)}
        self.assertEqual(jobs["2"]["first_seen"], "2026-11-01T00:00:00+00:00")
        self.assertTrue(jobs["2"]["has_desc"])
        self.assertEqual(jobs["2"]["visa"], "no")
        self.assertNotEqual(jobs["7"]["first_seen"], "2026-11-01T00:00:00+00:00")
        stats = sourcer.last_run_stats(path)
        self.assertEqual((stats["added"], stats["removed"]), (1, 0))   # the returning one is not "new"
        conn = sourcer._connect(path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM removed").fetchone()[0], 0)
        conn.close()

    def test_old_tombstones_are_pruned(self):
        path = db("prune")
        run(path, [job(i, CO["co"]) for i in range(2)])
        run(path, [job(0, CO["co"])])
        conn = sourcer._connect(path)
        conn.execute("UPDATE removed SET removed_at = '2020-01-01T00:00:00+00:00'")
        conn.commit()
        conn.close()
        run(path, [job(0, CO["co"])])
        conn = sourcer._connect(path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM removed").fetchone()[0], 0)
        conn.close()


class WorkdayDetailProgressTest(unittest.TestCase):
    def test_fetched_descriptions_are_not_fetched_again(self):
        path = db("wd-progress")
        cfg = {"name": "WdCo", "ats": "workday", "slug": "wdco", "wd": 5, "site": "Ext"}
        rows = lambda c: [{"id": f"wd-wdco-R{i}", "company": "WdCo", "title": f"Job {i}", "location": "Austin, TX",
                           "url": f"https://wdco.wd5.myworkdayjobs.com/en-US/Ext/job/Austin/Job_{i}",
                           "source": "workday", "fortune500": 0, "posted": ""} for i in range(3)]
        detail = Resp({"jobPostingInfo": {"jobDescription": "<p>Hello</p>"}})
        with mock.patch.dict(sourcer.FETCHERS, {"workday": rows}):
            sourcer.sync(companies={"wdco": cfg}, path=path, details=0)
            with mock.patch.object(sourcer.requests, "request", return_value=detail) as req:
                sourcer.sync(companies={"wdco": cfg}, path=path, details=2)
                self.assertEqual(req.call_count, 2)
                sourcer.sync(companies={"wdco": cfg}, path=path, details=10)   # a list sync keeps them
                self.assertEqual(req.call_count, 3)                              # only the third is new
        self.assertEqual(sourcer.counts(path)["with_description"], 3)


def stats(total, by_source=None, **kw):
    return {"started": "2026-12-13T17:00:00+00:00", "total": total, "companies": 3, "by_source": by_source or {},
            "by_company": {}, "sources": {}, "added": 0, "removed": 0, "failed": {}, "workday_details": {}, **kw}


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"JOBFINDER_STATE_DIR": str(self.dir / "state"),
                                                "NIGHTLY_LOGS": str(self.dir / "logs"), "NIGHTLY_NOTIFY": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_rails_refuse_a_big_total_drop(self):
        self.assertEqual(pipeline.problems(stats(8000), stats(10000)), [])
        found = pipeline.problems(stats(7000), stats(10000))
        self.assertEqual(len(found), 1)
        self.assertIn("30%", found[0])
        self.assertTrue(pipeline.problems(stats(500), None))          # under NIGHTLY_MIN_JOBS
        self.assertEqual(pipeline.problems(stats(5000), None), [])    # first run: no baseline

    def test_check_and_finish_keep_the_last_good_run_as_baseline(self):
        sd = self.dir / "state"
        pipeline._write(sd / "last_run.json", stats(10000))
        pipeline._write(sd / "run_current.json", stats(6000))
        self.assertEqual(pipeline.main(["check"]), 2)
        with mock.patch.object(pipeline, "notify") as note:
            pipeline.main(["finish", "--result", "refused", "--step", "check", "--code", "3"])
        note.assert_called_once()
        self.assertIn("total fell 40%", note.call_args.args[1])
        self.assertEqual(json.loads((sd / "last_run.json").read_text())["total"], 10000)  # baseline unchanged
        summary = (self.dir / "logs" / "last-run-summary.txt").read_text()
        self.assertIn("REFUSED", summary)
        self.assertIn("-4000 vs last good run", summary)

        pipeline._write(sd / "run_current.json", stats(9500))
        self.assertEqual(pipeline.main(["check"]), 0)
        with mock.patch.object(pipeline, "notify") as note:
            pipeline.main(["finish", "--result", "ok", "--deployed"])
        note.assert_not_called()
        self.assertEqual(json.loads((sd / "last_run.json").read_text())["total"], 9500)
        self.assertIn("OK (deployed)", (self.dir / "logs" / "last-run-summary.txt").read_text())
        self.assertEqual(len((self.dir / "logs" / "run-summaries.log").read_text().split("jobfinder nightly")), 3)

    def test_force_deploy_overrides_the_rails(self):
        pipeline._write(self.dir / "state" / "last_run.json", stats(10000))
        pipeline._write(self.dir / "state" / "run_current.json", stats(100))
        with mock.patch.dict(os.environ, {"NIGHTLY_FORCE_DEPLOY": "1"}):
            self.assertEqual(pipeline.main(["check"]), 0)

    def test_failure_before_stats_still_summarises_and_notifies(self):
        pipeline.main(["start"])
        with mock.patch.object(pipeline, "notify") as note:
            pipeline.main(["finish", "--result", "failed", "--step", "sync", "--code", "1"])
        self.assertIn("FAILED at sync", note.call_args.args[1] + (self.dir / "logs" / "last-run-summary.txt").read_text())

    def test_stats_and_public_status_from_a_real_sync(self):
        path = db("status")
        co2 = {"co": CO["co"], "bad": {"name": "BadCo", "ats": "fakebad", "slug": "bad"}}

        def bad(cfg):
            raise RuntimeError(f"429 at {path}")
        with mock.patch.dict(sourcer.FETCHERS, {"fakep": lambda c: [job(i, c) for i in range(4)], "fakebad": bad}):
            sourcer.sync(companies=co2, path=path)
        cur = pipeline.collect(path)
        self.assertEqual((cur["total"], cur["added"]), (4, 4))
        self.assertEqual(cur["failed"]["bad"]["status"], "failed")
        pipeline._write(self.dir / "state" / "run_current.json", cur)
        out = self.dir / "dist"
        self.assertEqual(pipeline.main(["status", "--out", str(out)]), 0)
        raw = (out / "status.json").read_text()
        status = json.loads(raw)
        self.assertEqual(status["total_jobs"], 4)
        self.assertEqual(status["sources"]["fakep"]["status"], "ok")
        self.assertEqual(status["sources_failed"], ["fakebad"])
        self.assertEqual(status["failed_companies"], ["BadCo"])
        self.assertNotIn(TMP, raw)                  # no local paths (the error text had one)
        self.assertNotIn(str(Path.home()), raw)

    def test_notify_uses_osascript_and_escapes(self):
        with mock.patch.dict(os.environ, {"NIGHTLY_NOTIFY": "1"}), \
                mock.patch.object(pipeline.sys, "platform", "darwin"), \
                mock.patch.object(pipeline.subprocess, "run") as run_:
            pipeline.notify("t", 'say "hi"')
        args = run_.call_args.args[0]
        self.assertEqual(args[:2], ["osascript", "-e"])
        self.assertIn('say \\"hi\\"', args[2])


class LockTest(unittest.TestCase):
    def setUp(self):
        self.lock = Path(tempfile.mkdtemp()) / ".nightly.lock"

    def test_second_live_run_is_refused(self):
        with mock.patch.object(pipeline, "_is_nightly", return_value=True):
            self.assertTrue(pipeline.acquire(self.lock, os.getpid())[0])
            ok, why = pipeline.acquire(self.lock, 12345)
        self.assertFalse(ok)
        self.assertIn(str(os.getpid()), why)

    def test_lock_of_a_dead_process_is_taken_over(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        pipeline.acquire(self.lock, dead.pid)
        ok, _ = pipeline.acquire(self.lock, os.getpid())
        self.assertTrue(ok)
        self.assertEqual(json.loads((self.lock / "owner.json").read_text())["pid"], os.getpid())

    def test_lock_held_too_long_is_taken_over_and_owner_stopped(self):
        with mock.patch.object(pipeline, "_is_nightly", return_value=True):
            pipeline.acquire(self.lock, 4242, now=time.time() - 6 * 3600)
            with mock.patch.object(pipeline, "_alive", return_value=True), \
                    mock.patch.object(pipeline, "_stop") as stop:
                ok, _ = pipeline.acquire(self.lock, os.getpid(), max_age=4 * 3600)
        self.assertTrue(ok)
        stop.assert_called_once_with(4242)

    def test_legacy_empty_lock_dir(self):
        self.lock.mkdir()
        old = time.time() - 10 * 3600
        os.utime(self.lock, (old, old))
        self.assertTrue(pipeline.acquire(self.lock, os.getpid())[0])

    def test_release_only_removes_our_own_lock(self):
        pipeline.acquire(self.lock, os.getpid())
        pipeline.release(self.lock, 99999)
        self.assertTrue(self.lock.exists())
        pipeline.release(self.lock, os.getpid())
        self.assertFalse(self.lock.exists())


class DueTest(unittest.TestCase):
    def at(self, s):
        return datetime.fromisoformat(s)

    def test_slot_rules(self):
        st = lambda t: {"last_attempt": t}  # noqa: E731
        self.assertTrue(pipeline.is_due(self.at("2026-12-14T22:30:05+05:30"), {}, "22:30"))
        # Ran at 22:30 tonight: the 23:00 and later starts are no-ops.
        self.assertFalse(pipeline.is_due(self.at("2026-12-14T23:00:00+05:30"), st("2026-12-14T22:30:01+05:30"), "22:30"))
        self.assertFalse(pipeline.is_due(self.at("2026-12-15T09:00:00+05:30"), st("2026-12-14T22:30:01+05:30"), "22:30"))
        # Asleep / off at 22:30 yesterday: the first start this morning catches up, once.
        self.assertTrue(pipeline.is_due(self.at("2026-12-15T09:00:00+05:30"), st("2026-12-13T22:31:00+05:30"), "22:30"))
        self.assertFalse(pipeline.is_due(self.at("2026-12-15T09:30:00+05:30"), st("2026-12-15T09:00:00+05:30"), "22:30"))
        # ... and tonight's slot still runs.
        self.assertTrue(pipeline.is_due(self.at("2026-12-15T22:30:00+05:30"), st("2026-12-15T09:00:00+05:30"), "22:30"))

    def test_scheduled_start_exits_quietly_when_not_due(self):
        root = Path(__file__).resolve().parent
        state = Path(tempfile.mkdtemp())
        pipeline_env = {**os.environ, "JOBFINDER_STATE_DIR": str(state)}
        (state / "nightly_state.json").write_text(json.dumps(
            {"last_attempt": datetime.now().astimezone().isoformat(timespec="seconds")}))
        r = subprocess.run([sys.executable, str(root / "scripts" / "pipeline.py"), "due"], env=pipeline_env,
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""))


if __name__ == "__main__":
    unittest.main()
