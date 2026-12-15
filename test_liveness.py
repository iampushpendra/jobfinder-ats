"""app/liveness.py: closed postings are removed, unconfirmed ones expire, nothing touches the network."""
import os
import tempfile
import unittest
from unittest import mock

from app import liveness, sourcer

NOW = "2026-12-15T17:00:00+00:00"
OLD = "2026-12-11T17:00:00+00:00"     # 4 days before NOW: past STALE_DAYS (3)
RECENT = "2026-12-14T17:00:00+00:00"  # yesterday


class FakeResp:
    def __init__(self, status, url):
        self.status_code, self.url = status, url

    def close(self):
        pass


class LivenessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.conn = sourcer._connect(os.path.join(self.tmp, "jobs.db"))

    def tearDown(self):
        self.conn.close()

    def add(self, id, source, url, last_seen=NOW):
        cols = ("id", "company", "title", "location", "url", "source", "fortune500", "first_seen", "last_seen")
        self.conn.execute(f"INSERT INTO jobs ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          (id, "Co", "Engineer", "New York, NY", url, source, 1, "2026-12-01T00:00:00+00:00", last_seen))

    def ids(self):
        return {r[0] for r in self.conn.execute("SELECT id FROM jobs")}

    def test_classify(self):
        self.assertEqual(liveness.classify("lever", 404, "x"), "gone")
        self.assertEqual(liveness.classify("ashby", 410, "x"), "gone")
        self.assertEqual(liveness.classify("greenhouse", 200, "https://job-boards.greenhouse.io/co?error=true"), "gone")
        self.assertEqual(liveness.classify("greenhouse", 200, "https://job-boards.greenhouse.io/co/jobs/1"), "live")
        self.assertEqual(liveness.classify("lever", 503, "x"), "unknown")
        self.assertEqual(liveness.classify("apple", 403, "x"), "unknown")

    def test_gone_postings_are_removed_and_tombstoned(self):
        self.add("gh-live", "greenhouse", "https://gh.example/co/jobs/1")
        self.add("gh-gone", "greenhouse", "https://gh.example/co/jobs/2")
        self.add("lv-gone", "lever", "https://lv.example/co/abc")
        self.add("msft", "microsoft", "https://ms.example/jobs/9")    # not checkable: left alone
        answers = {"https://gh.example/co/jobs/1": FakeResp(200, "https://gh.example/co/jobs/1"),
                   "https://gh.example/co/jobs/2": FakeResp(200, "https://gh.example/co?error=true"),
                   "https://lv.example/co/abc": FakeResp(404, "https://lv.example/co/abc")}
        with mock.patch.object(sourcer, "_send", side_effect=lambda m, url, **kw: answers[url]), \
                mock.patch.object(sourcer, "_challenged", return_value=False):
            stats = liveness.run_checks(self.conn, {}, NOW, limit=10, workers=2)
        self.assertEqual(stats["gone"], 2)
        self.assertEqual(stats["removed"], 2)
        self.assertEqual(self.ids(), {"gh-live", "msft"})
        tomb = {r[0] for r in self.conn.execute("SELECT id FROM removed")}
        self.assertEqual(tomb, {"gh-gone", "lv-gone"})

    def test_unconfirmed_postings_are_checked_first(self):
        self.add("fresh", "lever", "https://lv.example/co/fresh", NOW)
        self.add("stale", "lever", "https://lv.example/co/stale", RECENT)
        order = [j["id"] for j in liveness.candidates(self.conn, NOW, 10)]
        self.assertEqual(order[0], "stale")

    def test_a_challenge_stops_the_host(self):
        for i in range(6):
            self.add(f"j{i}", "lever", f"https://lv.example/co/{i}", RECENT)
        calls = []

        def send(method, url, **kw):
            calls.append(url)
            return FakeResp(403, url)
        with mock.patch.object(sourcer, "_send", side_effect=send), \
                mock.patch.object(sourcer, "_challenged", return_value=True):
            stats = liveness.run_checks(self.conn, {}, NOW, limit=10, workers=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(stats.get("skipped"), 5)
        self.assertEqual(len(self.ids()), 6)                      # a challenge removes nothing

    def test_expire_unconfirmed_unless_link_check_says_live(self):
        for i in range(10):
            self.add(f"ok{i}", "greenhouse", f"https://gh.example/{i}", NOW)
        self.add("stale", "amazon", "https://amazon.example/1", OLD)
        self.add("stale-but-live", "lever", "https://lv.example/1", OLD)
        self.add("yesterday", "amazon", "https://amazon.example/2", RECENT)
        self.conn.execute(liveness.SCHEMA)
        self.conn.execute("INSERT INTO link_checks VALUES ('stale-but-live', ?, 'live')", (NOW,))
        self.assertEqual(liveness.expire(self.conn, NOW), 1)
        self.assertNotIn("stale", self.ids())
        self.assertIn("stale-but-live", self.ids())
        self.assertIn("yesterday", self.ids())

    def test_expire_refuses_to_wipe_most_of_the_board(self):
        for i in range(4):
            self.add(f"old{i}", "amazon", f"https://amazon.example/{i}", OLD)
        self.add("new", "amazon", "https://amazon.example/new", NOW)
        self.assertIsNone(liveness.expire(self.conn, NOW))
        self.assertEqual(len(self.ids()), 5)

    def test_amazon_uses_the_job_json_redirect(self):
        self.add("a-live", "amazon", "https://www.amazon.jobs/en/jobs/111/some-title", RECENT)
        self.add("a-gone", "amazon", "https://www.amazon.jobs/en/jobs/222/other-title", RECENT)
        asked = []

        def send(method, url, **kw):
            asked.append((url, kw.get("allow_redirects")))
            return FakeResp(302 if "/111.json" in url else 404, url)
        with mock.patch.object(sourcer, "_send", side_effect=send):
            liveness.run_checks(self.conn, {}, NOW, limit=5, workers=1)
        self.assertEqual(self.ids(), {"a-live"})
        self.assertIn(("https://www.amazon.jobs/en/jobs/111.json", False), asked)

    def test_workday_gone_via_detail_endpoint(self):
        self.add("wd", "workday", "https://co.wd5.myworkdayjobs.com/en-US/Ext/job/X_JR1", RECENT)
        cfg = {"x": {"name": "Co", "ats": "workday"}}
        with mock.patch.object(sourcer, "_workday_detail", return_value=(None, "gone")):
            stats = liveness.run_checks(self.conn, cfg, NOW, limit=5, workers=1)
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(self.ids(), set())


if __name__ == "__main__":
    unittest.main()
