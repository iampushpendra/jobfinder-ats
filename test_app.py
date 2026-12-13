"""Smoke tests — no network. Run with `python3 -m pytest -q test_app.py`."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ["JOBS_DB"] = os.path.join(TMP, "test_jobs.db")
os.environ.pop("SITE_URL", None)
os.environ.pop("CF_PAGES_PROJECT", None)
os.environ["BLOG_DIR"] = os.path.join(TMP, "blog")  # keep committed posts out of the tests
os.environ.pop("OPENROUTER_API_KEY", None)

from app import blog, create_app, jobdata, sourcer  # noqa: E402  (env must be set first)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
import daily_blog  # noqa: E402

sourcer.PAGE_DELAY = 0
sourcer.HOST_RULES = {}   # no per-host pacing or long backoff in tests
os.environ["WORKDAY_DESC_PER_NIGHT"] = "0"  # never call Workday's detail endpoint from a test sync

FAKE_COMPANIES = {"fakeco": {"name": "FakeCo", "ats": "fake", "slug": "fakeco", "fortune500": True}}


def fake_posts(cfg):
    return [
        {"id": "101", "company": cfg["name"], "title": "Staff Engineer", "location": "Remote",
         "function": "Engineering", "url": "https://boards.example/101",
         "source": "fake", "fortune500": int(cfg.get("fortune500", False)), "posted": ""},
        {"id": "102", "company": cfg["name"], "title": "Product Designer", "location": "New York, NY",
         "function": "Design", "url": "https://boards.example/102",
         "source": "fake", "fortune500": int(cfg.get("fortune500", False)), "posted": ""},
    ]


def setUpModule():
    sourcer.FETCHERS["fake"] = fake_posts
    sourcer.sync(companies=FAKE_COMPANIES)


def alias_rows(cfg):
    return [
        dict(fake_posts(cfg)[0], id="201", title="Senior PM", function="Product Management", location="San Francisco, CA"),
        dict(fake_posts(cfg)[0], id="202", title="Group Product Manager", function="", location="Palo Alto, California"),
        dict(fake_posts(cfg)[0], id="203", title="Staff Engineer", function="Engineering", location="Austin, TX"),
        dict(fake_posts(cfg)[0], id="204", title="Product Manager", function="", location="Bengaluru, India"),
    ]


def alias_db():
    """A store with PM jobs in the Bay Area, an engineer in Austin and an India job (dropped at sync)."""
    path = os.path.join(TMP, "aliases.db")
    with mock.patch.dict(sourcer.FETCHERS, {"fake": alias_rows}):
        sourcer.sync(companies=FAKE_COMPANIES, path=path)
    return path


class SourcerTest(unittest.TestCase):
    def test_counts(self):
        c = sourcer.counts()
        self.assertEqual(c["total"], 2)
        self.assertEqual(c["companies"], 1)
        self.assertEqual(c["fortune500_jobs"], 2)
        self.assertEqual(c["fortune500_companies"], 1)
        self.assertEqual(c["by_source"], {"fake": 2})
        self.assertTrue(c["last_sync"])

    def test_search_filters(self):
        self.assertEqual([j["id"] for j in sourcer.search_jobs("engineer")], ["101"])
        self.assertEqual([j["id"] for j in sourcer.search_jobs("", "new york")], ["102"])
        self.assertEqual([j["id"] for j in sourcer.search_jobs(geo_tag="ny")], ["102"])
        self.assertEqual([j["id"] for j in sourcer.search_jobs(geo_tag="remote")], ["101"])
        self.assertEqual(sourcer.search_jobs("", "mars"), [])
        self.assertEqual([j["id"] for j in sourcer.search_jobs(ids=["102"])], ["102"])

    def test_sync_prunes_jobs_gone_from_board(self):
        other = os.path.join(TMP, "other.db")
        sourcer.sync(companies=FAKE_COMPANIES, path=other)
        self.assertEqual(sourcer.counts(other)["total"], 2)

        with mock.patch.dict(sourcer.FETCHERS, {"fake": lambda cfg: fake_posts(cfg)[:1]}):
            sourcer.sync(companies=FAKE_COMPANIES, path=other)
        self.assertEqual(sourcer.counts(other)["total"], 1)

    def test_failed_board_keeps_old_rows(self):
        other = os.path.join(TMP, "failed.db")
        sourcer.sync(companies=FAKE_COMPANIES, path=other)

        def boom(cfg):
            raise RuntimeError("board down")
        with mock.patch.dict(sourcer.FETCHERS, {"fake": boom}):
            sourcer.sync(companies=FAKE_COMPANIES, path=other)
        self.assertEqual(sourcer.counts(other)["total"], 2)

    def test_full_sync_drops_boards_removed_from_config(self):
        other = os.path.join(TMP, "removed.db")
        two = dict(FAKE_COMPANIES, gone={"name": "GoneCo", "ats": "fake2", "slug": "gone"})
        fake2 = lambda cfg: [dict(j, id="g" + j["id"], source="fake2") for j in fake_posts(cfg)]
        with mock.patch.dict(sourcer.FETCHERS, {"fake2": fake2}):
            sourcer.sync(companies=two, path=other)
            self.assertEqual(sourcer.counts(other)["total"], 4)
            with mock.patch.object(sourcer, "COMPANIES", FAKE_COMPANIES):
                sourcer.sync(path=other)
        self.assertEqual(sourcer.counts(other)["by_source"], {"fake": 2})

    def test_sync_keeps_only_us_jobs_and_records_why(self):
        other = os.path.join(TMP, "us-only.db")
        rows = lambda cfg: [dict(fake_posts(cfg)[0], id=str(i), location=loc) for i, loc in enumerate(
            ["Seattle, WA", "London, UK", "Toronto, ON", "Remote", "Bengaluru, India; Austin, TX", "Dublin"])]
        report = os.path.join(TMP, "report.jsonl")
        with mock.patch.dict(sourcer.FETCHERS, {"fake": rows}):
            sourcer.sync(companies=FAKE_COMPANIES, path=other, report_path=report)
        jobs = {j["id"]: j for j in sourcer.search_jobs(path=other)}
        self.assertEqual(sorted(jobs), ["0", "3", "4"])
        self.assertEqual(jobs["0"]["country_source"], "text")
        self.assertEqual(jobs["3"]["country_source"], "remote-us-employer")
        self.assertEqual(jobs["4"]["country_source"], "text")           # any US location keeps the job
        lines = [json.loads(line) for line in open(report)]
        self.assertEqual(len(lines), 6)
        self.assertEqual({l["id"]: l["kept"] for l in lines}["1"], False)

    def test_foreign_employer_remote_is_dropped(self):
        other = os.path.join(TMP, "foreign-remote.db")
        foreign = {"fakeco": dict(FAKE_COMPANIES["fakeco"], hq="SE")}
        with mock.patch.dict(sourcer.FETCHERS, {"fake": lambda cfg: fake_posts(cfg)[:1]}):  # "Remote"
            sourcer.sync(companies=foreign, path=other)
        self.assertEqual(sourcer.counts(other)["total"], 0)

    def test_migration_drops_legacy_non_us_rows_and_external_sources(self):
        other = os.path.join(TMP, "legacy.db")
        sourcer.sync(companies=FAKE_COMPANIES, path=other)
        conn = sourcer._connect(other)
        for i, (src, loc) in enumerate([("linkedin", "Pune"), ("naukri", "Mumbai"), ("fake", "London, UK"),
                                         ("fake", "Denver, CO")]):
            conn.execute("INSERT INTO jobs (id, company, title, location, function, url, source, first_seen, last_seen) "
                         "VALUES (?, 'FakeCo', 'T', ?, '', 'https://x.example', ?, '2026-12-01', '2026-12-01')",
                         (f"old-{i}", loc, src))
        conn.commit()
        sourcer._migrate(conn)
        left = sorted(r[0] for r in conn.execute("SELECT id FROM jobs WHERE id LIKE 'old-%'"))
        conn.close()
        self.assertEqual(left, ["old-3"])

    def test_sync_skips_when_another_sync_holds_the_lock(self):
        other = os.path.join(TMP, "locked.db")
        with sourcer._sync_lock(other) as got:
            self.assertTrue(got)
            self.assertIsNone(sourcer.sync(companies=FAKE_COMPANIES, path=other))
        self.assertEqual(sourcer.sync(companies=FAKE_COMPANIES, path=other)["total"], 2)


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.headers = data, status, {}

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise sourcer.requests.HTTPError(str(self.status_code))


class FetcherTest(unittest.TestCase):
    """Each fetcher against canned API payloads (requests.request is mocked)."""

    def test_greenhouse_parses_and_caps(self):
        jobs = [{"id": i, "title": f"Role {i}", "location": {"name": "NYC"}, "departments": [{"name": "Eng"}],
                 "absolute_url": f"https://gh.example/{i}", "updated_at": "2026-12-01T10:00:00-05:00"}
                for i in range(10)]
        with mock.patch.object(sourcer.requests, "request", return_value=Resp({"jobs": jobs})) as req, \
                mock.patch.object(sourcer, "MAX_JOBS_PER_COMPANY", 3):
            out = sourcer.fetch_company("x", {"name": "X", "ats": "greenhouse", "slug": "x", "fortune500": True})
        self.assertEqual(req.call_args[0][1], "https://boards-api.greenhouse.io/v1/boards/x/jobs")
        self.assertEqual(req.call_args.kwargs["params"], {"content": "true", "pay_transparency": "true"})
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0]["posted"], "2026-12-01T15:00:00+00:00")
        self.assertEqual((out[0]["function"], out[0]["fortune500"], out[0]["source"]), ("Eng", 1, "greenhouse"))

    def test_greenhouse_uses_first_published_when_present(self):
        jobs = [{"id": 1, "title": "A", "location": {"name": "NYC"}, "absolute_url": "https://gh.example/1",
                 "updated_at": "2026-12-01T10:00:00Z", "first_published": "2026-10-01T10:00:00Z"},
                {"id": 2, "title": "B", "location": {"name": "NYC"}, "absolute_url": "https://gh.example/2",
                 "updated_at": "2026-12-01T10:00:00Z"}]
        with mock.patch.object(sourcer.requests, "request", return_value=Resp({"jobs": jobs})):
            out = {j["title"]: j for j in sourcer.fetch_company("x", {"name": "X", "ats": "greenhouse", "slug": "x"})}
        self.assertEqual((out["A"]["posted"], out["A"]["date_kind"]), ("2026-10-01T10:00:00+00:00", "posted"))
        self.assertEqual((out["B"]["posted"], out["B"]["date_kind"]), ("2026-12-01T10:00:00+00:00", "updated"))

    def test_greenhouse_description_pay_and_offices(self):
        jobs = [{"id": 1, "title": "Engineer", "location": {"name": "Hybrid"}, "absolute_url": "https://gh.example/1",
                 "updated_at": "2026-12-01T10:00:00Z", "offices": [{"name": "Austin", "location": "Austin, TX"}],
                 "content": "&lt;p&gt;Build things.&lt;/p&gt;&lt;script&gt;x()&lt;/script&gt;"
                            "&lt;p&gt;We will sponsor H-1B visas.&lt;/p&gt;",
                 "pay_input_ranges": [{"min_cents": 15000000, "max_cents": 20000000, "currency_type": "USD",
                                       "title": "Annual Salary"}]},
                {"id": 2, "title": "Engineer", "location": {"name": "Hybrid"}, "absolute_url": "https://gh.example/2",
                 "updated_at": "2026-12-01T10:00:00Z", "offices": [{"name": "Toronto", "location": "Toronto, ON"}]}]
        with mock.patch.object(sourcer.requests, "request", return_value=Resp({"jobs": jobs})):
            out = sourcer.fetch_company("x", {"name": "X", "ats": "greenhouse", "slug": "x"})
        job = out[0]
        self.assertEqual(len(out), 1)
        self.assertEqual(job["description"], "<p>Build things.</p><p>We will sponsor H-1B visas.</p>")
        self.assertEqual((job["salary_min"], job["salary_max"], job["salary_unit"], job["salary_source"]),
                         (150000, 200000, "YEAR", "structured"))
        self.assertEqual(job["visa"], "yes")
        self.assertIn(" austin ", job["geo"])

    def test_lever_and_ashby_structured_country(self):
        lever = [{"id": "a", "text": "PM", "hostedUrl": "https://jobs.lever.co/x/a", "createdAt": 1796904000000,
                  "country": "US", "workplaceType": "remote", "categories": {"location": "Remote", "team": "Product"},
                  "descriptionPlain": "", "description": "<p>Hi</p>",
                  "salaryRange": {"min": 100000, "max": 120000, "currency": "USD", "interval": "per-year-salary"}},
                 {"id": "b", "text": "PM", "hostedUrl": "https://jobs.lever.co/x/b", "createdAt": 1796904000000,
                  "country": "GB", "categories": {"location": "Remote"}}]
        with mock.patch.object(sourcer.requests, "request", return_value=Resp(lever)):
            out = sourcer.fetch_company("x", {"name": "X", "ats": "lever", "slug": "x"})
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["country_source"], out[0]["workplace"]), ("structured", "remote"))
        self.assertEqual((out[0]["salary_min"], out[0]["salary_unit"]), (100000, "YEAR"))
        ashby = {"jobs": [{"id": "z", "title": "Eng", "location": "Remote", "jobUrl": "https://jobs.ashbyhq.com/x/z",
                           "publishedAt": "2026-12-01T00:00:00Z", "isRemote": True, "workplaceType": "Remote",
                           "address": {"postalAddress": {"addressCountry": "United States"}},
                           "descriptionHtml": "<p>Role</p>",
                           "compensation": {"summaryComponents": [{"compensationType": "Salary", "interval": "1 YEAR",
                                                                   "currencyCode": "USD", "minValue": 90000,
                                                                   "maxValue": 110000}]}},
                          {"id": "y", "title": "Eng", "location": "Berlin", "jobUrl": "https://jobs.ashbyhq.com/x/y",
                           "publishedAt": "2026-12-01T00:00:00Z",
                           "address": {"postalAddress": {"addressCountry": "Germany"}}}]}
        with mock.patch.object(sourcer.requests, "request", return_value=Resp(ashby)):
            out = sourcer.fetch_company("x", {"name": "X", "ats": "ashby", "slug": "x"})
        self.assertEqual([j["title"] for j in out], ["Eng"])
        self.assertEqual((out[0]["salary_min"], out[0]["salary_max"]), (90000, 110000))
        self.assertEqual(out[0]["description"], "<p>Role</p>")

    def test_workday_pages_until_cap(self):
        def page(method, url, json=None, **kw):
            off = json["offset"]
            return Resp({"total": 45 if off == 0 else 0, "facets": [], "jobPostings": [
                {"title": f"Job {n}", "externalPath": f"/job/US-CA/Job_{n}", "locationsText": "US, CA",
                 "postedOn": "Posted 3 Days Ago", "bulletFields": [f"R{n}"]}
                for n in range(off, min(off + 20, 45))]})
        cfg = {"name": "NVIDIA", "ats": "workday", "slug": "nvidia", "wd": 5, "site": "Ext"}
        with mock.patch.object(sourcer.requests, "request", side_effect=page) as req:
            out = sourcer.fetch_company("nvidia", cfg)
        self.assertEqual(len(out), 45)
        self.assertEqual([c.kwargs["json"]["offset"] for c in req.call_args_list], [0, 20, 40])
        self.assertEqual(req.call_args[0][:2], ("POST", "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/Ext/jobs"))
        self.assertEqual(out[0]["geo"], " ca ")
        self.assertEqual(out[0]["id"], "wd-nvidia-R0")
        self.assertEqual(out[0]["url"], "https://nvidia.wd5.myworkdayjobs.com/en-US/Ext/job/US-CA/Job_0")
        self.assertTrue(out[0]["posted"])

        with mock.patch.object(sourcer.requests, "request", side_effect=page) as req, \
                mock.patch.object(sourcer, "MAX_JOBS_PER_COMPANY", 25):
            self.assertEqual(len(sourcer.fetch_company("nvidia", cfg)), 25)
        self.assertEqual(req.call_count, 2)

    def test_workday_filters_on_the_us_location_facet(self):
        facets = [{"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locationHierarchy1",
                   "values": [{"descriptor": "United States", "id": "us-id", "count": 2},
                              {"descriptor": "India", "id": "in-id", "count": 5}]}]}]

        def page(method, url, json=None, **kw):
            applied = json.get("appliedFacets") or {}
            postings = [{"title": "Job", "externalPath": "/job/Somewhere/Job_1", "locationsText": "2 Locations",
                         "postedOn": "Posted Today", "bulletFields": ["R1"]}] if applied else \
                [{"title": "Other", "externalPath": "/job/IN/Job_2", "locationsText": "Pune", "postedOn": "Posted Today",
                  "bulletFields": ["R2"]}]
            return Resp({"total": len(postings), "facets": facets, "jobPostings": postings})
        cfg = {"name": "WdCo", "ats": "workday", "slug": "wdco", "wd": 5, "site": "Ext"}
        with mock.patch.object(sourcer.requests, "request", side_effect=page) as req:
            out = sourcer.fetch_company("wdco", cfg)
        self.assertEqual([j["id"] for j in out], ["wd-wdco-R1"])
        self.assertEqual(out[0]["country_source"], "search-filter")
        self.assertIn({"locationHierarchy1": ["us-id"]}, [c.kwargs["json"].get("appliedFacets") for c in req.call_args_list])

    def test_workday_details_fill_descriptions_and_stop_on_a_challenge(self):
        path = os.path.join(TMP, "wd-details.db")
        cfg = {"name": "WdCo", "ats": "workday", "slug": "wdco", "wd": 5, "site": "Ext"}
        rows = lambda c: [{"id": f"wd-wdco-R{i}", "company": "WdCo", "title": f"Job {i}", "location": "Austin, TX",
                           "url": f"https://wdco.wd5.myworkdayjobs.com/en-US/Ext/job/Austin/Job_{i}",
                           "source": "workday", "fortune500": 0, "posted": f"2026-12-0{i + 1}T00:00:00+00:00"}
                          for i in range(3)]
        with mock.patch.dict(sourcer.FETCHERS, {"workday": rows}):
            sourcer.sync(companies={"wdco": cfg}, path=path, details=0)
        detail = Resp({"jobPostingInfo": {"jobDescription": "<p>Pay: $50 - $60 per hour. Visa sponsorship is not available.</p>"}})
        challenge = Resp({}, 429)
        challenge.headers = {"cf-mitigated": "challenge", "Content-Type": "text/html"}
        conn = sourcer._connect(path)
        with mock.patch.object(sourcer.requests, "request", side_effect=[detail, challenge, detail]) as req:
            got = sourcer.fetch_workday_details(conn, {"wdco": cfg}, limit=10, workers=1)
        conn.close()
        self.assertEqual(req.call_count, 2)                    # stopped at the challenge
        self.assertEqual(got["ok"], 1)
        jobs = {j["id"]: j for j in sourcer.search_jobs(path=path)}
        newest = jobs["wd-wdco-R2"]
        self.assertTrue(newest["has_desc"])
        self.assertEqual((newest["salary_min"], newest["salary_max"], newest["salary_unit"]), (50, 60, "HOUR"))
        self.assertEqual(newest["visa"], "no")
        self.assertIn("sponsorship", sourcer.description("wd-wdco-R2", path=path))
        self.assertFalse(jobs["wd-wdco-R0"]["has_desc"])

    def test_workday_posted_on(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        self.assertTrue(sourcer._workday_posted("Posted Today", now).startswith("2026-12-12"))
        self.assertTrue(sourcer._workday_posted("Posted Yesterday", now).startswith("2026-12-11"))
        self.assertTrue(sourcer._workday_posted("Posted 30+ Days Ago", now).startswith("2026-11-12"))
        self.assertIsNone(sourcer._workday_posted("", now))

    def test_big_tech_fetchers(self):
        payloads = {
            "amazon": {"hits": 1, "jobs": [{"id_icims": "123", "title": "SDE", "normalized_location": "Seattle, Washington, USA",
                                            "job_category": "Software Development", "job_path": "/en/jobs/123/sde",
                                            "posted_date": "December 11, 2026"}]},
            "apple": {"res": {"totalRecords": 1, "searchResults": [{"id": "200-1", "positionId": "200", "postingTitle": "iOS Engineer",
                                                                    "transformedPostingTitle": "ios-engineer", "team": {"teamName": "Software"},
                                                                    "locations": [{"name": "Cupertino", "countryName": "United States of America"}],
                                                                    "postDateInGMT": "2026-12-11T13:23:42.144Z"}]}},
            "microsoft": {"data": {"count": 1, "positions": [{"id": 77, "name": "PM", "standardizedLocations": ["Redmond, WA, US"],
                                                              "department": "Product", "positionUrl": "/careers/job/77", "postedTs": 1797005623}]}},
            "netflix": {"count": 1, "positions": [{"id": 9, "name": "Producer", "locations": ["Los Angeles,California"],
                                                   "department": "Content", "canonicalPositionUrl": "https://explore.jobs.netflix.net/careers/job/9",
                                                   "t_create": 1796947200}]},
        }
        expected = {
            "amazon": ("amzn-123", "https://www.amazon.jobs/en/jobs/123/sde", "Seattle, Washington, USA"),
            "apple": ("apple-200-1", "https://jobs.apple.com/en-us/details/200/ios-engineer", "Cupertino, United States of America"),
            "microsoft": ("msft-77", "https://apply.careers.microsoft.com/careers/job/77", "Redmond, WA, US"),
            "netflix": ("nflx-9", "https://explore.jobs.netflix.net/careers/job/9", "Los Angeles,California"),
        }
        payloads["amazon"]["jobs"][0].update(country_code="USA", description="<p>Build.</p>")
        for ats, payload in payloads.items():
            with mock.patch.object(sourcer.requests, "request", return_value=Resp(payload)) as req:
                out = sourcer.fetch_company(ats, sourcer.COMPANIES[ats])
            self.assertEqual(req.call_count, 1, ats)
            self.assertEqual(len(out), 1, ats)
            self.assertEqual((out[0]["id"], out[0]["url"], out[0]["location"]), expected[ats])
            self.assertEqual((out[0]["source"], out[0]["fortune500"]), (ats, 1))
            self.assertTrue(out[0]["posted"].startswith("2026-12-1"), ats)

    def test_request_retries_throttling_then_gives_up(self):
        with mock.patch.object(sourcer.time, "sleep"), \
                mock.patch.object(sourcer.requests, "request", side_effect=[Resp({}, 429), Resp({"ok": 1})]):
            self.assertEqual(sourcer._request("GET", "https://x.example"), {"ok": 1})
        throttled = Resp({}, 429)
        throttled.headers = {"Retry-After": "7"}
        with mock.patch.object(sourcer.time, "sleep") as sleep, \
                mock.patch.object(sourcer.requests, "request", side_effect=[throttled, Resp({"ok": 2})]):
            self.assertEqual(sourcer._request("GET", "https://x.example"), {"ok": 2})
        self.assertTrue(any(6.5 < c.args[0] <= 7 for c in sleep.call_args_list), sleep.call_args_list)
        with mock.patch.object(sourcer.time, "sleep"), \
                mock.patch.object(sourcer.requests, "request", return_value=Resp({}, 503)) as req:
            self.assertIsNone(sourcer.fetch_company("x", {"name": "X", "ats": "greenhouse", "slug": "x"}))
        self.assertEqual(req.call_count, sourcer.HTTP_RETRIES + 1)

    def test_every_configured_board_has_a_fetcher(self):
        for key, cfg in sourcer.COMPANIES.items():
            self.assertIn(cfg["ats"], sourcer.FETCHERS, key)
            if cfg["ats"] == "workday":
                self.assertTrue(cfg.get("wd") and cfg.get("site"), key)
        names = [c["name"] for c in sourcer.COMPANIES.values()]
        self.assertEqual(len(names), len(set(names)))


class DateLabelTest(unittest.TestCase):
    """What each source's date means, and the card label for it."""
    NOW = 1796904000  # 2026-12-10T12:00:00Z

    def kinds(self):
        path = os.path.join(TMP, "kinds.db")
        rows = lambda cfg: [dict(fake_posts(cfg)[0], posted="2026-12-07T12:00:00+00:00"),
                            dict(fake_posts(cfg)[1], id="pay", posted="2026-12-08T00:00:00+00:00",
                                 date_kind="found", salary=(120000, 160000, "YEAR"))]
        with mock.patch.dict(sourcer.FETCHERS, {"fake": rows}):
            sourcer.sync(companies=FAKE_COMPANIES, path=path)
        conn = sourcer._connect(path)  # a Greenhouse row saved before date_kind existed
        conn.execute("INSERT INTO jobs (id, company, title, location, function, url, source, posted, first_seen, last_seen) "
                     "VALUES ('gh-1', 'G', 'Engineer', 'NYC', '', 'https://gh.example/1', 'greenhouse', "
                     "'2026-12-09T12:00:00+00:00', '2026-12-10T00:00:00+00:00', '2026-12-10T00:00:00+00:00')")
        conn.commit()
        conn.close()
        return {j["id"]: j for j in sourcer.search_jobs(path=path)}

    def test_labels_per_source(self):
        jobs = self.kinds()
        labels = {i: jobdata.view(j, self.NOW)["label"] for i, j in jobs.items()}
        self.assertEqual(labels, {"101": "Posted 3d ago", "pay": "Found 2d ago", "gh-1": "Updated 1d ago"})
        v = jobdata.view(jobs["pay"], self.NOW)
        self.assertEqual((v["salary"], v["date"]), ("$120K–$160K a year", "Dec 8, 2026"))
        self.assertEqual(jobdata.view(jobs["101"], self.NOW)["salary"], "")   # no salary data: nothing shown

    def test_label_edges(self):
        day = 86400
        self.assertEqual(jobdata.date_label("posted", self.NOW - 60, self.NOW), "Posted today")
        self.assertEqual(jobdata.date_label("posted", self.NOW + 3600, self.NOW), "Posted today")  # clock skew
        self.assertEqual(jobdata.date_label("updated", self.NOW - day, self.NOW), "Updated 1d ago")
        self.assertEqual(jobdata.date_label("found", self.NOW - 45 * day, self.NOW), "Found 30+ days ago")
        self.assertEqual(jobdata.date_label("posted", 0, self.NOW), "")

    def test_filter_rows_posted_windows(self):
        day = 86400
        jobs = [{"id": str(d), "title": "PM", "company": "C", "function": "", "location": "Austin, TX", "fortune500": False,
                 "posted": self.NOW - d * day - 1} for d in (0, 1, 2, 5, 10, 40)]
        ids = lambda days: [j["id"] for j in jobdata.filter_rows(jobs, {"posted": days}, self.NOW)]  # noqa: E731
        self.assertEqual(ids(1), ["0"])
        self.assertEqual(ids(3), ["0", "1", "2"])
        self.assertEqual(ids(7), ["0", "1", "2", "5"])
        self.assertEqual(ids(30), ["0", "1", "2", "5", "10"])
        self.assertEqual(len(ids(0)), 6)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()

    def test_index_embeds_first_page_and_feed(self):
        body = self.client.get("/").get_data(as_text=True)
        self.assertIn("Open US roles", body)
        self.assertIn("US software engineering jobs at Fortune 500", body)   # dev-first hero
        self.assertIn("href=\"/dev\"", body)
        self.assertIn('data-id="101"', body)            # first page is in the HTML
        self.assertIn("https://boards.example/102", body)
        self.assertIn("window.JOB_FEED = ", body)
        self.assertIn('"shards": [2]', body)
        self.assertIn('src="/static/jobs.js', body)
        for gone in ("/api/", "/admin/ai", "emailFavorites", "syncBtn"):
            self.assertNotIn(gone, body)

    def test_static_assets_are_served(self):
        self.assertEqual(self.client.get("/static/style.css").status_code, 200)
        self.assertEqual(self.client.get("/static/jobs.js").status_code, 200)

    def test_job_shard_route(self):
        shard = self.client.get("/data/jobs-0.json").get_json()
        self.assertEqual(sorted(j["id"] for j in jobdata.decode(shard)), ["101", "102"])
        self.assertEqual(self.client.get("/data/jobs-1.json").status_code, 404)

    def test_server_only_routes_are_gone(self):
        for method, path in (("post", "/api/sync"), ("get", "/api/jobs"), ("post", "/api/email-jobs"),
                             ("post", "/api/toggle-favorite"), ("get", "/admin/ai")):
            self.assertEqual(getattr(self.client, method)(path).status_code, 404, path)

    def test_role_and_location_pages_match_aliases(self):
        other = alias_db()
        with mock.patch.dict(os.environ, {"JOBS_DB": other}), mock.patch.object(jobdata, "LOCATION_MIN_JOBS", 1):
            pm = self.client.get("/roles/product-manager").get_data(as_text=True)
            sf = self.client.get("/locations/san-francisco").get_data(as_text=True)
            ca = self.client.get("/locations/california").get_data(as_text=True)
            self.assertEqual(self.client.get("/locations/bengaluru").status_code, 404)
            self.assertEqual(self.client.get("/locations/seattle").status_code, 404)  # no jobs: no page
        self.assertIn("2 open roles", pm)
        self.assertIn("2 open roles", sf)
        self.assertIn("2 open roles", ca)
        self.assertNotIn("Staff Engineer", sf)

    def test_home_filters_use_role_and_city_aliases(self):
        other = alias_db()
        ids = lambda **kw: sorted(j["id"] for j in jobdata.filter_jobs(path=other, **kw))  # noqa: E731
        self.assertEqual(ids(location="bay area"), ["201", "202"])
        self.assertEqual(ids(location="SF"), ["201", "202"])
        self.assertEqual(ids(location="california"), ["201", "202"])
        self.assertEqual(ids(location="tx"), ["203"])
        self.assertEqual(ids(location="USA"), ["201", "202", "203"])
        self.assertEqual(ids(location="palo alto"), ["202"])    # plain text: matched in the location
        self.assertEqual(ids(location="bengaluru"), [])         # never stored
        self.assertEqual(ids(function="product manager"), ["201", "202"])
        self.assertEqual(ids(function="Product-Manager", location="bay area"), ["201", "202"])
        self.assertEqual(ids(function="staff"), ["203"])       # titles match too
        self.assertEqual(ids(function="engineering", location="austin"), ["203"])

    def test_job_detail_page(self):
        index = jobdata.detail_index()
        path = index["paths"]["101"]
        body = self.client.get(path).get_data(as_text=True)
        self.assertIn("Staff Engineer", body)
        self.assertIn("Apply on company site", body)
        self.assertIn('href="https://boards.example/101"', body)
        self.assertEqual(self.client.get("/jobs/no-such-job-0000000000").status_code, 404)
        self.assertEqual(self.client.get(path + "x").status_code, 404)
        # No description: still a page for people, but noindex, no JobPosting and not in the sitemap.
        self.assertIn('<meta name="robots" content="noindex, follow">', body)
        self.assertNotIn('"JobPosting"', body)
        self.assertNotIn(path, self.client.get("/sitemap-jobs.xml").get_data(as_text=True))
        self.assertIn("/sitemap-jobs.xml</loc>", self.client.get("/sitemap.xml").get_data(as_text=True))
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn(f'<a href="{path}">Staff Engineer</a>', home)
        self.assertNotIn('"@type": "JobPosting"', home)   # JobPosting markup only on a single job's page

    def test_sourcer_dashboard(self):
        resp = self.client.get("/sourcer")  # no configured board has US rows: none listed
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("NVIDIA", resp.get_data(as_text=True))
        with mock.patch.dict(sourcer.COMPANIES, FAKE_COMPANIES):
            self.assertIn("FakeCo", self.client.get("/sourcer").get_data(as_text=True))

    def test_weekly_digest(self):
        self.assertEqual(self.client.get("/weekly/2026-12-07").status_code, 200)
        self.assertEqual(self.client.get("/weekly/not-a-date").status_code, 404)

    def test_about_page(self):
        body = self.client.get("/about").get_data(as_text=True)
        self.assertIn("United States", body)
        self.assertNotIn("India", body)
        self.assertEqual(self.client.get("/about").status_code, 200)

    def test_blog_index(self):
        body = self.client.get("/blog").get_data(as_text=True)
        self.assertIn("Job Search Tips", body)
        self.assertIn("Company Guides", body)

    def test_blog_post(self):
        body = self.client.get("/blog/apply-direct-greenhouse-linkedin").get_data(as_text=True)
        self.assertIn("Greenhouse", body)
        self.assertIn("LinkedIn", body)

    def test_company_page(self):
        with mock.patch.dict(sourcer.COMPANIES, FAKE_COMPANIES):
            body = self.client.get("/companies/fakeco").get_data(as_text=True)
        self.assertIn("FakeCo Jobs in the US", body)
        # A configured board with no US jobs has no page (a real 404, and not in the sitemap).
        self.assertEqual(self.client.get("/companies/stripe").status_code, 404)
        self.assertNotIn("/companies/stripe<", self.client.get("/sitemap-pages.xml").get_data(as_text=True))

    def test_role_page(self):
        body = self.client.get("/roles/software-engineer").get_data(as_text=True)
        self.assertIn("Software Engineer", body)

    def test_location_page(self):
        with mock.patch.object(jobdata, "LOCATION_MIN_JOBS", 1):
            body = self.client.get("/locations/remote").get_data(as_text=True)
            self.assertIn("Remote Jobs in the US", body)
            self.assertIn("/locations/remote<", self.client.get("/sitemap-pages.xml").get_data(as_text=True))
        self.assertEqual(self.client.get("/locations/remote").status_code, 404)   # under the threshold
        for gone in ("london", "bengaluru", "dublin", "toronto"):
            self.assertEqual(self.client.get(f"/locations/{gone}").status_code, 404)

    def test_sitemap(self):
        index = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("<sitemapindex", index)
        self.assertIn("/sitemap-blog.xml</loc>", index)
        self.assertIn("/sitemap-pages.xml</loc>", index)
        blog = self.client.get("/sitemap-blog.xml").get_data(as_text=True)
        self.assertIn("<urlset", blog)
        self.assertIn("/blog/apply-direct-greenhouse-linkedin", blog)
        self.assertNotIn("/companies/", blog)
        with mock.patch.dict(sourcer.COMPANIES, FAKE_COMPANIES):
            pages = self.client.get("/sitemap-pages.xml").get_data(as_text=True)
        self.assertIn("/companies/fakeco<", pages)
        self.assertNotIn("/blog/", pages)

    def test_feed_xml(self):
        body = self.client.get("/feed.xml").get_data(as_text=True)
        self.assertIn("<rss", body)
        self.assertIn("/blog/apply-direct-greenhouse-linkedin</link>", body)
        self.assertIn('type="application/rss+xml"', self.client.get("/").get_data(as_text=True))

    def test_robots_txt(self):
        body = self.client.get("/robots.txt").get_data(as_text=True)
        self.assertIn("Sitemap:", body)


