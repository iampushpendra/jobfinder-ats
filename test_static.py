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
                       mock.patch.object(sourcer, "EXTERNAL_JSON", str(cls.tmp / "none.json")),
                       mock.patch.dict(sourcer.FETCHERS, {"fake": fake_board}),
                       mock.patch.object(jobdata, "FIRST_SHARD_ROWS", 3),
                       mock.patch.object(jobdata, "SHARD_ROWS", 4)]
        for p in cls.patches:
            p.start()
        companies = {"fakeco": {"name": "FakeCo", "ats": "fake", "slug": "fakeco"},
                     "other": {"name": "Other Inc", "ats": "fake", "slug": "other"}}
        sourcer.sync(companies=companies, path=cls.db)
        cls.dist = build_static.build(cls.tmp / "dist", today=date(2026, 12, 12))

    @classmethod
    def tearDownClass(cls):
        for p in reversed(cls.patches):
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_sitemap_url_has_a_file(self):
        index = build_static.LOC_RE.findall((self.dist / "sitemap.xml").read_text())
        self.assertEqual(index, [SITE + "/sitemap-blog.xml", SITE + "/sitemap-pages.xml"])
        locs = [loc for name in ("sitemap-blog.xml", "sitemap-pages.xml")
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
        self.assertEqual(feed["total"], 26)
        self.assertEqual(feed["shards"], [3, 4, 4, 4, 4, 4, 3])
        self.assertEqual(home.count('class="card job-card"'), 26)  # fewer jobs than one page

    def test_json_shards_round_trip(self):
        files = sorted((self.dist / "data").glob("jobs-*.json"), key=lambda f: int(f.stem.split("-")[1]))
        self.assertEqual(len(files), 7)
        decoded = [j for f in files for j in jobdata.decode(json.loads(f.read_text()))]
        expected = [{k: j[k] for k in ("id", "title", "company", "location", "function", "source", "url",
                                       "fortune500")} for j in sourcer.search_jobs()]
        self.assertEqual(decoded, expected)  # same rows, same (home page) order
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
        self.assertEqual(len(by_query[("", "bengaluru")]), 4)       # Bangalore + Bengaluru, two companies
        self.assertEqual(by_query[("", "bengaluru")], by_query[("", "Bangalore")])
        self.assertEqual(len(by_query[("product manager", "")]), 4)  # title or "Product Management"
        self.assertEqual(len(by_query[("sales representative", "")]), 2)  # account executive alias


if __name__ == "__main__":
    unittest.main()
