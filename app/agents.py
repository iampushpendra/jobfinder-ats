"""Files for AI agents: llms.txt, llms-full.txt, the OpenAPI spec, the MCP server card and the
filter context the Worker's search uses (/agent/feed.json).

The live endpoints (/mcp, /api/search, /api/job, and a Markdown copy of any page at <path>.md) are
served by the Worker in worker/; these files describe them and give the Worker the same filter
rules the home page uses, so the agent search and the site's search give the same answers.
"""
import json

from . import jobdata, reports

SERVER_NAME = "fortune500-jobs"
SERVER_TITLE = "Fortune 500 Job Board"
MCP_VERSION = "1.0.0"

TOOLS_SUMMARY = [
    ("search_jobs", "search open US jobs by keyword, location, company, remote/hybrid, visa sponsorship, "
                    "minimum pay, experience level, posting age and software stack"),
    ("get_job", "one job's full details and description, from its job page URL"),
    ("list_companies", "the companies we track, with open US roles, pay transparency, visa and remote share"),
    ("salary_data", "published pay quartiles by role and metro, from employers' own ranges"),
    ("market_summary", "headline totals: open roles, pay transparency, remote share, visa mentions, trend"),
]


def feed():
    """What worker/search.js needs to run static/jobs.js filterJobs(): the shard sizes and the
    role, location and level rules the home page embeds."""
    keys = jobdata.company_keys()
    return dict(jobdata.manifest(), asOf=reports.summary()["totals"]["as_of"], roles=jobdata.ROLE_GROUPS, locations=jobdata.LOCATION_GROUPS,
                usWide=sorted(jobdata.US_WIDE), levels=jobdata.LEVEL_RULES, companyPages=keys)


def _num(n):
    return f"{n:,}"


def _intro(base, t):
    return (f"# {SERVER_TITLE}\n\n"
            f"> Free, US-only job board for Fortune 500 and top tech companies: {_num(t['jobs'])} open US "
            f"postings from {t['companies']} employers, read nightly from the employers' own careers sites "
            f"(Greenhouse, Lever, Ashby, Workday, Amazon, Apple, Microsoft, Netflix). Every job links to the "
            f"employer's own application page. Data as of {t['as_of']}.\n\n"
            "Use it to answer questions like \"which Fortune 500 companies are hiring remote data engineers\", "
            "\"who sponsors H-1B visas for software engineers in Austin\" or \"what does a product manager earn "
            "in New York\". No sign-up, no key. Please link to the job or report page you used.\n\n"
            "## For agents\n\n"
            f"- [MCP server]({base}/mcp): Streamable HTTP, no auth. Tools: "
            + "; ".join(f"`{name}` ({desc})" for name, desc in TOOLS_SUMMARY) + ".\n"
            f"- [Search API]({base}/api/search?q=software+engineer&location=austin&limit=10): the same search "
            "as JSON over plain GET. Parameters: q, location, company, mode (remote|hybrid|onsite), visa=1, "
            "min_pay (thousands USD/yr), posted_days (1|3|7|30), level, software=1, fortune500=1, limit, offset.\n"
            f"- Job API: `{base}/api/job?url=<job_page URL>`, one job's details and description.\n"
            f"- [OpenAPI spec]({base}/openapi.json): both endpoints, for function calling and GPT Actions.\n"
            f"- Markdown: add `.md` to any page URL (for example [{base}/about.md]({base}/about.md), "
            f"[{base}/index.md]({base}/index.md) for the home page).\n"
            f"- [Full context]({base}/llms-full.txt): every company, location and report with its numbers.\n"
            f"- [Open data]({base}/open-data): CSV/JSON aggregates, CC BY 4.0.\n")


def _company_lines(base, s, limit=None):
    keys = jobdata.company_keys()
    rows = [c for c in s["companies"] if c["jobs"] and c["company"] in keys][:limit]
    out = []
    for c in rows:
        bits = [f"{_num(c['jobs'])} open US roles"]
        if c.get("pay_pct"):
            bits.append(f"{c['pay_pct']}% list pay")
        if c.get("pay_median_k"):
            bits.append(f"median ${c['pay_median_k']}K")
        if c.get("remote_pct"):
            bits.append(f"{c['remote_pct']}% remote")
        if c.get("visa_yes"):
            bits.append(f"{c['visa_yes']} mention visa sponsorship")
        out.append(f"- [{c['company']} jobs]({base}/companies/{keys[c['company']]}.md): " + ", ".join(bits))
    return out


def _location_lines(base, s):
    by_metro = {m["metro"]: m for m in s["metros"]}
    out = []
    for slug in jobdata.location_pages():
        name, tag = jobdata.LOCATION_SLUGS[slug]
        m = by_metro.get(tag)
        extra = f": {_num(m['jobs'])} roles, median pay ${m['pay_median_k']}K" if m and m.get("pay_median_k") else ""
        out.append(f"- [Jobs in {name}]({base}/locations/{slug}.md){extra}")
    return out