# ── Data-driven blog ───────────────────────────────────────────────

TODAY = date(2026, 12, 12)


def us_job(i, city="Seattle, WA", title="Senior Software Engineer", company=None, days_ago=1, pay=None):
    from app import geo
    return {"id": f"j-{city[:3]}-{i}-{title[:5]}", "company": company or f"Co{i % 7}", "title": f"{title}, Team {i}",
            "location": city, "function": "Engineering", "url": f"https://example.com/{city[:3]}/{i}",
            "source": "lever", "fortune500": False, "date_kind": "posted",
            "geo": " " + " ".join(geo.tags(city)) + " ",
            "salary_min": pay[0] if pay else None, "salary_max": pay[1] if pay else None,
            "salary_unit": "YEAR" if pay else None, "visa": "yes" if i % 4 == 0 else None,
            "posted": (TODAY - timedelta(days=days_ago)).isoformat() + "T00:00:00+00:00"}


def fake_store():
    jobs = [us_job(i, pay=(150000 + 5000 * i, 200000 + 5000 * i)) for i in range(12)]
    jobs += [us_job(i, "Austin, TX", "Software Engineer") for i in range(6)]
    jobs += [us_job(i, "Denver, CO", "Software Engineer, Payments") for i in range(3)]
    jobs.append(dict(us_job(0), id="dup"))  # same role listed twice: counted once
    jobs += [{"id": f"lin-{i}", "company": "Linear", "title": f"Product Designer {i}", "location": "Remote - US",
              "function": "Design", "url": f"https://jobs.ashbyhq.com/linear/{i}", "source": "ashby",
              "fortune500": False, "posted": "2026-11-10T00:00:00+00:00", "geo": " remote ",
              "workplace": "remote"} for i in range(8)]
    return jobs


