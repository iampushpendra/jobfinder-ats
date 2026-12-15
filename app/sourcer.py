"""Source US jobs from public job-board APIs into SQLite.

Run standalone to refresh the local job store:

    python3 -m app.sourcer

Sources: Greenhouse, Lever and Ashby board APIs, Workday's public CXS search
endpoint, and the public careers-site search APIs of Amazon, Apple, Microsoft
and Netflix. Meta (robots.txt forbids automated collection) and Google (no
public JSON API; results pages are disallowed in robots.txt) are not sourced.

Only US jobs are stored. Each posting is classified at sync (app/geo.py) from
the board's structured location data where it has any (Greenhouse offices,
Lever country/allLocations, Ashby postal addresses, a Workday "United States"
location facet, the big-tech sites' US search filters), then from the location
text. `country_source` records why a row was kept. Descriptions are sanitized
(app/enrich.py) and pay ranges and visa sponsorship read from structured fields
and the description. Workday list results carry no description: those are
fetched per job, a capped number per night (WORKDAY_DESC_PER_NIGHT), and kept
across syncs.
"""
import fcntl
import json
import os
import random
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from . import enrich, geo

# ── Fetch limits (all overridable from the environment) ───────────────
# Per-company cap on stored (US) jobs, by source. Single-request boards (Greenhouse, Lever,
# Ashby) cost nothing extra per job; paged sources cost one request per page, so their caps
# bound the night's request count: Workday 2000 = 100 pages of 20, Amazon 10000 = 100 pages
# of 100 (its search stops at offset 10000), Apple 6000 = 300 pages of 20, Microsoft and
# Netflix 10 per page behind a strict rate limit. MAX_JOBS_<ATS> overrides one source,
# cfg["max"] one company; MAX_JOBS_PER_COMPANY is a hard ceiling over all of them.
SOURCE_CAPS = {
    "greenhouse": 5000, "lever": 5000, "ashby": 5000, "workday": 2000,
    "amazon": 10000, "apple": 6000, "microsoft": 1500, "netflix": 1000,
}
SOURCE_CAPS.update({ats: int(os.environ[f"MAX_JOBS_{ats.upper()}"]) for ats in SOURCE_CAPS
                    if os.environ.get(f"MAX_JOBS_{ats.upper()}", "").isdigit()})
MAX_JOBS_PER_COMPANY = int(os.environ.get("MAX_JOBS_PER_COMPANY", "10000"))
SYNC_WORKERS = int(os.environ.get("SYNC_WORKERS", "16"))  # boards fetched at once (per-host limits below)
WORKDAY_DESC_PER_NIGHT = int(os.environ.get("WORKDAY_DESC_PER_NIGHT", "3000"))
WORKDAY_DESC_WORKERS = int(os.environ.get("WORKDAY_DESC_WORKERS", "8"))
WORKDAY_DESC_RETRY_DAYS = 7   # a posting whose detail fetch failed is retried after this long
TIMEOUT = 20
# Politeness: at most HOST_CONCURRENCY requests in flight per host, spaced PAGE_DELAY seconds
# apart (HOST_RULES overrides both, plus the backoff base, for hosts that throttle hard).
PAGE_DELAY = float(os.environ.get("PAGE_DELAY", "0.25"))
HOST_CONCURRENCY = int(os.environ.get("HOST_CONCURRENCY", "2"))
HOST_RULES = {
    # Eightfold-hosted search APIs answer 429 after a handful of quick requests.
    "apply.careers.microsoft.com": {"interval": 8.0, "concurrency": 1, "backoff": 30.0},
    "explore.jobs.netflix.net": {"interval": 8.0, "concurrency": 1, "backoff": 30.0},
    "www.amazon.jobs": {"interval": 1.0, "concurrency": 1},
    "jobs.apple.com": {"interval": 1.0, "concurrency": 1},
}
HTTP_RETRIES = int(os.environ.get("HTTP_RETRIES", "4"))   # retries after the first try (429, 5xx, network)
BACKOFF_BASE = 2.0      # seconds; doubles per retry, plus up to 25% jitter
BACKOFF_MAX = 300.0     # never wait longer than this for one retry ...
RETRY_AFTER_MAX = 600   # ... and give up at once if a Retry-After asks for more
# Safety rail: a company that had at least SHRINK_MIN_PREV jobs and now returns fewer than
# SHRINK_FLOOR of them is treated as a failed fetch (old rows kept), unless its rows are
# already older than STALE_DAYS (then the drop is accepted as real).
SHRINK_MIN_PREV = int(os.environ.get("SHRINK_MIN_PREV", "200"))
SHRINK_FLOOR = float(os.environ.get("SHRINK_FLOOR", "0.1"))
STALE_DAYS = int(os.environ.get("STALE_DAYS", "3"))
REMOVED_KEEP_DAYS = 30  # tombstones of removed postings (first_seen, Workday description) kept this long
USER_AGENT = "jobfinder-ats/5.0 (+https://github.com/iampushpendra/jobfinder-ats)"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(ROOT, "jobs.db")

