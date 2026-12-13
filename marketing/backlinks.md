# Backlink playbook (drafts only, owner approves every outreach)

Status: research and drafts, 2026-12-13. **Nothing here has been posted, submitted, emailed or signed
up for.** Every pitch below is a draft for the owner to edit and send personally. Read each
community's current rules on the live site before posting; rules quoted here come from search
results and mirrors and can be out of date.

Numbers in the pitches are from the 2026-12-13 build (43,929 US postings, 250 companies,
6,313 software engineering postings). They change nightly: refresh them from
`/data/v1/summary.json` and the report pages before sending anything.

## 0. Before heavy outreach: move to a custom domain

The site lives on `fortune500-jobs.loan-book.workers.dev`. Links earned now point at a subdomain
of Cloudflare's shared `workers.dev` domain, which:

- reads as a side project to editors and career-center webmasters (many won't link to it);
- ties every earned link to a hostname we don't own (if the account or project name changes,
  the links die);
- builds no brand: "fortune500-jobs.loan-book.workers.dev" is hard to cite in print or on a podcast.

**Recommendation: buy a short custom domain (a `.com`, roughly $10-15/yr through Cloudflare
Registrar) and switch before the outreach in sections 2-6.** Directory listings (section 5) can wait
for the domain too, since most of them don't let you change the URL later.

What is already implemented and switched off (5.1.0):

1. `CANONICAL_HOST` (env, e.g. in `~/.config/jobfinder-ats/env`): when set, the build writes every
   canonical, `og:url`, sitemap, robots.txt, RSS, JSON-LD, open-data and widget URL for
   `https://<CANONICAL_HOST>` (`app.site_url()`; `SITE_URL` still overrides it).
2. `worker/canonical.js` + `wrangler.custom-domain.jsonc`: a tiny Worker that runs before the
   static assets and 301s every `*.workers.dev` request to the same path and query on the custom
   domain; any other host is served from the assets unchanged. With `CANONICAL_HOST` empty it is a
   pass-through. It is **not** used by the nightly deploy (`wrangler.jsonc` has no `main`), so nothing
   changes until the owner switches.

Switch-over steps (owner): buy the domain → in the Cloudflare dashboard add it as a Custom Domain
of the `fortune500-jobs` Worker → set `CANONICAL_HOST=<domain>` in the env file → put the same host
in `vars.CANONICAL_HOST` of `wrangler.custom-domain.jsonc` and copy it over `wrangler.jsonc` → run
the nightly once → in Google Search Console add the new domain property, submit its sitemap and
use *Change of Address* from the workers.dev property → re-run IndexNow for the new host. Keep the
workers.dev redirect forever (old links keep passing equity). Note: with `run_worker_first` every
request counts against the Workers free-plan request quota (100k/day at the time of writing), so
check usage after the switch.

## 1. The assets we pitch

| Asset | URL | Who cares |
|---|---|---|
| Developer Pay Transparency Index | `/reports/developer-pay` | dev newsletters, r/cscareerquestions, pay journalists |
| Stack Demand Index (Fortune 500 vs tech, weekly) | `/reports/stack-demand` | HN, dev newsletters, bootcamps, CS departments |
| Visa-Sponsoring Tech Employers | `/reports/dev-visa-sponsorship`, `/dev/visa-sponsorship` | international-student offices, r/h1b, r/csMajors |
| Pay Transparency Index (all jobs, by state, with the law table) | `/reports/pay-transparency` | HR/pay-equity journalists, policy blogs, r/dataisbeautiful |
| Remote-Friendliness for Engineers | `/reports/dev-remote` | remote-work newsletters and awesome lists |
| US Hiring Index (weekly change once history has 7 days) | `/reports/hiring-index` | business/labor reporters, LinkedIn/Substack writers |
| Salary pages (`/dev/<stack>/salary`, `/reports/salaries/<role>`) | e.g. `/dev/python/salary` | bootcamps, career blogs |
| Open data + JSON API (CC BY 4.0, attribution link required) | `/open-data` | data journalists, students, GitHub lists |
| Embeddable job widget + hiring badges | `/embed-jobs`, `/badges/<company>.svg` | career centers, bootcamps, clubs, company READMEs |
| Entry-level / new-grad SWE jobs | `/dev/entry-level` | CS career centers, r/csMajors, new-grad repos |

Every report has a "Cite or embed this" box (HTML/Markdown attribution with a followable link),
Dataset JSON-LD and CSV/JSON downloads, so a yes from any target turns into a link with no extra work.