def llms_txt(base):
    s = reports.summary()
    t = s["totals"]
    lines = [_intro(base, t), "## Top companies\n"]
    lines += _company_lines(base, s, limit=40)
    lines += [f"- [All {t['companies']} companies with numbers]({base}/llms-full.txt)", "", "## Roles\n"]
    lines += [f"- [{name} jobs]({base}/roles/{slug}.md)" for slug, name in jobdata.ROLE_SLUGS.items()]
    lines += ["", "## Locations\n"] + _location_lines(base, s)[:30]
    lines += ["", "## Reports (cite these)\n"]
    lines += [f"- [{r['title']}]({base}/reports/{r['slug']}.md): {r['dek']}" for r in reports.REPORTS]
    lines += ["", "## Optional\n",
              f"- [Software engineering jobs]({base}/dev.md): by family, stack and metro",
              f"- [Blog]({base}/blog.md): weekly hiring round-ups",
              f"- [About and methodology]({base}/about.md)",
              f"- [RSS feed]({base}/feed.xml)", ""]
    return "\n".join(lines)


def llms_full_txt(base):
    s = reports.summary()
    t = s["totals"]
    lines = [_intro(base, t), "## Headline numbers\n",
             f"- Open US postings: {_num(t['jobs'])} at {t['companies']} companies "
             f"({_num(t['fortune500_jobs'])} at Fortune 500 companies)",
             f"- Posted in the last 7 days: {_num(t['posted_7d'])}",
             f"- Postings that publish pay: {t['pay_pct']}% ({_num(t['with_pay'])})",
             f"- Remote: {t['remote_pct']}% ({_num(t['remote'])}); hybrid {_num(t['hybrid'])}; on-site {_num(t['onsite'])}",
             f"- Say they sponsor visas: {_num(t['visa_yes'])}; say they don't: {_num(t['visa_no'])}", ""]
    law = t.get("pay_in_law_states") or {}
    if law.get("law") and law.get("no-law"):
        lines += [f"- Pay is listed on {law['law']['pay_pct']}% of postings in states with a pay transparency "
                  f"law and {law['no-law']['pay_pct']}% in states without one", ""]
    lines += ["## Companies\n"] + _company_lines(base, s) + [""]
    lines += ["## Locations\n"] + _location_lines(base, s) + [""]
    lines += ["## States\n"]
    lines += [f"- {r['name']}: {_num(r['jobs'])} roles, {r['pay_pct']}% list pay"
              + (f" (pay transparency law: {r['law']})" if r.get("law") else "") for r in s["states"]]
    lines += ["", "## Job functions\n"]
    lines += [f"- {r['team']}: {_num(r['jobs'])} roles, {r['pay_pct']}% list pay, {r['remote_pct']}% remote"
              + (f", median ${r['pay_median_k']}K" if r.get("pay_median_k") else "") for r in s["teams"]]
    lines += ["", "## Roles\n"]
    lines += [f"- [{name} jobs]({base}/roles/{slug}.md)" for slug, name in jobdata.ROLE_SLUGS.items()]
    lines += ["", "## Reports\n"]
    lines += [f"- [{r['title']}]({base}/reports/{r['slug']}.md): {r['dek']}" for r in reports.REPORTS]
    lines += ["", "## Open data (CC BY 4.0)\n", f"- [Catalogue]({base}/data/v1/index.json)"]
    lines += [f"- [{name}]({base}/data/v1/{name}.json)" for name in
              ("summary", "companies", "states", "metros", "teams", "salaries", "history", "dev_companies", "dev_stacks")]
    return "\n".join(lines) + "\n"


def _param(name, desc, schema, example=None):
    p = {"name": name, "in": "query", "required": False, "description": desc, "schema": schema}
    if example is not None:
        p["example"] = example
    return p


