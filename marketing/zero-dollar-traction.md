# $0 traction playbook: the first 1,000 (then 10,000) visitors, organic only

Status: 2026-12-15. Budget: $0. The only cost is the owner's Claude Pro plan (drafting, code, analysis).
No custom domain until there is traction (rule of thumb used here: ~1,000 visitors a week for 3 weeks
running, or the first earned links from real publications). **Everything that posts, submits, emails or
signs up is done by the owner or approved by the owner first.** Drafts live next to this file.

What this is built from: what serial indie makers report on Indie Hackers, Reddit, Substack, Hacker News
and X (Pieter Levels, Marc Lou, Danny Postma, Arvid Kahl, Lenny Rachitsky's first-1,000-users research,
niche job board founders), filtered for what fits a free, data-heavy US job board. Their numbers are
self-reported anecdotes; treat them as rough expectations, not benchmarks. Sources at the end.

---

## 0. The rules everyone repeats

1. **Pick one main channel, keep the others warm.** Market heavily on one channel, keep a presence on a
   few more so you are never dependent on one (Arvid Kahl). Here: SEO + data stories are the engine;
   Reddit/HN are the ignition.
2. **SEO is slow: judge it at 6-12 months, not 6 weeks.** Niche job board founders report ~6 months
   before Google sends meaningful traffic; Marc Lou: indexing is fast, ranking takes 3-6 months.
   The site went live 2026-12-12. Expect near zero from Google until roughly March-June 2027.
3. **Go where the users already are, and recruit them directly.** Lenny's study of 100+ consumer
   companies: almost every first 1,000 came from going to the users directly (online communities,
   offline places, DMs, friends), not from launch sites.
4. **Lead with something useful, not with the product.** The posts that work on Reddit/HN are a
   finding, a free tool or a story; the link is the source, not the pitch.
5. **Disclose you made it.** A disclosed maker post gets a fair hearing; stealth promotion gets
   reported and banned.
6. **Long-tail beats head terms.** Job board founders saw the jump when pages targeted specific job
   titles and industries, not "jobs". Marc Lou's filter: keyword difficulty under ~20, a few hundred
   searches a month, so ~10 backlinks are enough to rank.
7. **Do things that don't scale until something does.** Reply to every comment, answer every
   question, DM the people who asked.
8. **Measure one number weekly.** Weekly unique visitors (Cloudflare Web Analytics) + GSC impressions.

---

## 1. SEO and programmatic pages (the engine; already ~15,000 pages)

Already live: company, role, location, dev family/stack, salary, weekly and report pages, job pages with
JobPosting markup, sitemaps, IndexNow, Google Indexing API. Next, in order of expected value:

1. **Get indexed first.** GSC shows 0 indexed today. Resubmit `sitemap-jobs.xml` ("Couldn't fetch"
   on Dec 13; it fetches fine now), request indexing for home, `/dev`, `/reports/*`, top 20 companies.
   Verify in **Bing Webmaster Tools** too (free; feeds ChatGPT search and DuckDuckGo; can import from GSC).