Headline facts that make the pitches (2026-12-13; recheck before sending):
- 41.7% of US postings state a pay range; **53% in states with a posting law in force vs 19% in
  states without one**; remote postings with no state: 66%.
- 2,038 software postings name Python; Go, Kubernetes, AWS and C++ follow (Stack Demand Index).
- Median published midpoint for software engineer roles: $222K (2,270 postings with pay).
- 791 postings say the employer sponsors visas, 3,591 say it won't.

## 2. Top 15 targets, in priority order

Priority = likely link value × chance of yes × effort. Do 1-5 first, after the domain switch.

### 1. Hacker News (Show HN) — https://news.ycombinator.com/showhn.html
- **Fit:** HN rewards original data and tools you can try. Show HN is for something people can
  play with; landing pages, lists and blog posts are not Show HNs (official guidelines). No upvote
  asks; plain titles, no hype (https://news.ycombinator.com/newsguidelines.html).
- **Asset:** the Stack Demand Index + open JSON API (try-able), not the job board itself.
- **Draft title:** `Show HN: Which languages Fortune 500 companies hire for, from 6k live job posts`
- **Draft first comment:** "I read the public job boards (Greenhouse, Lever, Ashby, Workday, plus
  Amazon/Apple/Microsoft/Netflix careers APIs) of 250 big US employers every night and classify the
  6,313 software postings by role family and stack. Go/Swift/React/Rust are only counted in their
  technical sense (word-boundary rules, case, nearby tech words), bare C and R never; methodology is
  on the page. Everything is static files: CSV/JSON under CC BY 4.0 at /open-data, no signup. I'd
  love to hear where the classifier is wrong. Code: github.com/iampushpendra/jobfinder-ats."