# Boards verified to answer publicly. fortune500 marks companies on Fortune's US
# 500 list (2025 edition); subsidiaries and non-US-listed companies are not
# marked. "hq" is set for employers headquartered outside the US: a bare
# "Remote" there is not assumed to mean the US.
COMPANIES = {
    # ── Greenhouse ─────────────────────────────────────────────────
    "airbnb": {"name": "Airbnb", "ats": "greenhouse", "slug": "airbnb", "fortune500": True},
    "block": {"name": "Block", "ats": "greenhouse", "slug": "block", "fortune500": True},
    "brex": {"name": "Brex", "ats": "greenhouse", "slug": "brex"},
    "cloudflare": {"name": "Cloudflare", "ats": "greenhouse", "slug": "cloudflare"},
    "coinbase": {"name": "Coinbase", "ats": "greenhouse", "slug": "coinbase"},
    "databricks": {"name": "Databricks", "ats": "greenhouse", "slug": "databricks"},
    "datadog": {"name": "Datadog", "ats": "greenhouse", "slug": "datadog"},
    "dropbox": {"name": "Dropbox", "ats": "greenhouse", "slug": "dropbox"},
    "figma": {"name": "Figma", "ats": "greenhouse", "slug": "figma"},
    "gitlab": {"name": "GitLab", "ats": "greenhouse", "slug": "gitlab"},
    "instacart": {"name": "Instacart", "ats": "greenhouse", "slug": "instacart"},
    "lyft": {"name": "Lyft", "ats": "greenhouse", "slug": "lyft"},
    "pinterest": {"name": "Pinterest", "ats": "greenhouse", "slug": "pinterest"},
    "reddit": {"name": "Reddit", "ats": "greenhouse", "slug": "reddit"},
    "stripe": {"name": "Stripe", "ats": "greenhouse", "slug": "stripe"},
    # Added in 5.0 (verified US boards, 2026-12-12)
    "attentive": {"name": "Attentive", "ats": "greenhouse", "slug": "attentive"},
    "netskope": {"name": "Netskope", "ats": "greenhouse", "slug": "netskope"},
    "tanium": {"name": "Tanium", "ats": "greenhouse", "slug": "tanium"},
    "sigmacomputing": {"name": "Sigma Computing", "ats": "greenhouse", "slug": "sigmacomputing"},
    "seatgeek": {"name": "SeatGeek", "ats": "greenhouse", "slug": "seatgeek"},
    "doximity": {"name": "Doximity", "ats": "greenhouse", "slug": "doximity"},
    "figure": {"name": "Figure", "ats": "greenhouse", "slug": "figure"},
    "twilio": {"name": "Twilio", "ats": "greenhouse", "slug": "twilio"},
    "vercel": {"name": "Vercel", "ats": "greenhouse", "slug": "vercel"},
    "spacex": {"name": "SpaceX", "ats": "greenhouse", "slug": "spacex"},
    "anduril": {"name": "Anduril", "ats": "greenhouse", "slug": "andurilindustries"},
    "carvana": {"name": "Carvana", "ats": "greenhouse", "slug": "carvana", "fortune500": True},
    "anthropic": {"name": "Anthropic", "ats": "greenhouse", "slug": "anthropic"},
    "coupang": {"name": "Coupang", "ats": "greenhouse", "slug": "coupang", "fortune500": True, "hq": "KR"},
    "doordash": {"name": "DoorDash", "ats": "greenhouse", "slug": "doordashusa", "fortune500": True},
    "oscar": {"name": "Oscar Health", "ats": "greenhouse", "slug": "oscar", "fortune500": True},
    "lucid": {"name": "Lucid Motors", "ats": "greenhouse", "slug": "lucidmotors"},
    "rocketlab": {"name": "Rocket Lab", "ats": "greenhouse", "slug": "rocketlab"},
    "mongodb": {"name": "MongoDB", "ats": "greenhouse", "slug": "mongodb"},
    "relativity": {"name": "Relativity Space", "ats": "greenhouse", "slug": "relativity"},
    "zscaler": {"name": "Zscaler", "ats": "greenhouse", "slug": "zscaler"},
    "verkada": {"name": "Verkada", "ats": "greenhouse", "slug": "verkada"},
    "elastic": {"name": "Elastic", "ats": "greenhouse", "slug": "elastic"},
    "okta": {"name": "Okta", "ats": "greenhouse", "slug": "okta"},
    "waymo": {"name": "Waymo", "ats": "greenhouse", "slug": "waymo"},
    "samsara": {"name": "Samsara", "ats": "greenhouse", "slug": "samsara"},
    "toast": {"name": "Toast", "ats": "greenhouse", "slug": "toast"},
    "roblox": {"name": "Roblox", "ats": "greenhouse", "slug": "roblox"},
    "flexport": {"name": "Flexport", "ats": "greenhouse", "slug": "flexport"},
    "affirm": {"name": "Affirm", "ats": "greenhouse", "slug": "affirm"},
    "janestreet": {"name": "Jane Street", "ats": "greenhouse", "slug": "janestreet"},
    "robinhood": {"name": "Robinhood", "ats": "greenhouse", "slug": "robinhood"},
    "fivetran": {"name": "Fivetran", "ats": "greenhouse", "slug": "fivetran"},
    "scaleai": {"name": "Scale AI", "ats": "greenhouse", "slug": "scaleai"},
    "intercom": {"name": "Intercom", "ats": "greenhouse", "slug": "intercom", "hq": "IE"},
    "imc": {"name": "IMC Trading", "ats": "greenhouse", "slug": "imc", "hq": "NL"},
    "klaviyo": {"name": "Klaviyo", "ats": "greenhouse", "slug": "klaviyo"},
    "asana": {"name": "Asana", "ats": "greenhouse", "slug": "asana"},
    "nuro": {"name": "Nuro", "ats": "greenhouse", "slug": "nuro"},
    "zoominfo": {"name": "ZoomInfo", "ats": "greenhouse", "slug": "zoominfo"},
    "gusto": {"name": "Gusto", "ats": "greenhouse", "slug": "gusto"},
    "jfrog": {"name": "JFrog", "ats": "greenhouse", "slug": "jfrog", "hq": "IL"},
    "smartsheet": {"name": "Smartsheet", "ats": "greenhouse", "slug": "smartsheet"},
    "chime": {"name": "Chime", "ats": "greenhouse", "slug": "chime"},
    "motional": {"name": "Motional", "ats": "greenhouse", "slug": "motional"},
    "upstart": {"name": "Upstart", "ats": "greenhouse", "slug": "upstart"},
    "jumptrading": {"name": "Jump Trading", "ats": "greenhouse", "slug": "jumptrading"},
    "faire": {"name": "Faire", "ats": "greenhouse", "slug": "faire"},
    "mercury": {"name": "Mercury", "ats": "greenhouse", "slug": "mercury"},
    "carta": {"name": "Carta", "ats": "greenhouse", "slug": "carta"},
    "duolingo": {"name": "Duolingo", "ats": "greenhouse", "slug": "duolingo"},
    "sofi": {"name": "SoFi", "ats": "greenhouse", "slug": "sofi"},
    "cloverhealth": {"name": "Clover Health", "ats": "greenhouse", "slug": "cloverhealth"},
    "pagerduty": {"name": "PagerDuty", "ats": "greenhouse", "slug": "pagerduty"},
    "peloton": {"name": "Peloton", "ats": "greenhouse", "slug": "peloton"},
    "twitch": {"name": "Twitch", "ats": "greenhouse", "slug": "twitch"},
    "hubspot": {"name": "HubSpot", "ats": "greenhouse", "slug": "hubspotjobs"},
    "coursera": {"name": "Coursera", "ats": "greenhouse", "slug": "coursera"},
    "mixpanel": {"name": "Mixpanel", "ats": "greenhouse", "slug": "mixpanel"},
    "kodiak": {"name": "Kodiak Robotics", "ats": "greenhouse", "slug": "kodiak"},
    "newrelic": {"name": "New Relic", "ats": "greenhouse", "slug": "newrelic"},
    "virtu": {"name": "Virtu Financial", "ats": "greenhouse", "slug": "virtu"},
    "checkr": {"name": "Checkr", "ats": "greenhouse", "slug": "checkr"},
    "launchdarkly": {"name": "LaunchDarkly", "ats": "greenhouse", "slug": "launchdarkly"},
    "starburst": {"name": "Starburst", "ats": "greenhouse", "slug": "starburst"},
    "discord": {"name": "Discord", "ats": "greenhouse", "slug": "discord"},
    "nextdoor": {"name": "Nextdoor", "ats": "greenhouse", "slug": "nextdoor"},
    "sumologic": {"name": "Sumo Logic", "ats": "greenhouse", "slug": "sumologic"},
    "groupon": {"name": "Groupon", "ats": "greenhouse", "slug": "groupon"},
    "flatironhealth": {"name": "Flatiron Health", "ats": "greenhouse", "slug": "flatironhealth"},
    "squarespace": {"name": "Squarespace", "ats": "greenhouse", "slug": "squarespace"},
    "tripadvisor": {"name": "Tripadvisor", "ats": "greenhouse", "slug": "tripadvisor"},
    "betterment": {"name": "Betterment", "ats": "greenhouse", "slug": "betterment"},
    "circleci": {"name": "CircleCI", "ats": "greenhouse", "slug": "circleci"},
    "stitchfix": {"name": "Stitch Fix", "ats": "greenhouse", "slug": "stitchfix"},
    "airtable": {"name": "Airtable", "ats": "greenhouse", "slug": "airtable"},
    "glossier": {"name": "Glossier", "ats": "greenhouse", "slug": "glossier"},
    "cockroachlabs": {"name": "Cockroach Labs", "ats": "greenhouse", "slug": "cockroachlabs"},
    "lattice": {"name": "Lattice", "ats": "greenhouse", "slug": "lattice"},
    "offerup": {"name": "OfferUp", "ats": "greenhouse", "slug": "offerup"},
    "netlify": {"name": "Netlify", "ats": "greenhouse", "slug": "netlify"},
    "planetscale": {"name": "PlanetScale", "ats": "greenhouse", "slug": "planetscale"},
    "stabilityai": {"name": "Stability AI", "ats": "greenhouse", "slug": "stabilityai", "hq": "GB"},
    "coreweave": {"name": "CoreWeave", "ats": "greenhouse", "slug": "coreweave"},
    "qualtrics": {"name": "Qualtrics", "ats": "greenhouse", "slug": "qualtrics"},
    "riotgames": {"name": "Riot Games", "ats": "greenhouse", "slug": "riotgames"},
    "scopely": {"name": "Scopely", "ats": "greenhouse", "slug": "scopely"},
    "thetradedesk": {"name": "The Trade Desk", "ats": "greenhouse", "slug": "thetradedesk"},
    "drw": {"name": "DRW", "ats": "greenhouse", "slug": "drweng"},
    "optiver": {"name": "Optiver", "ats": "greenhouse", "slug": "optiverus", "hq": "NL"},
    "box": {"name": "Box", "ats": "greenhouse", "slug": "boxinc"},
    "fanduel": {"name": "FanDuel", "ats": "greenhouse", "slug": "fanduel"},
    "glean": {"name": "Glean", "ats": "greenhouse", "slug": "gleanwork"},
    "epicgames": {"name": "Epic Games", "ats": "greenhouse", "slug": "epicgames"},
    "justworks": {"name": "Justworks", "ats": "greenhouse", "slug": "justworks"},
    "togetherai": {"name": "Together AI", "ats": "greenhouse", "slug": "togetherai"},
    "pubmatic": {"name": "PubMatic", "ats": "greenhouse", "slug": "pubmatic"},
    "gong": {"name": "Gong", "ats": "greenhouse", "slug": "gongio"},
    "zocdoc": {"name": "Zocdoc", "ats": "greenhouse", "slug": "zocdoc"},
    "neo4j": {"name": "Neo4j", "ats": "greenhouse", "slug": "neo4j"},
    "contentful": {"name": "Contentful", "ats": "greenhouse", "slug": "contentful", "hq": "DE"},
    "ziprecruiter": {"name": "ZipRecruiter", "ats": "greenhouse", "slug": "ziprecruiter"},
    "axios": {"name": "Axios", "ats": "greenhouse", "slug": "axios"},
    "chargepoint": {"name": "ChargePoint", "ats": "greenhouse", "slug": "chargepoint"},
    "singlestore": {"name": "SingleStore", "ats": "greenhouse", "slug": "singlestore"},
    "bitwarden": {"name": "Bitwarden", "ats": "greenhouse", "slug": "bitwarden"},
    "everlane": {"name": "Everlane", "ats": "greenhouse", "slug": "everlane"},
    "dataiku": {"name": "Dataiku", "ats": "greenhouse", "slug": "dataiku", "hq": "FR"},
    "gofundme": {"name": "GoFundMe", "ats": "greenhouse", "slug": "gofundme"},
    "omadahealth": {"name": "Omada Health", "ats": "greenhouse", "slug": "omadahealth"},
    "algolia": {"name": "Algolia", "ats": "greenhouse", "slug": "algolia", "hq": "FR"},
    "prizepicks": {"name": "PrizePicks", "ats": "greenhouse", "slug": "prizepicks"},
    "voxmedia": {"name": "Vox Media", "ats": "greenhouse", "slug": "voxmedia"},
    "yugabyte": {"name": "Yugabyte", "ats": "greenhouse", "slug": "yugabyte"},
    "godaddy": {"name": "GoDaddy", "ats": "greenhouse", "slug": "godaddy"},
    "typeform": {"name": "Typeform", "ats": "greenhouse", "slug": "typeform", "hq": "ES"},
    "buzzfeed": {"name": "BuzzFeed", "ats": "greenhouse", "slug": "buzzfeed"},
    "kickstarter": {"name": "Kickstarter", "ats": "greenhouse", "slug": "kickstarter"},
    # Added in 5.1 for the dev-first site: US tech employers with many engineering roles
    # (boards probed 2026-12-13; kept with 5+ US jobs and some engineering roles)
    "addepar": {"name": "Addepar", "ats": "greenhouse", "slug": "addepar1"},
    "alloy": {"name": "Alloy", "ats": "greenhouse", "slug": "alloy"},
    "appian": {"name": "Appian", "ats": "greenhouse", "slug": "appian"},
    "archer": {"name": "Archer Aviation", "ats": "greenhouse", "slug": "archer56"},
    "astranis": {"name": "Astranis", "ats": "greenhouse", "slug": "astranis"},
    "billcom": {"name": "BILL", "ats": "greenhouse", "slug": "billcom"},
    "blend": {"name": "Blend", "ats": "greenhouse", "slug": "blend"},
    "braze": {"name": "Braze", "ats": "greenhouse", "slug": "braze"},
    "c3ai": {"name": "C3 AI", "ats": "greenhouse", "slug": "c3iot"},
    "compass": {"name": "Compass", "ats": "greenhouse", "slug": "urbancompass"},
    "digitalocean": {"name": "DigitalOcean", "ats": "greenhouse", "slug": "digitalocean98"},
    "fastly": {"name": "Fastly", "ats": "greenhouse", "slug": "fastly"},
    "fireblocks": {"name": "Fireblocks", "ats": "greenhouse", "slug": "fireblocks"},
    "gemini": {"name": "Gemini", "ats": "greenhouse", "slug": "gemini"},
    "grafanalabs": {"name": "Grafana Labs", "ats": "greenhouse", "slug": "grafanalabs"},
    "harness": {"name": "Harness", "ats": "greenhouse", "slug": "harnessinc"},
    "honeycomb": {"name": "Honeycomb", "ats": "greenhouse", "slug": "honeycomb"},
    "hudsonrivertrading": {"name": "Hudson River Trading", "ats": "greenhouse", "slug": "wehrtyou"},
    "labelbox": {"name": "Labelbox", "ats": "greenhouse", "slug": "labelbox"},
    "mozilla": {"name": "Mozilla", "ats": "greenhouse", "slug": "mozilla"},
    "navan": {"name": "Navan", "ats": "greenhouse", "slug": "tripactions"},
    "pingidentity": {"name": "Ping Identity", "ats": "greenhouse", "slug": "pingidentity"},
    "point72": {"name": "Point72", "ats": "greenhouse", "slug": "point72"},
    "purestorage": {"name": "Pure Storage", "ats": "greenhouse", "slug": "purestorage"},
    "ripple": {"name": "Ripple", "ats": "greenhouse", "slug": "ripple"},
    "rubrik": {"name": "Rubrik", "ats": "greenhouse", "slug": "rubrik"},
    "sambanova": {"name": "SambaNova", "ats": "greenhouse", "slug": "sambanovasystems"},
    "sentinelone": {"name": "SentinelOne", "ats": "greenhouse", "slug": "sentinellabs"},
    "snorkelai": {"name": "Snorkel AI", "ats": "greenhouse", "slug": "snorkelai"},
    "sourcegraph": {"name": "Sourcegraph", "ats": "greenhouse", "slug": "sourcegraph91"},
    "tailscale": {"name": "Tailscale", "ats": "greenhouse", "slug": "tailscale"},
    "towerresearch": {"name": "Tower Research Capital", "ats": "greenhouse", "slug": "towerresearchcapital"},
    "varda": {"name": "Varda Space", "ats": "greenhouse", "slug": "vardaspace"},
    "warp": {"name": "Warp", "ats": "greenhouse", "slug": "warp"},
    "wikimedia": {"name": "Wikimedia Foundation", "ats": "greenhouse", "slug": "wikimedia"},
    "wiz": {"name": "Wiz", "ats": "greenhouse", "slug": "wizinc"},
    "yext": {"name": "Yext", "ats": "greenhouse", "slug": "yext"},
    "zipline": {"name": "Zipline", "ats": "greenhouse", "slug": "flyzipline"},
    # ── Workday (CXS: https://{slug}.wd{wd}.myworkdayjobs.com/wday/cxs/{slug}/{site}/jobs) ──
    "nvidia": {"name": "NVIDIA", "ats": "workday", "slug": "nvidia", "wd": 5, "site": "NVIDIAExternalCareerSite", "fortune500": True},
    "salesforce": {"name": "Salesforce", "ats": "workday", "slug": "salesforce", "wd": 12, "site": "External_Career_Site", "fortune500": True},
    "adobe": {"name": "Adobe", "ats": "workday", "slug": "adobe", "wd": 5, "site": "external_experienced", "fortune500": True},
    "intel": {"name": "Intel", "ats": "workday", "slug": "intel", "wd": 1, "site": "External", "fortune500": True},
    "target": {"name": "Target", "ats": "workday", "slug": "target", "wd": 5, "site": "targetcareers", "fortune500": True},
    "cvshealth": {"name": "CVS Health", "ats": "workday", "slug": "cvshealth", "wd": 1, "site": "CVS_Health_Careers", "fortune500": True},
    "capitalone": {"name": "Capital One", "ats": "workday", "slug": "capitalone", "wd": 12, "site": "Capital_One", "fortune500": True},
    "mastercard": {"name": "Mastercard", "ats": "workday", "slug": "mastercard", "wd": 1, "site": "CorporateCareers", "fortune500": True},
    "3m": {"name": "3M", "ats": "workday", "slug": "3m", "wd": 1, "site": "Search", "fortune500": True},
    "boeing": {"name": "Boeing", "ats": "workday", "slug": "boeing", "wd": 1, "site": "EXTERNAL_CAREERS", "fortune500": True},
    "chevron": {"name": "Chevron", "ats": "workday", "slug": "chevron", "wd": 5, "site": "jobs", "fortune500": True},
    "pfizer": {"name": "Pfizer", "ats": "workday", "slug": "pfizer", "wd": 1, "site": "PfizerCareers", "fortune500": True},
    "johnsonandjohnson": {"name": "Johnson & Johnson", "ats": "workday", "slug": "jj", "wd": 5, "site": "JJ", "fortune500": True},
    "humana": {"name": "Humana", "ats": "workday", "slug": "humana", "wd": 5, "site": "Humana_External_Career_Site", "fortune500": True},
    "hp": {"name": "HP", "ats": "workday", "slug": "hp", "wd": 5, "site": "ExternalCareerSite", "fortune500": True},
    "motorolasolutions": {"name": "Motorola Solutions", "ats": "workday", "slug": "motorolasolutions", "wd": 5, "site": "Careers", "fortune500": True},
    "workday": {"name": "Workday", "ats": "workday", "slug": "workday", "wd": 5, "site": "Workday", "fortune500": True},
    "statestreet": {"name": "State Street", "ats": "workday", "slug": "statestreet", "wd": 1, "site": "Global", "fortune500": True},
    "northropgrumman": {"name": "Northrop Grumman", "ats": "workday", "slug": "ngc", "wd": 1, "site": "Northrop_Grumman_External_Site", "fortune500": True},
    "generalmotors": {"name": "General Motors", "ats": "workday", "slug": "generalmotors", "wd": 5, "site": "Careers_GM", "fortune500": True},
    "crowdstrike": {"name": "CrowdStrike", "ats": "workday", "slug": "crowdstrike", "wd": 5, "site": "crowdstrikecareers"},
    "paypal": {"name": "PayPal", "ats": "workday", "slug": "paypal", "wd": 1, "site": "jobs", "fortune500": True},
    "broadcom": {"name": "Broadcom", "ats": "workday", "slug": "broadcom", "wd": 1, "site": "External_Career", "fortune500": True},
    "zillow": {"name": "Zillow", "ats": "workday", "slug": "zillow", "wd": 5, "site": "Zillow_Group_External"},
    "nike": {"name": "Nike", "ats": "workday", "slug": "nike", "wd": 1, "site": "nke", "fortune500": True},
    "moderna": {"name": "Moderna", "ats": "workday", "slug": "modernatx", "wd": 1, "site": "M_tx"},
    "gilead": {"name": "Gilead", "ats": "workday", "slug": "gilead", "wd": 1, "site": "gileadcareers", "fortune500": True},
    "amgen": {"name": "Amgen", "ats": "workday", "slug": "amgen", "wd": 1, "site": "Careers", "fortune500": True},
    "bristolmyerssquibb": {"name": "Bristol Myers Squibb", "ats": "workday", "slug": "bristolmyerssquibb", "wd": 5, "site": "BMS", "fortune500": True},
    "elevancehealth": {"name": "Elevance Health", "ats": "workday", "slug": "elevancehealth", "wd": 1, "site": "ANT", "fortune500": True},
    "cigna": {"name": "Cigna", "ats": "workday", "slug": "cigna", "wd": 5, "site": "cignacareers", "fortune500": True},
    "blackrock": {"name": "BlackRock", "ats": "workday", "slug": "blackrock", "wd": 1, "site": "BlackRock_Professional", "fortune500": True},
    "mckesson": {"name": "McKesson", "ats": "workday", "slug": "mckesson", "wd": 3, "site": "External_Careers", "fortune500": True},
    "cardinalhealth": {"name": "Cardinal Health", "ats": "workday", "slug": "cardinalhealth", "wd": 1, "site": "EXT", "fortune500": True},
    "caterpillar": {"name": "Caterpillar", "ats": "workday", "slug": "cat", "wd": 5, "site": "CaterpillarCareers", "fortune500": True},
    "rtx": {"name": "RTX", "ats": "workday", "slug": "globalhr", "wd": 5, "site": "REC_RTX_Ext_Gateway", "fortune500": True},
    "cocacola": {"name": "Coca-Cola", "ats": "workday", "slug": "coke", "wd": 1, "site": "coca-cola-careers", "fortune500": True},
    "travelers": {"name": "Travelers", "ats": "workday", "slug": "travelers", "wd": 5, "site": "External", "fortune500": True},
    "allstate": {"name": "Allstate", "ats": "workday", "slug": "allstate", "wd": 5, "site": "allstate_careers", "fortune500": True},
    "aig": {"name": "AIG", "ats": "workday", "slug": "aig", "wd": 1, "site": "aig", "fortune500": True},
    "equifax": {"name": "Equifax", "ats": "workday", "slug": "equifax", "wd": 5, "site": "External"},
    "hpe": {"name": "HPE", "ats": "workday", "slug": "hpe", "wd": 5, "site": "Jobsathpe", "fortune500": True},
    "appliedmaterials": {"name": "Applied Materials", "ats": "workday", "slug": "amat", "wd": 1, "site": "External", "fortune500": True},
    "analogdevices": {"name": "Analog Devices", "ats": "workday", "slug": "analogdevices", "wd": 1, "site": "External", "fortune500": True},
    "marvell": {"name": "Marvell", "ats": "workday", "slug": "marvell", "wd": 1, "site": "MarvellCareers"},
    "fidelityinvestments": {"name": "Fidelity Investments", "ats": "workday", "slug": "fmr", "wd": 1, "site": "FidelityCareers"},
    "bankofamerica": {"name": "Bank of America", "ats": "workday", "slug": "ghr", "wd": 1, "site": "Lateral-US", "fortune500": True},
    "wellsfargo": {"name": "Wells Fargo", "ats": "workday", "slug": "wf", "wd": 1, "site": "WellsFargoJobs", "fortune500": True},
    "citi": {"name": "Citi", "ats": "workday", "slug": "citi", "wd": 5, "site": "2", "fortune500": True},
    "usbank": {"name": "US Bank", "ats": "workday", "slug": "usbank", "wd": 1, "site": "US_Bank_Careers", "fortune500": True},
    "mondelez": {"name": "Mondelez", "ats": "workday", "slug": "mdlz", "wd": 3, "site": "External", "fortune500": True},
    "kraftheinz": {"name": "Kraft Heinz", "ats": "workday", "slug": "heinz", "wd": 1, "site": "KraftHeinz_Careers", "fortune500": True},
    "procterandgamble": {"name": "Procter & Gamble", "ats": "workday", "slug": "pg", "wd": 5, "site": "1000", "fortune500": True},
    "generaldynamics": {"name": "General Dynamics IT", "ats": "workday", "slug": "gdit", "wd": 5, "site": "External_Career_Site", "fortune500": True},
    "thermofisher": {"name": "Thermo Fisher", "ats": "workday", "slug": "thermofisher", "wd": 5, "site": "ThermoFisherCareers", "fortune500": True},
    "abbott": {"name": "Abbott", "ats": "workday", "slug": "abbott", "wd": 5, "site": "abbottcareers", "fortune500": True},
    "medtronic": {"name": "Medtronic", "ats": "workday", "slug": "medtronic", "wd": 1, "site": "MedtronicCareers"},
    "baxter": {"name": "Baxter", "ats": "workday", "slug": "baxter", "wd": 1, "site": "baxter", "fortune500": True},
    "bectondickinson": {"name": "Becton Dickinson", "ats": "workday", "slug": "bdx", "wd": 1, "site": "EXTERNAL_CAREER_SITE_USA", "fortune500": True},
    "merck": {"name": "Merck", "ats": "workday", "slug": "msd", "wd": 5, "site": "SearchJobs", "fortune500": True},
    "homedepot": {"name": "Home Depot", "ats": "workday", "slug": "homedepot", "wd": 5, "site": "CareerDepot", "fortune500": True},
    "lowes": {"name": "Lowe's", "ats": "workday", "slug": "lowes", "wd": 5, "site": "LWS_External_CS", "fortune500": True},
    "gapinc": {"name": "Gap Inc", "ats": "workday", "slug": "gapinc", "wd": 1, "site": "GAPINC", "fortune500": True},
    "tmobile": {"name": "T-Mobile", "ats": "workday", "slug": "tmobile", "wd": 1, "site": "External", "fortune500": True},
    "verizon": {"name": "Verizon", "ats": "workday", "slug": "verizon", "wd": 12, "site": "verizon-careers", "fortune500": True},
    "atandt": {"name": "AT&T", "ats": "workday", "slug": "att", "wd": 1, "site": "ATTGeneral", "fortune500": True},
    "snap": {"name": "Snap", "ats": "workday", "slug": "snapchat", "wd": 1, "site": "snap"},
    "synchrony": {"name": "Synchrony", "ats": "workday", "slug": "synchronyfinancial", "wd": 5, "site": "Careers", "fortune500": True},
    "visa": {"name": "Visa", "ats": "workday", "slug": "visa", "wd": 5, "site": "Visa", "fortune500": True},
    "fiserv": {"name": "Fiserv", "ats": "workday", "slug": "fiserv", "wd": 5, "site": "EXT", "fortune500": True},
    "fis": {"name": "FIS", "ats": "workday", "slug": "fis", "wd": 5, "site": "SearchJobs", "fortune500": True},
    "prudential": {"name": "Prudential", "ats": "workday", "slug": "pru", "wd": 5, "site": "Careers", "fortune500": True},
    "geaerospace": {"name": "GE Aerospace", "ats": "workday", "slug": "geaerospace", "wd": 5, "site": "GE_ExternalSite", "fortune500": True},
    "gevernova": {"name": "GE Vernova", "ats": "workday", "slug": "gevernova", "wd": 5, "site": "Vernova_ExternalSite", "fortune500": True},
    "micron": {"name": "Micron", "ats": "workday", "slug": "micron", "wd": 1, "site": "External", "fortune500": True},
    "cisco": {"name": "Cisco", "ats": "workday", "slug": "cisco", "wd": 5, "site": "Cisco_Careers", "fortune500": True},
    "redhat": {"name": "Red Hat", "ats": "workday", "slug": "redhat", "wd": 5, "site": "jobs"},
    "sony": {"name": "Sony", "ats": "workday", "slug": "sonyglobal", "wd": 1, "site": "SonyGlobalCareers", "hq": "JP"},
    "warnerbrosdiscovery": {"name": "Warner Bros. Discovery", "ats": "workday", "slug": "warnerbros", "wd": 5, "site": "global", "fortune500": True},
    "zoom": {"name": "Zoom", "ats": "workday", "slug": "zoom", "wd": 5, "site": "Zoom"},
    # Added in 5.0 (verified 2026-12-12)
    "morganstanley": {"name": "Morgan Stanley", "ats": "workday", "slug": "ms", "wd": 5, "site": "External", "fortune500": True},
    "centene": {"name": "Centene", "ats": "workday", "slug": "centene", "wd": 5, "site": "Centene_External", "fortune500": True},
    "equinix": {"name": "Equinix", "ats": "workday", "slug": "equinix", "wd": 1, "site": "External", "fortune500": True},
    "kla": {"name": "KLA", "ats": "workday", "slug": "kla", "wd": 1, "site": "Search", "fortune500": True},
    "gehealthcare": {"name": "GE HealthCare", "ats": "workday", "slug": "gehc", "wd": 5, "site": "GEHC_ExternalSite", "fortune500": True},
    "johnsoncontrols": {"name": "Johnson Controls", "ats": "workday", "slug": "jci", "wd": 5, "site": "JCI"},
    # Added in 5.1 for the dev-first site: US tech employers with many engineering roles
    # (boards probed 2026-12-13; kept with 5+ US jobs and some engineering roles)
    "ebay": {"name": "eBay", "ats": "workday", "slug": "ebay", "wd": 5, "site": "apply", "fortune500": True},
    "leidos": {"name": "Leidos", "ats": "workday", "slug": "leidos", "wd": 5, "site": "External", "fortune500": True},
    "cadence": {"name": "Cadence", "ats": "workday", "slug": "cadence", "wd": 1, "site": "External_Careers"},
    "ciena": {"name": "Ciena", "ats": "workday", "slug": "ciena", "wd": 5, "site": "Careers"},
    "athenahealth": {"name": "athenahealth", "ats": "workday", "slug": "athenahealth", "wd": 1, "site": "External"},
    "globalfoundries": {"name": "GlobalFoundries", "ats": "workday", "slug": "globalfoundries", "wd": 1, "site": "External"},
    "unisys": {"name": "Unisys", "ats": "workday", "slug": "unisys", "wd": 5, "site": "External"},
    "ncr": {"name": "NCR Voyix", "ats": "workday", "slug": "ncr", "wd": 1, "site": "ext_us"},
    "trimble": {"name": "Trimble", "ats": "workday", "slug": "trimble", "wd": 1, "site": "TrimbleCareers"},
    "ptc": {"name": "PTC", "ats": "workday", "slug": "ptc", "wd": 1, "site": "PTC"},
    # ── Lever ──────────────────────────────────────────────────────
    "palantir": {"name": "Palantir", "ats": "lever", "slug": "palantir"},
    "spotify": {"name": "Spotify", "ats": "lever", "slug": "spotify", "hq": "SE"},
    "zoox": {"name": "Zoox", "ats": "lever", "slug": "zoox"},
    "ro": {"name": "Ro", "ats": "lever", "slug": "ro"},
    "includedhealth": {"name": "Included Health", "ats": "lever", "slug": "includedhealth"},
    # Added in 5.1 for the dev-first site: US tech employers with many engineering roles
    # (boards probed 2026-12-13; kept with 5+ US jobs and some engineering roles)
    "veeva": {"name": "Veeva", "ats": "lever", "slug": "veeva"},
    "wealthfront": {"name": "Wealthfront", "ats": "lever", "slug": "wealthfront"},
    # ── Ashby ──────────────────────────────────────────────────────
    "openai": {"name": "OpenAI", "ats": "ashby", "slug": "openai"},
    "ramp": {"name": "Ramp", "ats": "ashby", "slug": "ramp"},
    "linear": {"name": "Linear", "ats": "ashby", "slug": "linear"},
    "notion": {"name": "Notion", "ats": "ashby", "slug": "notion"},
    "snowflake": {"name": "Snowflake", "ats": "ashby", "slug": "snowflake"},
    "plaid": {"name": "Plaid", "ats": "ashby", "slug": "plaid"},
    "benchling": {"name": "Benchling", "ats": "ashby", "slug": "benchling"},
    "thumbtack": {"name": "Thumbtack", "ats": "ashby", "slug": "thumbtack"},
    "whoop": {"name": "WHOOP", "ats": "ashby", "slug": "whoop"},
    "sentry": {"name": "Sentry", "ats": "ashby", "slug": "sentry"},
    "replit": {"name": "Replit", "ats": "ashby", "slug": "replit"},
    "perplexity": {"name": "Perplexity", "ats": "ashby", "slug": "perplexity"},
    "harvey": {"name": "Harvey", "ats": "ashby", "slug": "harvey"},
    "vanta": {"name": "Vanta", "ats": "ashby", "slug": "vanta"},
    "decagon": {"name": "Decagon", "ats": "ashby", "slug": "decagon"},
    "sierra": {"name": "Sierra", "ats": "ashby", "slug": "sierra"},
    "1password": {"name": "1Password", "ats": "ashby", "slug": "1password"},
    "hex": {"name": "Hex", "ats": "ashby", "slug": "hex"},
    "modal": {"name": "Modal", "ats": "ashby", "slug": "modal"},
    "baseten": {"name": "Baseten", "ats": "ashby", "slug": "baseten"},
    "cerebras": {"name": "Cerebras", "ats": "ashby", "slug": "cerebras"},
    "headway": {"name": "Headway", "ats": "ashby", "slug": "headway"},
    "paxos": {"name": "Paxos", "ats": "ashby", "slug": "paxos"},
    "alchemy": {"name": "Alchemy", "ats": "ashby", "slug": "alchemy"},
    "skydio": {"name": "Skydio", "ats": "ashby", "slug": "skydio"},
    "saronic": {"name": "Saronic", "ats": "ashby", "slug": "saronic"},
    # Added in 5.1 for the dev-first site: US tech employers with many engineering roles
    # (boards probed 2026-12-13; kept with 5+ US jobs and some engineering roles)
    "abridge": {"name": "Abridge", "ats": "ashby", "slug": "abridge"},
    "acorns": {"name": "Acorns", "ats": "ashby", "slug": "acorns"},
    "airbyte": {"name": "Airbyte", "ats": "ashby", "slug": "airbyte"},
    "amplitude": {"name": "Amplitude", "ats": "ashby", "slug": "amplitude"},
    "anyscale": {"name": "Anyscale", "ats": "ashby", "slug": "anyscale"},
    "characterai": {"name": "Character.AI", "ats": "ashby", "slug": "character"},
    "clickhouse": {"name": "ClickHouse", "ats": "ashby", "slug": "clickhouse"},
    "cognition": {"name": "Cognition", "ats": "ashby", "slug": "cognition"},
    "cohere": {"name": "Cohere", "ats": "ashby", "slug": "cohere", "hq": "CA"},
    "cribl": {"name": "Cribl", "ats": "ashby", "slug": "cribl"},
    "crusoe": {"name": "Crusoe", "ats": "ashby", "slug": "crusoe"},
    "dave": {"name": "Dave", "ats": "ashby", "slug": "dave"},
    "elevenlabs": {"name": "ElevenLabs", "ats": "ashby", "slug": "elevenlabs", "hq": "GB"},
    "ironclad": {"name": "Ironclad", "ats": "ashby", "slug": "ironcladhq"},
    "lambda": {"name": "Lambda", "ats": "ashby", "slug": "lambda"},
    "langchain": {"name": "LangChain", "ats": "ashby", "slug": "langchain"},
    "mercor": {"name": "Mercor", "ats": "ashby", "slug": "mercor"},
    "nerdwallet": {"name": "NerdWallet", "ats": "ashby", "slug": "nerdwallet"},
    "physicalintelligence": {"name": "Physical Intelligence", "ats": "ashby", "slug": "physicalintelligence"},
    "pinecone": {"name": "Pinecone", "ats": "ashby", "slug": "pinecone"},
    "quora": {"name": "Quora", "ats": "ashby", "slug": "quora"},
    "railway": {"name": "Railway", "ats": "ashby", "slug": "railway"},
    "redis": {"name": "Redis", "ats": "ashby", "slug": "redis"},
    "render": {"name": "Render", "ats": "ashby", "slug": "render"},
    "snyk": {"name": "Snyk", "ats": "ashby", "slug": "snyk"},
    "socure": {"name": "Socure", "ats": "ashby", "slug": "socure"},
    "strava": {"name": "Strava", "ats": "ashby", "slug": "strava"},
    "suno": {"name": "Suno", "ats": "ashby", "slug": "suno"},
    "supabase": {"name": "Supabase", "ats": "ashby", "slug": "supabase"},
    "temporal": {"name": "Temporal", "ats": "ashby", "slug": "temporal"},
    "webflow": {"name": "Webflow", "ats": "ashby", "slug": "webflow"},
    "writer": {"name": "Writer", "ats": "ashby", "slug": "writer"},
    "zip": {"name": "Zip", "ats": "ashby", "slug": "zip"},
    # ── Big tech careers sites (US postings) ───────────────────────
    "amazon": {"name": "Amazon", "ats": "amazon", "slug": "amazon", "fortune500": True},
    "apple": {"name": "Apple", "ats": "apple", "slug": "apple", "fortune500": True},
        # Microsoft and Netflix throttle hard: see HOST_RULES (paced, long backoff on 429).
    "microsoft": {"name": "Microsoft", "ats": "microsoft", "slug": "microsoft", "fortune500": True},
    "netflix": {"name": "Netflix", "ats": "netflix", "slug": "netflix", "fortune500": True},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    function TEXT,
    url TEXT NOT NULL,
    source TEXT NOT NULL,
    fortune500 INTEGER NOT NULL DEFAULT 0,
    posted TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    date_kind TEXT
);
CREATE INDEX IF NOT EXISTS jobs_company ON jobs(company);
CREATE INDEX IF NOT EXISTS jobs_company_nocase ON jobs(company COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS jobs_posted ON jobs(posted);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
-- Postings that left a board, kept REMOVED_KEEP_DAYS: one that comes back (a board that
-- skipped it for a night, a cap that it fell under and back over) keeps its first_seen
-- and any Workday description already fetched, instead of counting as new.
CREATE TABLE IF NOT EXISTS removed (
    id TEXT PRIMARY KEY, company TEXT, source TEXT, first_seen TEXT, removed_at TEXT,
    description TEXT, visa TEXT, salary_min REAL, salary_max REAL, salary_unit TEXT,
    salary_source TEXT, alt_location TEXT, desc_checked TEXT
);
"""
_TOMB = ("first_seen", "description", "visa", "salary_min", "salary_max", "salary_unit", "salary_source",
         "alt_location", "desc_checked")
# Columns added after the first schema (ALTER TABLE on old stores).
COLUMNS = (
    ("posted", "TEXT"), ("date_kind", "TEXT"),
    ("country_source", "TEXT"),     # why the row counts as a US job (geo.classify reason)
    ("geo", "TEXT"),                # " ca san-francisco remote ": state codes, metro slugs (geo.tags)
    ("workplace", "TEXT"),          # remote / hybrid / onsite from the board's structured data
    ("description", "TEXT"),        # sanitized HTML (enrich.sanitize)
    ("salary_min", "REAL"), ("salary_max", "REAL"), ("salary_unit", "TEXT"), ("salary_source", "TEXT"),
    ("visa", "TEXT"),               # yes / no / NULL (enrich.sponsorship)
    ("alt_location", "TEXT"),       # Workday detail locations when the list says "3 Locations"
    ("desc_checked", "TEXT"),       # last Workday detail attempt
)
LOC = "COALESCE(alt_location, location)"
_MULTI_RE = re.compile(r"^\s*\d+\s+locations?\s*$", re.I)


def db_path() -> str:
    return os.environ.get("JOBS_DB", DEFAULT_DB)


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)
    # WAL lets readers (local dev server, the static build) read while a sync writes.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    for col, kind in COLUMNS:
        if col not in have:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {kind}")
    return conn


def _norm_iso(value):
    """Normalise ATS timestamps (ISO strings or epoch ms) to UTC ISO strings."""
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _job(row, cfg, source):
    """A fetched posting. Besides the stored fields it carries what classification needs:
    loc_texts (office / secondary location names), countries (structured), search_us."""
    return {
        "id": str(row.get("id")),
        "company": cfg["name"],
        "title": row["title"],
        "location": row["location"],
        "function": row["function"],
        "url": row["url"],
        "source": source,
        "fortune500": 1 if cfg.get("fortune500") else 0,
        "posted": _norm_iso(row.get("posted")),
        # What `posted` means: "posted" (publish date) or "updated" (last edit, Greenhouse
        # boards that do not send first_published).
        "date_kind": row.get("date_kind") or "posted",
        "loc_texts": [t for t in row.get("loc_texts") or [] if t],
        "countries": [c for c in row.get("countries") or [] if c],
        "search_us": bool(row.get("search_us")),
        "raw_description": row.get("description"),
        "escaped": bool(row.get("escaped")),
        "salary": row.get("salary"),
        "workplace": row.get("workplace"),
    }


class _Host:
    def __init__(self, rule):
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.slots = threading.BoundedSemaphore(rule.get("concurrency", HOST_CONCURRENCY))


_hosts, _hosts_lock = {}, threading.Lock()


def _host(name):
    with _hosts_lock:
        if name not in _hosts:
            _hosts[name] = _Host(HOST_RULES.get(name, {}))
        return _hosts[name]


def _pace(name):
    """Wait for this host's next free slot (requests to one host are spaced `interval` apart)."""
    h = _host(name)
    interval = HOST_RULES.get(name, {}).get("interval", PAGE_DELAY)
    with h.lock:
        now = time.monotonic()
        wait = h.next_at - now
        h.next_at = max(now, h.next_at) + interval
    if wait > 0:
        time.sleep(wait)


def _cool_down(name, seconds):
    """Hold every request to this host for `seconds` (after a 429 / 5xx)."""
    h = _host(name)
    with h.lock:
        h.next_at = max(h.next_at, time.monotonic() + seconds)


def _retry_after(resp):
    """Seconds a 429/503 asks us to wait (delta-seconds or HTTP-date), or None."""
    value = (resp.headers.get("Retry-After") or "").strip()
    if value.isdigit():
        return int(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, int((when - datetime.now(timezone.utc)).total_seconds()))


def _backoff(name, attempt):
    base = HOST_RULES.get(name, {}).get("backoff", BACKOFF_BASE)
    return min(BACKOFF_MAX, base * 2 ** attempt * (1 + random.random() / 4))


def _send(method, url, **kw):
    """One HTTP call, paced per host and retried with exponential backoff on 429, 5xx and
    network errors (Retry-After honoured). Returns the last response; raises the network
    error if no response ever came. Bot challenges are returned at once, never retried."""
    name = urlsplit(url).hostname or ""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **kw.pop("headers", {})}
    h = _host(name)
    for attempt in range(HTTP_RETRIES + 1):
        resp = error = None
        with h.slots:
            _pace(name)
            try:
                resp = requests.request(method, url, headers=headers, timeout=TIMEOUT, **kw)
            except requests.RequestException as e:
                error = e
        if resp is not None and (_challenged(resp) or (resp.status_code != 429 and resp.status_code < 500)):
            return resp
        if attempt == HTTP_RETRIES:
            break
        asked = _retry_after(resp) if resp is not None else None
        if asked is not None and asked > RETRY_AFTER_MAX:
            break
        # The next _pace() sleeps it off, and every other thread bound for this host waits too.
        _cool_down(name, asked if asked is not None else _backoff(name, attempt))
    if resp is None:
        raise error
    return resp


