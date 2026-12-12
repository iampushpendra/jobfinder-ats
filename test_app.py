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

# The repo's real jobfinder export would otherwise be loaded into every test sync.
sourcer.EXTERNAL_JSON = os.path.join(TMP, "no-jobfinder-export.json")
sourcer.PAGE_DELAY = 0

FAKE_COMPANIES = {"fakeco": {"name": "FakeCo", "ats": "fake", "slug": "fakeco", "fortune500": True}}


def fake_posts(cfg):
    return [
        {"id": "101", "company": cfg["name"], "title": "Staff Engineer", "location": "Remote",
         "function": "Engineering", "url": "https://boards.example/101",
         "source": "fake", "fortune500": int(cfg.get("fortune500", False)), "posted": ""},
        {"id": "102", "company": cfg["name"], "title": "Product Designer", "location": "London",
         "function": "Design", "url": "https://boards.example/102",
         "source": "fake", "fortune500": int(cfg.get("fortune500", False)), "posted": ""},
    ]


def setUpModule():
    sourcer.FETCHERS["fake"] = fake_posts
    sourcer.sync(companies=FAKE_COMPANIES)


def alias_rows(cfg):
    return [
        dict(fake_posts(cfg)[0], id="201", title="Senior PM", function="Product Management", location="Bangalore, KA"),
        dict(fake_posts(cfg)[0], id="202", title="Group Product Manager", function="", location="Bengaluru, Karnataka, India"),
        dict(fake_posts(cfg)[0], id="203", title="Staff Engineer", function="Engineering", location="Pune"),
    ]


