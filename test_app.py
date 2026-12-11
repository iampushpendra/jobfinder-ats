"""Smoke tests — no network. Run with `python3 -m unittest test_app`."""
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
os.environ["AUTO_SYNC"] = "0"
os.environ["BLOG_DIR"] = os.path.join(TMP, "blog")  # keep committed posts out of the tests
os.environ.pop("OPENROUTER_API_KEY", None)

from app import blog, create_app, sourcer  # noqa: E402  (env must be set first)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
import daily_blog  # noqa: E402

# The repo's real jobfinder export would otherwise be loaded into every test sync.
sourcer.EXTERNAL_JSON = os.path.join(TMP, "no-jobfinder-export.json")

FAKE_COMPANIES = {"fakeco": {"name": "FakeCo", "ats": "fake", "slug": "fakeco", "fortune500": True}}


def fake_posts(slug, name, fortune500):
    return [
        {"id": "101", "company": name, "title": "Staff Engineer", "location": "Remote",
         "function": "Engineering", "url": "https://boards.example/101",
         "source": "fake", "fortune500": bool(fortune500), "posted": ""},
        {"id": "102", "company": name, "title": "Product Designer", "location": "London",
         "function": "Design", "url": "https://boards.example/102",
         "source": "fake", "fortune500": bool(fortune500), "posted": ""},
    ]


def setUpModule():
    sourcer.FETCHERS["fake"] = fake_posts
    sourcer.sync(companies=FAKE_COMPANIES)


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

        sourcer.FETCHERS["fake"] = lambda slug, name, f: [{
            "id": "101", "company": name, "title": "Staff Engineer", "location": "Remote",
            "function": "Engineering", "url": "https://boards.example/101",
            "source": "fake", "fortune500": True}]
        sourcer.sync(companies=FAKE_COMPANIES, path=other)
        self.assertEqual(sourcer.counts(other)["total"], 1)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()

    def test_index_renders(self):
        body = self.client.get("/").get_data(as_text=True)
        self.assertIn("let favorites = [];", body)
        self.assertIn("Fortune 500 roles", body)

    def test_static_css_is_served(self):
        self.assertEqual(self.client.get("/static/style.css").status_code, 200)

    def test_jobs_come_from_store(self):
        data = self.client.get("/api/jobs").get_json()
        self.assertEqual(data["count"], 2)
        self.assertTrue(all(j["url"].startswith("https://") for j in data["jobs"]))
        self.assertEqual(self.client.get("/api/jobs?function=design").get_json()["count"], 1)

    def test_demo_jobs_still_work(self):
        self.assertEqual(self.client.get("/api/jobs?demo=true").get_json()["count"], 7)

    def test_toggle_favorite_and_filter(self):
        first = self.client.post("/api/toggle-favorite", json={"job_id": 101}).get_json()
        self.assertEqual(first["favorite"], True)
        self.assertEqual(first["favorites"], ["101"])
        self.assertEqual(self.client.get("/api/jobs?favorite=true").get_json()["count"], 1)

        second = self.client.post("/api/toggle-favorite", json={"job_id": "101"}).get_json()
        self.assertEqual(second["favorite"], False)
        self.assertEqual(second["favorites"], [])

    def test_email_links_to_job_ids(self):
        self.client.post("/api/toggle-favorite", json={"job_id": "101"})
        data = self.client.post("/api/email-jobs", json={"job_ids": ["101"]}).get_json()
        self.assertEqual(data["jobs"], 1)
        self.assertTrue(data["mailto"].startswith("mailto:?subject=Job%20Recommendations"))
        self.assertIn("https://boards.example/101", data["mailto"].replace("%3A", ":").replace("%2F", "/"))

    def test_stats_endpoint(self):
        s = self.client.get("/api/stats").get_json()
        self.assertEqual(s["total"], 2)
        self.assertEqual(s["fortune500_jobs"], 2)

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
        body = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("<urlset", body)
        self.assertIn("/blog/apply-direct-greenhouse-linkedin", body)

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
        self.assertIn('<link rel="canonical" href="https://fortune-500-job-board.onrender.com/blog/'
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
        second = self.client.get("/blog?page=2").get_data(as_text=True)
        self.assertIn("Post number 0", second)
        self.assertIn("Job Search Tips", second)       # hand-written posts are older
        self.assertIn('<link rel="canonical" href="https://fortune-500-job-board.onrender.com/blog?page=2">',
                      second)
        self.assertEqual(self.client.get("/blog?page=3").status_code, 404)

    def test_sitemap_lists_markdown_posts_with_lastmod(self):
        write_post(self.dir, "2026-12-12", "pm-jobs-in-pune-december-2026", "pm-city:pune")
        body = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("<loc>https://fortune-500-job-board.onrender.com/blog/pm-jobs-in-pune-december-2026</loc>"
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
