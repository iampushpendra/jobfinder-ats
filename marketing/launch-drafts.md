# Launch drafts (5.3.0): ready to edit, nothing posted

Every post below goes out from **your** accounts, in **your** words. Treat these as notes: Reddit and
HN filter text that reads machine-written, and communities reward a person's voice (playbook §16).
Numbers are from the 2026-12-14 build; refresh them from `/data/v1/summary.json` on the day.

Key numbers: 90,246 open US roles · 335 companies (61,152 roles at Fortune 500) · 33.6% state pay ·
**43% state pay in states with a pay-transparency law vs 16% without** · 1,019 postings say they
sponsor visas, 7,332 say they don't · 16,818 posted in the last 7 days · 7.7% remote.

Links to use: home `/`, salary checker `/tools/salary-check`, visa checker `/tools/visa-sponsor-check`,
reports `/reports/pay-transparency`, open data `/open-data` (spreadsheet lists + `=IMPORTDATA`),
MCP `/agents`. All on https://fortune500-jobs.loan-book.workers.dev.

---

## 1. Show HN (Tue-Thu, ~9-11am US Eastern; comment on HN for a couple of weeks first)

**Title** (pick one):
- Show HN: I read 90k job postings from 335 big employers' careers pages every night
- Show HN: Pay transparency laws work – 43% of postings list pay where required, 16% elsewhere

**Text** (first comment, your words): who you are and why you built it (aggregators show stale
jobs; you wanted the employers' own pages); how it works (Greenhouse/Lever/Ashby/Workday APIs plus
Amazon/Apple/Microsoft/Netflix sites, nightly SQLite → static site on Cloudflare, ~17k files,
$0 hosting); what broke (Workday bot challenges, per-company caps, dedupe, location parsing);
the finding (43% vs 16%); something to use right now: the open CSVs, the free search API and the
MCP server (`claude mcp add --transport http fortune500-jobs https://…/mcp`). Ask one question:
"what would make this useful to you?". Reply to every comment the same day; ship one request
during the thread and say so.

## 2. r/dataisbeautiful [OC] (needs account history; one chart, source + tool in the first comment)

**Title**: [OC] Where states require it, 43% of big-employer job postings show pay. Elsewhere: 16%.
**Image**: `/charts/` pay-by-law chart (or a cleaner remake), 90,246 US postings, 335 employers.
**First comment**: Source: postings read from employers' own careers pages on 2026-12-14
(link `/reports/pay-transparency`); Tools: Python, SQLite, SVG. Methodology in two lines.

## 3. r/SideProject / r/buildinpublic (story first, link last)

**Title**: I built a job board that only reads employers' own careers pages ($0/month to run)
**Body**: the stale-listing problem → the build (static site, nightly, 17k files on the free tier)
→ what surprised you (pay law gap; how few postings mention visas) → what's free (salary checker,
visa checker, CSVs, MCP for AI assistants) → ask for feedback on one specific thing.

## 4. r/h1b, r/f1visa, r/cscareerquestions: comments, not posts

Only reply where someone asks "does X sponsor?" or "is $X fair for Y in Z?". Answer fully in the
comment with the numbers ("Capital One: 45 of its 1,801 open US postings say they sponsor, 141 say
they don't"), then: "I made a free checker that reads their live postings: <link> (my site)".
Never paste the same text twice. Read and upvote for weeks before the first answer in visa subs.

## 5. LinkedIn (text post, link in the first comment; 3-5 a week on one topic)

> Pay transparency laws are working.
> I read 90,246 open US job postings from 335 of the biggest employers' own careers pages.
> In states that require a salary range: 43% of postings show pay.
> In states that don't: 16%.
> Same companies. Same week. The law is the difference.
> Biggest gaps by company in the comments ↓

First comment: link to `/reports/pay-transparency`.

## 6. Substack issue #1 (weekly, free)

Title: "This week in big-company hiring: 16,818 new US roles". Sections: the number of the week;
three findings from `/reports`; 10 notable new roles that list pay; one tool; reply-to-suggest.
Turn on Recommendations; daily Notes with one stat each.

## 7. Journalist pitch (Source of Sources / Qwoted free tier; one reporter at a time, personal)

> Subject: Data: big employers show pay on 43% of postings where required, 16% elsewhere
> Hi <name>, I saw your piece on <their article>. I read 90,246 current US job postings from
> 335 large employers' own careers pages each night. Where a state requires salary ranges, 43%
> include pay; elsewhere 16%. <Their state>: <number>. Free to use with credit (CC BY 4.0);
> CSVs and method: <link>. Happy to pull a cut for <their beat/region>. <name>

## 8. Product Hunt (after the above; treat as a backlink)

Tagline: "Every job at 335 big employers, straight from their careers pages". First comment =
the Show HN story, shorter. Gallery: home search, salary checker, visa checker, MCP in Claude.

## 9. Public GitHub list repo (needs your OK to create)

Repo: `iampushpendra/fortune500-new-grad-jobs`. Description: "New grad, entry-level and
internship roles at Fortune 500 and top tech companies, updated nightly." Topics: new-grad,
internships, jobs, entry-level, software-engineering. README is generated by
`scripts/github_list.py`; set `JOBLIST_REPO=<clone path>` in the nightly env to keep it fresh.

## 10. Dataset mirrors (need your Kaggle / Hugging Face accounts)

`python3 scripts/dataset_bundle.py --dist dist --out /tmp/ds --kaggle-user <you>` then
`kaggle datasets create -p /tmp/ds` or
`huggingface-cli upload <you>/fortune500-us-job-postings /tmp/ds --repo-type dataset`.