def alias_db():
    """A store with PM jobs in Bangalore/Bengaluru and an engineer in Pune."""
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
        self.assertEqual([j["id"] for j in sourcer.search_jobs("", "london")], ["102"])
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

    def test_jobfinder_export_keeps_ats_rows(self):
        other = os.path.join(TMP, "export.db")
        export = os.path.join(TMP, "export.json")
        with open(export, "w") as f:
            json.dump({"jobs": [{"id": "jf-1", "source": "linkedin", "title": "PM", "company": "X",
                                 "url": "https://linkedin.example/1"}]}, f)
        wd = {"wdco": {"name": "WdCo", "ats": "workday", "slug": "wdco", "wd": 5, "site": "Ext"}}
        with mock.patch.dict(sourcer.FETCHERS, {"workday": lambda cfg: [dict(j, source="workday") for j in fake_posts(cfg)]}), \
                mock.patch.object(sourcer, "EXTERNAL_JSON", export):
            sourcer.sync(companies=wd, path=other)
            sourcer.sync(companies={}, path=other)  # export reload alone must not delete workday rows
        self.assertEqual(sourcer.counts(other)["by_source"], {"workday": 2, "linkedin": 1})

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
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0]["posted"], "2026-12-01T15:00:00+00:00")
        self.assertEqual((out[0]["function"], out[0]["fortune500"], out[0]["source"]), ("Eng", 1, "greenhouse"))

    def test_greenhouse_uses_first_published_when_present(self):
        jobs = [{"id": 1, "title": "A", "location": {"name": "NYC"}, "absolute_url": "https://gh.example/1",
                 "updated_at": "2026-12-01T10:00:00Z", "first_published": "2026-10-01T10:00:00Z"},
                {"id": 2, "title": "B", "location": {"name": "NYC"}, "absolute_url": "https://gh.example/2",
                 "updated_at": "2026-12-01T10:00:00Z"}]
        with mock.patch.object(sourcer.requests, "request", return_value=Resp({"jobs": jobs})):
            out = sourcer.fetch_company("x", {"name": "X", "ats": "greenhouse", "slug": "x"})
        self.assertEqual((out[0]["posted"], out[0]["date_kind"]), ("2026-10-01T10:00:00+00:00", "posted"))
        self.assertEqual((out[1]["posted"], out[1]["date_kind"]), ("2026-12-01T10:00:00+00:00", "updated"))

    def test_workday_pages_until_cap(self):
        def page(method, url, json=None, **kw):
            off = json["offset"]
            return Resp({"total": 45 if off == 0 else 0, "jobPostings": [
                {"title": f"Job {n}", "externalPath": f"/job/US-CA/Job_{n}", "locationsText": "US, CA",
                 "postedOn": "Posted 3 Days Ago", "bulletFields": [f"R{n}"]}
                for n in range(off, min(off + 20, 45))]})
        cfg = {"name": "NVIDIA", "ats": "workday", "slug": "nvidia", "wd": 5, "site": "Ext"}
        with mock.patch.object(sourcer.requests, "request", side_effect=page) as req:
            out = sourcer.fetch_company("nvidia", cfg)
        self.assertEqual(len(out), 45)
        self.assertEqual([c.kwargs["json"]["offset"] for c in req.call_args_list], [0, 20, 40])
        self.assertEqual(req.call_args[0][:2], ("POST", "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/Ext/jobs"))
        self.assertEqual(out[0]["id"], "wd-nvidia-R0")
        self.assertEqual(out[0]["url"], "https://nvidia.wd5.myworkdayjobs.com/en-US/Ext/job/US-CA/Job_0")
        self.assertTrue(out[0]["posted"])

        with mock.patch.object(sourcer.requests, "request", side_effect=page) as req, \
                mock.patch.object(sourcer, "MAX_JOBS_PER_COMPANY", 25):
            self.assertEqual(len(sourcer.fetch_company("nvidia", cfg)), 25)
        self.assertEqual(req.call_count, 2)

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
        sleep.assert_called_once_with(7)
        with mock.patch.object(sourcer.time, "sleep"), \
                mock.patch.object(sourcer.requests, "request", return_value=Resp({}, 503)) as req:
            self.assertIsNone(sourcer.fetch_company("x", {"name": "X", "ats": "greenhouse", "slug": "x"}))
        self.assertEqual(req.call_count, 3)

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
        export = os.path.join(TMP, "kinds.json")
        with open(export, "w") as f:
            json.dump({"jobs": [{"id": "jf-1", "source": "linkedin", "title": "PM", "company": "Z", "location": "Pune",
                                 "url": "https://www.linkedin.com/jobs/view/1", "posted": "2026-12-08T00:00:00+00:00",
                                 "exp_min": 4, "exp_max": 7, "lpa_min": "18", "lpa_max": 0}]}, f)
        rows = lambda cfg: [dict(fake_posts(cfg)[0], posted="2026-12-07T12:00:00+00:00")]
        with mock.patch.object(sourcer, "EXTERNAL_JSON", export), mock.patch.dict(sourcer.FETCHERS, {"fake": rows}):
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
        self.assertEqual(labels, {"101": "Posted 3d ago", "jf-1": "Found 2d ago", "gh-1": "Updated 1d ago"})
        v = jobdata.view(jobs["jf-1"], self.NOW)
        self.assertEqual((v["exp"], v["salary"], v["date"]), ("4-7 yrs", "₹18 LPA", "8 Dec 2026"))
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
        jobs = [{"id": str(d), "title": "PM", "company": "C", "function": "", "location": "Pune", "fortune500": False,
                 "posted": self.NOW - d * day - 1} for d in (0, 1, 2, 5, 10, 40)]
        ids = lambda days: [j["id"] for j in jobdata.filter_rows(jobs, {"posted": days}, self.NOW)]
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
        self.assertIn("Fortune 500 roles", body)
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
        with mock.patch.dict(os.environ, {"JOBS_DB": other}):
            pm = self.client.get("/roles/product-manager").get_data(as_text=True)
            blr = self.client.get("/locations/bengaluru").get_data(as_text=True)
        self.assertIn("2 open roles", pm)
        self.assertIn("2 open roles", blr)
        self.assertNotIn("Staff Engineer", blr)

    def test_home_filters_use_role_and_city_aliases(self):
        other = alias_db()
        ids = lambda **kw: sorted(j["id"] for j in jobdata.filter_jobs(path=other, **kw))
        self.assertEqual(ids(location="bangalore"), ["201", "202"])
        self.assertEqual(ids(location="Bengaluru"), ["201", "202"])
        self.assertEqual(ids(function="product manager"), ["201", "202"])
        self.assertEqual(ids(function="Product-Manager", location="bangalore"), ["201", "202"])
        self.assertEqual(ids(function="staff"), ["203"])       # titles match too
        self.assertEqual(ids(function="engineering", location="pune"), ["203"])

    def test_job_detail_page(self):
        index = jobdata.detail_index()
        path = index["paths"]["101"]
        body = self.client.get(path).get_data(as_text=True)
        self.assertIn("Staff Engineer", body)
        self.assertIn("Apply on company site", body)
        self.assertIn('href="https://boards.example/101"', body)
        self.assertEqual(self.client.get("/jobs/no-such-job-0000000000").status_code, 404)
        self.assertEqual(self.client.get(path + "x").status_code, 404)
        self.assertIn(path, self.client.get("/sitemap-jobs.xml").get_data(as_text=True))
        self.assertIn("/sitemap-jobs.xml</loc>", self.client.get("/sitemap.xml").get_data(as_text=True))
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn(f'<a href="{path}">Staff Engineer</a>', home)
        self.assertNotIn('"@type": "JobPosting"', home)   # JobPosting markup only on a single job's page

    def test_sourcer_dashboard(self):
        resp = self.client.get("/sourcer")  # fresh deploy: no configured board has rows yet
        self.assertEqual(resp.status_code, 200)
        self.assertIn("NVIDIA", resp.get_data(as_text=True))

    def test_weekly_digest(self):
        self.assertEqual(self.client.get("/weekly/2026-12-07").status_code, 200)
        self.assertEqual(self.client.get("/weekly/not-a-date").status_code, 404)

    def test_about_page(self):
        body = self.client.get("/about").get_data(as_text=True)
        self.assertIn("We source live job openings", body)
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
        body = self.client.get("/companies/stripe").get_data(as_text=True)
        self.assertIn("Stripe Jobs", body)
        self.assertIn("greenhouse", body)

    def test_role_page(self):
        body = self.client.get("/roles/software-engineer").get_data(as_text=True)
        self.assertIn("Software Engineer", body)

    def test_location_page(self):
        body = self.client.get("/locations/remote").get_data(as_text=True)
        self.assertIn("Remote", body)

    def test_sitemap(self):
        index = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("<sitemapindex", index)
        self.assertIn("/sitemap-blog.xml</loc>", index)
        self.assertIn("/sitemap-pages.xml</loc>", index)
        blog = self.client.get("/sitemap-blog.xml").get_data(as_text=True)
        self.assertIn("<urlset", blog)
        self.assertIn("/blog/apply-direct-greenhouse-linkedin", blog)
        self.assertNotIn("/companies/", blog)
        pages = self.client.get("/sitemap-pages.xml").get_data(as_text=True)
        self.assertIn("/companies/", pages)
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


