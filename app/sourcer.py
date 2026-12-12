"""Source jobs from public job-board APIs into SQLite.

Run standalone to refresh the local job store:

    python3 -m app.sourcer

Sources: Greenhouse, Lever and Ashby board APIs, Workday's public CXS search
endpoint, and the public careers-site search APIs of Amazon, Apple, Microsoft
and Netflix. Meta (robots.txt forbids automated collection) and Google (no
public JSON API; results pages are disallowed in robots.txt) are not sourced.
"""
import fcntl
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import requests

# Per-company cap. Greenhouse/Lever/Ashby return everything in one request, so
# this only trims; paged sources (Workday, Amazon, Apple, Microsoft, Netflix)
# stop paging once they reach it.
MAX_JOBS_PER_COMPANY = int(os.environ.get("MAX_JOBS_PER_COMPANY", "500"))
SYNC_WORKERS = int(os.environ.get("SYNC_WORKERS", "8"))  # boards fetched at once
TIMEOUT = 20
PAGE_DELAY = 0.2  # seconds between pages of one board; cfg["page_delay"] overrides
USER_AGENT = "jobfinder-ats/3.0 (+https://github.com/iampushpendra/jobfinder-ats)"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(ROOT, "jobs.db")
# Daily export from the jobfinder project (LinkedIn, Naukri, job boards), committed here.
EXTERNAL_JSON = os.path.join(ROOT, "data", "jobfinder.json")

