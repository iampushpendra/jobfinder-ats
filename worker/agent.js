// Agent-facing routes: the MCP server (/mcp), the JSON search API (/api/search, /api/job), the
// MCP server card (/.well-known/mcp/server-card.json) and a Markdown copy of any page (<path>.md).
// `page(request)` is how the entry worker serves an ordinary site page; it is passed in so job
// pages come from wherever the entry gets them.
import { search } from './search.js';
import { pageMarkdown, jsonLd, toMarkdown } from './markdown.js';
import { handleMcp, ToolError } from './mcp.js';

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, DELETE, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type, Accept, Authorization, Mcp-Session-Id, Mcp-Protocol-Version, Last-Event-ID',
  'Access-Control-Expose-Headers': 'Mcp-Session-Id, Mcp-Protocol-Version',
  'Access-Control-Max-Age': '86400',
};

export function json(body, status = 200, extra = {}) {
  return new Response(JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json; charset=utf-8', ...CORS, ...extra },
  });
}

// The site's public origin: the canonical host when one is set, else the request's own.
export function baseUrl(request, env) {
  const host = String(env.CANONICAL_HOST || '').trim().replace(/^https?:\/\//, '').replace(/\/+$/, '');
  return host ? `https://${host}` : new URL(request.url).origin;
}

// "https://any.host/jobs/x-1a2b", "/jobs/x-1a2b" or "x-1a2b" -> "/jobs/x-1a2b" (or null).
export function jobPath(input) {
  let s = String(input || '').trim();
  try { if (/^https?:\/\//i.test(s)) s = new URL(s).pathname; } catch { return null; }
  s = s.replace(/\.md$/, '').replace(/\/+$/, '');
  if (!s.startsWith('/jobs/')) s = '/jobs/' + s.replace(/^\/+/, '');
  return /^\/jobs\/[a-z0-9-]{1,200}$/.test(s) ? s : null;
}

export async function getJob(env, origin, base, page, input) {
  const path = jobPath(input);
  if (!path) return null;
  const res = await page(new Request(new URL(path, origin)));
  if (res.status !== 200) return null;
  const html = await res.text();
  const ld = jsonLd(html).find(x => x && x['@type'] === 'JobPosting');
  const apply = /<a class="btn btn-solid[^"]*" href="([^"]+)"/.exec(html);
  const h1 = /<h1[^>]*>([\s\S]*?)<\/h1>/.exec(html);
  const out = {
    title: ld ? ld.title : (h1 ? toMarkdown(h1[1], base).trim() : ''),
    company: ld && ld.hiringOrganization ? ld.hiringOrganization.name : '',
    job_page: base + path,
    apply_url: apply ? apply[1].replace(/&amp;/g, '&') : null,
  };
  if (ld) {
    const places = [].concat(ld.jobLocation || []).map(p => p.address || {})
      .map(a => [a.addressLocality, a.addressRegion].filter(Boolean).join(', ')).filter(Boolean);
    if (places.length) out.location = places.join('; ');
    if (ld.jobLocationType === 'TELECOMMUTE') out.work_mode = 'remote';
    out.posted = String(ld.datePosted || '').slice(0, 10) || null;
    if (ld.employmentType) out.employment_type = ld.employmentType;
    const v = ld.baseSalary && ld.baseSalary.value;
    if (v) out.pay = { currency: 'USD', unit: v.unitText, min: v.minValue ?? v.value, max: v.maxValue ?? v.value };
    out.description = toMarkdown(ld.description || '', base).trim();
  } else {
    out.page_markdown = pageMarkdown(html, base + path);   // no structured data: the page itself
  }
  return out;
}

async function companies(env, origin, base, args) {
  const res = await env.ASSETS.fetch(new Request(new URL('/data/v1/companies.json', origin)));
  const data = await res.json();
  const q = String((args && args.query) || '').trim().toLowerCase();
  const sortBy = ['jobs', 'pay_median_k', 'pay_pct', 'remote_pct', 'visa_yes', 'posted_7d'].includes(args && args.sort_by)
    ? args.sort_by : 'jobs';
  const limit = Math.min(500, Math.max(1, Number(args && args.limit) || 25));
  const rows = data.rows.filter(r => r.jobs && (!q || r.company.toLowerCase().includes(q)))
    .sort((a, b) => (b[sortBy] || 0) - (a[sortBy] || 0)).slice(0, limit);
  return {
    as_of: data.as_of,
    companies: rows.map(r => ({
      company: r.company, fortune500: r.fortune500, open_us_jobs: r.jobs, posted_last_7_days: r.posted_7d,
      pay_listed_pct: r.pay_pct, pay_median_k: r.pay_median_k ?? null, remote_pct: r.remote_pct,
      postings_saying_they_sponsor_visas: r.visa_yes, top_metro: r.top_metro,
      jobs_page: `${base}/companies/${r.key}`,
    })),
    note: 'Pay in thousands of USD a year (midpoints of published ranges). Source: ' + base + '/open-data (CC BY 4.0).',
  };
}

async function salaries(env, origin, base, args) {
  const res = await env.ASSETS.fetch(new Request(new URL('/data/v1/salaries.json', origin)));
  const data = await res.json();
  const norm = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const role = norm(args && args.role), metro = norm(args && args.metro);
  const rows = data.rows.filter(r => (!role || norm(r.role_name).includes(role) || norm(r.role).includes(role))
    && (!metro || norm(r.metro_name).includes(metro) || norm(r.metro).includes(metro)));
  const roles = [...new Set(data.rows.map(r => r.role_name))];
  return {
    as_of: data.as_of,
    rows: rows.slice(0, 100).map(r => ({ role: r.role_name, metro: r.metro_name, postings_with_pay: r.n,
      p25_k: r.p25_k, median_k: r.median_k, p75_k: r.p75_k })),
    roles_available: roles,
    note: 'Yearly pay in thousands of USD from employers\' published ranges (midpoints; hourly x 2,080). '
      + `Report: ${base}/reports/salaries`,
  };
}

async function marketSummary(env, origin, base) {
  const get = async p => (await env.ASSETS.fetch(new Request(new URL(p, origin)))).json();
  const [s, metros] = await Promise.all([get('/data/v1/summary.json'), get('/data/v1/metros.json')]);
  return {
    as_of: s.as_of, totals: s.totals, trend: s.trend,
    top_metros: metros.rows.slice(0, 15).map(m => ({ metro: m.name, jobs: m.jobs, pay_listed_pct: m.pay_pct,
      remote: m.remote, pay_median_k: m.pay_median_k ?? null, jobs_page: `${base}/locations/${m.metro}` })),
    reports: `${base}/reports`,
  };
}

// The tools the MCP server and the REST API share: name -> (args) => result.
export function tools(env, origin, base, page) {
  return {
    search_jobs: args => search(env, origin, base, args || {}),
    get_job: async args => {
      const job = await getJob(env, origin, base, page, args && (args.job_url || args.url));
      if (!job) throw new ToolError(`No job page at ${args && (args.job_url || args.url)}. Use a job_page URL from search_jobs.`);
      return job;
    },
    list_companies: args => companies(env, origin, base, args),
    salary_data: args => salaries(env, origin, base, args),
    market_summary: () => marketSummary(env, origin, base),
  };
}

const MD_HEADERS = { 'Content-Type': 'text/markdown; charset=utf-8', 'Cache-Control': 'public, max-age=3600',
  'Access-Control-Allow-Origin': '*', 'X-Robots-Tag': 'noindex' };

// Response for an agent route, or null when the path is an ordinary page.
export async function agentRoute(request, env, page) {
  const url = new URL(request.url);
  const path = url.pathname;
  const origin = url.origin;
  const base = baseUrl(request, env);
  const isAgent = path === '/mcp' || path.startsWith('/api/') || path.endsWith('.md')
    || path === '/.well-known/mcp/server-card.json' || path === '/.well-known/mcp.json';
  if (!isAgent) return null;
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: CORS });

  if (path === '/mcp') return handleMcp(request, tools(env, origin, base, page), { cors: CORS, base, env });

  if (path === '/.well-known/mcp/server-card.json' || path === '/.well-known/mcp.json') {
    const res = await env.ASSETS.fetch(new Request(new URL('/agent/server-card.json', origin)));
    return new Response(res.body, { status: res.status, headers: { 'Content-Type': 'application/json', ...CORS } });
  }

  if (path === '/api/search' || path === '/api/job') {
    if (request.method !== 'GET' && request.method !== 'HEAD') return json({ error: 'Use GET' }, 405, { Allow: 'GET' });
    const args = Object.fromEntries(url.searchParams);
    try {
      if (path === '/api/search') {
        const result = await search(env, origin, base, args);
        return json(result, 200, { 'Cache-Control': 'public, max-age=600' });
      }
      const job = await getJob(env, origin, base, page, args.url || args.job_url);
      return job ? json(job, 200, { 'Cache-Control': 'public, max-age=3600' })
        : json({ error: 'No such job page. Pass a job_page URL from /api/search.' }, 404);
    } catch (e) {
      console.error('api error', path, e && e.stack);
      return json({ error: 'Internal error' }, 500);
    }
  }
  if (path.startsWith('/api/')) return json({ error: 'Not found', docs: `${base}/openapi.json` }, 404);

  // <path>.md: the page as Markdown.
  if (request.method !== 'GET' && request.method !== 'HEAD') return new Response('Use GET', { status: 405 });
  const htmlPath = path === '/index.md' ? '/' : path.slice(0, -3);
  if (!htmlPath || htmlPath.endsWith('/') && htmlPath !== '/') return new Response('Not found\n', { status: 404 });
  const res = await page(new Request(new URL(htmlPath, origin)));
  const type = res.headers.get('Content-Type') || '';
  if (res.status !== 200 || !type.includes('text/html')) {
    return new Response('Not found\n', { status: 404, headers: { 'Content-Type': 'text/plain' } });
  }
  const md = pageMarkdown(await res.text(), base + htmlPath);
  return new Response(request.method === 'HEAD' ? null : md, {
    headers: { ...MD_HEADERS, Link: `<${base}${htmlPath}>; rel="canonical"` },
  });
}