def _request(method, url, **kw):
    """JSON from _send; raises for any error status left after the retries."""
    resp = _send(method, url, **kw)
    resp.raise_for_status()
    return resp.json()


def _challenged(resp):
    """True when a CDN answered with a bot challenge instead of the API."""
    return bool(resp.headers.get("cf-mitigated")) or (
        resp.status_code in (403, 429) and "text/html" in (resp.headers.get("Content-Type") or ""))


class Fetched(list):
    """A fetcher's rows. `partial` holds the error when paging stopped early: the rows are
    good (newest first) but the board's other postings were not seen this time."""
    partial = None


def _carry(rows, jobs):
    out = Fetched(jobs)
    out.partial = getattr(rows, "partial", None)
    return out


def cap_for(cfg) -> int:
    """How many US jobs one company may store (SOURCE_CAPS, cfg["max"], MAX_JOBS_PER_COMPANY)."""
    return min(cfg.get("max") or SOURCE_CAPS.get(cfg.get("ats"), 5000), MAX_JOBS_PER_COMPANY)


def company_cap(name) -> int:
    """cap_for() by display name (blog topics carry the name)."""
    cfg = next((c for c in COMPANIES.values() if c["name"] == name), {})
    return cap_for(cfg)


def _paged(fetch_page, page_size, cfg):
    """Collect rows page by page until the cap, a short page, or the reported total.

    A page that still fails after _request's retries ends paging: with nothing fetched the
    error propagates (the board failed), otherwise the rows so far come back marked partial.
    Pacing between pages is per host (_pace)."""
    cap = cap_for(cfg)
    rows, offset = Fetched(), 0
    while len(rows) < cap:
        try:
            page, total = fetch_page(offset)
        except Exception as e:
            if not rows:
                raise
            rows.partial = f"stopped at offset {offset}: {e}"
            break
        rows.extend(page)
        offset += page_size
        if len(page) < page_size or (total is not None and offset >= total):
            break
    del rows[cap:]
    return rows