# Boards verified to answer publicly (2026-12-12). fortune500 marks companies
# on Fortune's US 500 list (2025 edition); subsidiaries and non-US-listed
# companies are not marked.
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
    "twilio": {"name": "Twilio", "ats": "greenhouse", "slug": "twilio"},
    "vercel": {"name": "Vercel", "ats": "greenhouse", "slug": "vercel"},
    "spacex": {"name": "SpaceX", "ats": "greenhouse", "slug": "spacex"},
    "anduril": {"name": "Anduril", "ats": "greenhouse", "slug": "andurilindustries"},
    "carvana": {"name": "Carvana", "ats": "greenhouse", "slug": "carvana", "fortune500": True},
    "anthropic": {"name": "Anthropic", "ats": "greenhouse", "slug": "anthropic"},
    "coupang": {"name": "Coupang", "ats": "greenhouse", "slug": "coupang", "fortune500": True},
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
    "intercom": {"name": "Intercom", "ats": "greenhouse", "slug": "intercom"},
    "imc": {"name": "IMC Trading", "ats": "greenhouse", "slug": "imc"},
    "klaviyo": {"name": "Klaviyo", "ats": "greenhouse", "slug": "klaviyo"},
    "asana": {"name": "Asana", "ats": "greenhouse", "slug": "asana"},
    "nuro": {"name": "Nuro", "ats": "greenhouse", "slug": "nuro"},
    "zoominfo": {"name": "ZoomInfo", "ats": "greenhouse", "slug": "zoominfo"},
    "gusto": {"name": "Gusto", "ats": "greenhouse", "slug": "gusto"},
    "jfrog": {"name": "JFrog", "ats": "greenhouse", "slug": "jfrog"},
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
    "stabilityai": {"name": "Stability AI", "ats": "greenhouse", "slug": "stabilityai"},
    "coreweave": {"name": "CoreWeave", "ats": "greenhouse", "slug": "coreweave"},
    "qualtrics": {"name": "Qualtrics", "ats": "greenhouse", "slug": "qualtrics"},
    "riotgames": {"name": "Riot Games", "ats": "greenhouse", "slug": "riotgames"},
    "scopely": {"name": "Scopely", "ats": "greenhouse", "slug": "scopely"},
    "thetradedesk": {"name": "The Trade Desk", "ats": "greenhouse", "slug": "thetradedesk"},
    "drw": {"name": "DRW", "ats": "greenhouse", "slug": "drweng"},
    "optiver": {"name": "Optiver", "ats": "greenhouse", "slug": "optiverus"},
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
    "contentful": {"name": "Contentful", "ats": "greenhouse", "slug": "contentful"},
    "ziprecruiter": {"name": "ZipRecruiter", "ats": "greenhouse", "slug": "ziprecruiter"},
    "axios": {"name": "Axios", "ats": "greenhouse", "slug": "axios"},
    "chargepoint": {"name": "ChargePoint", "ats": "greenhouse", "slug": "chargepoint"},
    "singlestore": {"name": "SingleStore", "ats": "greenhouse", "slug": "singlestore"},
    "bitwarden": {"name": "Bitwarden", "ats": "greenhouse", "slug": "bitwarden"},
    "everlane": {"name": "Everlane", "ats": "greenhouse", "slug": "everlane"},
    "dataiku": {"name": "Dataiku", "ats": "greenhouse", "slug": "dataiku"},
    "gofundme": {"name": "GoFundMe", "ats": "greenhouse", "slug": "gofundme"},
    "omadahealth": {"name": "Omada Health", "ats": "greenhouse", "slug": "omadahealth"},
    "algolia": {"name": "Algolia", "ats": "greenhouse", "slug": "algolia"},
    "prizepicks": {"name": "PrizePicks", "ats": "greenhouse", "slug": "prizepicks"},
    "voxmedia": {"name": "Vox Media", "ats": "greenhouse", "slug": "voxmedia"},
    "yugabyte": {"name": "Yugabyte", "ats": "greenhouse", "slug": "yugabyte"},
    "godaddy": {"name": "GoDaddy", "ats": "greenhouse", "slug": "godaddy"},
    "typeform": {"name": "Typeform", "ats": "greenhouse", "slug": "typeform"},
    "buzzfeed": {"name": "BuzzFeed", "ats": "greenhouse", "slug": "buzzfeed"},
    "kickstarter": {"name": "Kickstarter", "ats": "greenhouse", "slug": "kickstarter"},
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
    "sony": {"name": "Sony", "ats": "workday", "slug": "sonyglobal", "wd": 1, "site": "SonyGlobalCareers"},
    "warnerbrosdiscovery": {"name": "Warner Bros. Discovery", "ats": "workday", "slug": "warnerbros", "wd": 5, "site": "global", "fortune500": True},
    "zoom": {"name": "Zoom", "ats": "workday", "slug": "zoom", "wd": 5, "site": "Zoom"},
    # ── Lever ──────────────────────────────────────────────────────
    "palantir": {"name": "Palantir", "ats": "lever", "slug": "palantir"},
    "spotify": {"name": "Spotify", "ats": "lever", "slug": "spotify"},
    # ── Ashby ──────────────────────────────────────────────────────
    "openai": {"name": "OpenAI", "ats": "ashby", "slug": "openai"},
    "ramp": {"name": "Ramp", "ats": "ashby", "slug": "ramp"},
    "linear": {"name": "Linear", "ats": "ashby", "slug": "linear"},
    # ── Big tech careers sites (US postings) ───────────────────────
    "amazon": {"name": "Amazon", "ats": "amazon", "slug": "amazon", "fortune500": True},
    "apple": {"name": "Apple", "ats": "apple", "slug": "apple", "fortune500": True},
    # Microsoft throttles after ~10 pages even at 3s spacing (10 jobs/page), so take the newest 100.
    "microsoft": {"name": "Microsoft", "ats": "microsoft", "slug": "microsoft", "fortune500": True,
                  "page_delay": 3, "max": 100},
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
    date_kind TEXT,
    exp_min INTEGER,
    exp_max INTEGER,
    lpa_min REAL,
    lpa_max REAL
);
CREATE INDEX IF NOT EXISTS jobs_company ON jobs(company);
CREATE INDEX IF NOT EXISTS jobs_company_nocase ON jobs(company COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS jobs_posted ON jobs(posted);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def db_path() -> str:
    return os.environ.get("JOBS_DB", DEFAULT_DB)


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)
    # WAL lets readers (local dev server, the static build) read while a sync writes.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    for col, kind in (("posted", "TEXT"), ("date_kind", "TEXT"), ("exp_min", "INTEGER"),
                      ("exp_max", "INTEGER"), ("lpa_min", "REAL"), ("lpa_max", "REAL")):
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
        # What `posted` means: "posted" (publish date), "updated" (last edit, Greenhouse
        # boards that do not send first_published) or "found" (first seen by a scraper).
        "date_kind": row.get("date_kind") or "posted",
    }


