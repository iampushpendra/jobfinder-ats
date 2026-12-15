# Agent distribution playbook (drafts only, owner approves every listing and post)

Status: 2026-12-15. **Nothing here has been submitted, posted or signed up for.** Each step that
creates an account, publishes a listing or posts publicly is for the owner to do or approve.

The idea (the Supabase playbook): be the thing an AI agent reaches for. Supabase shipped `llms.txt`
early, serves every docs page as Markdown, and runs a hosted MCP server that ChatGPT and Claude can
call; agents now create most new Supabase projects. For a job board the equivalent is: when someone asks
Claude or ChatGPT for jobs at big US companies, the answer comes from our data, with our links.

## What is live (5.2.0)

| Surface | URL |
|---|---|
| MCP server (Streamable HTTP, no auth, 5 read-only tools) | `/mcp` |
| Search API (GET, JSON, CORS) and OpenAPI 3.1 spec | `/api/search`, `/api/job`, `/openapi.json` |
| `llms.txt` / `llms-full.txt` | `/llms.txt`, `/llms-full.txt` |
| Markdown copy of every page | `<page>.md`, home is `/index.md` |
| MCP server card | `/.well-known/mcp/server-card.json` |
| Human docs page (link target for every listing) | `/agents` |
| MCP Registry manifest | `server.json` in this repo |

Usage shows up in Cloudflare Workers Logs (observability is on): each MCP `initialize` logs the client
name, each tool call its name and latency. Check weekly: Workers → fortune500-jobs → Logs, filter `mcp`.

## 1. MCP registries (in this order)

1. **Official MCP Registry** (feeds GitHub's MCP list, VS Code, and most other directories).
   `brew install mcp-publisher`, then in the repo root: `mcp-publisher login github` (signs in as
   iampushpendra, which owns the `io.github.iampushpendra/*` namespace), `mcp-publisher publish`.
   `server.json` is ready; bump `version` there with each tools change.
2. **Smithery** (smithery.ai): "Add server" → URL deployment → `https://<site>/mcp`.
3. **Glama** (glama.ai/mcp/servers): submit the GitHub repo; it reads the README.
4. **PulseMCP** (pulsemcp.com/submit) and **mcp.so** (submit form): name, URL, one-liner below.
5. **awesome-mcp-servers** (github.com/punkpeye/awesome-mcp-servers): a PR adding one line under
   a "Career" / "Search" heading. Draft line:
   `- [iampushpendra/jobfinder-ats](https://github.com/iampushpendra/jobfinder-ats) ☁️ - Search 90K+ open US jobs at Fortune 500 and top tech companies with pay, visa sponsorship and remote filters. Remote MCP, no auth.`
6. **Cursor directory** (cursor.directory/mcp) and **Claude connector directory** (when it accepts
   third-party remote servers; needs a privacy policy page first: we collect no personal data, say so).

One-liner for all forms: *Search open US jobs at Fortune 500 and top tech companies, with published
pay, visa sponsorship and remote filters. Free remote MCP server, no auth, refreshed nightly.*

## 2. The first 1,000 visitors

Ranked by expected visitors per hour of effort for a job board with open data:

1. **Show HN**: "Show HN: A free MCP server and job board for 90K Fortune 500 jobs (with pay and visa data)".
   HN likes the open data + no-auth API angle. Post Tue–Thu, 8–10am US Eastern. Draft in `launch-posts-us.md`.
2. **Reddit** (read each sub's self-promo rules first; several require a mod's OK):
   r/cscareerquestions (weekly threads only), r/h1b and r/f1visa (visa sponsorship tracker),
   r/datasets (open data), r/mcp and r/ClaudeAI (the MCP server), r/remotework.
   Lead with a finding from the reports, not the site.
3. **Data-led posts** on LinkedIn/X: one chart a week from `/reports` (pay transparency by state,
   visa sponsors, remote share). Each chart page has a cite box, so reposts link back.
4. **Launch directories** worth the time: Product Hunt, Peerlist, Uneed, Microlaunch, BetaList,
   There's An AI For That (for the MCP angle). Skip the long tail; most send almost no traffic.
5. **University career centres and visa newsletters**: the Visa Sponsorship Tracker is the asset.
   Draft pitches are in `backlinks.md`.

Useful lists for picking further venues: github.com/Praneetbrar/startup-launch-platforms,
github.com/mmccaff/PlacesToPostYourStartup, github.com/octolens/first-1000-members.

## 3. Being recommended by ChatGPT / Claude / Perplexity (GEO)

- AI search answers cite pages that state one dated fact plainly. Each report should open with one
  sentence like "33.6% of US postings at Fortune 500 and top tech companies list pay (Dec 2026)".
- ChatGPT search leans on Bing: IndexNow already runs nightly. Verify the site in Bing Webmaster Tools.
- Track whether assistants cite us: github.com/Auriti-Labs/geo-optimizer-skill audits that;
  the broader tool list is github.com/amplifying-ai/awesome-generative-engine-optimization.
- A custom domain matters here too (see `backlinks.md`, section 0): assistants and editors trust
  `*.workers.dev` less, and every listing above should point at the final domain if it's coming soon.