def pm_job(i, city="Bengaluru, Karnataka, India", title="Senior Product Manager", company=None, days_ago=1):
    return {"id": f"jf-{city[:3]}-{i}-{title[:5]}", "company": company or f"Co{i % 7}", "title": f"{title}, Team {i}",
            "location": city, "function": "Product Management", "url": f"https://example.com/{city[:3]}/{i}",
            "source": "linkedin", "fortune500": False,
            "posted": (TODAY - timedelta(days=days_ago)).isoformat() + "T00:00:00+00:00"}


def fake_store():
    jobs = [pm_job(i) for i in range(12)]
    jobs += [pm_job(i, "Mumbai, Maharashtra, India", "Product Manager") for i in range(6)]
    jobs += [pm_job(i, "Pune, Maharashtra, India", "Product Manager, Payments") for i in range(3)]
    jobs.append(dict(pm_job(0), id="dup"))  # same role on a second site: counted once
    jobs += [{"id": f"lin-{i}", "company": "Linear", "title": f"Software Engineer {i}", "location": "Remote - US",
              "function": "Engineering", "url": f"https://jobs.ashbyhq.com/linear/{i}", "source": "ashby",
              "fortune500": False, "posted": "2026-12-10T00:00:00+00:00"} for i in range(8)]
    return jobs