def _request(method, url, **kw):
    """HTTP with a timeout and two retries on throttling, 5xx and network errors."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **kw.pop("headers", {})}
    for attempt in range(3):
        try:
            resp = requests.request(method, url, headers=headers, timeout=TIMEOUT, **kw)
        except requests.RequestException:
            if attempt == 2:
                raise
        else:
            if resp.status_code != 429 and resp.status_code < 500 or attempt == 2:
                resp.raise_for_status()
                return resp.json()
            retry_after = resp.headers.get("Retry-After", "")
            if retry_after.isdigit():
                time.sleep(min(int(retry_after), 30))
                continue
        time.sleep(5 * (attempt + 1))


def _paged(fetch_page, page_size, cfg):
    """Collect rows page by page until the cap, a short page, or the reported total."""
    cap = min(cfg.get("max", MAX_JOBS_PER_COMPANY), MAX_JOBS_PER_COMPANY)
    rows, offset = [], 0
    while len(rows) < cap:
        if offset:
            time.sleep(cfg.get("page_delay", PAGE_DELAY))
        page, total = fetch_page(offset)
        rows.extend(page)
        offset += page_size
        if len(page) < page_size or (total is not None and offset >= total):
            break
    return rows[:cap]


def fetch_greenhouse(cfg):
    data = _request("GET", f"https://boards-api.greenhouse.io/v1/boards/{cfg['slug']}/jobs")
    return [_job({
        "id": j.get("id"),
        "title": j.get("title") or "",
        "location": (j.get("location") or {}).get("name"),
        "function": ", ".join(d.get("name", "") for d in j.get("departments") or []),
        "url": j.get("absolute_url"),
        # first_published is the original posting date; updated_at changes on every edit.
        "posted": j.get("first_published") or j.get("updated_at"),
        "date_kind": "posted" if j.get("first_published") else "updated",
    }, cfg, "greenhouse") for j in data.get("jobs", [])[:MAX_JOBS_PER_COMPANY]]


def fetch_lever(cfg):
    data = _request("GET", f"https://api.lever.co/v0/postings/{cfg['slug']}")
    jobs = []
    for j in data[:MAX_JOBS_PER_COMPANY]:
        categories = j.get("categories") or {}
        jobs.append(_job({
            "id": j.get("id"),
            "title": j.get("text") or j.get("title"),
            "location": categories.get("location"),
            "function": categories.get("team") or categories.get("department"),
            "url": j.get("hostedUrl"),
            "posted": j.get("createdAt"),
        }, cfg, "lever"))
    return jobs


def fetch_ashby(cfg):
    data = _request("GET", f"https://api.ashbyhq.com/posting-api/job-board/{cfg['slug']}")
    listed = [j for j in data.get("jobs", []) if j.get("isListed", True)]
    return [_job({
        "id": j.get("id"),
        "title": j.get("title"),
        "location": j.get("location"),
        "function": j.get("department"),
        "url": j.get("jobUrl"),
        "posted": j.get("publishedAt"),
    }, cfg, "ashby") for j in listed[:MAX_JOBS_PER_COMPANY]]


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


def fetch_workday(cfg):
    host = f"https://{cfg['slug']}.wd{cfg['wd']}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{cfg['slug']}/{cfg['site']}/jobs"
    first_total = []

    def page(offset):
        data = _request("POST", api, json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": ""})
        if not first_total:  # some tenants only report the total on the first page
            first_total.append(data.get("total") or None)
        return data.get("jobPostings") or [], first_total[0]

    jobs = []
    for j in _paged(page, 20, cfg):
        path = j.get("externalPath") or ""
        if not path:
            continue
        req = (j.get("bulletFields") or [path])[0]
        jobs.append(_job({
            "id": f"wd-{cfg['slug']}-{req}",
            "title": j.get("title"),
            "location": j.get("locationsText"),
            "function": "",
            "url": f"{host}/en-US/{cfg['site']}{path}",
            "posted": _workday_posted(j.get("postedOn")),
        }, cfg, "workday"))
    return jobs


def fetch_amazon(cfg):
    def page(offset):
        data = _request("GET", "https://www.amazon.jobs/en/search.json", params={
            "offset": offset, "result_limit": 100, "sort": "recent", "country[]": "USA"})
        return data.get("jobs") or [], data.get("hits")

    jobs = []
    for j in _paged(page, 100, cfg):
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
        }, cfg, "amazon"))
    return jobs


def fetch_apple(cfg):
    def page(offset):
        data = _request("POST", "https://jobs.apple.com/api/v1/search", json={
            "query": "", "page": offset // 20 + 1, "locale": "en-us", "sort": "newest",
            "filters": {"range": {"standardWeeklyHours": {"start": None, "end": None}},
                        "locations": ["postLocation-USA"]},
            "format": {"longDate": "MMMM D, YYYY", "mediumDate": "MMM D, YYYY"}})
        res = data.get("res") or {}
        return res.get("searchResults") or [], res.get("totalRecords")

    jobs = []
    for j in _paged(page, 20, cfg):
        loc = (j.get("locations") or [{}])[0]
        jobs.append(_job({
            "id": f"apple-{j.get('id')}",
            "title": j.get("postingTitle"),
            "location": ", ".join(x for x in (loc.get("name"), loc.get("countryName")) if x),
            "function": (j.get("team") or {}).get("teamName"),
            "url": f"https://jobs.apple.com/en-us/details/{j.get('positionId')}/{j.get('transformedPostingTitle') or ''}",
            "posted": j.get("postDateInGMT"),
        }, cfg, "apple"))
    return jobs


def fetch_microsoft(cfg):
    base = "https://apply.careers.microsoft.com"

    def page(offset):
        data = _request("GET", f"{base}/api/pcsx/search", params={
            "domain": "microsoft.com", "query": "", "location": "United States", "start": offset})
        data = data.get("data") or {}
        return data.get("positions") or [], data.get("count")

    return [_job({
        "id": f"msft-{j.get('id')}",
        "title": j.get("name"),
        "location": "; ".join(j.get("standardizedLocations") or j.get("locations") or []),
        "function": j.get("department"),
        "url": base + (j.get("positionUrl") or f"/careers/job/{j.get('id')}"),
        "posted": (j.get("postedTs") or 0) * 1000 or None,
    }, cfg, "microsoft") for j in _paged(page, 10, cfg)]


def fetch_netflix(cfg):
    def page(offset):
        data = _request("GET", "https://explore.jobs.netflix.net/api/apply/v2/jobs",
                        params={"domain": "netflix.com", "start": offset, "num": 10})
        return data.get("positions") or [], data.get("count")

    return [_job({
        "id": f"nflx-{j.get('id')}",
        "title": j.get("name"),
        "location": "; ".join(j.get("locations") or []) or j.get("location"),
        "function": j.get("department"),
        "url": j.get("canonicalPositionUrl"),
        "posted": (j.get("t_create") or 0) * 1000 or None,
    }, cfg, "netflix") for j in _paged(page, 10, cfg)]


FETCHERS = {
    "greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
    "workday": fetch_workday, "amazon": fetch_amazon, "apple": fetch_apple,
    "microsoft": fetch_microsoft, "netflix": fetch_netflix,
}
# Sources written by sync(); everything else in the jobs table comes from the jobfinder export.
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


def fetch_company(key: str, cfg: dict):
    """Fetch one board. Returns None on failure so the caller keeps its old rows."""
    fetch = FETCHERS.get(cfg.get("ats", ""))
    if not fetch:
        print(f"Unsupported ATS for {key}: {cfg.get('ats')}")
        return None
    try:
        jobs = fetch(cfg)
    except Exception as e:
        print(f"{cfg.get('ats')} error for {key}: {e}")
        return None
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
    return list(unique.values())


def _protected_sources():
    """Sources owned by the ATS sync; load_external must not delete these rows."""
    return tuple(FETCHERS)


def _save_company(conn, cfg, jobs, now):
    conn.executemany("""
        INSERT INTO jobs (id, company, title, location, function, url, source, fortune500, posted, date_kind,
                          first_seen, last_seen)
        VALUES (:id, :company, :title, :location, :function, :url, :source, :fortune500, :posted, :date_kind,
                :now, :now)
        ON CONFLICT(id) DO UPDATE SET
            company = excluded.company, title = excluded.title, location = excluded.location,
            function = excluded.function, url = excluded.url, source = excluded.source,
            fortune500 = excluded.fortune500, posted = excluded.posted, date_kind = excluded.date_kind,
            last_seen = excluded.last_seen
    """, [dict(j, now=now) for j in jobs])
    # Postings gone from the board are no longer listed.
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM seen")
    conn.executemany("INSERT OR IGNORE INTO seen (id) VALUES (?)", [(j["id"],) for j in jobs])
    conn.execute("DELETE FROM jobs WHERE company = ? AND source = ? AND id NOT IN (SELECT id FROM seen)",
                 (cfg["name"], cfg["ats"]))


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


def sync(companies=None, path=None):
    """Fetch every board and upsert into SQLite. Failed boards keep their old rows.

    Rows are written as each board finishes. Returns counts(), or None if
    another process is already syncing this DB.
    """
    full = companies is None
    companies = COMPANIES if full else companies
    path = path or db_path()
    with _sync_lock(path) as got:
        if not got:
            return None
        conn = _connect(path)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        load_external(conn, now)
        conn.commit()

        failed = []
        with ThreadPoolExecutor(max_workers=SYNC_WORKERS) as pool:
            futures = {pool.submit(fetch_company, key, cfg): key for key, cfg in companies.items()}
            for fut in as_completed(futures):
                key = futures.pop(fut)  # drop the reference so saved rows can be freed
                jobs = fut.result()
                if not jobs:
                    failed.append(key)
                    continue
                _save_company(conn, companies[key], jobs, now)
                conn.commit()

        if full:
            # Drop rows of boards that were removed from COMPANIES.
            configured = {(c["name"], c["ats"]) for c in companies.values()}
            for name, source in conn.execute(
                    f"SELECT DISTINCT company, source FROM jobs WHERE source IN "
                    f"({','.join('?' * len(FETCHERS))})", _protected_sources()).fetchall():
                if (name, source) not in configured:
                    conn.execute("DELETE FROM jobs WHERE company = ? AND source = ?", (name, source))

        conn.execute("INSERT INTO meta (key, value) VALUES ('last_sync', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (now,))
        conn.execute("INSERT INTO meta (key, value) VALUES ('last_sync_failed', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (",".join(sorted(failed)),))
        conn.commit()
        conn.close()
    return counts(path)


def load_external(conn, now, path=None) -> int:
    """Replace all non-ATS rows with the jobfinder export. Missing file: leave them alone."""
    path = path or EXTERNAL_JSON
    if not os.path.exists(path):
        return 0
    with open(path) as f:
        jobs = [j for j in json.load(f).get("jobs", []) if j.get("title") and j.get("url")]
    protected = _protected_sources()
    marks = ",".join("?" * len(protected))
    conn.execute(f"DELETE FROM jobs WHERE source NOT IN ({marks})", protected)
    conn.executemany("""
        INSERT OR REPLACE INTO jobs (id, company, title, location, function, url, source, fortune500, posted,
                                     date_kind, first_seen, last_seen, exp_min, exp_max, lpa_min, lpa_max)
        VALUES (:id, :company, :title, :location, :function, :url, :source, 0, :posted, 'found', :posted, :now,
                :exp_min, :exp_max, :lpa_min, :lpa_max)
    """, [{"id": j["id"], "company": j.get("company") or "Unknown", "title": j["title"],
           "location": j.get("location") or "Location not specified",
           "function": j.get("function") or "", "url": j["url"], "source": j.get("source") or "jobfinder",
           # jobfinder's `posted` is the day its scraper first saw the job, not a publish date.
           "posted": j.get("posted") or now, "now": now,
           **{k: _num(j.get(k)) for k in ("exp_min", "exp_max", "lpa_min", "lpa_max")}} for j in jobs
          if (j.get("source") or "jobfinder") not in protected])
    return len(jobs)


def _num(value):
    """Optional experience/salary numbers from the export: a positive number or None."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return (int(n) if n == int(n) else n) if n > 0 else None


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
            "GROUP BY company ORDER BY COUNT(*) DESC").fetchall()
    ]
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    conn.close()
    return {
        "total": total,
        "companies": companies,
        "fortune500_jobs": f500_jobs,
        "fortune500_companies": f500_companies,
        "by_source": by_source,
        "by_company": by_company,
        "last_sync": meta.get("last_sync"),
    }