### 2. r/cscareerquestions — https://www.reddit.com/r/cscareerquestions/
- **Fit:** the biggest SWE career community; data posts about the market do well. Self-promotion
  and "check out my site" posts are removed and can lead to bans (per the r/cscareerquestionsCAD
  wiki, which says it mirrors the parent's rules). Read the live sidebar; consider asking the mods
  first via modmail, or post the findings in full with the link only at the end/in a comment.
- **Asset:** Developer Pay Transparency Index + visa-sponsoring employers.
- **Draft (data post, findings first):** "I looked at 6,313 US software engineering postings at
  250 Fortune 500/big tech companies tonight. 87% of Python postings publish a pay range; median
  midpoint $214K; the middle half $178K-$250K. In states with pay-range posting laws, 53% of all
  postings show pay, vs 19% elsewhere. 231 software postings say they sponsor visas (list by
  company). Full tables, method and CSVs in the comment. I built the tool; happy to share the
  classifier rules."

### 3. University CS / engineering career-center resource pages
Targets with existing "job sites" lists (each page links outside job boards):
- MIT CAPD, Computing & computer technology job/internship sites —
  https://capd.mit.edu/resources/computing-computer-technology-job-internship-search-sites/
- Georgia Tech College of Computing, Job and internship search — https://www.cc.gatech.edu/job-and-internship-search
- UMN College of Science & Engineering, Job search resources — https://cse.umn.edu/college/career/job-search-resources
- Harvey Mudd Career Services, Job Search Toolbox — https://hmc.edu/career-services/?p=28
- UC San Diego Career Center, online tools — https://career.ucsd.edu/resources/online-tools/index.html
- CU Boulder CS, Resources for students exploring computing careers — https://www.colorado.edu/cs/students/resources-students-exploring-computing-careers
- UW–Madison, Job & internship search — https://oss.wisc.edu/job-internship-search/
- Portland State, Job search resources — https://www.pdx.edu/careers/job-search-resources
- **Fit:** they list free, non-commercial-feeling tools; our pitch is "direct from employers, pay and
  visa facts, free widget, no signup, no ads". Domain switch first.
- **Asset:** `/embed-jobs` (widget for their page) + `/dev/entry-level` + visa tracker.
- **Draft email:** "Subject: Free resource for your CS job-search page: live US software jobs with
  pay ranges and visa sponsorship. Hi <name>, I run a free job board that reads US openings
  directly from 250 employers' own careers pages every night (no reposts, closed roles drop off).
  It shows pay ranges where employers publish them and flags postings that say they sponsor visas,
  which international students tell us is the first filter they need. There's an entry-level/new
  grad view (<url>/dev/entry-level) and a free widget you can drop on a page for a role or city
  (<url>/embed-jobs). Would it be a fit for your <page name> list? No accounts, no ads, no tracking
  cookies. Thanks, <owner>."

### 4. International student office / H-1B resource pages
- UW Career & Internship Center, H-1B sponsor databases & tools — https://careers.uw.edu/resources/h1-b-sponsor-databases-target-employers-for-international-students/
- CU Boulder, International student job search — https://www.colorado.edu/career/international-students/international-student-job-search
- USC Career Center, Job and internship search for international students — https://careers.usc.edu/resources/job-and-internship-search-for-international-students-alumni/
- Texas A&M, International friendly companies — https://careercenter.tamu.edu/current-students/international-students/international-friendly-companies/
- NYU Libraries guide, H-1B visas — https://guides.nyu.edu/jobs/h1b-visas
- University of Rhode Island grad school, career resources for international students — https://web.uri.edu/graduate-school/additional-career-resources-for-international-students/
- **Fit:** these pages list MyVisaJobs, the USCIS H-1B Employer Data Hub, Interstride, GoinGlobal.
  Ours is complementary: those show *past* petitions; we show *current* postings whose text says
  the employer will (or won't) sponsor.
- **Asset:** `/reports/dev-visa-sponsorship` and `/reports/visa-sponsorship`.
- **Draft email:** "Subject: Live list of US job postings that say they sponsor visas. Hi <name>,
  your H-1B resources page points students to petition databases, which show who sponsored in past
  years. We publish the other half: open postings at 250 large US employers whose description says
  the company will sponsor (and the ones that say it won't), updated nightly with methodology and a
  CSV: <url>/reports/visa-sponsorship. Free, no signup. Would it help your students? <owner>"

### 5. GitHub awesome lists (PRs drafted, not opened)
- emredurukn/awesome-job-boards — https://github.com/emredurukn/awesome-job-boards (categories
  include Programming and Remote)
- tramcar/awesome-job-boards — https://github.com/tramcar/awesome-job-boards
- DhanushNehru/Ultimate-Tech-Jobs — https://github.com/DhanushNehru/Ultimate-Tech-Jobs/wiki
- lukasz-madon/awesome-remote-job — https://github.com/lukasz-madon/awesome-remote-job (remote section; pitch `/dev/remote`)
- rogerluan/joblist — https://github.com/rogerluan/joblist
- jackbridger/developer-newsletters — https://github.com/jackbridger/developer-newsletters (for the RSS feed only if it fits their format)
- Public-data lists (e.g. awesome-public-datasets, "Economics"/"Social" sections): pitch `/open-data`.
- **Fit:** each wants one line per entry, alphabetical, in the right section; read CONTRIBUTING.md.
- **Draft list line:** `- [Fortune 500 Job Board](<url>/dev) - US software jobs read nightly from 250
  employers' own careers pages, with pay ranges, visa-sponsorship flags and open CSV/JSON data.`
- **Draft PR text:** "Adds a free US tech job board that sources directly from employers' ATS
  boards (Greenhouse/Lever/Ashby/Workday), no reposts. Not affiliated with any employer; I'm the
  maintainer. Happy to move it to another section."

### 6. SimplifyJobs New-Grad-Positions / Summer internship repos
- https://github.com/SimplifyJobs/New-Grad-Positions and https://github.com/SimplifyJobs/Summer2026-Internships
- **Fit:** huge audience; but they list individual roles, not other boards. Don't PR a link to the
  site. Instead (owner decides) submit genuinely new new-grad roles our sync finds via their own
  contribution process, and make sure `/dev/entry-level` is good enough to be cited by students.
- **Asset:** `/dev/entry-level`. Pitch: none (contribution, not promotion).

### 7. Dev newsletters
- **TLDR** (tldr.tech): editorial links are curated; the public site mostly documents paid
  placements (https://advertise.tldr.tech/). Pitch the editors a data story by email, never an ad,
  unless the owner chooses to pay.
- **Console** (console.dev): devtools only; "suggest a tool" via hello@console.dev, criteria at
  https://console.dev/selection-criteria. The open JSON API is the only plausible fit; low odds.
- **Bytes** (https://bytes.dev): JavaScript-only, humor-heavy. Pitch the React/TypeScript slice of
  the Stack Demand Index as a one-line "fun fact".
- **Hacker Newsletter** (https://hackernewsletter.com): curates from HN, so it follows a good Show HN.
- **The Pragmatic Engineer** (https://newsletter.pragmaticengineer.com): Gergely writes about the
  big-tech job market with data. Pitch only the strongest, verified finding with the CSV.
- **Draft (to an editor):** "Subject: Data: which stacks Fortune 500 vs tech companies ask for
  (6k live US postings). Hi <name>, a finding your readers may like: <one concrete stat from
  /reports/stack-demand, e.g. Fortune 500 share vs tech share for Java/Go/Python>. It's from tonight's
  US postings at 250 employers, read straight from their careers pages; method + CSV (CC BY 4.0):
  <url>/reports/stack-demand. Happy to pull a custom cut. <owner>"

### 8. Journalist request platforms
- **Qwoted** (https://www.qwoted.com): most query volume of the platforms in BuzzStream's study
  (https://buzzstream.com/blog/journalist-request-platform-study/); free tier with limits.
- **Featured** (https://featured.com): now also runs the HARO brand as a newsletter (per HARO's site).
- **Help a B2B Writer** (https://helpab2bwriter.com): B2B/SaaS/HR-tech angles.
- **Source of Sources** (https://www.sourceofsources.com): free daily email.
- **Fit:** answer only queries about pay transparency, hiring trends, tech jobs, visa sponsorship
  or remote work, with one number from our reports and the report URL as the source.
- **Draft answer:** "<one-sentence answer>. In tonight's data from 43,929 US job postings at 250
  large employers, 53% of postings in states with pay-range posting laws list pay versus 19% in
  states without one (<url>/reports/pay-transparency, methodology on the page). — <owner>, maintainer,
  Fortune 500 Job Board."

### 9. Pay-transparency and labor journalists (direct pitches)
- HR Dive covers posting-level pay transparency (e.g. https://www.hrdive.com/news/salary-transparency-is-trending-up-but-at-a-slower-pace/731502/).
- Axios has covered Indeed's salary-transparency data (https://www.axios.com/2023/09/14/salary-transparency-jobs-labor-wages).
- Researchers/blogs: NY Fed Liberty Street Economics on compliance (https://libertystreeteconomics.newyorkfed.org/2025/10/do-employers-comply-with-pay-transparency-requirements-in-job-postings),
  Minneapolis Fed on wage data in listings (https://www.minneapolisfed.org/article/2026/sparse-vague-and-potentially-selected-assessing-wage-data-from-online-job-listings).
- **Fit:** our angle differs from Indeed's (which covers all of Indeed): big employers only, read at
  the source, with the law table. Cite Indeed Hiring Lab's tracker as context, never compete.
- **Draft:** "Subject: Big employers and pay-range laws: 53% vs 19%. Hi <name>, I track US postings
  at 250 Fortune 500 and large tech employers straight from their careers sites. Tonight, postings in
  states with a pay-range posting law in force list pay 53% of the time; postings only in states
  without one, 19%. Remote postings with no state: 66%. Company and state tables + CSV:
  <url>/reports/pay-transparency. Caveat we state on the page: multi-state employers often post
  ranges everywhere, so this isn't a causal estimate. Happy to run any cut. <owner>"

### 10. r/dataisbeautiful — https://www.reddit.com/r/dataisbeautiful/
- **Fit:** an original chart (pay transparency by state with law states highlighted) is exactly an
  [OC] post. Rules (per wiki mirrors): "[OC]" in the title, data source and tool in the first
  top-level comment, link to the original source page.
- **Asset:** `/charts/pay-transparency-by-state.svg` rendered as PNG + `/reports/pay-transparency`.
- **Draft title:** `[OC] Share of US job postings that state a pay range, by state (green = pay transparency law in force)`
- **Draft first comment:** "Source: 43,929 US postings at 250 large employers, read from their own
  careers pages on 2026-12-13 (<url>/reports/pay-transparency, CSV there). Tool: Python, chart is a
  hand-rolled SVG. A posting listed in several states counts in each."

### 11. Product directories (after the domain switch; most can't change URLs later)
- **Product Hunt** (https://www.producthunt.com): launch the dev-first board + widget on a weekday;
  maker comment explains the direct-from-ATS sourcing.
- **AlternativeTo** (https://alternativeto.net/faq): account → "Suggest new application"; list as an
  alternative to Indeed, LinkedIn Jobs, Dice, Wellfound, levels.fyi (for the pay data).
- **SaaSHub** (https://www.saashub.com): submit and verify the product.
- **BetaList** (https://betalist.com) and **Indie Hackers** (https://www.indiehackers.com/products):
  product page + a build-in-public post about the static-site architecture.
- **Draft one-liner:** "Free US software job board built straight from 250 employers' own careers
  pages: pay ranges, visa-sponsorship flags, stack filters, open data. No signup, no ads."

### 12. Subreddits for international and student devs
- r/csMajors (https://www.reddit.com/r/csMajors/): `/dev/entry-level` + visa list. Check the
  self-promotion rule; post findings, link last.
- r/h1b (https://www.reddit.com/r/h1b/): `/dev/visa-sponsorship`, framed as "postings that *say* they
  sponsor", with the not-immigration-advice line.
- r/ExperiencedDevs: generally no self-promotion; only answer existing threads where the data helps.
- r/remotejs / remote-work subs: `/dev/remote`, `/reports/dev-remote`.
- **Draft (r/h1b):** "Not legal advice, just data: tonight 231 US software postings at big employers
  say in the description that they sponsor visas, and ~3,600 postings (all functions) say they
  won't. List by company with links to the postings: <url>/reports/dev-visa-sponsorship. I built it;
  tell me if a company is misclassified."

### 13. "Best job boards for software engineers" listicles (ask for inclusion)
- Recruitee, 48 best job boards for software engineers — https://recruitee.com/blog/best-job-boards-software-engineers
- Underdog, 12 best job search sites for software engineers (2026) — https://underdog.io/blog/best-job-search-sites-for-software-engineers
- Built In, Top 20 tech job boards — https://builtin.com/articles/tech-job-boards
- devjobsscanner, the best job boards — https://www.devjobsscanner.com/blog/the-best-job-boards/
- DEV Community, best job sites for software engineers in 2026 — https://dev.to/kstabach/best-job-sites-for-software-engineers-in-2026-complete-comparison-guide-579a
- Fueler, best US job boards for tech professionals — https://www.fueler.io/blog/best-us-job-boards-for-tech-professionals
- **Fit:** several are written by competitors (lower odds); prefer independent authors (DEV, Fueler).
  Offer a unique angle: "only board that shows which big-company postings say they sponsor visas".
- **Draft:** "Hi <author>, thanks for <article>. One you may want for the next update: <name>, a free
  board for US software jobs read directly from 250 large employers' careers pages, with pay ranges,
  visa-sponsorship flags and open data (<url>/dev). Different from aggregators in that nothing is
  reposted and closed roles drop off nightly. Happy to answer questions. <owner>"

### 14. Bootcamps and coding-school career services
- Targets: career-services and "outcomes/resources" pages of US bootcamps (e.g. Hack Reactor,
  Turing School alumni resources, App Academy, Codesmith, Launch School, Flatiron School). Find the
  resource-page URL and contact per school before sending; none were verified for this doc.
- **Asset:** widget for "React jobs in NYC" style feeds (`/embed-jobs`) + `/dev/react`, `/dev/javascript`,
  `/dev/<stack>/salary` pages for outcome conversations.
- **Draft:** "Subject: Free live job feed for your grads (React/JS/Python, by city). Hi <name>, we
  publish a free embeddable list of US developer openings at Fortune 500 and big tech, filtered by
  stack and city, straight from the employers' careers pages (no reposts) with pay ranges where
  stated. One line of HTML: <url>/embed-jobs. Also useful for salary conversations: <url>/dev/react/salary.
  <owner>"

### 15. Company engineering READMEs / careers pages (hiring badge)
- **Fit:** engineering teams with public GitHub orgs and an "we're hiring" line in their README can
  use `/badges/<key>.svg` (count updates nightly) linking to their company page here, which links on
  to their careers site. Low volume but followable links on high-authority github.com pages.
- **Draft (to a DevRel/eng-brand contact):** "Hi <name>, a small free thing: a 'is hiring: N open US
  roles' badge for <company>'s README that updates nightly from your own careers board:
  `<a href="<url>/companies/<key>"><img src="<url>/badges/<key>.svg"></a>`. No tracking. <owner>"

## 3. Ground rules

- The owner sends everything personally; no automation, no paid link schemes, no reciprocal-link
  deals, no posting the same text in many subreddits.
- Always say "I built this". Lead with the finding; link last or in a comment where rules require.
- Use numbers from that night's build and quote the methodology caveats (lower bounds for capped
  boards, postings without descriptions, multi-state counting).
- Track outreach in a simple sheet: target, date, asset, reply, link URL (check with a backlink tool
  or Search Console → Links monthly).
- Re-pitch quarterly with new trend data (week-over-week change in the hiring and stack indexes
  needs a few weeks of history first; it started 2026-12-13).