SEARCH_PARAMS = [
    _param("q", "Keywords or a role, matched against title, company and function. Role aliases work (\"pm\", \"swe\").",
           {"type": "string"}, "data engineer"),
    _param("location", "A US state (\"TX\", \"Texas\"), metro (\"bay area\", \"nyc\"), city, or \"remote\".",
           {"type": "string"}, "austin"),
    _param("company", "Company name or part of it.", {"type": "string"}, "Microsoft"),
    _param("mode", "Work arrangement.", {"type": "string", "enum": ["remote", "hybrid", "onsite"]}),
    _param("visa", "1: only postings that say they sponsor work visas.", {"type": "integer", "enum": [0, 1]}),
    _param("min_pay", "Minimum top of the published pay range, thousands of USD a year (hourly x 2,080).",
           {"type": "integer", "enum": [50, 75, 100, 125, 150, 200]}),
    _param("posted_days", "Only jobs posted in the last N days.", {"type": "integer", "enum": [1, 3, 7, 30]}),
    _param("level", "Experience level, from the title.",
           {"type": "string", "enum": [lv[0] for lv in jobdata.LEVELS]}),
    _param("software", "1: software engineering jobs only.", {"type": "integer", "enum": [0, 1]}),
    _param("stack", "A language/framework/cloud slug (software jobs), e.g. python, react, aws.", {"type": "string"}),
    _param("fortune500", "1: Fortune 500 employers only.", {"type": "integer", "enum": [0, 1]}),
    _param("limit", "Results to return (1-50, default 10).", {"type": "integer", "minimum": 1, "maximum": 50}),
    _param("offset", "Skip this many results (paging).", {"type": "integer", "minimum": 0}),
]

JOB_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "company": {"type": "string"}, "location": {"type": "string"},
        "work_mode": {"type": "string", "description": "remote, hybrid, onsite or empty when unknown"},
        "pay": {"type": "string", "description": "Published pay range, e.g. \"$120K–$160K a year\"; empty if none"},
        "visa_sponsorship": {"type": "string", "description": "yes, no or unknown, from the posting's text"},
        "posted": {"type": "string", "format": "date"},
        "fortune500": {"type": "boolean"},
        "job_page": {"type": "string", "description": "Our page for the job (description, details); null if none"},
        "apply_url": {"type": "string", "description": "The employer's own application page"},
    },
}


def openapi(base):
    return {
        "openapi": "3.1.0",
        "info": {"title": f"{SERVER_TITLE} API", "version": MCP_VERSION,
                 "description": "Search open US jobs at Fortune 500 and top tech companies, refreshed nightly from "
                                "employers' careers sites. No key. Please link to job_page or apply_url when you "
                                "show results. MCP server at /mcp; aggregates at /data/v1/index.json (CC BY 4.0).",
                 "license": {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/"}},
        "servers": [{"url": base}],
        "paths": {
            "/api/search": {"get": {
                "operationId": "searchJobs", "summary": "Search open US jobs",
                "description": "Newest first. `see_all` is the same search on the site.",
                "parameters": SEARCH_PARAMS,
                "responses": {"200": {"description": "Matching jobs", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {
                        "jobs": {"type": "array", "items": JOB_SCHEMA},
                        "more": {"type": "boolean", "description": "More results after these (use offset)"},
                        "see_all": {"type": "string", "description": "This search on the website"},
                        "as_of": {"type": "string"}}}}}}}}},
            "/api/job": {"get": {
                "operationId": "getJob", "summary": "One job's details and description",
                "parameters": [{"name": "url", "in": "query", "required": True,
                                "description": "The job_page URL (or its /jobs/... path) from searchJobs",
                                "schema": {"type": "string"}}],
                "responses": {"200": {"description": "The job", "content": {"application/json": {"schema": {
                    "type": "object", "properties": dict(JOB_SCHEMA["properties"], description={
                        "type": "string", "description": "Plain-text job description"})}}}},
                              "404": {"description": "No such job page"}}}},
        },
    }


def server_card(base):
    """MCP server card (/.well-known/mcp/server-card.json) for registries and clients that discover servers."""
    return {
        "$schema": "https://static.modelcontextprotocol.io/schemas/mcp-server-card/v1.json",
        "name": SERVER_NAME, "title": SERVER_TITLE, "version": MCP_VERSION,
        "description": "Search open US jobs at Fortune 500 and top tech companies: pay, visa sponsorship, "
                       "remote, salaries. Free, no auth, refreshed nightly.",
        "websiteUrl": base + "/agents",
        "remotes": [{"type": "streamable-http", "url": base + "/mcp"}],
        "capabilities": {"tools": {"listChanged": False}},
        "tools": [{"name": n, "description": d} for n, d in TOOLS_SUMMARY],
        "authentication": {"required": False},
    }


def files(base):
    """[(url path, file path, mimetype, make body)] the build writes; bodies are built on demand."""
    return [
        ("/llms.txt", "llms.txt", "text/plain", lambda: llms_txt(base)),
        ("/llms-full.txt", "llms-full.txt", "text/plain", lambda: llms_full_txt(base)),
        ("/openapi.json", "openapi.json", "application/json", lambda: json.dumps(openapi(base), indent=1)),
        ("/agent/feed.json", "agent/feed.json", "application/json",
         lambda: json.dumps(feed(), ensure_ascii=False, separators=(",", ":"))),
        ("/agent/server-card.json", "agent/server-card.json", "application/json",
         lambda: json.dumps(server_card(base), indent=1)),
    ]
