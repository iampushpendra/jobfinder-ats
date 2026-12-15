// Job search for agents (MCP search_jobs, /api/search): the browser's own filter code
// (static/jobs.js filterJobs) over the same JSON shards, read from the static assets. Shards are
// newest first, so a search stops as soon as it has the page it needs. Parsed shards stay in the
// isolate between requests; a deploy starts new isolates, so they never go stale.
import J from '../static/jobs.js';

const PAY_STEPS = [50, 75, 100, 125, 150, 200];
const MAX_LIMIT = 50;
const READ_AHEAD = 4;   // shards fetched in parallel ahead of the one being filtered
const cache = { feed: null, shards: new Map() };

export function resetCache() {
  cache.feed = null;
  cache.shards.clear();
}

async function assetJSON(env, origin, path) {
  const res = await env.ASSETS.fetch(new Request(new URL(path, origin)));
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
  return res.json();
}

export async function feed(env, origin) {
  if (!cache.feed) {
    const f = await assetJSON(env, origin, '/agent/feed.json');
    cache.feed = { ...f, ctx: { roles: f.roles, locations: f.locations, usWide: f.usWide || [],
      levels: J.compileLevels(f.levels) } };
  }
  return cache.feed;
}

async function shard(env, origin, name, i) {
  const key = `${name}-${i}`;
  if (!cache.shards.has(key)) {
    const p = assetJSON(env, origin, `/data/${key}.json`);
    cache.shards.set(key, p);
    p.catch(() => cache.shards.delete(key));
  }
  return cache.shards.get(key);
}

const truthy = v => v === true || v === 1 || v === '1' || v === 'true' || v === 'yes';

// Tool / query arguments -> the site's search criteria (validated by the site's own parseQuery).
export function criteria(args) {
  const a = args || {};
  const p = new URLSearchParams();
  const set = (k, v) => { if (v !== undefined && v !== null && String(v).trim() !== '') p.set(k, String(v).trim()); };
  set('q', a.query ?? a.q);
  set('loc', a.location ?? a.loc);
  set('co', a.company ?? a.co);
  set('mode', a.work_mode ?? a.mode);
  set('exp', a.experience ?? a.level);
  set('stack', a.stack);
  const days = Number(a.posted_within_days ?? a.posted_days ?? a.posted);
  if (days > 0) set('posted', [1, 3, 7, 30].find(w => w >= days) || 30);
  const pay = Number(a.min_salary_k ?? a.min_pay ?? a.pay);
  if (pay > 0) set('pay', PAY_STEPS.filter(s => s <= pay).pop() || PAY_STEPS[0]);
  if (truthy(a.visa_sponsorship ?? a.visa)) p.set('visa', '1');
  if (truthy(a.software_only ?? a.software ?? a.dev)) p.set('dev', '1');
  if (truthy(a.fortune500_only ?? a.fortune500 ?? a.f500)) p.set('f500', '1');
  const crit = J.parseQuery('?' + p.toString());
  delete crit.view;
  return crit;
}

function clampInt(v, lo, hi, dflt) {
  const n = Math.floor(Number(v));
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
}

const isoDate = ts => (ts ? new Date(ts * 1000).toISOString().slice(0, 10) : null);

export function present(j, base) {
  return {
    title: j.title, company: j.company, location: j.location,
    work_mode: j.mode || '', pay: J.payText(j.pay_min, j.pay_max, j.pay_unit),
    visa_sponsorship: j.visa || 'unknown', posted: isoDate(j.posted || j.first_seen),
    fortune500: j.fortune500,
    job_page: j.key ? base + J.detailPath(j.title, j.company, j.key) : null,
    apply_url: j.url,
  };
}

// {jobs, more, see_all, as_of, criteria}: newest first, like the site's "Most recent" order.
export async function search(env, origin, base, args) {
  const f = await feed(env, origin);
  const crit = criteria(args);
  const limit = clampInt(args && args.limit, 1, MAX_LIMIT, 10);
  const offset = clampInt(args && args.offset, 0, 100000, 0);
  const dev = !!(crit.dev || crit.fam || crit.stack);
  const name = dev ? 'dev' : 'jobs';
  const sizes = (dev ? f.devShards : f.shards) || [];
  const want = offset + limit + 1;
  const now = Math.floor(Date.now() / 1000);
  const found = [];
  const run = { ...crit, sort: 'recent' };
  for (let i = 0; i < sizes.length && found.length < want; i++) {
    // Read ahead: a cold isolate would otherwise fetch the shards one after another.
    for (let k = i + 1; k <= Math.min(sizes.length - 1, i + READ_AHEAD); k++) shard(env, origin, name, k).catch(() => {});
    const rows = J.decodeShard(await shard(env, origin, name, i));
    for (const j of J.filterJobs(rows, run, now, f.ctx)) {
      found.push(j);
      if (found.length >= want) break;
    }
  }
  const page = found.slice(offset, offset + limit);
  return {
    jobs: page.map(j => present(j, base)),
    more: found.length > offset + limit,
    see_all: base + '/' + J.buildQuery(crit),
    criteria: Object.fromEntries(Object.entries(crit).filter(([, v]) => v && (!Array.isArray(v) || v.length))),
    total_jobs_on_site: f.total,
    as_of: f.asOf || null,
  };
}