def fetch_greenhouse(cfg):
    data = _request("GET", f"https://boards-api.greenhouse.io/v1/boards/{cfg['slug']}/jobs",
                    params={"content": "true", "pay_transparency": "true"})
    jobs = []
    for j in data.get("jobs", []):
        offices = j.get("offices") or []
        jobs.append(_job({
            "id": j.get("id"),
            "title": j.get("title") or "",
            "location": (j.get("location") or {}).get("name"),
            "function": ", ".join(d.get("name", "") for d in j.get("departments") or []),
            "url": j.get("absolute_url"),
            # first_published is the original posting date; updated_at changes on every edit.
            "posted": j.get("first_published") or j.get("updated_at"),
            "date_kind": "posted" if j.get("first_published") else "updated",
            # Office names ("US", "Remote - Canada") and their own location field (a place or an ISO code).
            "loc_texts": [o.get("name") for o in offices] + [
                o.get("location") for o in offices if o.get("location") and len(o["location"]) > 3],
            "countries": [o["location"] for o in offices if o.get("location") and len(o["location"]) == 2],
            "description": j.get("content"),
            "escaped": True,
            "salary": enrich.salary_from_greenhouse(j.get("pay_input_ranges")),
        }, cfg, "greenhouse"))
    return jobs


def _lever_html(j):
    html = j.get("description") or ""
    for block in j.get("lists") or []:
        html += f"<h3>{block.get('text') or ''}</h3><ul>{block.get('content') or ''}</ul>"
    return html + (j.get("additional") or "")


