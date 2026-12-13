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

from app import blog, jobdata, reports, sourcer  # noqa: E402
import build_static  # noqa: E402

SITE = "https://jobs.example.org"
DESC = ("<h2>About the role</h2><p>Build things &amp; ship them.</p><ul><li>Python</li><li>SQL</li></ul>"
        "<script>alert(1)</script><p><a href=\"javascript:alert(1)\">x</a></p>")
JOBS = [  # (title, function, location, US?, description, pay)
    ("Senior Product Manager", "", "San Francisco, CA", True,
     DESC + "<p>The base pay range is $150,000 - $200,000 per year. We sponsor H-1B visas.</p>", None),
    ("Group PM", "Product Management", "Bengaluru, Karnataka, India", False, None, None),
    ("Staff Software Engineer", "Engineering", "Pune, India", False, None, None),
    ("Backend Engineer", "", "Remote - US", True, "<p>Remote role.</p>", (120000, 160000, "YEAR")),
    ("Product Designer", "Design", "London, UK", False, None, None),
    ("Account Executive", "Sales", "New York, NY", True,
     "<p>We are unable to sponsor visas for this role.</p>", None),
    ("Data Scientist", "Data", "Remote", True, None, None),
    ("Site Reliability Engineer", "Infra", "Seattle, WA", True, None, None),
    ("Marketing Manager", "Marketing", "Austin, TX", True, "<p>Pay: $45 - $60 per hour.</p>", None),
    ("Program Manager", "TPM", "Dublin", False, None, None),
    ("Frontend Engineer", "Engineering", "Toronto, ON", False, None, None),
    ("Product Marketing Lead", "Marketing", "Brooklyn, NY", True, None, None),
    ("Recruiter", "People", "Location not specified", False, None, None),
    ("Software Engineer, New Grad", "Engineering", "Austin, Texas; London, UK", True, None, None),
    ("Data Engineer", "Data", "Hybrid - Palo Alto, CA", True, None, None),
]
US_PER_BOARD = sum(1 for j in JOBS if j[3])
TOTAL = 2 * US_PER_BOARD
NOW = 1796904000  # 2026-12-10T12:00:00Z
BUILD_NOW = 1797076800  # 2026-12-12T12:00:00Z
CRITERIA = [
    {}, {"q": "product manager"}, {"q": "Product-Manager", "loc": "bay area"}, {"loc": "sf"},
    {"q": "fakeco"}, {"q": "other engineer"}, {"q": "engineer", "sort": "recent"}, {"q": "marketing"},
    {"posted": 1}, {"posted": 3}, {"posted": 7}, {"posted": 30}, {"posted": 3, "q": "engineer"},
    {"exp": ["senior"]}, {"exp": ["lead", "director"]}, {"exp": ["intern"]}, {"exp": ["mid"]},
    {"mode": ["remote"]}, {"mode": ["hybrid", "onsite"]}, {"co": "other"},
    {"f500": True}, {"f500": True, "mode": ["remote"], "posted": 7}, {"loc": "nyc"}, {"loc": "New York"},
    {"loc": "tx"}, {"loc": "Texas"}, {"loc": "california"}, {"loc": "usa"}, {"loc": "brooklyn"},
    {"q": "nothing-matches-this"}, {"loc": "  remote  "}, {"pay": 100}, {"pay": 125}, {"pay": 200},
    {"visa": True}, {"visa": True, "pay": 100}, {"mode": ["hybrid"]},
    {"dev": True}, {"dev": True, "q": "engineer"}, {"fam": "software-engineering"}, {"stack": "python"},
]
QUERIES = [("", ""), ("product manager", ""), ("Product-Manager", "bay area"), ("", "SF"),
           ("", "san francisco"), ("engineer", ""), ("ENGINEERING", "remote"), ("sales representative", ""),
           ("devops engineer", ""), ("design", "london"), ("", "new york"), ("market", ""),
           ("nothing-matches", ""), ("", "  remote  "), ("", "TX"), ("", "seattle")]