def write_post(directory, day, slug, topic, title="A post", tags=("product-manager",)):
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

    def test_picks_only_topics_with_enough_jobs(self):
        picked, skipped = daily_blog.plan(self.jobs, TODAY, [], target=50, per_family=50)
        keys = self.keys(picked)
        self.assertIn("pm-city:bengaluru", keys)
        self.assertIn("ats-company:linear", keys)
        # Mumbai's 6 roles are 6 of the 9 mid-level India roles already picked: too similar.
        self.assertIn(("pm-city:mumbai", "near-duplicate of another post"), skipped)
        self.assertNotIn("pm-city:pune", keys)
        self.assertIn(("pm-city:pune", "thin data (3 jobs)"), skipped)
        bengaluru = next(t for t in picked if t["key"] == "pm-city:bengaluru")
        self.assertEqual(len(bengaluru["jobs"]), 12)  # duplicate listing dropped

    def test_respects_target_and_family_cap(self):
        picked, _ = daily_blog.plan(self.jobs, TODAY, [], target=3)
        self.assertEqual(len(picked), 3)
        self.assertEqual(len({t["family"] for t in picked}), 3)

    def test_skips_recent_topics_and_near_duplicates(self):
        done = [{"topic": "pm-city:bengaluru", "date": "2026-12-01", "slug": "x"}]
        picked, skipped = daily_blog.plan(self.jobs, TODAY, done, target=50, per_family=50)
        keys = self.keys(picked)
        self.assertNotIn("pm-city:bengaluru", keys)
        self.assertIn(("pm-city:bengaluru", "published recently"), skipped)
        # Same 12 Bengaluru jobs = "Senior PM in Bengaluru": a near-duplicate of the recent post.
        self.assertNotIn("pm-city-level:bengaluru:senior-product-manager", keys)
        self.assertIn(("pm-city-level:bengaluru:senior-product-manager", "near-duplicate of another post"), skipped)
        old = [{"topic": "pm-city:bengaluru", "date": "2026-10-01", "slug": "x"}]
        self.assertIn("pm-city:bengaluru", self.keys(daily_blog.plan(self.jobs, TODAY, old, target=50)[0]))

    def test_template_post_has_real_numbers_and_links(self):
        picked, _ = daily_blog.plan(self.jobs, TODAY, [], target=50, per_family=50)
        topic = next(t for t in picked if t["key"] == "pm-city:bengaluru")
        meta, body = daily_blog.build_post(topic, TODAY)
        self.assertEqual(meta["title"], "Product Manager Jobs in Bengaluru: 12 Openings (December 2026)")
        self.assertEqual(meta["jobs"], 12)
        self.assertEqual(meta["intro"], "template")
        self.assertLessEqual(len(meta["description"]), 160)
        self.assertIn("We count **12** open Product Manager roles in Bengaluru from 7 companies", body)
        self.assertIn("| Senior | 12 | 100% |", body)
        self.assertIn("(https://example.com/Ben/0)", body)
        self.assertIn("[Live product manager roles](/roles/product-manager)", body)
        html_body = blog.to_html(body)
        self.assertIn("<h2>Latest openings</h2>", html_body)

    def test_llm_intro_used_when_numbers_check_out(self):
        topic = self.topic("pm-city:mumbai")
        good = ("Mumbai has 6 open product manager roles right now across a handful of employers. " * 4).strip()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
                mock.patch("app.openrouter._call", return_value=good) as call:
            meta, body = daily_blog.build_post(topic, TODAY)
        self.assertTrue(call.called)
        self.assertNotEqual(meta["intro"], "template")
        self.assertTrue(body.startswith("Mumbai has 6 open"))

    def test_llm_intro_with_invented_numbers_falls_back(self):
        topic = self.topic("pm-city:mumbai")
        bad = ("Mumbai has 6 roles paying 45 lakh on average, up 30% this year for product managers. " * 4)
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
                mock.patch("app.openrouter._call", return_value=bad):
            meta, body = daily_blog.build_post(topic, TODAY)
        self.assertEqual(meta["intro"], "template")
        self.assertNotIn("lakh", body)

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