def fetch_lever(cfg):
    data = _request("GET", f"https://api.lever.co/v0/postings/{cfg['slug']}", params={"mode": "json"})
    jobs = []
    for j in data:
        categories = j.get("categories") or {}
        workplace = (j.get("workplaceType") or "").lower().replace("-", "")
        jobs.append(_job({
            "id": j.get("id"),
            "title": j.get("text") or j.get("title"),
            "location": categories.get("location"),
            "function": categories.get("team") or categories.get("department"),
            "url": j.get("hostedUrl"),
            "posted": j.get("createdAt"),
            "loc_texts": categories.get("allLocations") or [],
            "countries": [j.get("country")],
            "description": _lever_html(j),
            "salary": enrich.salary_from_lever(j.get("salaryRange")),
            "workplace": workplace if workplace in ("remote", "hybrid", "onsite") else None,
        }, cfg, "lever"))
    return jobs


def fetch_ashby(cfg):
    data = _request("GET", f"https://api.ashbyhq.com/posting-api/job-board/{cfg['slug']}",
                    params={"includeCompensation": "true"})
    jobs = []
    for j in data.get("jobs", []):
        if not j.get("isListed", True):
            continue
        secondary = j.get("secondaryLocations") or []
        addresses = [j.get("address")] + [s.get("address") for s in secondary]
        workplace = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}.get(
            (j.get("workplaceType") or "").lower().replace("-", ""))
        jobs.append(_job({
            "id": j.get("id"),
            "title": j.get("title"),
            "location": j.get("location"),
            "function": j.get("department"),
            "url": j.get("jobUrl"),
            "posted": j.get("publishedAt"),
            "loc_texts": [s.get("location") for s in secondary],
            "countries": [((a or {}).get("postalAddress") or {}).get("addressCountry") for a in addresses],
            "description": j.get("descriptionHtml"),
            "salary": enrich.salary_from_ashby(j.get("compensation")),
            "workplace": workplace or ("remote" if j.get("isRemote") and not j.get("workplaceType") else None),
        }, cfg, "ashby"))
    return jobs