def fake_board(cfg):
    return [{"id": f"{cfg['slug']}-{i}", "company": cfg["name"], "title": t, "function": f, "location": loc,
             "url": f"https://boards.example/{cfg['slug']}/jobs/{i}?src=x&a=b", "source": "fake",
             "fortune500": int(cfg.get("fortune500", True)), "posted": f"2026-12-{(i % 9) + 1:02d}T00:00:00+00:00",
             "raw_description": desc, "salary": pay, "workplace": "hybrid" if "Hybrid" in loc else None}
            for i, (t, f, loc, _, desc, pay) in enumerate(JOBS)]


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
                       mock.patch.object(jobdata, "JOB_PAGE_CAP", 12),
                       mock.patch.object(jobdata, "LOCATION_MIN_JOBS", 4),
                       mock.patch.dict(sourcer.FETCHERS, {"fake": fake_board}),
                       mock.patch.object(jobdata, "FIRST_SHARD_ROWS", 3),
                       mock.patch.object(jobdata, "SHARD_ROWS", 4),
                       mock.patch.object(reports, "DEV_MIN_JOBS", 2),
                       mock.patch.object(reports, "DEV_MIN_COMBO", 2)]
        for p in cls.patches:
            p.start()
        companies = {"fakeco": {"name": "FakeCo", "ats": "fake", "slug": "fakeco"},
                     "other": {"name": "Other Inc", "ats": "fake", "slug": "other", "fortune500": False}}
        cls.patches.append(mock.patch.dict(sourcer.COMPANIES, companies))
        cls.patches[-1].start()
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
        self.assertGreater(len(locs), 60)
        for loc in locs:
            self.assertTrue(loc.startswith(SITE), loc)
            self.assertIsNotNone(build_static.resolve(self.dist, loc[len(SITE):] or "/"), loc)
        for path in ("/", "/about", "/sourcer", "/blog", "/blog/page/2", "/blog/post-3",
                     "/companies/fakeco", "/roles/product-manager", "/locations/san-francisco", "/locations/texas",
                     "/locations/new-york", "/locations/remote", "/reports", "/reports/pay-transparency",
                     "/reports/visa-sponsorship", "/reports/hiring-index", "/reports/remote-work",
                     "/reports/salaries", "/open-data", "/embed-jobs"):
            self.assertIn(SITE + (path if path != "/" else "/"), locs)
        # Thin weekly digests (< WEEKLY_THIN_JOBS) and the embed frame are built but noindex and unlisted.
        self.assertNotIn(SITE + "/weekly/2026-12-07", locs)
        self.assertIn('content="noindex, follow"', (self.dist / "weekly" / "2026-12-07.html").read_text())
        self.assertNotIn(SITE + "/embed", locs)
        self.assertIn('content="noindex, follow"', (self.dist / "embed.html").read_text())
        for gone in ("/companies/stripe", "/locations/bengaluru", "/locations/london", "/locations/seattle",
                     "/locations/denver"):
            self.assertNotIn(SITE + gone, locs)    # no US jobs / too few: no page, nothing in the sitemap

    def test_report_pages_have_dataset_ld_cite_box_and_charts(self):
        for slug in ("pay-transparency", "visa-sponsorship", "hiring-index", "remote-work", "salaries"):
            html = (self.dist / "reports" / f"{slug}.html").read_text()
            blocks = [json.loads(chunk.split("</script>", 1)[0])
                      for chunk in html.split('<script type="application/ld+json">')[1:]]
            types = [b.get("@type") for b in blocks]
            self.assertIn("Dataset", types, slug)
            self.assertIn("BreadcrumbList", types, slug)
            ds = next(b for b in blocks if b.get("@type") == "Dataset")
            self.assertEqual(ds["url"], f"{SITE}/reports/{slug}")
            self.assertTrue(all(d["contentUrl"].startswith(SITE + "/data/v1/") for d in ds["distribution"]))
            self.assertIn("Cite or embed this", html)
            self.assertIn(f'<a href="{SITE}/reports/{slug}">', html)       # ready-made attribution link
            self.assertIn("<svg", html)
            self.assertIn("Methodology", html)
        self.assertTrue((self.dist / "reports.html").is_file())
        self.assertTrue((self.dist / "open-data.html").is_file())
        self.assertIn("/charts/pay-transparency-by-state.svg", (self.dist / "reports" / "pay-transparency.html").read_text())

    def test_open_data_widgets_badges_and_headers(self):
        companies = json.loads((self.dist / "data" / "v1" / "companies.json").read_text())
        self.assertEqual({r["company"] for r in companies["rows"]}, {"FakeCo", "Other Inc"})
        self.assertEqual(companies["license"], "CC BY 4.0")
        self.assertTrue((self.dist / "data" / "v1" / "companies.csv").read_text().startswith("company,"))
        feed = json.loads((self.dist / "data" / "v1" / "jobs" / "company" / "fakeco.json").read_text())
        self.assertEqual(feed["total"], TOTAL // 2)
        self.assertLessEqual(len(feed["jobs"]), 10)
        self.assertTrue(all(j["url"].startswith(SITE + "/") for j in feed["jobs"]))   # links back to us
        self.assertTrue((self.dist / "data" / "v1" / "jobs" / "location" / "remote.json").is_file())
        badge = (self.dist / "badges" / "fakeco.svg").read_text()
        self.assertIn(f"FakeCo is hiring", badge)
        self.assertIn(f"{TOTAL // 2} open US roles", badge)
        self.assertFalse((self.dist / "badges" / "stripe.svg").exists())            # no US jobs: no badge
        headers = (self.dist / "_headers").read_text()
        self.assertIn("/data/v1/*\n  Access-Control-Allow-Origin: *", headers)
        self.assertIn("/static/widget.js", headers)
        self.assertTrue((self.dist / "static" / "widget.js").is_file())
        embed = (self.dist / "embed-jobs.html").read_text()
        self.assertIn("data-f5-jobs", embed)

    def test_site_wide_structured_data_and_meta(self):
        home = (self.dist / "index.html").read_text()
        graph = json.loads(home.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0])["@graph"]
        org, site = graph
        self.assertEqual(org["@type"], "Organization")
        self.assertEqual(site["potentialAction"]["target"]["urlTemplate"], f"{SITE}/?q={{search_term_string}}")
        self.assertIn(f'<meta property="og:image" content="{SITE}/static/og-default.png">', home)
        self.assertNotIn("@import", (self.dist / "static" / "style.css").read_text())
        company = (self.dist / "companies" / "fakeco.html").read_text()
        self.assertIn('"@type": "BreadcrumbList"', company)
        self.assertIn('id="hiring-data"', company)
        self.assertIn(f"{SITE}/badges/fakeco.svg", company)
        not_found = (self.dist / "404.html").read_text()
        self.assertNotIn('rel="canonical"', not_found)
        self.assertIn('content="noindex"', not_found)

    def test_dev_pages(self):
        hub = (self.dist / "dev.html").read_text()
        self.assertIn("Software engineering jobs in the US", hub)
        self.assertIn("Not a developer?", hub)                                   # everything else one click away
        self.assertTrue((self.dist / "dev" / "devops-sre.html").is_file())        # SRE x 2 boards
        self.assertTrue((self.dist / "dev" / "data-engineering.html").is_file())
        self.assertFalse((self.dist / "dev" / "backend.html").exists())            # /roles/backend-engineer covers it
        self.assertTrue((self.dist / "dev" / "remote.html").is_file())
        sre = (self.dist / "dev" / "devops-sre.html").read_text()
        self.assertIn("DevOps, SRE &amp; Platform Engineer Jobs in the US", sre)
        self.assertIn('"@type": "BreadcrumbList"', sre)
        self.assertTrue((self.dist / "dev" / "data-engineering" / "san-francisco.html").is_file())   # family x metro
        self.assertFalse((self.dist / "dev" / "devops-sre" / "seattle.html").exists())   # no Seattle page: no combo
        for slug in ("developer-pay", "stack-demand", "dev-visa-sponsorship", "dev-remote"):
            self.assertIn("Dataset", (self.dist / "reports" / f"{slug}.html").read_text())
        self.assertTrue((self.dist / "data" / "v1" / "dev_stacks.csv").is_file())
        home = (self.dist / "index.html").read_text()
        self.assertIn('href="/dev"', home)
        self.assertIn("US software engineering jobs", home)

    def test_seo_audit_finds_no_duplicate_titles_or_bad_canonicals(self):
        # The fixture's markdown posts all share description "d"; everything else must be unique.
        problems = [p for p in build_static.seo_audit(self.dist) if not p.startswith("/blog/post-")]
        self.assertEqual(problems, [])

    def test_internal_links_resolve_without_redirects(self):
        self.assertEqual(build_static.check(self.dist), [])
        links = {link for _, link in build_static.internal_links(self.dist)}
        self.assertIn("/blog/page/2", links)
        self.assertFalse([l for l in links if "?page=" in l or l.startswith("/api/") or l.startswith("/admin")])

    def test_pages_files_and_special_files(self):
        for rel in ("index.html", "about.html", "blog.html", "blog/page/2.html", "companies/fakeco.html",
                    "404.html", "robots.txt", "sitemap.xml", "static/style.css", "static/jobs.js",
                    "google846fa3a21a23b5fc.html"):
            self.assertTrue((self.dist / rel).is_file(), rel)
        self.assertFalse((self.dist / "static" / "google846fa3a21a23b5fc.html").exists())
        self.assertIn("/google846fa3a21a23b5fc.html /google846fa3a21a23b5fc 200",
                      (self.dist / "_redirects").read_text())
        self.assertEqual(build_static.resolve(self.dist, "/google846fa3a21a23b5fc.html").name,
                         "google846fa3a21a23b5fc.html")
        self.assertIsNone(build_static.resolve(self.dist, "/companies/nope"))
        self.assertIsNone(build_static.resolve(self.dist, "/companies/stripe"))     # no US jobs: a plain 404
        self.assertIsNone(build_static.resolve(self.dist, "/locations/bengaluru"))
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
        self.assertEqual(feed["total"], TOTAL)
        self.assertEqual(sum(feed["shards"]), TOTAL)
        self.assertEqual(feed["shards"][:2], [3, 4])
        self.assertEqual(home.count('class="card job-card"'), TOTAL)  # fewer jobs than one page
        for word in ("India", "Bengaluru", "LPA", "Naukri", "LinkedIn"):
            self.assertNotIn(word, home)
        self.assertIn("$150K–$200K a year", home)
        self.assertIn("Sponsors visa", home)
        self.assertNotIn("About the role", home)               # descriptions never ship on the home page

    def test_json_shards_round_trip(self):
        files = sorted((self.dist / "data").glob("jobs-*.json"), key=lambda f: int(f.stem.split("-")[1]))
        self.assertEqual(len(files), len(json.loads((self.dist / "index.html").read_text().split(
            "window.JOB_FEED = ", 1)[1].split(";</script>", 1)[0])["shards"]))
        decoded = [j for f in files for j in jobdata.decode(json.loads(f.read_text()))]
        keys = ("id", "title", "company", "location", "function", "source", "url", "fortune500", "geo", "visa")
        expected = [{k: (j[k] or "") if k in ("geo", "visa") else j[k] for k in keys} for j in sourcer.search_jobs()]
        for e in expected:
            e["geo"] = e["geo"].strip()
        self.assertEqual([{k: j[k] for k in keys} for j in decoded], expected)  # same rows, same order
        by_id = {j["id"]: j for j in decoded}
        self.assertEqual(by_id["fakeco-0"]["kind"], "posted")
        self.assertEqual((by_id["fakeco-0"]["pay_min"], by_id["fakeco-0"]["pay_max"], by_id["fakeco-0"]["pay_unit"]),
                         (150000, 200000, "YEAR"))
        self.assertEqual((by_id["fakeco-8"]["pay_min"], by_id["fakeco-8"]["pay_unit"]), (45, "HOUR"))
        self.assertEqual(by_id["fakeco-0"]["visa"], "yes")
        self.assertEqual(by_id["fakeco-5"]["visa"], "no")
        self.assertEqual(by_id["fakeco-14"]["mode"], "hybrid")
        self.assertEqual(by_id["fakeco-0"]["geo"], "ca san-francisco")
        self.assertEqual(by_id["fakeco-11"]["geo"], "new-york ny")      # Brooklyn
        self.assertEqual(sum(1 for j in decoded if j["key"]), 12)  # JOB_PAGE_CAP
        shard = json.loads(files[1].read_text())
        self.assertEqual(set(shard), {"v", "c", "l", "f", "s", "u", "b", "g", "p", "t", "d", "k", "j"})
        self.assertEqual(shard["v"], 4)
        stored = {j["id"]: j for j in sourcer.search_jobs()}
        for j in decoded:   # dates survive the first_seen table and posted delta
            self.assertEqual(j["first_seen"], jobdata.to_ts(stored[j["id"]]["first_seen"]))
            self.assertEqual(j["posted"], jobdata.to_ts(stored[j["id"]].get("posted")) or j["first_seen"])
        for f in files:
            self.assertNotIn("About the role", f.read_text())       # no descriptions in shards

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_browser_filters_match_the_server_rules(self):
        script = """
        const fs = require('fs'), path = require('path');
        const {expand, whereMatch, decodeShard} = require(process.argv[1]);
        const dist = process.argv[2], queries = JSON.parse(process.argv[3]);
        const home = fs.readFileSync(path.join(dist, 'index.html'), 'utf8');
        const feed = JSON.parse(home.split('window.JOB_FEED = ')[1].split(';</script>')[0]);
        const jobs = feed.shards.flatMap((_, i) =>
            decodeShard(JSON.parse(fs.readFileSync(path.join(dist, 'data', `jobs-${i}.json`), 'utf8'))));
        console.log(JSON.stringify(queries.map(([f, l]) => {
            const fn = expand(f, feed.roles);
            return jobs.filter(j => (!fn.length || fn.some(x => (j.function || '').toLowerCase().includes(x)
                || (j.title || '').toLowerCase().includes(x))) && whereMatch(j, l, feed.locations, feed.usWide))
                .map(j => j.id);
        })));
        """
        out = subprocess.run(["node", "-e", script, str(HERE / "static" / "jobs.js"), str(self.dist),
                              json.dumps(QUERIES)], capture_output=True, text=True, check=True).stdout
        browser = json.loads(out)
        for (f, l), ids in zip(QUERIES, browser):
            server = [j["id"] for j in jobdata.filter_jobs(f, l)]
            self.assertEqual(ids, server, (f, l))
        by_query = dict(zip(QUERIES, browser))
        self.assertEqual(len(by_query[("", "SF")]), 4)               # San Francisco + Palo Alto, two companies
        self.assertEqual(by_query[("", "SF")], by_query[("", "san francisco")])
        self.assertEqual(len(by_query[("", "new york")]), 4)         # Manhattan + Brooklyn
        self.assertEqual(len(by_query[("", "TX")]), 4)               # Austin, TX + Austin, Texas
        self.assertEqual(by_query[("design", "london")], [])         # never stored
        self.assertEqual(len(by_query[("product manager", "")]), 2)  # title or "Product Management"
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
        const ctx = {roles: feed.roles, locations: feed.locations, usWide: feed.usWide, levels: js.compileLevels(feed.levels)};
        const full = c => Object.assign({q: '', loc: '', posted: 0, exp: [], mode: [], co: '', f500: false, pay: 0,
                                         visa: false, sort: ''}, c);
        console.log(JSON.stringify(crits.map(c => js.filterJobs(jobs, full(c), now, ctx).map(j => j.id))));
        """
        browser = self.node(script, json.dumps(CRITERIA), str(NOW))
        jobs = self.all_jobs()
        for crit, ids in zip(CRITERIA, browser):
            self.assertEqual(ids, [j["id"] for j in jobdata.filter_rows(jobs, crit, NOW)], crit)
        got = dict(zip(map(json.dumps, CRITERIA), browser))
        self.assertEqual(len(got[json.dumps({})]), TOTAL)
        windows = [len(got[json.dumps({"posted": d})]) for d in (1, 3, 7, 30)]
        self.assertEqual(windows, sorted(windows))           # wider window, more jobs
        self.assertLess(windows[0], windows[2])
        self.assertLess(windows[2], windows[3])
        self.assertEqual(got[json.dumps({"loc": "nyc"})], got[json.dumps({"loc": "New York"})])
        self.assertEqual(len(got[json.dumps({"loc": "nyc"})]), 4)
        self.assertEqual(got[json.dumps({"loc": "tx"})], got[json.dumps({"loc": "Texas"})])
        self.assertEqual(len(got[json.dumps({"loc": "usa"})]), TOTAL)
        self.assertEqual(len(got[json.dumps({"loc": "brooklyn"})]), 2)          # plain text
        self.assertIn("fakeco-13", got[json.dumps({"exp": ["intern"]})])     # New Grad -> entry level
        self.assertTrue(got[json.dumps({"q": "fakeco"})])            # keyword matches the company
        self.assertNotIn("other-0", got[json.dumps({"f500": True})])
        self.assertEqual(sorted(got[json.dumps({"pay": 100})]), ["fakeco-0", "fakeco-3", "fakeco-8",
                                                                 "other-0", "other-3", "other-8"])  # $60/h = $124.8K
        self.assertEqual(sorted(got[json.dumps({"pay": 200})]), ["fakeco-0", "other-0"])
        self.assertEqual(sorted(got[json.dumps({"visa": True})]), ["fakeco-0", "other-0"])
        self.assertEqual(sorted(got[json.dumps({"mode": ["hybrid"]})]), ["fakeco-14", "other-14"])
        titles = {j["id"]: j["title"] for j in jobs}
        rel = got[json.dumps({"q": "marketing"})]
        self.assertIn("marketing", titles[rel[0]].lower())   # relevance: title matches before function-only ones

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_date_labels_and_derived_fields_match_python(self):
        titles = [t for t, *_ in JOBS] + ["Associate Director, Product", "Head of Product", "Sr. Staff Engineer",
                                           "Product Manager Intern", "APM", "VP Engineering", "Software Engineer III",
                                           "Lead Generation", "Remote Sensing Analyst", "Chief of Staff", "Staffing Partner"]
        locs = [j[2] for j in JOBS] + ["Hybrid - Denver, CO", "3 Locations", "", "Work from home", "Anywhere"]
        stamps = [(k, NOW - secs) for k in ("posted", "updated", "found")
                  for secs in (0, 3600, 86399, 86400, 3 * 86400 + 5, 29 * 86400, 30 * 86400, 400 * 86400, -500)]
        pays = [[120000, 160000, "YEAR"], [150000, None, "YEAR"], [150000, 150000, "YEAR"], [None, None, ""],
                [45, 60, "HOUR"], [18.5, 22.75, "HOUR"], [1200000, 1500000, "YEAR"], [950, 1000, "YEAR"],
                [60000.5, 80000, "YEAR"], [100000, 200000, ""]]
        workplaces = [None, "remote", "hybrid", "onsite", ""]
        script = """
        const js = require(process.argv[1]);
        const [titles, locs, stamps, pays, workplaces, now, levels] = JSON.parse(process.argv[3]);
        const rules = js.compileLevels(levels);
        console.log(JSON.stringify({
            labels: stamps.map(([k, ts]) => js.dateLabel(k, ts, now)),
            levels: titles.map(t => js.level(t, rules)),
            modes: locs.flatMap(l => titles.slice(0, 3).flatMap(t => workplaces.map(w => js.workMode(t, l, w)))),
            pay: pays.map(([a, b, u]) => js.payText(a, b, u)),
            paths: titles.map((t, i) => js.detailPath(t, locs[i % locs.length], 'abc123')),
        }));
        """
        out = self.node(script, json.dumps([titles, locs, stamps, pays, workplaces, NOW, jobdata.LEVEL_RULES]))
        self.assertEqual(out["labels"], [jobdata.date_label(k, ts, NOW) for k, ts in stamps])
        self.assertEqual(out["levels"], [jobdata.level(t) for t in titles])
        self.assertEqual(out["modes"], [jobdata.work_mode(t, l, w) for l in locs for t in titles[:3] for w in workplaces])
        from app import enrich
        self.assertEqual(out["pay"], [enrich.salary_text(a, b, u or None) for a, b, u in pays])
        self.assertEqual(out["pay"][:5], ["$120K–$160K a year", "$150K a year", "$150K a year", "", "$45–$60 an hour"])
        self.assertEqual(out["paths"], [jobdata.detail_path(t, locs[i % len(locs)], "abc123")
                                        for i, t in enumerate(titles)])
        self.assertEqual(out["labels"][:9], ["Posted today", "Posted today", "Posted today", "Posted 1d ago",
                                             "Posted 3d ago", "Posted 29d ago", "Posted 30+ days ago",
                                             "Posted 30+ days ago", "Posted today"])
        self.assertEqual(out["labels"][9], "Updated today")
        self.assertEqual(out["labels"][22], "Found 3d ago")

    def test_dev_shards_hold_the_software_jobs(self):
        feed = json.loads((self.dist / "index.html").read_text().split(
            "window.JOB_FEED = ", 1)[1].split(";</script>", 1)[0])
        files = sorted((self.dist / "data").glob("dev-*.json"), key=lambda f: int(f.stem.split("-")[1]))
        self.assertEqual(len(files), len(feed["devShards"]))
        dev = [j for f in files for j in jobdata.decode(json.loads(f.read_text()))]
        everything = self.all_jobs()
        self.assertTrue(dev)
        self.assertEqual(len(dev), feed["devTotal"])
        self.assertEqual(dev, [j for j in everything if j["family"]])   # same rows, same order, same fields
        self.assertLess(len(dev), len(everything))
        for crit in ({"dev": True}, {"stack": "python"}, {"fam": "software-engineering", "q": "engineer"}):
            self.assertEqual(jobdata.filter_rows(dev, crit, NOW), jobdata.filter_rows(everything, crit, NOW))
        self.assertIn('id="stack"', (self.dist / "index.html").read_text())
        self.assertIn("python", [x[0] for x in feed["stacks"]])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_query_string_round_trip(self):
        script = """
        const js = require(process.argv[1]);
        const [crits, strings] = JSON.parse(process.argv[3]);
        const full = c => Object.assign({q: '', loc: '', posted: 0, exp: [], mode: [], co: '', f500: false, pay: 0,
                                         visa: false, dev: false, fam: '', stack: '', sort: '', view: ''}, c);
        console.log(JSON.stringify({
            crits: crits.map(c => js.parseQuery(js.buildQuery(full(c)))),
            strings: strings.map(s => js.buildQuery(js.parseQuery(s))),
        }));
        """
        crits = [{}, {"q": "senior product manager", "loc": "Bay Area", "posted": 7, "exp": ["senior", "lead"],
                      "mode": ["remote", "hybrid"], "co": "Stripe & Co", "f500": True, "pay": 150, "visa": True,
                      "sort": "recent", "view": "saved"},
                 {"q": "c++ / ml", "loc": "New York, NY"}, {"posted": 1}, {"view": "new"},
                 {"dev": True, "fam": "ml-ai", "stack": "python"}]
        strings = ["", "?dev=1&fam=backend&stack=go", "?dev=yes&fam=<b>&stack=Py thon", "?q=pm&loc=nyc&posted=3&exp=intern,mid&mode=onsite&co=Zeta&f500=1&pay=100&visa=1&sort=relevance&view=applied",
                   "?posted=5&exp=boss,senior,senior&mode=moon&f500=yes&pay=99&visa=yes&sort=random&view=everything",
                   "?q=++spaced++&loc="]
        out = self.node(script, json.dumps([crits, strings]))
        empty = {"q": "", "loc": "", "posted": 0, "exp": [], "mode": [], "co": "", "f500": False, "pay": 0, "visa": False,
                 "dev": False, "fam": "", "stack": "", "sort": "", "view": ""}
        for crit, back in zip(crits, out["crits"]):
            self.assertEqual(back, dict(empty, **crit))
        self.assertEqual(out["strings"], [
            "", "?dev=1&fam=backend&stack=go", "", "?q=pm&loc=nyc&posted=3&exp=intern,mid&mode=onsite&co=Zeta&f500=1&pay=100&visa=1&sort=relevance&view=applied",
            "?exp=senior", "?q=spaced"])

    def test_detail_pages_have_valid_job_posting_json_ld(self):
        pages = sorted((self.dist / "jobs").glob("*.html"))
        self.assertEqual(len(pages), 12)
        index = jobdata.detail_index()
        for i in (0, 3, 5, 8):                         # jobs with a description come first
            self.assertIn(f"fakeco-{i}", index["paths"])
            self.assertIn(f"other-{i}", index["paths"])
        lds = {}
        for f in pages:
            html = f.read_text()
            self.assertIn(f'<link rel="canonical" href="{SITE}/jobs/{f.stem}">', html)
            self.assertIn('rel="noopener nofollow"', html)
            blocks = [json.loads(chunk.split("</script>", 1)[0])
                      for chunk in html.split('<script type="application/ld+json">')[1:]]
            postings = [b for b in blocks if b.get("@type") == "JobPosting"]
            if "<h2>Job description</h2>" not in html:   # no description: no markup, noindex
                self.assertEqual(postings, [], f.stem)
                self.assertIn('<meta name="robots" content="noindex, follow">', html)
                continue
            self.assertEqual(len(postings), 1, f.stem)
            self.assertNotIn('content="noindex', html)
            self.assertEqual([b for b in blocks if b.get("@type") == "BreadcrumbList"][0]["itemListElement"][-1]["item"],
                             f"{SITE}/jobs/{f.stem}")
            lds[f.stem] = postings[0]
        for stem, ld in lds.items():
            for field in ("title", "description", "datePosted", "hiringOrganization"):
                self.assertTrue(ld.get(field), (stem, field))
            self.assertIs(ld["directApply"], False)
            self.assertNotIn("validThrough", ld)
            self.assertEqual(ld["url"], f"{SITE}/jobs/{stem}")
            if ld.get("jobLocationType") == "TELECOMMUTE":
                self.assertEqual(ld["applicantLocationRequirements"], {"@type": "Country", "name": "US"})
            else:
                places = ld["jobLocation"] if isinstance(ld["jobLocation"], list) else [ld["jobLocation"]]
                self.assertTrue(all(p["address"]["addressCountry"] == "US" for p in places), stem)
            self.assertNotEqual(ld.get("employmentType"), "FULL_TIME")   # never guessed
        by_id = {index["by_slug"][stem]["id"]: ld for stem, ld in lds.items()}
        pm = by_id["fakeco-0"]
        self.assertEqual(pm["baseSalary"], {"@type": "MonetaryAmount", "currency": "USD", "value": {
            "@type": "QuantitativeValue", "unitText": "YEAR", "minValue": 150000, "maxValue": 200000}})
        self.assertEqual(pm["jobLocation"]["address"], {"@type": "PostalAddress", "addressLocality": "San Francisco",
                                                        "addressRegion": "CA", "addressCountry": "US"})
        self.assertIn("<h3>About the role</h3>", pm["description"])
        self.assertNotIn("script", pm["description"])
        self.assertNotIn("javascript", pm["description"])
        self.assertEqual(by_id["fakeco-8"]["baseSalary"]["value"]["unitText"], "HOUR")
        self.assertEqual(by_id["fakeco-3"]["jobLocationType"], "TELECOMMUTE")

    def test_detail_page_shows_description_pay_visa_and_two_apply_buttons(self):
        index = jobdata.detail_index()
        html = (self.dist / (index["paths"]["fakeco-0"].lstrip("/") + ".html")).read_text()
        self.assertIn("<h2>Job description</h2>", html)
        self.assertIn("From FakeCo's careers page (boards.example)", html)
        self.assertIn("<li>Python</li>", html)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("javascript:", html)
        self.assertEqual(html.count('href="https://boards.example/fakeco/jobs/0?src=x&amp;a=b" target="_blank"'), 2)
        self.assertIn("$150K–$200K a year", html)
        self.assertIn("Sponsors visa", html)
        meta = html.split('<meta name="description" content="', 1)[1].split('"', 1)[0]
        self.assertTrue(meta.startswith("About the role Build things"), meta)
        self.assertLessEqual(len(meta), 170)
        no_desc = next(p for i, p in index["paths"].items() if i == "fakeco-6" or i == "other-6")
        plain = (self.dist / (no_desc.lstrip("/") + ".html")).read_text()
        self.assertNotIn("Job description", plain)
        self.assertIn("About this listing", plain)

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
        self.assertIn("$45–$60 an hour", home)
        self.assertIn("No visa sponsorship", home)

    def test_job_sitemap_lists_every_detail_page(self):
        locs = build_static.LOC_RE.findall((self.dist / "sitemap-jobs.xml").read_text())
        with_desc = {f.stem for f in (self.dist / "jobs").glob("*.html") if "<h2>Job description</h2>" in f.read_text()}
        self.assertEqual(len(with_desc), 8)       # pages without a description are noindex, not listed
        self.assertEqual({loc[len(SITE) + len("/jobs/"):] for loc in locs}, with_desc)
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
        with mock.patch.object(build_static, "MAX_FILES", 30):
            with self.assertRaises(SystemExit) as err:
                build_static.build(self.tmp / "dist-capped", today=date(2026, 12, 12))
        self.assertIn("lower JOB_PAGE_CAP", str(err.exception))
        self.assertFalse((self.tmp / "dist-capped").exists())
        self.assertLessEqual(len([f for f in self.dist.rglob("*") if f.is_file()]), build_static.MAX_FILES)


if __name__ == "__main__":
    unittest.main()