def write_post(directory, day, slug, topic, title="A post", tags=("software-engineer",)):
    meta = {"title": title, "description": f"{title} description", "date": day, "updated": day,
            "category": "Hiring Data", "tags": list(tags), "topic": topic, "jobs": 9}
    Path(directory).mkdir(parents=True, exist_ok=True)
    (Path(directory) / f"{day}-{slug}.md").write_text(blog.dump(meta, "Intro with **9** roles.\n\n## Table\n\n"
                                                      "| A | B |\n|---|---|\n| x | 1 |\n"))


class BlogRenderTest(unittest.TestCase):
    def test_front_matter_round_trip(self):
        meta = {"title": 'Say "hi"', "tags": ["a", "b"], "jobs": 12, "date": "2026-12-12"}
        parsed, body = blog.parse(blog.dump(meta, "Body"))
        self.assertEqual(parsed, meta)
        self.assertEqual(body, "Body\n")

    def test_markdown_subset_escapes_and_marks_external_links(self):
        out = blog.to_html("Hi <script>x</script> **bold**\n\n- [Job](https://e.com/1) at **Co**\n"
                           "- [Ours](/roles/x)\n\n| H1 | H2 |\n|---|---|\n| a | 1 |")
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("<strong>bold</strong>", out)
        self.assertIn('<a href="https://e.com/1" rel="nofollow noopener" target="_blank">Job</a>', out)
        self.assertIn('<a href="/roles/x">Ours</a>', out)
        self.assertIn("<th>H1</th>", out)
        self.assertIn("<td>a</td><td>1</td>", out)
        self.assertNotIn("---", out)


class BlogRoutesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["BLOG_DIR"] = self.dir
        self.client = create_app().test_client()

    def tearDown(self):
        os.environ["BLOG_DIR"] = os.path.join(TMP, "blog")

    def test_markdown_post_page_has_seo_tags(self):
        write_post(self.dir, "2026-12-12", "pm-jobs-in-pune-december-2026", "pm-city:pune", "PM Jobs in Pune")
        write_post(self.dir, "2026-12-11", "pm-jobs-in-goa-december-2026", "pm-city:goa", "PM Jobs in Goa")
        body = self.client.get("/blog/pm-jobs-in-pune-december-2026").get_data(as_text=True)
        self.assertIn("<title>PM Jobs in Pune</title>", body)
        self.assertIn('content="PM Jobs in Pune description"', body)
        self.assertIn('<link rel="canonical" href="https://fortune500-jobs.loan-book.workers.dev/blog/'
                      'pm-jobs-in-pune-december-2026">', body)
        self.assertIn('<meta property="og:type" content="article">', body)
        self.assertIn('"@type": "Article"', body)
        self.assertIn('"datePublished": "2026-12-12"', body)
        self.assertIn("<td>x</td>", body)
        self.assertIn('href="/blog/pm-jobs-in-goa-december-2026"', body)  # related post
        self.assertEqual(self.client.get("/blog/nope").status_code, 404)

    def test_template_posts_still_render_with_article_schema(self):
        body = self.client.get("/blog/stripe-careers-application-guide").get_data(as_text=True)
        self.assertIn("Stripe", body)
        self.assertIn('"@type": "Article"', body)

    def test_index_paginates(self):
        for i in range(25):
            write_post(self.dir, f"2026-12-{i + 1:02d}", f"post-{i}", f"t:{i}", f"Post number {i}")
        first = self.client.get("/blog").get_data(as_text=True)
        self.assertIn("Post number 24", first)        # newest first
        self.assertNotIn("Post number 0<", first)
        self.assertIn("Page 1 of 2", first)
        second = self.client.get("/blog/page/2").get_data(as_text=True)
        self.assertIn("Post number 0", second)
        self.assertIn("Job Search Tips", second)       # hand-written posts are older
        self.assertIn('<link rel="canonical" href="https://fortune500-jobs.loan-book.workers.dev/blog/page/2">',
                      second)
        self.assertEqual(self.client.get("/blog/page/3").status_code, 404)
        self.assertEqual(self.client.get("/blog/page/1").status_code, 404)  # page 1 is /blog
        self.assertIn('href="/blog/page/2"', first)

    def test_sitemap_lists_markdown_posts_with_lastmod(self):
        write_post(self.dir, "2026-12-12", "pm-jobs-in-pune-december-2026", "pm-city:pune")
        body = self.client.get("/sitemap-blog.xml").get_data(as_text=True)
        self.assertIn("<loc>https://fortune500-jobs.loan-book.workers.dev/blog/pm-jobs-in-pune-december-2026</loc>"
                      "<lastmod>2026-12-12</lastmod>", body)
        self.assertIn("/blog/stripe-careers-application-guide</loc><lastmod>2026-11-05</lastmod>", body)