def _workday_posted(text, now=None):
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' / 'Posted 30+ Days Ago' -> ISO."""
    now = now or datetime.now(timezone.utc)
    text = (text or "").lower()
    if "today" in text:
        days = 0
    elif "yesterday" in text:
        days = 1
    else:
        digits = "".join(c for c in text if c.isdigit())
        if not digits:
            return None
        days = int(digits)
    return (now - timedelta(days=days)).replace(microsecond=0).isoformat()


_US_NAMES = {"united states", "united states of america", "usa", "us", "u.s.", "u.s.a."}


def _workday_us_facet(facets):
    """(facetParameter, id) of a location facet value that means the United States, or None."""
    def walk(group, param):
        for v in group.get("values") or []:
            if "values" in v:
                found = walk(v, v.get("facetParameter") or param)
                if found:
                    return found
            elif (v.get("descriptor") or "").strip().lower() in _US_NAMES and v.get("id"):
                return param, v["id"]
        return None

    for f in facets or []:
        param = f.get("facetParameter") or ""
        if "loc" in param.lower() or "country" in param.lower():
            found = walk(f, param)
            if found and found[0]:
                return found
    return None


def workday_host(cfg):
    return f"https://{cfg['slug']}.wd{cfg['wd']}.myworkdayjobs.com"


def fetch_workday(cfg):
    host = workday_host(cfg)
    api = f"{host}/wday/cxs/{cfg['slug']}/{cfg['site']}/jobs"
    state = {"total": None, "facets": {}}

    def page(offset):
        data = _request("POST", api, json={"appliedFacets": state["facets"], "limit": 20, "offset": offset,
                                           "searchText": ""})
        if state["total"] is None:  # some tenants only report the total on the first page
            state["total"] = data.get("total") or 0
        return data.get("jobPostings") or [], state["total"] or None

    # Ask for US postings only when the tenant has a "United States" location facet, so the
    # per-company cap is spent on US jobs and multi-location rows ("3 Locations") are known to be US.
    first = _request("POST", api, json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""})
    us = _workday_us_facet(first.get("facets"))
    if us:
        state["facets"] = {us[0]: [us[1]]}
        rows = _paged(page, 20, cfg)
    else:
        state["total"] = first.get("total") or 0
        rows = _paged(lambda off: page(off) if off else (first.get("jobPostings") or [], state["total"] or None),
                      20, cfg)
    jobs = []
    for j in rows:
        path = j.get("externalPath") or ""
        if not path:
            continue
        req = (j.get("bulletFields") or [path])[0]
        # The path names the primary location too: /job/US-CA-Santa-Clara/...
        where = path.split("/")[2].replace("-", " ") if path.count("/") >= 3 else ""
        jobs.append(_job({
            "id": f"wd-{cfg['slug']}-{req}",
            "title": j.get("title"),
            "location": j.get("locationsText"),
            "function": "",
            "url": f"{host}/en-US/{cfg['site']}{path}",
            "posted": _workday_posted(j.get("postedOn")),
            "loc_texts": [where] if where and _MULTI_RE.match(j.get("locationsText") or "") else [],
            "search_us": bool(us),
        }, cfg, "workday"))
    return _carry(rows, jobs)


def _amazon_html(j):
    def block(title, body):
        return f"<h3>{title}</h3><p>{body}</p>" if body else ""
    return ((f"<p>{j['description']}</p>" if j.get("description") else "")
            + block("Basic qualifications", j.get("basic_qualifications"))
            + block("Preferred qualifications", j.get("preferred_qualifications")))


def fetch_amazon(cfg):
    def page(offset):
        data = _request("GET", "https://www.amazon.jobs/en/search.json", params={
            "offset": offset, "result_limit": 100, "sort": "recent", "country[]": "USA"})
        return data.get("jobs") or [], data.get("hits")

    rows, jobs = _paged(page, 100, cfg), []
    for j in rows:
        try:
            posted = datetime.strptime(j.get("posted_date") or "", "%B %d, %Y").isoformat()
        except ValueError:
            posted = None
        jobs.append(_job({
            "id": f"amzn-{j.get('id_icims') or j.get('id')}",
            "title": j.get("title"),
            "location": j.get("normalized_location") or j.get("location"),
            "function": j.get("job_category"),
            "url": "https://www.amazon.jobs" + j["job_path"] if j.get("job_path") else None,
            "posted": posted,
            "countries": [j.get("country_code")],
            "search_us": True,
            "description": _amazon_html(j),
        }, cfg, "amazon"))
    return _carry(rows, jobs)


def fetch_apple(cfg):
    def page(offset):
        data = _request("POST", "https://jobs.apple.com/api/v1/search", json={
            "query": "", "page": offset // 20 + 1, "locale": "en-us", "sort": "newest",
            "filters": {"range": {"standardWeeklyHours": {"start": None, "end": None}},
                        "locations": ["postLocation-USA"]},
            "format": {"longDate": "MMMM D, YYYY", "mediumDate": "MMM D, YYYY"}})
        res = data.get("res") or {}
        return res.get("searchResults") or [], res.get("totalRecords")

    rows, jobs = _paged(page, 20, cfg), []
    for j in rows:
        loc = (j.get("locations") or [{}])[0]
        summary = j.get("jobSummary") or ""
        jobs.append(_job({
            "id": f"apple-{j.get('id')}",
            "title": j.get("postingTitle"),
            "location": ", ".join(x for x in (loc.get("name"), loc.get("countryName")) if x),
            "function": (j.get("team") or {}).get("teamName"),
            "url": f"https://jobs.apple.com/en-us/details/{j.get('positionId')}/{j.get('transformedPostingTitle') or ''}",
            "posted": j.get("postDateInGMT"),
            "search_us": True,
            # The search API sends the posting's summary section, not the whole posting.
            "description": "".join(f"<p>{p}</p>" for p in summary.split("\n") if p.strip()) or None,
        }, cfg, "apple"))
    return _carry(rows, jobs)


def fetch_microsoft(cfg):
    base = "https://apply.careers.microsoft.com"

    def page(offset):
        data = _request("GET", f"{base}/api/pcsx/search", params={
            "domain": "microsoft.com", "query": "", "location": "United States", "start": offset})
        data = data.get("data") or {}
        return data.get("positions") or [], data.get("count")

    rows = _paged(page, 10, cfg)
    return _carry(rows, [_job({
        "id": f"msft-{j.get('id')}",
        "title": j.get("name"),
        "location": "; ".join(j.get("standardizedLocations") or j.get("locations") or []),
        "function": j.get("department"),
        "url": base + (j.get("positionUrl") or f"/careers/job/{j.get('id')}"),
        "posted": (j.get("postedTs") or 0) * 1000 or None,
        "description": j.get("jobDescription") or j.get("job_description"),
    }, cfg, "microsoft") for j in rows])


def fetch_netflix(cfg):
    def page(offset):
        data = _request("GET", "https://explore.jobs.netflix.net/api/apply/v2/jobs",
                        params={"domain": "netflix.com", "start": offset, "num": 10})
        return data.get("positions") or [], data.get("count")

    rows = _paged(page, 10, cfg)
    return _carry(rows, [_job({
        "id": f"nflx-{j.get('id')}",
        "title": j.get("name"),
        "location": "; ".join(j.get("locations") or []) or j.get("location"),
        "function": j.get("department"),
        "url": j.get("canonicalPositionUrl"),
        "posted": (j.get("t_create") or 0) * 1000 or None,
        "description": j.get("job_description"),
    }, cfg, "netflix") for j in rows])


FETCHERS = {
    "greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
    "workday": fetch_workday, "amazon": fetch_amazon, "apple": fetch_apple,
    "microsoft": fetch_microsoft, "netflix": fetch_netflix,
}
ATS_SOURCES = tuple(FETCHERS)


def board_url(cfg) -> str:
    slug = cfg.get("slug", "")
    return {
        "greenhouse": f"https://job-boards.greenhouse.io/{slug}",
        "lever": f"https://jobs.lever.co/{slug}",
        "ashby": f"https://jobs.ashbyhq.com/{slug}",
        "workday": f"https://{slug}.wd{cfg.get('wd')}.myworkdayjobs.com/{cfg.get('site')}",
        "amazon": "https://www.amazon.jobs/en/search?country%5B%5D=USA",
        "apple": "https://jobs.apple.com/en-us/search?location=united-states-USA",
        "microsoft": "https://apply.careers.microsoft.com/careers",
        "netflix": "https://explore.jobs.netflix.net/careers",
    }.get(cfg.get("ats"), "#")


# ── Classification and enrichment ───────────────────────────────────

def finish(job, cfg):
    """Classify one fetched posting; for a US job fill the stored fields. Returns (keep, reason)."""
    keep, reason = geo.classify([job.get("location") or ""] + job.get("loc_texts", []), job.get("countries", ()),
                                search_us=job.get("search_us"), us_employer=not cfg.get("hq"))
    if not keep:
        return False, reason
    desc = enrich.sanitize(job.pop("raw_description", None), unescape=job.pop("escaped", False))
    job["description"] = desc or None
    text = enrich.to_text(desc) if desc else ""
    pay, source = job.pop("salary", None), "structured"
    if not pay and text:
        pay, source = enrich.salary_from_text(text), "description"
    job["salary_min"], job["salary_max"], job["salary_unit"] = pay if pay else (None, None, None)
    job["salary_source"] = source if pay else None
    job["visa"] = enrich.sponsorship(text) if text else None
    job["country_source"] = reason
    us_texts = [job.get("location") or ""] + [t for t in job.get("loc_texts", []) if geo.part_is_us(t) == "us"]
    job["geo"] = " " + " ".join(sorted(set().union(*(geo.tags(t) for t in us_texts)))) + " "
    for k in ("loc_texts", "countries", "search_us"):
        job.pop(k, None)
    return True, reason


