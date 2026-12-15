"""Agent layer tests (llms.txt, OpenAPI, MCP server, search API, Markdown pages) — no network.

Builds the same small static site as test_static.py, then runs the Worker (worker/index.js) under
node against it with worker/fake-assets.mjs standing in for Cloudflare's static assets.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

import test_static
from app import jobdata

HERE = Path(__file__).resolve().parent
SITE = test_static.SITE

# Runs a list of [path, body or null] requests through the Worker; prints [[status, type, text], ...].
RUNNER = """
console.log = () => {};
import { fakeAssets } from %(fake)s;
const { default: worker } = await import(%(index)s);
const env = { ASSETS: fakeAssets(%(dist)s), CANONICAL_HOST: '' };
const out = [];
for (const [path, body, accept] of %(reqs)s) {
  const init = body === null ? { headers: { Accept: accept || '*/*' } } : { method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' } };
  const res = await worker.fetch(new Request('%(site)s' + path, init), env);
  out.push([res.status, res.headers.get('content-type'), await res.text(), res.headers.get('location')]);
}
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class AgentLayerTest(unittest.TestCase):
    setUpClass = classmethod(test_static.StaticBuildTest.setUpClass.__func__)
    tearDownClass = classmethod(test_static.StaticBuildTest.tearDownClass.__func__)

    def worker(self, *reqs):
        script = RUNNER % {"fake": json.dumps((HERE / "worker" / "fake-assets.mjs").as_uri()),
                           "index": json.dumps((HERE / "worker" / "index.js").as_uri()),
                           "dist": json.dumps(str(self.dist)), "site": SITE,
                           "reqs": json.dumps([list(r) + [None] * (3 - len(r)) for r in reqs])}
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                             cwd=HERE, check=True)
        return json.loads(res.stdout)

    def rpc(self, method, params=None, rid=1):
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        return msg

    def call(self, name, args):
        (status, _, text, _), = self.worker(("/mcp", self.rpc("tools/call", {"name": name, "arguments": args})))
        self.assertEqual(status, 200)
        return json.loads(text)["result"]

    # ── Files the build writes ──────────────────────────────────────

    def test_llms_txt_openapi_feed_and_card(self):
        llms = (self.dist / "llms.txt").read_text()
        self.assertTrue(llms.startswith("# Fortune 500 Job Board\n\n> "))
        for needle in (SITE + "/mcp", SITE + "/api/search", SITE + "/openapi.json", SITE + "/llms-full.txt",
                       SITE + "/companies/fakeco.md", SITE + "/reports/pay-transparency.md"):
            self.assertIn(needle, llms)
        full = (self.dist / "llms-full.txt").read_text()
        self.assertIn("## Companies", full)
        self.assertIn("FakeCo jobs", full)
        spec = json.loads((self.dist / "openapi.json").read_text())
        self.assertEqual(spec["servers"], [{"url": SITE}])
        self.assertEqual(set(spec["paths"]), {"/api/search", "/api/job"})
        feed = json.loads((self.dist / "agent" / "feed.json").read_text())
        self.assertEqual(feed["shards"], jobdata.manifest()["shards"])
        self.assertTrue(feed["roles"] and feed["locations"] and feed["levels"] and feed["asOf"])
        card = json.loads((self.dist / "agent" / "server-card.json").read_text())
        self.assertEqual(card["remotes"], [{"type": "streamable-http", "url": SITE + "/mcp"}])
        self.assertIn("llms.txt", (self.dist / "robots.txt").read_text())
        home = (self.dist / "index.html").read_text()
        self.assertIn(f'<link rel="alternate" type="text/markdown" href="{SITE}/index.md">', home)
        self.assertIn('href="/agents"', home)
        self.assertIn(SITE + "/agents", (self.dist / "sitemap-pages.xml").read_text())
        self.assertIn(SITE + "/mcp", (self.dist / "agents.html").read_text())

    # ── MCP protocol ────────────────────────────────────────────────

    def test_mcp_handshake_and_tool_list(self):
        init, note, tools, bad, parse = self.worker(
            ("/mcp", self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "t", "version": "1"}})),
            ("/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}),
            ("/mcp", self.rpc("tools/list")),
            ("/mcp", self.rpc("nope")),
            ("/mcp", "{not json"))
        result = json.loads(init[2])["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "fortune500-jobs")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(note[0], 202)
        names = [t["name"] for t in json.loads(tools[2])["result"]["tools"]]
        self.assertEqual(names, ["search_jobs", "get_job", "list_companies", "salary_data", "market_summary"])
        self.assertEqual(json.loads(bad[2])["error"]["code"], -32601)
        self.assertEqual((parse[0], json.loads(parse[2])["error"]["code"]), (400, -32700))
        unknown = self.worker(("/mcp", self.rpc("initialize", {"protocolVersion": "1999-01-01"})))[0]
        self.assertEqual(json.loads(unknown[2])["result"]["protocolVersion"], "2025-11-25")
        get_html, get_api = self.worker(("/mcp", None, "text/html"), ("/mcp", None, "application/json"))
        self.assertEqual((get_html[0], get_html[3]), (302, SITE + "/agents"))
        self.assertEqual(get_api[0], 405)

    def test_search_matches_the_site_filters(self):
        decoded = [j for i in range(len(jobdata.manifest()["shards"]))
                   for j in jobdata.decode(json.loads((self.dist / "data" / f"jobs-{i}.json").read_text()))]
        for args, crit in (({}, {}), ({"query": "product manager"}, {"q": "product manager"}),
                           ({"location": "texas"}, {"loc": "texas"}), ({"visa_sponsorship": True}, {"visa": True}),
                           ({"work_mode": "remote", "company": "fakeco"}, {"mode": ["remote"], "co": "fakeco"}),
                           ({"min_salary_k": 130}, {"pay": 125})):
            res = self.call("search_jobs", dict(args, limit=50))["structuredContent"]
            want = [j for j in jobdata.filter_rows(decoded, dict(crit, sort="recent"), test_static.BUILD_NOW + 10**8)]
            # posted windows aside, the worker's results are the site's, newest first
            self.assertEqual([(j["title"], j["company"]) for j in res["jobs"]],
                             [(j["title"], j["company"]) for j in want][:50], args)
            self.assertFalse(res["more"])
            self.assertTrue(res["see_all"].startswith(SITE + "/"))
        page = self.call("search_jobs", {"limit": 2, "offset": 1})["structuredContent"]
        self.assertEqual(len(page["jobs"]), 2)
        self.assertTrue(page["more"])
        self.assertEqual(page["jobs"][0]["title"], decoded[1]["title"])
        job = self.call("search_jobs", {"visa_sponsorship": True})["structuredContent"]["jobs"][0]
        self.assertEqual(job["visa_sponsorship"], "yes")
        self.assertTrue(job["apply_url"].startswith("https://boards.example/"))

    def test_get_job_and_data_tools(self):
        with_page = next(j for j in self.call("search_jobs", {"limit": 50})["structuredContent"]["jobs"] if j["job_page"])
        res = self.call("get_job", {"job_url": with_page["job_page"]})["structuredContent"]
        self.assertEqual((res["title"], res["company"]), (with_page["title"], with_page["company"]))
        self.assertEqual(res["apply_url"], with_page["apply_url"])
        missing = self.call("get_job", {"job_url": SITE + "/jobs/no-such-job-123"})
        self.assertTrue(missing["isError"])
        companies = self.call("list_companies", {})["structuredContent"]["companies"]
        self.assertEqual({c["company"] for c in companies}, {"FakeCo", "Other Inc"})
        self.assertIn("totals", self.call("market_summary", {})["structuredContent"])
        self.assertIn("rows", self.call("salary_data", {"role": "product"})["structuredContent"])
        self.assertIn("-32602", json.dumps(self.worker(("/mcp", self.rpc("tools/call", {"name": "rm_rf"})))[0]))

    # ── Plain HTTP routes ───────────────────────────────────────────

    def test_search_api_markdown_and_card(self):
        search, job_api, nf, about, home, company, missing, card = self.worker(
            ("/api/search?q=engineer&limit=3",), ("/api/job?url=nope",), ("/api/nothing",),
            ("/about.md",), ("/index.md",), ("/companies/fakeco.md",), ("/no-such-page.md",),
            ("/.well-known/mcp/server-card.json",))
        self.assertEqual(search[0], 200)
        body = json.loads(search[2])
        self.assertEqual(len(body["jobs"]), 3)
        self.assertTrue(all("engineer" in j["title"].lower() for j in body["jobs"]))
        self.assertEqual((job_api[0], nf[0]), (404, 404))
        self.assertEqual(about[:2], [200, "text/markdown; charset=utf-8"])
        self.assertIn("# About Fortune 500 Job Board", about[2])
        self.assertIn(f"url: {SITE}/about", about[2])
        self.assertNotIn("<", about[2].split("---", 2)[2].replace("<job_page", ""))
        self.assertIn("url: " + SITE + "/\n", home[2])
        self.assertRegex(company[2], r"\n- \[[^\]]+\]\(https?://[^)]+\): FakeCo · ")
        self.assertEqual(missing[0], 404)
        self.assertEqual(json.loads(card[2])["name"], "fortune500-jobs")


if __name__ == "__main__":
    unittest.main()
