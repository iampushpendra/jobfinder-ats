"""Growth features in the static build: curated job sitemap, private job URL list, RSS feeds,
job-level spreadsheet lists, free tools, fact-first hub ledes, and the indexing scripts' inputs."""
import csv
import io
import json
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import test_static
from app import create_app
import build_static  # noqa: E402  (test_static puts scripts/ on sys.path)
import google_indexing  # noqa: E402
import indexnow  # noqa: E402

SITE = test_static.SITE


class GrowthTest(unittest.TestCase):
    setUpClass = classmethod(test_static.StaticBuildTest.setUpClass.__func__)
    tearDownClass = classmethod(test_static.StaticBuildTest.tearDownClass.__func__)

    def test_job_urls_list_every_indexable_job_and_is_not_uploaded(self):
        lines = (self.dist / "job-urls.txt").read_text().splitlines()
        sitemap = set(build_static.LOC_RE.findall((self.dist / "sitemap-jobs.xml").read_text()))
        urls = {line.split("\t")[0] for line in lines}
        self.assertEqual(len(urls), 8)                     # pages with a description (see test_static)
        self.assertTrue(sitemap <= urls)
        self.assertEqual((self.dist / ".assetsignore").read_text(), "job-urls.txt\n")
        # both indexing scripts read the full list, not only the sitemap
        self.assertEqual(set(google_indexing.job_pages(self.dist)), urls)
        self.assertTrue(urls <= set(indexnow.pages(self.dist)))

    def test_job_sitemap_is_capped_with_pay_first(self):
        with mock.patch("app.SITEMAP_JOBS", 3):
            xml = create_app().test_client().get("/sitemap-jobs.xml").get_data(as_text=True)
        locs = build_static.LOC_RE.findall(xml)
        self.assertEqual(len(locs), 3)
        pages = [(self.dist / (loc[len(SITE) + 1:] + ".html")).read_text() for loc in locs]
        with_pay = ["baseSalary" in p for p in pages]
        self.assertEqual(with_pay, sorted(with_pay, reverse=True))   # pay-stated pages come first

    def test_rss_feeds_parse_and_are_linked(self):
        feeds = sorted((self.dist / "feeds").rglob("*.xml"))
        self.assertTrue(feeds)
        for f in feeds:
            items = ET.parse(f).getroot().findall("./channel/item")
            self.assertTrue(items, f)
        company = (self.dist / "companies" / "fakeco.html").read_text()
        self.assertIn(f'type="application/rss+xml" title="New jobs on this page" href="{SITE}/feeds/company/fakeco.xml"', company)
        self.assertIn("Access-Control-Allow-Origin", (self.dist / "_headers").read_text().split("/feeds/*")[1])

    def test_job_lists_for_spreadsheets(self):
        rows = list(csv.DictReader(io.StringIO((self.dist / "data/v1/visa_sponsor_jobs.csv").read_text())))
        self.assertTrue(rows)
        self.assertTrue(all(r["visa"] == "yes" for r in rows))
        self.assertTrue(all(r["url"].startswith(("http://", "https://")) for r in rows))
        new = json.loads((self.dist / "data/v1/new_jobs_with_pay.json").read_text())
        self.assertTrue(all(r["pay"] for r in new["rows"]))
        self.assertIn("=IMPORTDATA(", (self.dist / "open-data.html").read_text())

    def test_tools_pages(self):
        for path in ("tools.html", "tools/salary-check.html", "tools/visa-sponsor-check.html", "tools/resume-keyword-checker.html"):
            self.assertTrue((self.dist / path).exists(), path)
        visa = (self.dist / "tools/visa-sponsor-check.html").read_text()
        self.assertIn("FakeCo", visa)
        self.assertIn('"@type": "WebApplication"', visa)
        self.assertIn("/tools/salary-check", (self.dist / "sitemap-pages.xml").read_text())
        self.assertIn('href="/tools"', (self.dist / "index.html").read_text())

    def test_visa_company_pages(self):
        with mock.patch("app.VISA_MIN_STATEMENTS", 1):
            client = create_app().test_client()
            keys = [k for k in ("fakeco", "other") if client.get(f"/visa-sponsorship/{k}").status_code == 200]
            self.assertTrue(keys)
            html = client.get(f"/visa-sponsorship/{keys[0]}").get_data(as_text=True)
            self.assertIn("sponsor H-1B visas?</h1>", html)
            self.assertIn('"@type": "FAQPage"', html)
            self.assertIn(f"/visa-sponsorship/{keys[0]}", client.get("/sitemap-pages.xml").get_data(as_text=True))
            self.assertEqual(client.get("/visa-sponsorship/nope").status_code, 404)
        with mock.patch("app.VISA_MIN_STATEMENTS", 10 ** 6):   # thin: no page, not in the sitemap
            client = create_app().test_client()
            self.assertEqual(client.get(f"/visa-sponsorship/{keys[0]}").status_code, 404)

    def test_company_subpages_and_rich_company_page(self):
        from app import reports
        with mock.patch.object(reports, "SUB_MIN_JOBS", 1), mock.patch.object(reports, "SUB_MIN_PAY", 1):
            reports._SUB_CACHE.clear()
            client = create_app().test_client()
            subs = reports.company_subpages()["fakeco"]
            self.assertTrue(subs)
            for sub in subs:
                r = client.get(f"/companies/fakeco/{sub}")
                self.assertEqual(r.status_code, 200, sub)
                self.assertIn("FakeCo", r.get_data(as_text=True))
            self.assertEqual(client.get("/companies/fakeco/not-a-sub").status_code, 404)
            page = client.get("/companies/fakeco").get_data(as_text=True)
            self.assertIn(f'href="/companies/fakeco/{subs[0]}"', page)
            self.assertIn('"@type": "FAQPage"', page)
            self.assertIn("What FakeCo is hiring for", page)
            self.assertIn(f"/companies/fakeco/{subs[0]}<", client.get("/sitemap-pages.xml").get_data(as_text=True))
        reports._SUB_CACHE.clear()

    def test_compare_pages(self):
        from app import compare
        client = create_app().test_client()
        hub = client.get("/compare").get_data(as_text=True)
        for c in compare.COMPETITORS:
            self.assertIn(f'href="/compare/{c["slug"]}"', hub)
            html = client.get(f"/compare/{c['slug']}").get_data(as_text=True)
            self.assertIn(f"Fortune 500 Job Board vs {c['name']}", html)
            self.assertIn("When " + c["name"] + " is the better choice", html)
            for _, url in c["sources"]:
                self.assertIn(url, html)
        self.assertEqual(client.get("/compare/nope").status_code, 404)
        self.assertTrue((self.dist / "compare" / "indeed.html").exists())

    def test_hub_ledes_open_with_the_answer(self):
        company = (self.dist / "companies" / "fakeco.html").read_text()
        self.assertRegex(company, r'<p class="lede"><strong>FakeCo</strong> has <strong>[\d,]+\+? open US roles</strong> as of 20')

    def test_resume_keywords(self):
        import subprocess
        from pathlib import Path
        js = """const {check}=require('./static/resume-keywords.js');
const r=check('I wrote Python services and k8s jobs, and ran a data pipeline on Amazon Web Services. Going to R&D.','Python and SQL. Python on AWS with Kubernetes. SQL. Go above and beyond. Experience with Go is a plus. Data pipelines. Data pipelines. R&D team, R&D.');
console.log(JSON.stringify([r.found.map(k=>k.name).sort(),r.missing.map(k=>k.name).sort()]))"""
        out = subprocess.run(["node", "-e", js], cwd=Path(__file__).parent, capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [["AWS", "Kubernetes", "data pipeline", "python", "r&d"], ["Go", "sql"]])


if __name__ == "__main__":
    unittest.main()