def fetch_company(key: str, cfg: dict, report=None, errors=None):
    """Fetch one board: its US jobs, newest first, capped. None on failure (the caller keeps old rows).

    The result is a Fetched list: `partial` is set when paging stopped early (the caller
    upserts those rows without pruning). report, when given, collects (company, id, location,
    reason, kept) for every posting seen; errors (a dict) gets key -> error text on failure.
    """
    fetch = FETCHERS.get(cfg.get("ats", ""))
    if not fetch:
        print(f"Unsupported ATS for {key}: {cfg.get('ats')}")
        if errors is not None:
            errors[key] = f"unsupported ATS {cfg.get('ats')}"
        return None
    try:
        jobs = fetch(cfg)
    except Exception as e:
        print(f"{cfg.get('ats')} error for {key}: {e}")
        if errors is not None:
            errors[key] = str(e)[:300]
        return None
    partial = getattr(jobs, "partial", None)
    if partial:
        print(f"{cfg.get('ats')} partial fetch for {key} ({len(jobs)} rows): {partial}")
    unique = {}
    for j in jobs:
        j["title"] = (j.get("title") or "").strip()
        j["location"] = j.get("location") or "Location not specified"
        j["function"] = j.get("function") or ""
        j["url"] = j.get("url") or ""
        j.setdefault("posted", None)
        j.setdefault("date_kind", "posted")
        if j["title"] and j["url"]:
            unique.setdefault(j["id"], j)
    kept = []
    for j in unique.values():
        keep, reason = finish(j, cfg)
        if report is not None:
            report.append((cfg["name"], j["source"], j["id"], j["title"], j["location"], reason, keep))
        if keep:
            kept.append(j)
    kept.sort(key=lambda j: j.get("posted") or "", reverse=True)
    out = Fetched(kept[:cap_for(cfg)])
    out.partial = partial
    return out


STORED = ("id", "company", "title", "location", "function", "url", "source", "fortune500", "posted",
          "date_kind", "country_source", "geo", "workplace", "description", "salary_min", "salary_max",
          "salary_unit", "salary_source", "visa")


def _save_company(conn, cfg, jobs, now, prune=True):
    """Upsert one board's jobs. prune: delete its rows that were not in this fetch (a full
    fetch); otherwise (a partial fetch) only rows unseen for STALE_DAYS go. Removed rows are
    tombstoned so a posting that returns keeps its first_seen. Returns (added, removed)."""
    company, source = cfg["name"], cfg["ats"]
    before = {r[0] for r in conn.execute("SELECT id FROM jobs WHERE company = ? AND source = ?",
                                         (company, source))}
    rows = [{**{k: j.get(k) for k in STORED}, "now": now} for j in jobs]
    conn.executemany(f"""
        INSERT INTO jobs ({", ".join(STORED)}, first_seen, last_seen)
        VALUES ({", ".join(":" + k for k in STORED)}, :now, :now)
        ON CONFLICT(id) DO UPDATE SET
            company = excluded.company, title = excluded.title, location = excluded.location,
            function = excluded.function, url = excluded.url, source = excluded.source,
            fortune500 = excluded.fortune500, posted = excluded.posted, date_kind = excluded.date_kind,
            country_source = excluded.country_source, workplace = excluded.workplace,
            -- Workday lists carry no description: keep the one fetched from the detail endpoint.
            description = COALESCE(excluded.description, jobs.description),
            salary_source = CASE WHEN excluded.salary_min IS NOT NULL THEN excluded.salary_source ELSE jobs.salary_source END,
            salary_unit = CASE WHEN excluded.salary_min IS NOT NULL THEN excluded.salary_unit ELSE jobs.salary_unit END,
            salary_max = CASE WHEN excluded.salary_min IS NOT NULL THEN excluded.salary_max ELSE jobs.salary_max END,
            salary_min = COALESCE(excluded.salary_min, jobs.salary_min),
            visa = CASE WHEN excluded.description IS NOT NULL THEN excluded.visa ELSE jobs.visa END,
            alt_location = CASE WHEN excluded.location = jobs.location THEN jobs.alt_location END,
            geo = CASE WHEN excluded.location = jobs.location AND jobs.alt_location IS NOT NULL
                       THEN jobs.geo ELSE excluded.geo END,
            last_seen = excluded.last_seen
    """, rows)
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM seen")
    conn.executemany("INSERT OR IGNORE INTO seen (id) VALUES (?)", [(j["id"],) for j in jobs])
    # Back from the tombstone: the original first_seen, and the Workday description if the
    # board still sends none.
    back = {r[0] for r in conn.execute("SELECT id FROM removed WHERE id IN (SELECT id FROM seen)")}
    conn.execute("""UPDATE jobs SET first_seen = (SELECT r.first_seen FROM removed r WHERE r.id = jobs.id)
                    WHERE id IN (SELECT id FROM removed WHERE id IN (SELECT id FROM seen))""")
    keep_desc = ", ".join(f"{c} = r.{c}" for c in _TOMB if c != "first_seen")
    conn.execute(f"""UPDATE jobs SET {keep_desc} FROM removed r
                     WHERE r.id = jobs.id AND jobs.description IS NULL AND r.description IS NOT NULL
                       AND jobs.id IN (SELECT id FROM seen)""")
    conn.execute("DELETE FROM removed WHERE id IN (SELECT id FROM seen)")
    # Postings gone from the board (or no longer in the US) are no longer listed.
    gone = "company = ? AND source = ? AND id NOT IN (SELECT id FROM seen)"
    args = [company, source]
    if not prune:
        gone += " AND last_seen < ?"
        args.append((datetime.fromisoformat(now) - timedelta(days=STALE_DAYS)).isoformat(timespec="seconds"))
    cols = ", ".join(_TOMB)
    conn.execute(f"""INSERT OR REPLACE INTO removed (id, company, source, removed_at, {cols})
                     SELECT id, company, source, ?, {cols} FROM jobs WHERE {gone}""", [now, *args])
    removed = conn.execute(f"DELETE FROM jobs WHERE {gone}", args).rowcount
    added = len({j["id"] for j in jobs} - before - back)
    return added, removed


