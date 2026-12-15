"""Comparison pages: this board next to other job sites, fairly.

Every statement about another site is either commonly documented (what the site is) or backed by a
source listed on its page; "when to use them" comes first so the pages stay useful and honest.
Checked 2026-12-15. Re-check before editing a claim.
"""

CHECKED = "2026-12-15"

GHOST_SOURCES = [
    ("Greenhouse analysis via Fox 5: 18-22% of postings were ghost jobs", "https://www.fox5atlanta.com/news/ghost-jobs-greenhouse-analysis"),
    ("MyPerfectResume / CPA Practice Advisor: up to 1 in 3 listings don't result in hires", "https://www.cpapracticeadvisor.com/2025/11/12/ghost-jobs-up-to-1-in-3-job-listings-dont-result-in-hires/173044/"),
]

COMPETITORS = [
    {
        "slug": "indeed", "name": "Indeed", "url": "https://www.indeed.com",
        "what": "one of the largest general job search engines, with listings posted by employers and staffing agencies and gathered from across the web",
        "model": "Employers can post a few jobs free and pay to sponsor listings so they rank higher; Indeed now bills sponsored jobs per started application.",
        "use_them": ["You want every kind of employer, including small local businesses, hourly and shift work",
                     "You want to apply in one click with a stored resume (Indeed Apply)",
                     "You are looking outside the United States"],
        "use_us": ["You only want roles at Fortune 500 and top tech companies, straight from their own careers pages",
                   "You want to filter by published pay range and by what the posting says about visa sponsorship",
                   "You don't want paid placement deciding what you see first: we have no sponsored listings"],
        "sources": [("Indeed: Pay per started application (Sponsored Jobs)", "https://ca.indeed.com/help/employers/articles/pay-per-started-application-ppsa-overview"),
                    ("Indeed: How pricing works", "https://www.indeed.com/hire/resources/howtohub/how-pricing-works-on-indeed")],
    },
    {
        "slug": "linkedin-jobs", "name": "LinkedIn Jobs", "url": "https://www.linkedin.com/jobs",
        "what": "the job board inside LinkedIn, the professional network, where employers post roles and recruiters reach out",
        "model": "Employers can post free or pay to promote a job; promoted jobs are billed per click and labelled \"Promoted\" in results.",
        "use_them": ["You want referrals and to message people at the company",
                     "You want recruiters to find you through your profile",
                     "You are targeting startups or mid-size companies we don't track"],
        "use_us": ["You want a clean list of what big employers have open today, without promoted placements",
                   "You want to see the published salary range and visa statement before clicking",
                   "You want no account and no sign-in to search"],
        "sources": [("LinkedIn: Jobs pricing tip sheet (promoted jobs, daily budget)", "https://business.linkedin.com/content/dam/me/business/en-us/talent-solutions-lodestone/body/pdf/LinkedIn-Jobs-Pricing-Tipsheet.pdf"),
                    ("LinkedIn Help: promoted job posts", "https://www.linkedin.com/help/linkedin/answer/74053")],
    },
    {
        "slug": "glassdoor", "name": "Glassdoor", "url": "https://www.glassdoor.com",
        "what": "a site for employee reviews, self-reported salaries and interview reports, with job listings; its owner Recruit Holdings announced in 2025 that Glassdoor's operations would be integrated into Indeed",
        "model": "Run by Recruit Holdings alongside Indeed; employers pay for branding and job advertising.",
        "use_them": ["You want employee reviews and interview questions for a company",
                     "You want self-reported salaries, including bonuses and stock",
                     "You want to research culture before you apply"],
        "use_us": ["You want the pay range the employer itself published on the posting, not self-reported estimates",
                   "You want every open role at a big company, refreshed nightly from its careers page",
                   "You want visa sponsorship statements and remote/hybrid filters on live roles"],
        "sources": [("Bloomberg: Indeed, Glassdoor to cut 1,300 jobs; operations to combine", "https://www.bloomberg.com/news/articles/2025-07-10/indeed-glassdoor-to-cut-1-300-jobs-in-ai-focused-consolidation"),
                    ("CBS News: Indeed and Glassdoor layoffs, Glassdoor integrated into Indeed", "https://www.cbsnews.com/news/indeed-glassdoor-layoffs-ai-job-search")],
    },
    {
        "slug": "ziprecruiter", "name": "ZipRecruiter", "url": "https://www.ziprecruiter.com",
        "what": "a job marketplace that distributes employers' paid job ads across many job boards and matches candidates to them",
        "model": "Employers pay to post and distribute jobs; job seekers use it free.",
        "use_them": ["You want small and mid-size employers and local roles",
                     "You want the site to match and push jobs to you by email"],
        "use_us": ["You want only Fortune 500 and top tech employers, read from their own careers pages",
                   "You want to see published pay ranges and visa statements and filter on them",
                   "You don't want to create an account"],
        "sources": [],
    },
    {
        "slug": "levels-fyi", "name": "Levels.fyi", "url": "https://www.levels.fyi",
        "what": "the best-known site for tech compensation, built on salaries, levels and offers that employees submit",
        "model": "Free crowdsourced compensation data, with paid services such as negotiation help.",
        "use_them": ["You want total compensation (base, stock, bonus) by level at a specific tech company",
                     "You are comparing levels across companies (L5 at Google vs E5 at Meta)",
                     "You are negotiating an offer"],
        "use_us": ["You want the open roles themselves, with the range each employer published on its posting",
                   "You care about non-tech Fortune 500 employers too: banks, retail, healthcare, industrials",
                   "You want visa statements, remote filters and an RSS feed per company"],
        "sources": [("How Levels.fyi grew (Alexander Jarvis)", "https://www.alexanderjarvis.com/levels-doing-things-that-dont-scale/")],
    },
    {
        "slug": "simplify", "name": "Simplify", "url": "https://simplify.jobs",
        "what": "a job search platform best known for its browser extension that autofills applications and tracks them, and for its GitHub lists of new-grad and internship roles",
        "model": "Free to use, with premium features (Simplify+).",
        "use_them": ["You apply to many jobs and want forms autofilled",
                     "You want an application tracker and AI-written resumes"],
        "use_us": ["You want to find which big-company roles are open and what they pay before applying",
                   "You want every open role at a company, not only a curated list",
                   "You want free data: CSV downloads, an API and an MCP server for AI assistants"],
        "sources": [("Chrome Web Store: Simplify Copilot", "https://chromewebstore.google.com/detail/simplify-copilot-autofill/pbanhockgagggenencehbnadejlgchfc"),
                    ("GitHub: SimplifyJobs/New-Grad-Positions", "https://github.com/SimplifyJobs/New-Grad-Positions")],
    },
    {
        "slug": "hiringcafe", "name": "HiringCafe", "url": "https://hiring.cafe",
        "what": "a free job search engine that reads jobs from companies' career pages and adds AI search",
        "model": "Free for job seekers; the company has raised a $6.8M pre-seed round.",
        "use_them": ["You want the widest set of companies, including startups and international roles",
                     "You want AI-powered search and matching"],
        "use_us": ["You want a focused list: Fortune 500 and top tech employers only",
                   "You want published pay, visa statements and hiring data reports per company",
                   "You want open data and an MCP server your AI assistant can query"],
        "sources": [("The Next Web: HiringCafe raises $6.8M", "https://thenextweb.com/news/hiringcafe-6-8m-pre-seed-ai-talent-agent")],
    },
    {
        "slug": "wellfound", "name": "Wellfound", "url": "https://wellfound.com",
        "what": "a job board for startup roles (formerly AngelList Talent), with salary and equity shown on many listings",
        "model": "Free for candidates; startups pay for recruiting tools.",
        "use_them": ["You want to work at a startup", "You want to see equity ranges"],
        "use_us": ["You want Fortune 500 and big-tech employers", "You want visa sponsorship statements and remote filters on big-company roles"],
        "sources": [],
    },
]
SLUGS = {c["slug"]: c for c in COMPETITORS}
