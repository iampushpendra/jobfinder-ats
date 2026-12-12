"""Static build tests — no network. Run with `python3 -m pytest -q`."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "scripts"))

from app import blog, jobdata, sourcer  # noqa: E402
import build_static  # noqa: E402

SITE = "https://jobs.example.org"
JOBS = [  # (title, function, location)
    ("Senior Product Manager", "", "Bangalore, KA"),
    ("Group PM", "Product Management", "Bengaluru, Karnataka, India"),
    ("Staff Software Engineer", "Engineering", "Pune, India"),
    ("Backend Engineer", "", "Remote - US"),
    ("Product Designer", "Design", "London, UK"),
    ("Account Executive", "Sales", "New York, NY"),
    ("Data Scientist", "Data", "Remote"),
    ("Site Reliability Engineer", "Infra", "Seattle, WA"),
    ("Marketing Manager", "Marketing", "Austin, TX"),
    ("Program Manager", "TPM", "Dublin"),
    ("Frontend Engineer", "Engineering", "Toronto, ON"),
    ("Product Marketing Lead", "Marketing", "San Francisco, CA"),
    ("Recruiter", "People", "Location not specified"),
]
EXTERNAL = {"jobs": [  # jobfinder rows: date = first seen by its scraper; some carry experience and salary
    {"id": "jf-1", "source": "linkedin", "title": "Senior Product Manager", "company": "Scapia",
     "location": "Bengaluru, Karnataka, India", "url": "https://www.linkedin.com/jobs/view/1",
     "function": "Product Management", "posted": "2026-12-09T00:00:00+00:00",
     "exp_min": 5, "exp_max": 8, "lpa_min": 25, "lpa_max": 40},
    {"id": "jf-2", "source": "naukri", "title": "Associate Product Manager", "company": "Zeta",
     "location": "Hybrid - Pune", "url": "https://www.naukri.com/job-listings-2",
     "function": "Product Management", "posted": "2026-11-20T00:00:00+00:00", "exp_min": 1, "exp_max": None,
     "lpa_min": 12.5, "lpa_max": None},
]}
NOW = 1796904000  # 2026-12-10T12:00:00Z
BUILD_NOW = 1797076800  # 2026-12-12T12:00:00Z
CRITERIA = [
    {}, {"q": "product manager"}, {"q": "Product-Manager", "loc": "bangalore"}, {"loc": "bengaluru"},
    {"q": "fakeco"}, {"q": "other engineer"}, {"q": "engineer", "sort": "recent"}, {"q": "design"},
    {"posted": 1}, {"posted": 3}, {"posted": 7}, {"posted": 30}, {"posted": 3, "q": "engineer"},
    {"exp": ["senior"]}, {"exp": ["lead", "director"]}, {"exp": ["intern"]}, {"exp": ["mid"]},
    {"mode": ["remote"]}, {"mode": ["hybrid", "onsite"]}, {"co": "other"}, {"co": "Scapia"},
    {"f500": True}, {"f500": True, "mode": ["remote"], "posted": 7}, {"loc": "india"}, {"loc": "delhi ncr"},
    {"q": "nothing-matches-this"}, {"loc": "  remote  "},
]
QUERIES = [("", ""), ("product manager", ""), ("Product-Manager", "bangalore"), ("", "bengaluru"),
           ("", "Bangalore"), ("engineer", ""), ("ENGINEERING", "remote"), ("sales representative", ""),
           ("devops engineer", ""), ("design", "london"), ("", "new york"), ("market", ""),
           ("nothing-matches", ""), ("", "  remote  ")]


def fake_board(cfg):
    return [{"id": f"{cfg['slug']}-{i}", "company": cfg["name"], "title": t, "function": f, "location": loc,
             "url": f"https://boards.example/{cfg['slug']}/jobs/{i}?src=x&a=b", "source": "fake",
             "fortune500": 1, "posted": f"2026-12-{(i % 9) + 1:02d}T00:00:00+00:00"}
            for i, (t, f, loc) in enumerate(JOBS)]


class StaticBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.db = str(cls.tmp / "jobs.db")
        blog_dir = cls.tmp / "blog"
        blog_dir.mkdir()
        for i in range(25):  # with the 10 template posts: two blog index pages
            (blog_dir / f"2026-12-{i + 1:02d}-post-{i}.md").write_text(blog.dump(
                {"title": f"Post {i}", "description": "d", "tags": ["x"]}, "Body with [a link](/roles/product-manager)."))
        cls.env = mock.patch.dict(os.environ, {"JOBS_DB": cls.db, "BLOG_DIR": str(blog_dir), "SITE_URL": SITE})
        cls.patches = [cls.env,
                       mock.patch.object(sourcer, "EXTERNAL_JSON", str(cls.tmp / "jobfinder.json")),
                       mock.patch.object(jobdata, "JOB_PAGE_CAP", 20),
                       mock.patch.dict(sourcer.FETCHERS, {"fake": fake_board}),
                       mock.patch.object(jobdata, "FIRST_SHARD_ROWS", 3),
                       mock.patch.object(jobdata, "SHARD_ROWS", 4)]
        (cls.tmp / "jobfinder.json").write_text(json.dumps(EXTERNAL))
        for p in cls.patches:
            p.start()
        companies = {"fakeco": {"name": "FakeCo", "ats": "fake", "slug": "fakeco"},
                     "other": {"name": "Other Inc", "ats": "fake", "slug": "other"}}
        sourcer.sync(companies=companies, path=cls.db)
        cls.last_sync = sourcer.counts(cls.db)["last_sync"]
        with mock.patch("time.time", return_value=BUILD_NOW):
            cls.dist = build_static.build(cls.tmp / "dist", today=date(2026, 12, 12))

    @classmethod
    def tearDownClass(cls):
        for p in reversed(cls.patches):
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_sitemap_url_has_a_file(self):
        index = build_static.LOC_RE.findall((self.dist / "sitemap.xml").read_text())
        self.assertEqual(index, [SITE + "/sitemap-blog.xml", SITE + "/sitemap-pages.xml",
                                 SITE + "/sitemap-jobs.xml"])
        locs = [loc for name in ("sitemap-blog.xml", "sitemap-pages.xml", "sitemap-jobs.xml")
                for loc in build_static.LOC_RE.findall((self.dist / name).read_text())]
        self.assertGreater(len(locs), 150)
        for loc in locs:
            self.assertTrue(loc.startswith(SITE), loc)
            self.assertIsNotNone(build_static.resolve(self.dist, loc[len(SITE):] or "/"), loc)
        for path in ("/", "/about", "/sourcer", "/blog", "/blog/page/2", "/blog/post-3",
                     "/companies/stripe", "/roles/product-manager", "/locations/bengaluru", "/weekly/2026-12-07"):
            self.assertIn(SITE + (path if path != "/" else "/"), locs)

    def test_internal_links_resolve_without_redirects(self):
        self.assertEqual(build_static.check(self.dist), [])
        links = {link for _, link in build_static.internal_links(self.dist)}
        self.assertIn("/blog/page/2", links)
        self.assertFalse([l for l in links if "?page=" in l or l.startswith("/api/") or l.startswith("/admin")])

    def test_pages_files_and_special_files(self):
        for rel in ("index.html", "about.html", "blog.html", "blog/page/2.html", "companies/stripe.html",
                    "404.html", "robots.txt", "sitemap.xml", "static/style.css", "static/jobs.js",
                    "google846fa3a21a23b5fc.html"):
            self.assertTrue((self.dist / rel).is_file(), rel)
        self.assertFalse((self.dist / "static" / "google846fa3a21a23b5fc.html").exists())
        self.assertIn("/google846fa3a21a23b5fc.html /google846fa3a21a23b5fc 200",
                      (self.dist / "_redirects").read_text())
        self.assertEqual(build_static.resolve(self.dist, "/google846fa3a21a23b5fc.html").name,
                         "google846fa3a21a23b5fc.html")
        self.assertIsNone(build_static.resolve(self.dist, "/companies/nope"))
        self.assertIn(f"Sitemap: {SITE}/sitemap.xml", (self.dist / "robots.txt").read_text())
        self.assertIn("Page not found", (self.dist / "404.html").read_text())

    def test_site_url_is_used_for_canonical_og_and_json_ld(self):
        about = (self.dist / "about.html").read_text()
        self.assertIn(f'<link rel="canonical" href="{SITE}/about">', about)
        self.assertIn(f'<meta property="og:url" content="{SITE}/about">', about)
        self.assertIn(f'"url": "{SITE}/"', about)
        post = (self.dist / "blog" / "post-3.html").read_text()
        self.assertIn(f"{SITE}/blog/post-3", post)
        self.assertNotIn("onrender.com", about + post)

    def test_home_embeds_first_page_and_shard_manifest(self):
        home = (self.dist / "index.html").read_text()
        feed = json.loads(home.split("window.JOB_FEED = ", 1)[1].split(";</script>", 1)[0])
        self.assertEqual(feed["total"], 28)
        self.assertEqual(feed["shards"], [3, 4, 4, 4, 4, 4, 4, 1])
        self.assertEqual(home.count('class="card job-card"'), 28)  # fewer jobs than one page

    def test_json_shards_round_trip(self):
        files = sorted((self.dist / "data").glob("jobs-*.json"), key=lambda f: int(f.stem.split("-")[1]))
        self.assertEqual(len(files), 8)
        decoded = [j for f in files for j in jobdata.decode(json.loads(f.read_text()))]
        keys = ("id", "title", "company", "location", "function", "source", "url", "fortune500",
                "exp_min", "exp_max", "lpa_min", "lpa_max")
        expected = [{k: j[k] for k in keys} for j in sourcer.search_jobs()]
        self.assertEqual([{k: j[k] for k in keys} for j in decoded], expected)  # same rows, same order
        by_id = {j["id"]: j for j in decoded}
        self.assertEqual(by_id["jf-1"]["kind"], "found")
        self.assertEqual(by_id["jf-1"]["posted"], jobdata.to_ts("2026-12-09T00:00:00+00:00"))
        self.assertEqual(by_id["fakeco-0"]["kind"], "posted")
        self.assertEqual((by_id["jf-2"]["exp_min"], by_id["jf-2"]["lpa_min"]), (1, 12.5))
        self.assertEqual(sum(1 for j in decoded if j["key"]), 20)  # JOB_PAGE_CAP
        shard = json.loads(files[1].read_text())
        self.assertEqual(set(shard), {"v", "c", "l", "f", "s", "u", "j"})

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_browser_filters_match_the_server_rules(self):
        script = """
        const fs = require('fs'), path = require('path');
        const {expand, matches, decodeShard} = require(process.argv[1]);
        const dist = process.argv[2], queries = JSON.parse(process.argv[3]);
        const home = fs.readFileSync(path.join(dist, 'index.html'), 'utf8');
        const feed = JSON.parse(home.split('window.JOB_FEED = ')[1].split(';</script>')[0]);
        const jobs = feed.shards.flatMap((_, i) =>
            decodeShard(JSON.parse(fs.readFileSync(path.join(dist, 'data', `jobs-${i}.json`), 'utf8'))));
        console.log(JSON.stringify(queries.map(([f, l]) => {
            const fn = expand(f, feed.roles), loc = expand(l, feed.locations);
            return jobs.filter(j => matches(j, fn, loc)).map(j => j.id);
        })));
        """
        out = subprocess.run(["node", "-e", script, str(HERE / "static" / "jobs.js"), str(self.dist),
                              json.dumps(QUERIES)], capture_output=True, text=True, check=True).stdout
        browser = json.loads(out)
        for (f, l), ids in zip(QUERIES, browser):
            server = [j["id"] for j in jobdata.filter_jobs(f, l)]
            self.assertEqual(ids, server, (f, l))
        by_query = dict(zip(QUERIES, browser))
        self.assertEqual(len(by_query[("", "bengaluru")]), 5)       # Bangalore + Bengaluru, three companies
        self.assertEqual(by_query[("", "bengaluru")], by_query[("", "Bangalore")])
        self.assertEqual(len(by_query[("product manager", "")]), 6)  # title or "Product Management"
        self.assertEqual(len(by_query[("sales representative", "")]), 2)  # account executive alias

    # ── 4.0: filters, dates, URLs, detail pages ──────────────────────

    def node(self, script, *args):
        out = subprocess.run(["node", "-e", script, str(HERE / "static" / "jobs.js"), str(self.dist), *args],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def all_jobs(self):
        files = sorted((self.dist / "data").glob("jobs-*.json"), key=lambda f: int(f.stem.split("-")[1]))
        return [j for f in files for j in jobdata.decode(json.loads(f.read_text()))]

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_browser_filter_pipeline_matches_python(self):
        """Keyword, where, date posted, experience, work mode, company, Fortune 500 and sort: same ids, same order."""
        script = """
        const fs = require('fs'), path = require('path');
        const js = require(process.argv[1]);
        const dist = process.argv[2], crits = JSON.parse(process.argv[3]), now = Number(process.argv[4]);
        const home = fs.readFileSync(path.join(dist, 'index.html'), 'utf8');
        const feed = JSON.parse(home.split('window.JOB_FEED = ')[1].split(';</script>')[0]);
        const jobs = feed.shards.flatMap((_, i) =>
            js.decodeShard(JSON.parse(fs.readFileSync(path.join(dist, 'data', `jobs-${i}.json`), 'utf8'))));
        const ctx = {roles: feed.roles, locations: feed.locations, levels: js.compileLevels(feed.levels)};
        const full = c => Object.assign({q: '', loc: '', posted: 0, exp: [], mode: [], co: '', f500: false, sort: ''}, c);
        console.log(JSON.stringify(crits.map(c => js.filterJobs(jobs, full(c), now, ctx).map(j => j.id))));
        """
        browser = self.node(script, json.dumps(CRITERIA), str(NOW))
        jobs = self.all_jobs()
        for crit, ids in zip(CRITERIA, browser):
            self.assertEqual(ids, [j["id"] for j in jobdata.filter_rows(jobs, crit, NOW)], crit)
        got = dict(zip(map(json.dumps, CRITERIA), browser))
        self.assertEqual(len(got[json.dumps({})]), 28)
        windows = [len(got[json.dumps({"posted": d})]) for d in (1, 3, 7, 30)]
        self.assertEqual(windows, sorted(windows))           # wider window, more jobs
        self.assertLess(windows[0], windows[2])
        self.assertLess(windows[2], windows[3])
        self.assertIn("jf-1", got[json.dumps({"loc": "india"})])
        self.assertIn("jf-2", got[json.dumps({"exp": ["intern"]})])   # Associate PM -> entry level
        self.assertEqual(got[json.dumps({"co": "Scapia"})], ["jf-1"])
        self.assertTrue(got[json.dumps({"q": "fakeco"})])            # keyword matches the company
        self.assertNotIn("jf-1", got[json.dumps({"f500": True})])
        titles = {j["id"]: j["title"] for j in jobs}
        rel = got[json.dumps({"q": "design"})]
        self.assertIn("design", titles[rel[0]].lower())   # relevance: title matches before function-only ones

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_date_labels_and_derived_fields_match_python(self):
        titles = [t for t, _, _ in JOBS] + ["Associate Director, Product", "Head of Product", "Sr. Staff Engineer",
                                           "Product Manager Intern", "APM", "VP Engineering", "Software Engineer III",
                                           "Lead Generation", "Remote Sensing Analyst", "Chief of Staff", "Staffing Partner"]
        locs = [l for _, _, l in JOBS] + ["Hybrid - Pune", "3 Locations", "", "Work from home, India", "Anywhere"]
        stamps = [(k, NOW - secs) for k in ("posted", "updated", "found")
                  for secs in (0, 3600, 86399, 86400, 3 * 86400 + 5, 29 * 86400, 30 * 86400, 400 * 86400, -500)]
        nums = [[5, 8], [5, None], [1, 1], [None, None], [12.5, 20], [7.5, None]]
        script = """
        const js = require(process.argv[1]);
        const [titles, locs, stamps, nums, now, levels] = JSON.parse(process.argv[3]);
        const rules = js.compileLevels(levels);
        console.log(JSON.stringify({
            labels: stamps.map(([k, ts]) => js.dateLabel(k, ts, now)),
            levels: titles.map(t => js.level(t, rules)),
            modes: locs.flatMap(l => titles.slice(0, 3).map(t => js.workMode(t, l))),
            exp: nums.map(([a, b]) => js.expText(a, b)), lpa: nums.map(([a, b]) => js.lpaText(a, b)),
            paths: titles.map((t, i) => js.detailPath(t, locs[i % locs.length], 'abc123')),
        }));
        """
        out = self.node(script, json.dumps([titles, locs, stamps, nums, NOW, jobdata.LEVEL_RULES]))
        self.assertEqual(out["labels"], [jobdata.date_label(k, ts, NOW) for k, ts in stamps])
        self.assertEqual(out["levels"], [jobdata.level(t) for t in titles])
        self.assertEqual(out["modes"], [jobdata.work_mode(t, l) for l in locs for t in titles[:3]])
        self.assertEqual(out["exp"], [jobdata.exp_text(a, b) for a, b in nums])
        self.assertEqual(out["lpa"], [jobdata.lpa_text(a, b) for a, b in nums])
        self.assertEqual(out["paths"], [jobdata.detail_path(t, locs[i % len(locs)], "abc123")
                                        for i, t in enumerate(titles)])
        self.assertEqual(out["labels"][:9], ["Posted today", "Posted today", "Posted today", "Posted 1d ago",
                                             "Posted 3d ago", "Posted 29d ago", "Posted 30+ days ago",
                                             "Posted 30+ days ago", "Posted today"])
        self.assertEqual(out["labels"][9], "Updated today")
        self.assertEqual(out["labels"][22], "Found 3d ago")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_query_string_round_trip(self):
        script = """
        const js = require(process.argv[1]);
        const [crits, strings] = JSON.parse(process.argv[3]);
        const full = c => Object.assign({q: '', loc: '', posted: 0, exp: [], mode: [], co: '', f500: false, sort: '', view: ''}, c);
        console.log(JSON.stringify({
            crits: crits.map(c => js.parseQuery(js.buildQuery(full(c)))),
            strings: strings.map(s => js.buildQuery(js.parseQuery(s))),
        }));
        """
        crits = [{}, {"q": "senior product manager", "loc": "Bengaluru", "posted": 7, "exp": ["senior", "lead"],
                      "mode": ["remote", "hybrid"], "co": "Stripe & Co", "f500": True, "sort": "recent", "view": "saved"},
                 {"q": "c++ / ml", "loc": "New York, NY"}, {"posted": 1}, {"view": "new"}]
        strings = ["", "?q=pm&loc=pune&posted=3&exp=intern,mid&mode=onsite&co=Zeta&f500=1&sort=relevance&view=applied",
                   "?posted=5&exp=boss,senior,senior&mode=moon&f500=yes&sort=random&view=everything",
                   "?q=++spaced++&loc="]
        out = self.node(script, json.dumps([crits, strings]))
        empty = {"q": "", "loc": "", "posted": 0, "exp": [], "mode": [], "co": "", "f500": False, "sort": "", "view": ""}
        for crit, back in zip(crits, out["crits"]):
            self.assertEqual(back, dict(empty, **crit))
        self.assertEqual(out["strings"], [
            "", "?q=pm&loc=pune&posted=3&exp=intern,mid&mode=onsite&co=Zeta&f500=1&sort=relevance&view=applied",
            "?exp=senior", "?q=spaced"])

    def test_detail_pages_have_valid_job_posting_json_ld(self):
        pages = sorted((self.dist / "jobs").glob("*.html"))
        self.assertEqual(len(pages), 20)
        index = jobdata.detail_index()
        self.assertIn("jf-1", index["paths"])           # jobfinder (India PM) rows come first
        self.assertIn("jf-2", index["paths"])
        lds = {}
        for f in pages:
            html = f.read_text()
            self.assertIn(f'<link rel="canonical" href="{SITE}/jobs/{f.stem}">', html)
            self.assertIn('rel="noopener nofollow"', html)
            blocks = [json.loads(chunk.split("</script>", 1)[0])
                      for chunk in html.split('<script type="application/ld+json">')[1:]]
            postings = [b for b in blocks if b.get("@type") == "JobPosting"]
            if postings:
                lds[f.stem] = postings[0]
        self.assertTrue(lds)
        for stem, ld in lds.items():
            for field in ("title", "description", "datePosted", "validThrough", "hiringOrganization"):
                self.assertTrue(ld.get(field), (stem, field))
            self.assertIs(ld["directApply"], False)
            self.assertGreater(ld["validThrough"], ld["datePosted"])
            self.assertEqual(jobdata.to_ts(ld["validThrough"]) - jobdata.to_ts(ld["datePosted"]), 30 * 86400)
            self.assertEqual(ld["url"], f"{SITE}/jobs/{stem}")
            if ld.get("jobLocationType") == "TELECOMMUTE":
                self.assertTrue(ld["applicantLocationRequirements"], stem)
            else:
                self.assertIn("jobLocation", ld, stem)
            self.assertNotEqual(ld.get("employmentType"), "FULL_TIME")   # never guessed
        scapia = next(ld for ld in lds.values() if ld["hiringOrganization"]["name"] == "Scapia")
        self.assertEqual(scapia["baseSalary"]["currency"], "INR")
        self.assertEqual(scapia["baseSalary"]["value"]["minValue"], 2500000)
        self.assertEqual(scapia["jobLocation"]["address"]["addressCountry"], "IN")
        self.assertEqual(scapia["datePosted"], "2026-12-09T00:00:00+00:00")
        remote = [ld for ld in lds.values() if ld.get("jobLocationType") == "TELECOMMUTE"]
        self.assertTrue(remote)
        self.assertEqual(remote[0]["applicantLocationRequirements"][0]["name"], "US")   # "Remote - US"
        # "Remote" with no country and "Location not specified" can't meet Google's rules: no JSON-LD
        for stem, job in index["by_slug"].items():
            if job["location"] in ("Remote", "Location not specified"):
                self.assertNotIn(stem, lds)

    def test_cards_link_to_detail_pages_or_apply_urls(self):
        home = (self.dist / "index.html").read_text()
        index = jobdata.detail_index()
        for job in sourcer.search_jobs():
            path = index["paths"].get(job["id"])
            if path:
                self.assertIn(f'<a href="{path}">', home)
            else:
                self.assertIn(f'<a href="{job["url"].replace("&", "&amp;")}" target="_blank" rel="noopener nofollow">', home)
        self.assertIn('data-ts="', home)
        self.assertIn("5-8 yrs", home)
        self.assertIn("₹25-40 LPA", home)
        self.assertIn("Found ", home)

    def test_job_sitemap_lists_every_detail_page(self):
        locs = build_static.LOC_RE.findall((self.dist / "sitemap-jobs.xml").read_text())
        self.assertEqual(len(locs), 20)
        self.assertEqual({loc[len(SITE) + len("/jobs/"):] for loc in locs},
                         {f.stem for f in (self.dist / "jobs").glob("*.html")})
        self.assertIn("<lastmod>2026-12-09</lastmod>", (self.dist / "sitemap-jobs.xml").read_text())

    def test_detail_pages_are_byte_identical_a_day_later(self):
        """Nightly rebuilds re-upload only new/changed job pages: nothing in them depends on the build."""
        conn = sourcer._connect(self.db)
        conn.execute("UPDATE meta SET value = '2026-12-13T21:30:00+00:00' WHERE key = 'last_sync'")
        conn.commit()
        conn.close()
        try:
            with mock.patch("time.time", return_value=BUILD_NOW + 86400):
                later = build_static.build(self.tmp / "dist-later", today=date(2026, 12, 13))
        finally:
            conn = sourcer._connect(self.db)
            conn.execute("UPDATE meta SET value = ? WHERE key = 'last_sync'", (self.last_sync,))
            conn.commit()
            conn.close()
        before = {f.name: f.read_bytes() for f in (self.dist / "jobs").glob("*.html")}
        after = {f.name: f.read_bytes() for f in (later / "jobs").glob("*.html")}
        self.assertEqual(set(before), set(after))
        self.assertEqual([n for n in before if before[n] != after[n]], [])
        self.assertNotEqual((self.dist / "index.html").read_bytes(), (later / "index.html").read_bytes())
        page = next(iter(before.values())).decode()
        self.assertNotIn("Last synced", page)
        self.assertNotIn(" ago<", page)           # absolute date server-side; jobs.js adds "3d ago"

    def test_build_fails_loudly_over_the_file_cap(self):
        with mock.patch.object(build_static, "MAX_FILES", 100):
            with self.assertRaises(SystemExit) as err:
                build_static.build(self.tmp / "dist-capped", today=date(2026, 12, 12))
        self.assertIn("lower JOB_PAGE_CAP", str(err.exception))
        self.assertFalse((self.tmp / "dist-capped").exists())
        self.assertLessEqual(len([f for f in self.dist.rglob("*") if f.is_file()]), build_static.MAX_FILES)


if __name__ == "__main__":
    unittest.main()