def remove_jobs(conn, ids, now):
    """Tombstone and delete postings by id (a posting that comes back keeps its first_seen).
    Returns how many were removed."""
    if not ids:
        return 0
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS drop_ids (id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM drop_ids")
    conn.executemany("INSERT OR IGNORE INTO drop_ids (id) VALUES (?)", [(i,) for i in ids])
    cols = ", ".join(_TOMB)
    conn.execute(f"""INSERT OR REPLACE INTO removed (id, company, source, removed_at, {cols})
                     SELECT id, company, source, ?, {cols} FROM jobs WHERE id IN (SELECT id FROM drop_ids)""", (now,))
    return conn.execute("DELETE FROM jobs WHERE id IN (SELECT id FROM drop_ids)").rowcount


def _suspect_drop(conn, cfg, jobs, now):
    """Why a fetch that returned (almost) nothing for a big board should not replace its
    rows, or None. A drop is believed once the old rows are older than STALE_DAYS."""
    prev, newest = conn.execute("SELECT COUNT(*), MAX(last_seen) FROM jobs WHERE company = ? AND source = ?",
                                (cfg["name"], cfg["ats"])).fetchone()
    if prev < SHRINK_MIN_PREV or len(jobs) >= prev * SHRINK_FLOOR:
        return None
    stale = (datetime.fromisoformat(now) - timedelta(days=STALE_DAYS)).isoformat(timespec="seconds")
    if newest and newest < stale:
        return None
    return f"returned {len(jobs)} jobs, had {prev}: kept the old rows"


def _migrate(conn):
    """Bring a store from before the US-only pivot in line: drop rows from sources we no longer
    load (the jobfinder export) and classify old rows from their location text."""
    marks = ",".join("?" * len(FETCHERS))
    conn.execute(f"DELETE FROM jobs WHERE source NOT IN ({marks})", tuple(FETCHERS))
    hq = {c["name"]: c.get("hq") for c in COMPANIES.values()}
    old = conn.execute("SELECT id, company, location FROM jobs WHERE country_source IS NULL").fetchall()
    drop, keep = [], []
    for job_id, company, location in old:
        ok, reason = geo.classify([location or ""], us_employer=not hq.get(company))
        if ok:
            keep.append((reason + "-legacy", " " + " ".join(geo.tags(location or "")) + " ", job_id))
        else:
            drop.append((job_id,))
    conn.executemany("DELETE FROM jobs WHERE id = ?", drop)
    conn.executemany("UPDATE jobs SET country_source = ?, geo = ? WHERE id = ?", keep)
    return len(drop)


@contextmanager
def _sync_lock(path):
    """Non-blocking exclusive lock shared by every process using this DB."""
    f = open(path + ".lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


def _set_meta(conn, key, value):
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


# Boards that page (one request per 10-100 jobs) start first so they are not the long tail.
_SLOW_FIRST = {"microsoft": 0, "netflix": 0, "apple": 1, "amazon": 1, "workday": 2}


def sync(companies=None, path=None, report_path=None, details=None):
    """Fetch every board and upsert its US jobs into SQLite. Failed boards keep their old rows.

    Rows are written as each board finishes, then Workday descriptions are fetched for up
    to `details` postings (default WORKDAY_DESC_PER_NIGHT). report_path (or env SYNC_REPORT)
    gets every posting's classification as JSON lines. The run's stats (per company status,
    jobs added / removed, errors, duration) are stored as JSON in meta "last_run_stats".
    Returns counts(), or None if another process is already syncing this DB.
    """
    full = companies is None
    companies = COMPANIES if full else companies
    path = path or db_path()
    report_path = report_path or os.environ.get("SYNC_REPORT")
    with _sync_lock(path) as got:
        if not got:
            return None
        started = time.time()
        conn = _connect(path)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _migrate(conn)
        conn.commit()

        failed, report, reasons, errors, per = [], [], {}, {}, {}
        order = sorted(companies, key=lambda k: _SLOW_FIRST.get(companies[k].get("ats"), 9))
        with ThreadPoolExecutor(max_workers=SYNC_WORKERS) as pool:
            futures = {pool.submit(fetch_company, key, companies[key], report, errors): key for key in order}
            for fut in as_completed(futures):
                key = futures.pop(fut)  # drop the reference so saved rows can be freed
                cfg, jobs = companies[key], fut.result()
                stat = per[key] = {"name": cfg["name"], "source": cfg.get("ats"), "status": "ok",
                                   "fetched": 0, "added": 0, "removed": 0}
                if jobs is None:
                    failed.append(key)
                    stat.update(status="failed", error=errors.get(key, "fetch failed"))
                    continue
                stat["fetched"] = len(jobs)
                why = _suspect_drop(conn, cfg, jobs, now)
                if why:
                    print(f"safety rail for {key}: {why}")
                    failed.append(key)
                    stat.update(status="suspect", error=why)
                    continue
                partial = getattr(jobs, "partial", None)
                if partial:
                    stat.update(status="partial", error=partial)
                stat["added"], stat["removed"] = _save_company(conn, cfg, jobs, now, prune=not partial)
                conn.commit()
        for _, source, _, _, _, reason, kept in report:
            k = f"{'kept' if kept else 'dropped'}:{reason}"
            reasons[k] = reasons.get(k, 0) + 1
        if report_path:
            with open(report_path, "w") as f:
                for row in report:
                    f.write(json.dumps(dict(zip(("company", "source", "id", "title", "location", "reason",
                                                 "kept"), row))) + "\n")

        if full:
            # Drop rows of boards that were removed from COMPANIES.
            configured = {(c["name"], c["ats"]) for c in companies.values()}
            for name, source in conn.execute("SELECT DISTINCT company, source FROM jobs").fetchall():
                if (name, source) not in configured:
                    conn.execute("DELETE FROM jobs WHERE company = ? AND source = ?", (name, source))
        keep_from = (datetime.fromisoformat(now) - timedelta(days=REMOVED_KEEP_DAYS)).isoformat(timespec="seconds")
        conn.execute("DELETE FROM removed WHERE removed_at < ?", (keep_from,))
        conn.commit()
        fetch_seconds = round(time.time() - started)

        limit = WORKDAY_DESC_PER_NIGHT if details is None else details
        detail_stats = fetch_workday_details(conn, companies, limit) if limit > 0 else {}
        from . import liveness  # noqa: E402  (imports sourcer)
        link_stats = liveness.run_checks(conn, companies, now)
        link_stats["expired"] = liveness.expire(conn, now) if full else 0

        stats = {"started": now, "duration_s": round(time.time() - started), "fetch_s": fetch_seconds,
                 "companies": per, "workday_details": detail_stats, "liveness": link_stats,
                 "added": sum(c["added"] for c in per.values()),
                 "removed": sum(c["removed"] for c in per.values())}
        _set_meta(conn, "last_sync", now)
        _set_meta(conn, "last_sync_failed", ",".join(sorted(failed)))
        _set_meta(conn, "last_sync_report", json.dumps({"postings": reasons, "workday_details": detail_stats},
                                                       sort_keys=True))
        _set_meta(conn, "last_run_stats", json.dumps(stats, sort_keys=True))
        conn.commit()
        conn.close()
    return counts(path)


def last_run_stats(path=None) -> dict:
    """The stats sync() stored for its last run ({} before the first)."""
    conn = _connect(path or db_path())
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_run_stats'").fetchone()
    conn.close()
    return json.loads(row[0]) if row else {}


# ── Workday descriptions (one request per posting, a capped number per night) ──

def _workday_detail(url, cfg):
    """jobPostingInfo for one posting: (info, status). status: ok, gone, challenged, error.
    Paced per host and retried like every other request (_send)."""
    prefix = f"{workday_host(cfg)}/en-US/{cfg['site']}"
    if not url.startswith(prefix):
        return None, "error"
    api = f"{workday_host(cfg)}/wday/cxs/{cfg['slug']}/{cfg['site']}{url[len(prefix):]}"
    try:
        resp = _send("GET", api)
    except requests.RequestException:
        return None, "error"
    if _challenged(resp):
        return None, "challenged"
    if resp.status_code in (404, 410):
        return None, "gone"
    if resp.status_code != 200:
        return None, "error"
    try:
        return (resp.json() or {}).get("jobPostingInfo") or {}, "ok"
    except ValueError:
        return None, "error"


def fetch_workday_details(conn, companies, limit, workers=None):
    """Fill description / pay / sponsorship for Workday postings that lack one, newest first.

    Stops for good on a bot challenge (no retries, no workarounds) and per host after
    five failures in a row. Returns counts by outcome.
    """
    by_name = {c["name"]: c for c in companies.values() if c.get("ats") == "workday"}
    if not by_name:
        return {}
    retry_before = (datetime.now(timezone.utc) - timedelta(days=WORKDAY_DESC_RETRY_DAYS)).isoformat(timespec="seconds")
    marks = ",".join("?" * len(by_name))
    todo = conn.execute(
        f"SELECT id, company, url, location FROM jobs WHERE source = 'workday' AND description IS NULL "
        f"AND company IN ({marks}) AND (desc_checked IS NULL OR desc_checked < ?) "
        f"ORDER BY COALESCE(posted, first_seen) DESC, id LIMIT ?",
        (*by_name, retry_before, int(limit))).fetchall()
    stats, lock, stop = {}, threading.Lock(), threading.Event()
    fails = {}

    def one(row):
        job_id, company, url, location = row
        cfg = by_name[company]
        host = workday_host(cfg)
        if stop.is_set() or fails.get(host, 0) >= 5:
            return job_id, None, "skipped", location
        info, status = _workday_detail(url, cfg)
        with lock:
            fails[host] = 0 if status in ("ok", "gone") else fails.get(host, 0) + 1
            if status == "challenged":
                stop.set()
        return job_id, info, status, location

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with ThreadPoolExecutor(max_workers=workers or WORKDAY_DESC_WORKERS) as pool:
        for job_id, info, status, location in pool.map(one, todo):
            stats[status] = stats.get(status, 0) + 1
            if status == "skipped":
                continue
            if status == "gone":  # the posting's own endpoint says it no longer exists
                remove_jobs(conn, [job_id], now)
                continue
            if status != "ok":
                conn.execute("UPDATE jobs SET desc_checked = ? WHERE id = ?", (now, job_id))
                continue
            desc = enrich.sanitize(info.get("jobDescription")) or None
            text = enrich.to_text(desc) if desc else ""
            pay = enrich.salary_from_text(text) if text else None
            places = [p for p in [info.get("location")] + list(info.get("additionalLocations") or []) if p]
            alt = "; ".join(places) if places and (_MULTI_RE.match(location or "") or
                                                   location == "Location not specified") else None
            sets = {"description": desc, "visa": enrich.sponsorship(text) if text else None, "desc_checked": now}
            if pay:
                sets.update(salary_min=pay[0], salary_max=pay[1], salary_unit=pay[2], salary_source="description")
            if alt:
                sets.update(alt_location=alt, geo=" " + " ".join(geo.tags(alt)) + " ")
            assign = ", ".join(f"{k} = ?" for k in sets)
            conn.execute(f"UPDATE jobs SET {assign} WHERE id = ? AND description IS NULL",
                         (*sets.values(), job_id))
            if sum(stats.values()) % 100 == 0:  # progress survives a killed run
                conn.commit()
    conn.commit()
    if stop.is_set():
        print("workday details: bot challenge, stopped for tonight")
    return stats


# ── Reading ─────────────────────────────────────────────────────────

def counts(path=None) -> dict:
    path = path or db_path()
    conn = _connect(path)
    total, companies = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT company) FROM jobs").fetchone()
    f500_jobs, f500_companies = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT company) FROM jobs WHERE fortune500 = 1").fetchone()
    by_source = dict(conn.execute(
        "SELECT source, COUNT(*) FROM jobs GROUP BY source").fetchall())
    by_company = [
        {"company": c, "jobs": n, "fortune500": bool(f)}
        for c, n, f in conn.execute(
            "SELECT company, COUNT(*), MAX(fortune500) FROM jobs "
            "GROUP BY company ORDER BY COUNT(*) DESC, company").fetchall()
    ]
    with_salary, with_desc, sponsors = conn.execute(
        "SELECT COUNT(salary_min), COUNT(description), SUM(visa = 'yes') FROM jobs").fetchone()
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    conn.close()
    return {
        "total": total,
        "companies": companies,
        "fortune500_jobs": f500_jobs,
        "fortune500_companies": f500_companies,
        "by_source": by_source,
        "by_company": by_company,
        "with_salary": with_salary,
        "with_description": with_desc,
        "sponsors": sponsors or 0,
        "last_sync": meta.get("last_sync"),
    }


def _filters(function="", location="", ids=None, company="", posted_from="", posted_to="", geo_tag=""):
    """function / location take one substring or a list of alternatives (any may match).
    geo_tag: a state code or metro slug from geo.tags() (or a list: any may match)."""
    where, params = [], []
    functions = [function] if isinstance(function, str) else list(function or [])
    locations = [location] if isinstance(location, str) else list(location or [])
    functions, locations = [f for f in functions if f], [x for x in locations if x]
    if functions:
        # Workday and some careers sites have no department, so match titles too.
        where.append("(" + " OR ".join(["LOWER(function) LIKE ? OR LOWER(title) LIKE ?"] * len(functions)) + ")")
        for f in functions:
            params += [f"%{f.lower()}%"] * 2
    if locations:
        where.append("(" + " OR ".join([f"LOWER({LOC}) LIKE ?"] * len(locations)) + ")")
        params += [f"%{x.lower()}%" for x in locations]
    tags = [geo_tag] if isinstance(geo_tag, str) else list(geo_tag or [])
    tags = [t for t in tags if t]
    if tags:
        where.append("(" + " OR ".join(["geo LIKE ?"] * len(tags)) + ")")
        params += [f"% {t} %" for t in tags]
    if company:
        where.append("company = ? COLLATE NOCASE")
        params.append(company)
    if posted_from:
        where.append("COALESCE(posted, first_seen) >= ?")
        params.append(posted_from)
    if posted_to:
        where.append("COALESCE(posted, first_seen) < ?")
        params.append(posted_to)
    if ids is not None:
        where.append(f"id IN ({','.join('?' * len(ids))})" if ids else "0")
        params.extend(ids)
    return (" WHERE " + " AND ".join(where)) if where else "", params


FIELDS = ("id", "company", "title", "location", "function", "url", "source", "fortune500", "posted", "first_seen",
          "date_kind", "geo", "workplace", "salary_min", "salary_max", "salary_unit", "visa", "has_desc",
          "country_source")


def search_jobs(function="", location="", ids=None, path=None, company="",
                posted_from="", posted_to="", limit=None, offset=0, geo_tag=""):
    where, params = _filters(function, location, ids, company, posted_from, posted_to, geo_tag)
    sql = (f"SELECT id, company, title, {LOC}, function, url, source, fortune500, posted, first_seen, "
           "date_kind, geo, workplace, salary_min, salary_max, salary_unit, visa, "
           "description IS NOT NULL AND description != '', country_source "
           "FROM jobs" + where + " ORDER BY COALESCE(posted, first_seen) DESC, company, title, id")
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
    conn = _connect(path or db_path())
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        j = dict(zip(FIELDS, r))
        j["fortune500"], j["has_desc"] = bool(j["fortune500"]), bool(j["has_desc"])
        j["date_kind"] = j["date_kind"] or _default_kind(j["source"])
        j["geo"] = (j["geo"] or "").strip()
        out.append(j)
    return out


def description(job_id, path=None):
    conn = _connect(path or db_path())
    row = conn.execute("SELECT description FROM jobs WHERE id = ?", (job_id,)).fetchone()
    conn.close()
    return (row[0] if row else None) or ""


def _default_kind(source):
    """date_kind for rows saved before the column existed."""
    return "updated" if source == "greenhouse" else "posted"


def count_jobs(function="", location="", ids=None, path=None, company="",
               posted_from="", posted_to="", geo_tag="") -> int:
    where, params = _filters(function, location, ids, company, posted_from, posted_to, geo_tag)
    conn = _connect(path or db_path())
    n = conn.execute("SELECT COUNT(*) FROM jobs" + where, params).fetchone()[0]
    conn.close()
    return n


if __name__ == "__main__":
    print(f"Database: {db_path()}")
    started = time.time()
    c = sync()
    if c is None:
        raise SystemExit("Another sync is already running.")
    print(f"{c['total']} US jobs from {c['companies']} companies "
          f"({c['fortune500_jobs']} Fortune 500) in {time.time() - started:.0f}s — sources: {c['by_source']}")
    print(f"  with description {c['with_description']}, with pay {c['with_salary']}, sponsors visa {c['sponsors']}")
    for row in c["by_company"][:60]:
        flag = "F500" if row["fortune500"] else "    "
        print(f"  {flag}  {row['company']:<24} {row['jobs']:>4}")
