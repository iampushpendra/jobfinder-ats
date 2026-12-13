"""SEO 5.1 tests: reports aggregates, history, canonical host, worker redirect, JobPosting fields. No network."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from app import jobdata, reports, site_url

HERE = Path(__file__).resolve().parent


def job(i, company="Acme", title="Software Engineer", geo=" ca san-francisco ", pay=None, visa=None,
        workplace=None, location="San Francisco, CA", posted="2026-12-10T00:00:00+00:00", unit="YEAR"):
    return {"id": str(i), "company": company, "title": title, "location": location, "function": "",
            "url": f"https://x.example/{i}", "source": "lever", "fortune500": company == "Acme",
            "posted": posted, "first_seen": "2026-12-11T00:00:00+00:00", "date_kind": "posted", "geo": geo,
            "workplace": workplace, "salary_min": pay[0] if pay else None, "salary_max": pay[1] if pay else None,
            "salary_unit": unit if pay else None, "visa": visa, "has_desc": True}


JOBS = ([job(i, pay=(100000 + i * 10000, 150000 + i * 10000), visa="yes" if i < 2 else None) for i in range(6)]
        + [job(10 + i, company="Beta", geo=" tx austin ", location="Austin, TX", visa="no") for i in range(4)]
        + [job(20, company="Beta", title="Product Manager", geo=" remote ", location="Remote - US",
               workplace="remote", pay=(50, 60), unit="HOUR")])


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self.s = reports.summarize(JOBS, "2026-12-13T17:00:00+00:00", [])

    def test_totals(self):
        t = self.s["totals"]
        self.assertEqual((t["jobs"], t["companies"], t["with_pay"], t["visa_yes"], t["visa_no"], t["remote"]),
                         (11, 2, 7, 2, 4, 1))
        self.assertEqual(t["as_of"], "2026-12-13")
        # CA has a posting law in force, TX doesn't; the remote job names no state.
        self.assertEqual(t["pay_in_law_states"]["law"], {"jobs": 6, "with_pay": 6, "pay_pct": 100})
        self.assertEqual(t["pay_in_law_states"]["no-law"], {"jobs": 4, "with_pay": 0, "pay_pct": 0})
        self.assertEqual(t["pay_in_law_states"]["remote"]["jobs"], 1)

    def test_companies_states_roles(self):
        acme = next(c for c in self.s["companies"] if c["company"] == "Acme")
        self.assertEqual((acme["jobs"], acme["pay_pct"], acme["visa_yes"]), (6, 100, 2))
        self.assertEqual(acme["pay"]["n"], 6)
        self.assertEqual(acme["pay"]["median_k"], 150)        # midpoints 125..175K
        ca = next(r for r in self.s["states"] if r["state"] == "CA")
        self.assertTrue(ca["law_in_force"])
        self.assertEqual(ca["law_effective"], "2023-01-01")
        self.assertFalse(next(r for r in self.s["states"] if r["state"] == "TX")["law"])
        swe = next(r for r in self.s["roles"] if r["role"] == "software-engineer")
        self.assertEqual((swe["jobs"], swe["with_pay"]), (10, 6))
        self.assertEqual(swe["by_metro"][0]["metro"], "san-francisco")
        pm = next(r for r in self.s["roles"] if r["role"] == "product-manager")
        self.assertIsNone(pm["pay"])                           # 1 posting: below MIN_PAY_N, never published

    def test_hourly_pay_is_annualised(self):
        self.assertEqual(reports.annual_range(JOBS[-1]), (50 * 2080, 60 * 2080))

    def test_law_in_force_respects_dates(self):
        self.assertTrue(reports.law_in_force("ny", "2026-12-13"))
        self.assertFalse(reports.law_in_force("de", "2026-12-13"))   # Delaware: 2027
        self.assertFalse(reports.law_in_force("ma", "2025-10-01"))   # before Oct 29, 2025

    def test_open_data_files_carry_licence_and_parse(self):
        files = reports.open_data_files(self.s, "https://jobs.example.org")
        for name in ("companies", "states", "metros", "teams", "salaries", "history", "summary"):
            self.assertIn(f"/data/v1/{name}.csv", files)
            self.assertIn(f"/data/v1/{name}.json", files)
        data = json.loads(files["/data/v1/companies.json"][1])
        self.assertEqual(data["license"], "CC BY 4.0")
        self.assertIn("https://jobs.example.org/open-data", data["attribution"])
        self.assertEqual([r["company"] for r in data["rows"]], ["Acme", "Beta"])
        self.assertTrue(files["/data/v1/companies.csv"][1].startswith("company,key,fortune500,jobs"))
        idx = json.loads(files["/data/v1/index.json"][1])
        self.assertEqual(idx["widgets"]["badge"], "https://jobs.example.org/badges/{key}.svg")

    def test_charts_and_badges_are_svg(self):
        import xml.etree.ElementTree as ET
        for name, svg in reports.charts(self.s).items():
            ET.fromstring(svg)                                 # well-formed
            self.assertIn("<title", svg, name)
        badge = reports.badge_svg("Acme & Co is hiring", "1,234 open US roles")
        ET.fromstring(badge)
        self.assertIn("Acme &amp; Co is hiring", badge)

    def test_dataset_ld(self):
        ld = reports.dataset_ld("X", "d", "https://s/r", "2026-12-13", "https://s", ["/data/v1/a.csv"], ["k"], ["m"])
        self.assertEqual(ld["@type"], "Dataset")
        self.assertEqual(ld["license"], "https://creativecommons.org/licenses/by/4.0/")
        self.assertEqual(ld["distribution"][0], {"@type": "DataDownload", "encodingFormat": "text/csv",
                                                 "contentUrl": "https://s/data/v1/a.csv"})


class HistoryTest(unittest.TestCase):
    def test_week_over_week_needs_a_snapshot_seven_days_back(self):
        s = reports.summarize(JOBS, "2026-12-13T17:00:00+00:00", [])
        rows = reports.snapshot_rows(s)
        self.assertEqual(rows[0], {"date": "2026-12-13", "dimension": "total", "key": "all", "jobs": 11, "with_pay": 7})
        self.assertIsNone(s["trend"]["base_date"])
        old = [dict(r, date="2026-12-06", jobs=r["jobs"] * 2) for r in rows]
        t = reports.trend(old + rows, date(2026, 12, 13), s["companies"], 11)
        self.assertEqual(t["base_date"], "2026-12-06")
        self.assertEqual(t["total_change"], {"from": 22, "to": 11, "pct": -50.0})
        self.assertEqual(t["series"], [("2026-12-06", 22), ("2026-12-13", 11)])
        self.assertEqual(t["companies"], [])                   # below MIN_COMPANY_JOBS: not ranked

    def test_record_snapshot_replaces_the_same_day(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            hist = tmp / "data" / "history.csv"
            dev = {"totals": {"jobs": 1, "with_pay": 0}, "families": [], "stacks": [{"slug": "go", "jobs": 1, "with_pay": 0}]}
            with mock.patch.object(reports.sourcer, "search_jobs", return_value=JOBS), \
                    mock.patch.object(reports, "dev_summary", return_value=dev), \
                    mock.patch.object(reports.sourcer, "counts", return_value={"last_sync": "2026-12-13T01:00:00+00:00"}):
                n = reports.record_snapshot(history_path=str(hist))
                reports.record_snapshot(history_path=str(hist))
            rows = reports.read_history(str(hist))
            self.assertEqual(len(rows), n)                     # re-running a night does not duplicate it
            self.assertEqual(rows[0]["date"], "2026-12-13")
            self.assertIn({"date": "2026-12-13", "dimension": "stack", "key": "go", "jobs": 1, "with_pay": 0}, rows)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CanonicalHostTest(unittest.TestCase):
    def test_site_url_precedence(self):
        with mock.patch.dict(os.environ, {"SITE_URL": "", "CANONICAL_HOST": "", "CF_PAGES_PROJECT": ""}):
            self.assertEqual(site_url(), "https://fortune500-jobs.loan-book.workers.dev")
        with mock.patch.dict(os.environ, {"SITE_URL": "", "CANONICAL_HOST": "jobs.example.com"}):
            self.assertEqual(site_url(), "https://jobs.example.com")
        with mock.patch.dict(os.environ, {"SITE_URL": "https://a.example/", "CANONICAL_HOST": "jobs.example.com"}):
            self.assertEqual(site_url(), "https://a.example")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_worker_redirects_workers_dev_only_when_enabled(self):
        script = """
        import(process.argv[1]).then(async (m) => {
          const out = [
            m.redirectFor('https://fortune500-jobs.loan-book.workers.dev/jobs/x?q=1', 'jobs.example.com'),
            m.redirectFor('https://fortune500-jobs.loan-book.workers.dev/jobs/x', ''),
            m.redirectFor('https://jobs.example.com/jobs/x', 'jobs.example.com'),
          ];
          const env = {CANONICAL_HOST: 'jobs.example.com', ASSETS: {fetch: () => new Response('asset')}};
          const r = await m.default.fetch(new Request('https://fortune500-jobs.loan-book.workers.dev/about'), env);
          out.push(r.status, r.headers.get('location'));
          const r2 = await m.default.fetch(new Request('https://jobs.example.com/about'), env);
          out.push(await r2.text());
          console.log(JSON.stringify(out));
        });
        """
        res = subprocess.run(["node", "--input-type=module", "-e", script.replace("process.argv[1]", json.dumps(
            (HERE / "worker" / "canonical.js").as_uri()))], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(res.stdout), ["https://jobs.example.com/jobs/x?q=1", None, None, 301,
                                                  "https://jobs.example.com/about", "asset"])


class JobPostingTest(unittest.TestCase):
    def test_employment_type_full_time_only_when_stated(self):
        self.assertEqual(jobdata.employment_type("Engineer", "<p>This is a full-time role.</p>"), "FULL_TIME")
        self.assertIsNone(jobdata.employment_type("Engineer", "<p>Full-time or part-time.</p>"))
        self.assertIsNone(jobdata.employment_type("Engineer", ""))
        self.assertEqual(jobdata.employment_type("Software Engineering Intern", "full-time"), "INTERN")

    def test_hiring_organization_same_as(self):
        j = job(1)
        v = jobdata.view(j, 1797076800, {"1": "/jobs/x-1"})
        ld = jobdata.job_posting_ld(j, v, "https://s", "<p>d</p>", "https://acme.example")
        self.assertEqual(ld["hiringOrganization"]["sameAs"], "https://acme.example")
        ld = jobdata.job_posting_ld(j, v, "https://s", "<p>d</p>")
        self.assertNotIn("sameAs", ld["hiringOrganization"])


if __name__ == "__main__":
    unittest.main()


class TechTest(unittest.TestCase):
    def test_families_from_tricky_titles(self):
        from app import tech
        cases = {
            "Senior Backend Software Engineer": "backend",
            "Staff Software Engineer, Payments": "software-engineering",
            "iOS Engineer": "mobile",
            "Senior Android Developer": "mobile",
            "Full-Stack Engineer 5": "full-stack",
            "Site Reliability Engineer": "devops-sre",
            "Platform Engineer, Kubernetes": "devops-sre",
            "Analytics Engineer": "data-engineering",
            "Machine Learning Engineer, Ranking": "ml-ai",
            "Application Security Engineer": "security",
            "SDET II": "qa",
            "Embedded Software Engineer": "embedded",
            "Firmware Engineer": "embedded",
            "Frontend Engineer, Design Systems": "frontend",
            "Software Development Engineer in Test": "qa",
            # Not software jobs:
            "Sales Engineer": None, "Solutions Engineer, Enterprise": None, "Customer Support Engineer": None,
            "Technical Recruiter, Software Engineering": None, "Mechanical Engineer": None,
            "Electrical Engineer": None, "Product Manager, Developer Platform": None, "Real Estate Developer": None,
            "Business Development Manager": None, "Developer Relations Advocate": None,
            "ASIC Design Verification Engineer": None, "Optics Reliability Engineer": None,
            "Registered Nurse": None, "Account Executive": None,
        }
        for title, want in cases.items():
            self.assertEqual(tech.family(title), want, title)

    def test_stacks_need_context_for_ambiguous_words(self):
        from app import tech
        s = tech.stacks
        self.assertEqual(s("Software Engineer", "<p>Strong Python and Go skills; AWS, Kubernetes.</p>"),
                         ["aws", "go", "kubernetes", "python"])
        self.assertEqual(s("Backend Engineer (Golang)"), ["go"])
        self.assertNotIn("go", s("Engineer", "<p>You will go above and beyond. Go-to person. Let's Go!</p>"))
        self.assertNotIn("go", s("Engineer", "<p>Ready to go, Python fans?</p>"))
        self.assertIn("go", s("Engineer", "<p>We write services in Java, Go and Rust.</p>"))
        self.assertNotIn("swift", s("Engineer", "<p>Swift decision making in a fast-paced team.</p>"))
        self.assertIn("swift", s("iOS Engineer", "<p>Build apps in Swift and SwiftUI.</p>"))
        self.assertNotIn("react", s("Engineer", "<p>Able to react quickly to incidents.</p>"))
        self.assertIn("react", s("Frontend Engineer", "<p>React and TypeScript.</p>"))
        self.assertNotIn("rust", s("Engineer", "<p>Prevent rust on pipelines. Rust Belt roots.</p>"))
        self.assertNotIn("java", s("Engineer", "<p>JavaScript only.</p>"))
        self.assertEqual(s("Engineer", "<p>JavaScript only.</p>"), ["javascript"])
        self.assertIn("cpp", s("Embedded Engineer", "<p>C/C++ on ARM.</p>"))
        self.assertEqual(s("Engineer", "<p>C and R experience.</p>"), [])     # plain C and R never count
        self.assertNotIn("spark", s("Engineer", "<p>Spark joy in customers.</p>"))
        self.assertIn("spark", s("Data Engineer", "<p>Spark, Kafka and Airflow pipelines.</p>"))
        self.assertIn("csharp", s("Engineer", "<p>C# and .NET Core.</p>"))
        self.assertNotIn("sql", s("Engineer", "<p>sequel</p>"))


class ShardEncodingTest(unittest.TestCase):
    """Shard v4: URL and id templates must give back exactly the stored values."""

    def row(self, jid, url, title, **kw):
        return dict({"id": jid, "url": url, "title": title, "company": "Co", "location": "Austin, TX",
                     "function": "", "source": "x", "fortune500": 0, "posted": "2026-12-01T00:00:00+00:00",
                     "first_seen": "2026-12-02T10:00:00+00:00", "date_kind": "posted", "geo": " tx ",
                     "visa": None, "salary_min": None, "salary_unit": None}, **kw)

    def test_round_trip_and_templates(self):
        from app import jobdata
        jobs = [
            self.row("wd-ms-PT-JR046651", "https://ms.wd5.myworkdayjobs.com/en-US/External/job/Alpharetta-Georgia/"
                     "Java-Developer---Identity---Access-Management_PT-JR046651",
                     "Java Developer - Identity & Access Management"),
            self.row("wd-visa-REF1", "https://visa.wd5.myworkdayjobs.com/job/X/Director--Other-Title_REF1", "Director, Data"),
            self.row("8440473", "https://www.riotgames.com/en/work-with-us/job/8440473?gh_jid=8440473", "Engineer"),
            self.row("amzn-10625252", "https://www.amazon.jobs/en/jobs/10625252/applied-scientist-ii-spiv-science",
                     "Applied Scientist II, (SPIV) Science"),
            self.row("apple-200697414-0157", "https://jobs.apple.com/en-us/details/200697414/devops-engineer",
                     "DevOps Engineer"),
            self.row("odd-1234", "https://example.com/jobs/1234?x=`^|", "Odd"),
            self.row("utf-5555", "https://example.com/jobs/5555/ingenieur", "Ingénieur logiciel"),
            self.row("short", "https://example.com/a/b", "Go", posted=None),
        ]
        dev = {"8440473": ("backend", ["go", "python"])}
        shard = jobdata.encode(jobs, dev=dev)
        back = jobdata.decode(shard)
        for j, b in zip(jobs, back):
            self.assertEqual((b["id"], b["url"], b["title"]), (j["id"], j["url"], j["title"]))
            self.assertEqual(b["first_seen"], jobdata.to_ts(j["first_seen"]))
            self.assertEqual(b["posted"], jobdata.to_ts(j["posted"]) or b["first_seen"])
        rows = shard["j"]
        self.assertEqual(rows[0][8], "^_`")                       # Workday: title slug + id
        self.assertEqual(rows[2][8], "`?gh_jid=`")
        self.assertEqual(rows[3][8], "|")                         # Amazon lowercase slug
        self.assertEqual(rows[5][7], -1)                          # marks already in the URL: stored as is
        self.assertEqual((back[2]["family"], back[2]["stacks"]), ("backend", ["python", "go"]))
        self.assertEqual((back[0]["family"], back[0]["stacks"]), ("", []))
        self.assertEqual(len(shard["t"]), 1)                      # one first_seen for the whole sync
        if shutil.which("node"):                                  # the browser decodes the same rows
            js = Path(__file__).parent / "static" / "jobs.js"
            out = subprocess.run(["node", "-e", "const js = require(process.argv[1]);"
                                  "console.log(JSON.stringify(js.decodeShard(JSON.parse(process.argv[2]))))",
                                  str(js), json.dumps(shard)], capture_output=True, text=True, check=True).stdout
            self.assertEqual(json.loads(out), json.loads(json.dumps(back)))
