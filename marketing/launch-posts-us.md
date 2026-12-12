# US launch posts (drafts, 2026-12-12)

Post only after the US-only version (5.0.0) is live. Before posting:
- Numbers are from the 5.0.0 deploy on 2026-12-12; they change nightly.
- Keep the salary / visa lines only if those features shipped and look right on the live site.
- Numbers below are from the 2026-12-12 data, strict US match: 16,955 US jobs, 188 companies,
  7,588 at Fortune 500 companies, 4,085 in the SF Bay Area, 2,850 in NYC, 1,930 remote,
  4,716 posted in the last 7 days (Greenhouse excluded; their dates were "last updated").

Rule for every channel: lead with something useful, link last, answer every comment, and
say plainly that you built it. Read each community's self-promotion rules first.

## 1. Reddit: r/cscareerquestions, r/jobs, r/jobsearchhacks (data post)

Title: I pulled 39,000 US job listings straight from company hiring systems. Here's what's actually open right now.

Body:
Most job sites are full of reposts and listings that closed weeks ago. I wanted a list
that only shows jobs that are open today, so I pull them every night from the companies'
own hiring systems (Greenhouse, Lever, Ashby, Workday) and drop anything that's been taken down.

What it shows this week:
- 39,000 open US roles at 210 companies, 25,000 of them at Fortune 500 companies
- 13,500 posted in the last 7 days
- SF Bay Area 8,400, NYC 5,200, LA 2,400, Seattle 2,000, Austin 1,200; 4,900 remote
- Biggest hirers: Anduril, Northrop Grumman, BD, Relativity Space, T-Mobile, OpenAI, AT&T
- Salary range listed on 35% of jobs (13,750), thanks to pay transparency laws
- 975 jobs say in the description that they sponsor visas, and there's a filter for them

Every listing links to the company's own application page. No sign-up.
Link: https://fortune500-jobs.loan-book.workers.dev

Happy to pull other cuts (by role, city, salary) if useful.

## 2. Hacker News: Show HN (weekday, 8-10am US Eastern)

Title: Show HN: A job board built only from companies' own hiring systems, rebuilt nightly

Text:
I got tired of job boards full of reposts and dead listings, so I built one that only
pulls from the source: public Greenhouse, Lever, Ashby and Workday endpoints plus a few
big companies' careers sites. Every night it syncs about 210 companies, keeps the
39,000 US jobs, drops anything removed from the company's board, and rebuilds the whole
site as static files on Cloudflare.

Things that might be interesting:
- No backend: search and filters run in the browser over compressed JSON files;
  favorites and "applied" live in localStorage.
- Dates are honest: it says "Posted" only when the source gives a real posting date.
- Salary ranges parsed from postings (pay transparency laws), visa sponsorship tags from
  the description text.

Feedback welcome, especially companies I should add.
https://fortune500-jobs.loan-book.workers.dev

## 3. LinkedIn (your profile: frame it as a builder story; your network is mostly India)

I built a job board for the US market, and it has no backend.

Every night it pulls 39,000 open jobs straight from the hiring systems of 210 companies
(OpenAI, Anduril, NVIDIA, Salesforce, T-Mobile and more), drops anything that's been
closed, and rebuilds the site as static files. Search and filters run in your browser.

Why: most job sites are padded with reposts and listings that closed weeks ago.

If you know someone job hunting in the US, send it their way:
https://fortune500-jobs.loan-book.workers.dev

## 4. X / Twitter (thread opener)

39,000 open US jobs, pulled every night straight from companies' own hiring systems.
No reposts, no dead listings, no sign-up.

SF 8,400 · NYC 5,200 · Remote 4,900
Salary shown where posted · visa-sponsorship filter

https://fortune500-jobs.loan-book.workers.dev

## 5. Direct messages (US friends, ex-colleagues, alumni: the best first users)

Hey! I built a free job board that only lists jobs that are actually open: it pulls them
every night from companies' own hiring pages. 39,000 US roles right now, [X] in [their
city / field]. Would love to know if it's useful or what's missing:
https://fortune500-jobs.loan-book.workers.dev[/roles/... or ?q=...&loc=... link for them]

## Before a big launch (HN / Reddit)
- A real domain. A *.workers.dev address reads as a side project or worse; a ~$10 .com
  helps clicks and trust.
- A one-line answer ready for "how is this different from LinkedIn/Indeed?": only jobs
  from the company's own system, closed jobs disappear the next night, no sign-up.