def _filters(function="", location="", ids=None, company="", posted_from="", posted_to=""):
    """function / location take one substring or a list of alternatives (any may match)."""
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
        where.append("(" + " OR ".join(["LOWER(location) LIKE ?"] * len(locations)) + ")")
        params += [f"%{x.lower()}%" for x in locations]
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


def search_jobs(function="", location="", ids=None, path=None, company="",
                posted_from="", posted_to="", limit=None, offset=0):
    where, params = _filters(function, location, ids, company, posted_from, posted_to)
    sql = ("SELECT id, company, title, location, function, url, source, fortune500, posted, first_seen, "
           "date_kind, exp_min, exp_max, lpa_min, lpa_max "
           "FROM jobs" + where + " ORDER BY COALESCE(posted, first_seen) DESC, company, title")
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
    conn = _connect(path or db_path())
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [{
        "id": r[0], "company": r[1], "title": r[2], "location": r[3],
        "function": r[4], "url": r[5], "source": r[6], "fortune500": bool(r[7]),
        "posted": r[8], "first_seen": r[9], "date_kind": r[10] or _default_kind(r[6]),
        "exp_min": r[11], "exp_max": r[12], "lpa_min": r[13], "lpa_max": r[14],
    } for r in rows]


def _default_kind(source):
    """date_kind for rows saved before the column existed."""
    if source == "greenhouse":
        return "updated"  # these rows hold updated_at
    return "posted" if source in FETCHERS else "found"


def count_jobs(function="", location="", ids=None, path=None, company="",
               posted_from="", posted_to="") -> int:
    where, params = _filters(function, location, ids, company, posted_from, posted_to)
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
    print(f"{c['total']} jobs from {c['companies']} companies "
          f"({c['fortune500_jobs']} Fortune 500) in {time.time() - started:.0f}s — sources: {c['by_source']}")
    for row in c["by_company"][:60]:
        flag = "F500" if row["fortune500"] else "    "
        print(f"  {flag}  {row['company']:<24} {row['jobs']:>4}")