2. **Visa-sponsor pages per company and per role** ("does Amazon sponsor H-1B", "companies that
   sponsor visas for data scientists"): huge intent, international students search these constantly,
   and we have the data (`visa` field). Low difficulty long-tail.
3. **"<Company> salary for <role>" pages** from published ranges, only where n ≥ 5. Pay
   transparency data is rare and linkable.
4. **"New grad / entry-level jobs at Fortune 500"** per role and metro (seasonal peaks Aug-Nov, Jan-Mar).
5. **"Remote <role> jobs at Fortune 500 companies"** per role.
6. **State pay-transparency law pages** ("does Colorado require salary ranges"), each with live
   compliance numbers per company: journalists and HR people link to these.
7. **Comparison pages**: "Amazon vs Microsoft: open roles, pay, remote, visas" for the top 30 pairs.
8. **Keep pages unique**: every programmatic page needs real numbers and a one-paragraph summary
   that differs; thin pages get dropped. Keep noindex on pages with < N jobs (already done for weekly).
9. **Internal links**: every job page → company, role, location, salary pages (done); add
   "related companies" and "companies that sponsor visas in this city" blocks.
10. **Freshness signals**: "Updated nightly, data as of <date>" on every hub page (done) and lastmod in
    sitemaps (done).
11. **Don't measure pSEO before ~100 pages per template** (Levels); we're past that, so the wait is time.

## 2. Free tools (engineering as marketing): links without outreach

Tools earn links on their own because a tool is a resource, not an opinion. All client-side or static,
so $0 to run. Build one a week; each gets its own page, its own Reddit/HN post and its own embed.

1. **H-1B / visa sponsor checker**: type a company, see whether its US postings say they sponsor,
   with examples. The single most shareable thing we can build for international students.
2. **Salary range checker**: role + metro → published p25/median/p75, with "N postings" (data exists).
3. **Offer checker**: "Is $X for <role> in <metro> fair?" → percentile vs published ranges.
4. **Pay transparency compliance checker**: pick a state → which big employers list pay, which don't.
5. **Job alert by RSS** for any search (`/feed.xml?q=...` style, static per popular search): zero email
   cost, power users love it, feed readers send steady return traffic.
6. **Resume keyword matcher** (runs in the browser, nothing uploaded): paste resume + job → missing
   keywords. Very high search volume; keep it client-side for $0 and privacy.
7. **Stack demand explorer**: "how many Fortune 500 postings ask for Rust / Go / Kubernetes this month".
8. **Embeddable widgets and badges** (already live: `/embed-jobs`, `/badges/*`): offer them to
   bootcamps, university clubs and newsletters; each embed is a backlink.
9. **The MCP server and API** (live): developers link to free, no-auth APIs from awesome lists,
   tutorials and blog posts. That's a backlink channel in its own right (see `agent-distribution.md`).

## 3. Data stories (the best fit for this site: we sit on fresh, unique data)

1. **One finding a week**, one sentence plus one chart, from `/reports`: "Only 16% of postings in
   states without a pay law list salary, vs 43% with one". Post it as a picture + link to the report.
2. **Monthly "US Hiring Index"** (open roles at Fortune 500 + top tech, month over month, by function
   and metro). Same day each month; journalists come back to recurring indexes.
3. **r/dataisbeautiful [OC]**: a chart made from our open data. The rules require naming the data
   source and tool in a comment; the source link is legitimately ours. Front-page posts there have
   sent 100k+ pageviews in a day; make sure the static site can take it (it can; it's a CDN).
4. **Journalist requests, free tiers only**: Source of Sources (free), Qwoted (free tier, ~10 pitches
   a month), SourceBottle (free). Answer hiring, pay transparency, H-1B and remote-work queries
   with a number from our data + link to the report.
5. **Cold email reporters who already cover the beat** (labor, HR tech, immigration, tech hiring):
   short, one number, one chart, "data is free to use under CC BY 4.0 with a link". Use Claude to
   find their recent articles; send from your own email, a few a week, personal, never bulk.
6. **Pitch to newsletters that cover hiring data** (Lenny's job board posts, Pragmatic Engineer's
   tech hiring pieces, The Hustle, Morning Brew-style business newsletters): they need numbers.
7. **Kaggle / data.world / Hugging Face datasets**: publish a monthly snapshot of the aggregates
   (CC BY 4.0, link back). Data people find it, cite it, and some write notebooks that link back.
8. **Wikipedia**: only where a report is a genuinely citable source for a fact; never add our links
   ourselves to promote. (Note for later, low priority.)

## 4. Reddit (ignition; also feeds Google, since Reddit threads rank)

How to not get banned: read each sub's sidebar, use the weekly promo threads where required, disclose
"I built this", have a normal comment history first (weeks of genuine answers), never post the same
link to many subs on one day, never ask for upvotes, reply to every comment including harsh ones.

Where, and with what angle (lead with the finding or the tool, not "check out my site"):

| Subreddit | Angle | Notes |
|---|---|---|
| r/cscareerquestions | weekly threads; pay-range and new-grad data | strict on self-promo |
| r/h1b, r/f1visa, r/immigration | visa sponsor checker, "companies that say they sponsor" | the strongest fit; answer questions there weekly |
| r/dataisbeautiful | [OC] charts from reports | rules on source attribution |
| r/datasets | the open data + API | dataset posts welcome |
| r/SideProject, r/indiehackers, r/microsaas | the build story (static site, 90K jobs, $0 hosting) | self-promo allowed, quality bar |
| r/webdev, r/programming | "a 90K-job board as a static site on a free CDN" technical write-up | one r/webdev post sent one founder 1,000+ signups in a day |
| r/ClaudeAI, r/mcp, r/LocalLLaMA | the MCP server ("ask Claude for Fortune 500 jobs") | show a real transcript |
| r/remotework, r/digitalnomad | remote share by company | |
| r/jobs, r/jobsearchhacks, r/careerguidance | "apply on the employer's site, not via aggregators" + the tool | answer, don't post links cold |
| r/recruitinghell | pay transparency data | people love this topic |
| r/dataengineering, r/datascience, r/MachineLearning (weekly threads) | stack demand data | |
| city subs (r/Austin, r/Seattle, r/bayarea…) | "who's hiring in <city>" monthly data posts | check rules; some allow monthly job threads |
| r/college, r/gradadmissions, r/csMajors | new-grad roles at big companies | high intent in Aug-Nov |

Also: answer existing threads that Google ranks for our keywords ("which companies sponsor H-1B for
new grads") with a real answer and, where allowed, the link. These keep sending traffic for years.

## 5. Hacker News

1. **Show HN** with a plain title: "Show HN: Free job board of 90K Fortune 500 jobs with pay and visa
   data (static site, MCP server)". No hype words. Post Tue-Thu ~8-10am US Eastern and stay in the
   thread for hours. Typical front-page result reported by makers: 500-10,000 visits, high intent.
2. **Write-up posts** (not Show HN): "What 90,000 job postings say about pay transparency laws",
   "Building a 15,000-page static site on a free CDN". Data posts and engineering posts both do well.
3. If the first try sinks, HN's second-chance pool sometimes re-ups good posts; don't repost the same
   link within days.

## 6. Launch sites and directories (free ones only; most send little, pick ~20)

Product Hunt (launch on a weekday, have the gallery and first comment ready), Peerlist, Uneed,
Microlaunch, BetaList, Indie Hackers products, DevHunt (for the API/MCP), There's An AI For That
(for the MCP angle), SaaSHub, AlternativeTo (as an alternative to Indeed / LinkedIn Jobs / Levels.fyi
for pay), Fazier, Launching Next, StartupBase, OpenHunts, TinyLaunch. Job-board specific: job board
directories (e.g. jobboardsearch.com lists niche boards), awesome lists on GitHub
(awesome-remote-job, awesome-job-boards, awesome-public-datasets, awesome-mcp-servers, public-apis).

Lists to pick from: Praneetbrar/startup-launch-platforms, mmccaff/PlacesToPostYourStartup.

## 7. Own audience channels ($0, compounding)

1. **A free Substack: "Fortune 500 Hiring, weekly"**: the weekly digest we already generate, plus one
   chart and one finding. Substack's own network (Notes, Recommendations) brings most new
   subscribers to small newsletters. Recommend other career/data newsletters and ask for a swap.
2. **Build in public on X and LinkedIn**: one post a day, alternating data findings and build notes
   ("Day 30: 90K jobs, 0 ad spend, here's the traffic"). LinkedIn is where recruiters, HR and
   job seekers are; data posts with a chart do well there.
3. **Cross-post write-ups** to dev.to, Hashnode and Medium with a canonical link back to the blog.
4. **Indie Hackers milestones**: post at 1K, 10K visitors with real numbers. Founders read these and link.
5. **Podcasts / interviews**: indie podcasts and newsletters need guests with numbers
   (First User Fridays-type newsletters interview small founders for free).

## 8. Direct, unscalable outreach (Lenny's #1 and #2 strategies)

1. **University career centers and international student offices**: they maintain "job search
   resources" pages; the visa sponsor checker belongs there. Personal email, 5 a week. Draft pitches
   are in `backlinks.md`.
2. **Coding bootcamps and CS clubs**: offer the free embeddable job widget filtered to new-grad roles.
3. **Visa/immigration communities**: Discord and Slack groups, Telegram/WhatsApp groups for F-1 and
   H-1B holders, Indian and Chinese student associations. Be a member who answers questions.
4. **Answer every relevant Quora / Stack Exchange (Workplace) question** with data and a link where useful.
5. **DM people who publicly ask** "which companies sponsor H-1B for X?" with a direct answer
   (no template blasts).
6. **Friends and colleagues first**: ask 20 people who are job hunting to use it and tell you what's
   broken. They become the first shares.

## 9. AI assistants and agents (done in 5.2.0; now distribute)

The MCP server, `/api/search`, `llms.txt`, Markdown pages and `/agents` are live. Next steps, all free:
official MCP Registry, Smithery, Glama, PulseMCP, mcp.so, awesome-mcp-servers PR, public-apis PR
(see `agent-distribution.md`). Post a demo in r/ClaudeAI and r/mcp. Track citations by asking
ChatGPT / Claude / Perplexity the target questions monthly.

## 10. Retention (traffic you don't have to win twice)

1. **Saved searches + "new since your last visit"** (exists): make it obvious on the home page.
2. **RSS per search** (tool #5) and the weekly Substack instead of paid email.
3. **Shareable search URLs** (exist): add a "Share this search" button with a pre-filled text.
4. **Browser "add to home screen"** (PWA manifest) for mobile job seekers.

## 11. Using Claude Pro as the whole team

- Draft every post, pitch and reply (owner edits and sends).
- Turn each report into: a Reddit OC post, a LinkedIn carousel outline, an X thread, a Substack issue.
- Weekly analysis: paste GSC + Cloudflare numbers, ask what to double down on.
- Build the free tools (static, client-side) and the new programmatic page templates.
- Research reporters and newsletters for each finding.

## 12. Don'ts (these get accounts banned or sites penalised)

Buying upvotes or reviews; sock-puppet accounts; the same link in ten subreddits in a day; bulk
cold email; AI-written comments posted as if human without reading the thread; thin doorway pages;
link exchanges and PBNs; scraping sites that forbid it (our sources are public APIs that allow it).

---

## 30-day plan (owner = you; drafts = Claude)

| Week | Do |
|---|---|
| 1 | GSC fixes + Bing Webmaster Tools. MCP Registry, Smithery, Glama, PulseMCP, awesome-mcp-servers PR. Start commenting usefully in r/h1b, r/f1visa, r/cscareerquestions (no links). Start the Substack (issue #1 = this week's digest). |
| 2 | Build the visa sponsor checker. Show HN (data angle). r/datasets post. First journalist pitches (Source of Sources, Qwoted free). |
| 3 | r/dataisbeautiful [OC] chart. r/SideProject + r/webdev build story. Product Hunt + 10 free directories. 5 university career center emails. |
| 4 | Salary range checker. r/ClaudeAI / r/mcp demo. LinkedIn data post every weekday. Review numbers; double down on whichever channel sent the most engaged visitors. |

Traction checkpoint for the custom domain: ~1,000 weekly visitors for 3 straight weeks, or the first
links from real publications. Until then, everything points at the workers.dev URL.

---

## Sources

- Lenny Rachitsky, [How the biggest consumer apps got their first 1,000 users](https://www.lennysnewsletter.com/p/how-the-biggest-consumer-apps-got) and [Find your early adopters by doing things that don't scale](https://www.lennysnewsletter.com/p/consumer-business-find-first-users)
- Marc Lou, [How to grow a micro startup with programmatic SEO](https://newsletter.marclou.com/p/how-to-grow-a-micro-startup-with-programmatic-seo); [thread on $0 pSEO](https://x.com/marclou/status/1797648193272029223); [~10 backlinks to rank](https://x.com/marclou/status/1797648636274520287); [credit to Danny Postma](https://x.com/marclou/status/1797648787005165883)
- [Ian Nuttall on Pieter Levels' pSEO](https://x.com/iannuttall/status/1783868343495319801); [Nomad List / RemoteOK case study](https://the-seo-autopilot.com/en/case-studies/pieter-levels); [Danny Postma / HeadshotPro](https://waytoclawearn.com/en/cases/danny-postma-headshotpro-300k-solo-ai)
- Arvid Kahl: [Embedded Entrepreneur summary](https://medium.com/the-wisdom-project/learn-from-arvid-kahl-the-embedded-entrepreneur-43538408b689), [audience-driven business AMA](https://www.producthunt.com/stories/how-to-build-an-audience-driven-business-ama-with-arvid-kahl)
- Indie Hackers: [How did you get your first 1000 users](https://www.indiehackers.com/post/how-did-you-get-your-first-1000-users-47b543fd28), [$0 and 10K visitors from Reddit](https://www.indiehackers.com/post/spent-0-on-marketing-and-got-10k-visitors-from-reddit-by-doing-the-opposite-of-what-everyone-teaches-K2nBwiULphanhiYi0tD9), [30x traffic from Reddit](https://www.indiehackers.com/post/how-i-30x-my-traffic-and-got-70-new-users-from-0-in-3-days-with-reddit-b346f43551), [Lessons from launching on Reddit](https://www.indiehackers.com/post/lessons-learned-from-launching-on-reddit-ec125c54e3), [Winning SEO with Reddit](https://www.indiehackers.com/post/how-to-win-at-seo-with-reddit-without-writing-blog-posts-UViIHUfhiQKNF905dSum), [HN front page postmortem](https://www.indiehackers.com/post/front-page-of-hn-the-full-postmortem-traffic-lessons-surprises-cbe9e0a7f6), [Show HN front page how-to](https://indiehackers.com/post/my-show-hn-reached-hacker-news-front-page-here-is-how-you-can-do-it-44c73fbdc6), [PH launch with 0 followers](https://indiehackers.com/post/i-launched-on-product-hunt-today-with-0-followers-0-network-and-0-users-heres-what-i-learned-in-12-hours-1c89889702), [Free tools for SEO](https://www.indiehackers.com/post/why-you-need-free-tool-marketing-for-seo-96483befea), [Build free tools](https://www.indiehackers.com/post/easy-hack-to-win-seo-build-free-tools-heres-how-it-works-7db4d2dadf)
- Job boards: [SEOjobs.com to 150K users](https://jboard.io/blog/nick-leroy-interview), [Job board directory to $100K](https://www.indiehackers.com/post/i-built-a-simple-directory-of-job-boards-4-years-ago-it-just-passed-100k-60da9ba8f2), [Driving traffic to a niche job board](https://www.indiehackers.com/post/how-to-drive-traffic-to-a-niche-job-board-what-to-prioritize-dlZ88TukbxlNkvj6zRz4), [First User Fridays: niche job board to 1,600 users](https://firstuserfridays.substack.com/p/first-user-fridays-issue-3-how-yogesh), [Job board case studies](https://partnerkin.com/en/blog/case_study/job_board_websites), [Starting a niche job board](https://dirstarter.com/blog/start-niche-job-board)
- Substack: [Organic first 1,000 users](https://antichurn.substack.com/p/how-to-get-your-first-1000-users), [What 100+ Substack creators did to grow](https://joanridsdel.substack.com/p/what-100-substack-creators-did-to), [Creator-led earned distribution](https://startupgtm.substack.com/p/earned-distribution-the-full-playbook)
- Reddit rules: [Promote without getting banned](https://scout7.ai/academy/social-media/how-to-promote-on-reddit-without-getting-banned), [Self-promotion rules](https://www.lidar.sh/blog/reddit-self-promotion-rules), [Best subreddits for launches 2026](https://launchkit-5du.pages.dev/compare/best-subreddits-product-launches/)
- Data posts: [Randal Olson on r/dataisbeautiful traffic](https://www.randalolson.com/2014/05/27/celebrating-2-years-of-research-blogging-by-analyzing-my-blog/), [Why posts get removed there](https://www.randalolson.com/2016/03/18/why-posts-get-removed-from-rdataisbeautiful/), [Fathom on the Reddit hug](https://fathom.info/notebook/9109/)
- Journalist platforms: [HARO alternatives for founders](https://www.wearefounders.uk/haro-alternatives-for-founders/), [Ahrefs on HARO alternatives](https://ahrefs.com/blog/haro-alternatives), [Backlinko on HARO alternatives](https://backlinko.com/haro-alternatives)
- HN: [Show HN guide with data](https://dev.to/iris1031/how-to-launch-on-hacker-news-the-show-hn-guide-real-data-461e), [What the HN front page did for my app](https://dev.to/garysieling/what-the-hacker-news-front-page-did-for-my-app)