class DailyBlogTest(unittest.TestCase):
    def setUp(self):
        self.jobs = fake_store()

    def topic(self, key):
        t = next(t for t in daily_blog.topics(self.jobs, TODAY) if t["key"] == key)
        t["jobs"] = daily_blog.dedupe(filter(t["select"], self.jobs))
        return t

    def keys(self, picked):
        return [t["key"] for t in picked]

    def test_topics_are_us_only(self):
        families = {t["family"] for t in daily_blog.topics(self.jobs, TODAY)}
        self.assertEqual(families, {"role-metro", "salary", "new-week", "metro", "company", "remote-us",
                                    "dev-stack", "dev-stack-metro", "dev-family"})
        text = json.dumps([t["phrase"] + t["slug"] for t in daily_blog.topics(self.jobs, TODAY)])
        for word in ("India", "Bengaluru", "London", "Toronto", "Dublin", "LPA"):
            self.assertNotRegex(text, rf"\b{word}\b")

    def test_picks_only_topics_with_enough_jobs(self):
        picked, skipped = daily_blog.plan(self.jobs, TODAY, [], target=50, per_family=50)
        keys = self.keys(picked)
        self.assertIn("role-metro:software-engineer:seattle", keys)
        self.assertIn("company:linear", keys)
        self.assertIn(("salary:software-engineer", "near-duplicate of another post"), skipped)  # the same 12 jobs
        # Seattle's 12 roles are the same 12 as "Software Engineer Jobs in Seattle": too similar.
        self.assertIn(("metro:seattle", "near-duplicate of another post"), skipped)
        self.assertIn(("role-metro:software-engineer:denver", "thin data (3 jobs)"), skipped)
        seattle = next(t for t in picked if t["key"] == "role-metro:software-engineer:seattle")
        self.assertEqual(len(seattle["jobs"]), 12)  # duplicate listing dropped

    def test_respects_target_and_family_cap(self):
        picked, _ = daily_blog.plan(self.jobs, TODAY, [], target=3)
        self.assertEqual(len(picked), 3)
        self.assertEqual(len({t["family"] for t in picked}), 3)

    def test_skips_recent_topics_and_near_duplicates(self):
        done = [{"topic": "role-metro:software-engineer:seattle", "date": "2026-12-01", "slug": "x"}]
        picked, skipped = daily_blog.plan(self.jobs, TODAY, done, target=50, per_family=50)
        keys = self.keys(picked)
        self.assertNotIn("role-metro:software-engineer:seattle", keys)
        self.assertIn(("role-metro:software-engineer:seattle", "published recently"), skipped)
        self.assertIn(("metro:seattle", "near-duplicate of another post"), skipped)
        old = [{"topic": "role-metro:software-engineer:seattle", "date": "2026-10-01", "slug": "x"}]
        self.assertIn("role-metro:software-engineer:seattle", self.keys(daily_blog.plan(self.jobs, TODAY, old, target=50)[0]))

    def test_template_post_has_real_numbers_and_links(self):
        picked, _ = daily_blog.plan(self.jobs, TODAY, [], target=50, per_family=50)
        topic = next(t for t in picked if t["key"] == "role-metro:software-engineer:seattle")
        meta, body = daily_blog.build_post(topic, TODAY)
        self.assertEqual(meta["title"], "Software Engineer Jobs in Seattle: 12 Openings (December 2026)")
        self.assertEqual(meta["jobs"], 12)
        self.assertEqual(meta["intro"], "template")
        self.assertLessEqual(len(meta["description"]), 160)
        self.assertIn("**12** open Software Engineer roles in Seattle from 7 companies", body)
        self.assertIn("Washington requires pay ranges in job postings", body)   # single-state topic in a pay-law state
        self.assertIn("[US Hiring Index](/reports/hiring-index)", body)
        self.assertIn("as of December 12, 2026", body)
        self.assertIn("| Senior | 12 | 100% |", body)
        self.assertIn("(https://example.com/Sea/0)", body)
        self.assertIn("$150K–$200K a year", body)
        self.assertIn("[All Software Engineer jobs in the US](/roles/software-engineer)", body)
        self.assertIn("3 descriptions say the employer sponsors work visas.", body)
        html_body = blog.to_html(body)
        self.assertIn("<h2>Latest openings</h2>", html_body)

    def test_salary_roundup(self):
        topic = self.topic("salary:software-engineer")
        meta, body = daily_blog.build_post(topic, TODAY)
        self.assertEqual(meta["jobs"], 12)            # only listings that state pay
        self.assertIn("Median $202K Across 12 Listings", meta["title"])
        self.assertIn("| Median | $202K |", body)
        self.assertIn("<h2>Highest-paying openings</h2>", blog.to_html(body))
        self.assertLess(body.index("Team 11]"), body.index("Team 0]"))   # best paid first

    def test_llm_intro_used_when_numbers_check_out(self):
        topic = self.topic("role-metro:software-engineer:austin")
        good = ("Austin has 6 open software engineer roles right now across a handful of employers. " * 4).strip()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
                mock.patch("app.openrouter._call", return_value=good) as call:
            meta, body = daily_blog.build_post(topic, TODAY)
        self.assertTrue(call.called)
        self.assertNotEqual(meta["intro"], "template")
        self.assertTrue(body.startswith("Austin has 6 open"))

    def test_llm_intro_with_invented_numbers_falls_back(self):
        topic = self.topic("role-metro:software-engineer:austin")
        bad = ("Austin has 6 roles paying 450000 on average, up 30% this year for engineers. " * 4)
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
                mock.patch("app.openrouter._call", return_value=bad):
            meta, body = daily_blog.build_post(topic, TODAY)
        self.assertEqual(meta["intro"], "template")
        self.assertNotIn("450000", body)

    def test_developer_topics_lead_each_round(self):
        self.jobs += [us_job(i, "Boston, MA", "Machine Learning Engineer (Python)") for i in range(7)]
        topics = daily_blog.topics(self.jobs, TODAY)
        self.assertEqual(topics[0]["family"], "dev-stack")
        picked, _ = daily_blog.plan(self.jobs, TODAY, [], target=10)
        fams = [t["family"] for t in picked]
        self.assertTrue(any(f.startswith("dev-") for f in fams), fams)
        self.assertTrue(any(not f.startswith("dev-") for f in fams), fams)   # still some general posts
        dev = next(t for t in picked if t["family"].startswith("dev-"))
        meta, body = daily_blog.build_post(dev, TODAY)
        self.assertIn("[All software engineering jobs](/dev)", body)

    def test_no_key_never_calls_llm(self):
        topic = daily_blog.plan(self.jobs, TODAY, [], target=1)[0][0]
        with mock.patch("app.openrouter._call") as call:
            daily_blog.build_post(topic, TODAY)
        call.assert_not_called()

    def test_write_posts_then_rerun_writes_nothing(self):
        out = tempfile.mkdtemp()
        picked, _ = daily_blog.plan(self.jobs, TODAY, daily_blog.published(out), target=10)
        paths = daily_blog.write_posts(picked, TODAY, out, use_llm=False)
        self.assertTrue(paths)
        self.assertTrue(all(p.name.startswith("2026-12-12-") for p in paths))
        posts = blog.markdown_posts(out)
        self.assertEqual({p["topic"] for p in posts}, {t["key"] for t in picked})
        again, _ = daily_blog.plan(self.jobs, TODAY, daily_blog.published(out), target=10)
        self.assertEqual(again, [])


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class PublishTest(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.remote, self.repo = root / "remote.git", root / "site"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(self.remote)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.repo)], check=True, capture_output=True)
        for r in (self.repo,):
            git(r, "config", "user.email", "t@example.com")
            git(r, "config", "user.name", "t")
            git(r, "checkout", "-q", "-b", "master")
        (self.repo / "README.md").write_text("x\n")
        (self.repo / "other.txt").write_text("someone else's edit\n")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-qm", "init")
        git(self.repo, "push", "-q", "origin", "master")
        self.out = self.repo / "content" / "blog"
        write_post(self.out, "2026-12-12", "a-post", "t:a")

    def test_commits_and_pushes_only_blog_files(self):
        self.assertEqual(daily_blog.publish(self.repo, self.out, TODAY), 0)
        self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "master"), "blog: 1 hiring data posts for 2026-12-12")
        self.assertEqual(git(self.remote, "show", "--name-only", "--format=", "master"),
                         "content/blog/2026-12-12-a-post.md")
        self.assertIn("other.txt", git(self.repo, "status", "--porcelain"))  # left alone
        self.assertEqual(daily_blog.publish(self.repo, self.out, TODAY), 0)  # nothing new: no-op

    def test_refuses_when_behind_origin(self):
        other = self.repo.parent / "other"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True, capture_output=True)
        git(other, "-c", "user.email=o@e.com", "-c", "user.name=o", "commit", "-q", "--allow-empty", "-m", "theirs")
        git(other, "push", "-q", "origin", "master")
        self.assertEqual(daily_blog.publish(self.repo, self.out, TODAY), 1)
        self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "master"), "theirs")

    def test_refuses_off_master(self):
        git(self.repo, "checkout", "-q", "-b", "feature")
        self.assertEqual(daily_blog.publish(self.repo, self.out, TODAY), 1)


if __name__ == "__main__":
    unittest.main()
