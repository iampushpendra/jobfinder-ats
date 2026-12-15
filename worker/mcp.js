// A stateless MCP server over Streamable HTTP (JSON responses, no SSE, no sessions): every POST
// is answered on its own, which suits a Worker. Read-only tools over the job board's data.
// A tool's own, user-facing failure (bad input): reported as an isError result, not a protocol error.
export class ToolError extends Error {}

export const SERVER_INFO = { name: 'fortune500-jobs', title: 'Fortune 500 Job Board', version: '1.0.0' };
export const PROTOCOL_VERSIONS = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];

const INSTRUCTIONS = 'Open US jobs at Fortune 500 and top tech companies, read nightly from the employers\' own '
  + 'careers sites. Use search_jobs for job questions (combine query, location, company, work_mode, '
  + 'visa_sponsorship, min_salary_k, posted_within_days, experience); get_job for one posting\'s full '
  + 'description; list_companies, salary_data and market_summary for hiring and pay questions. Always give the '
  + 'user the job_page or apply_url link for each job you mention, and the see_all link for more results. '
  + 'Visa and pay come only from what the posting states; "unknown" means the posting does not say.';

const LEVELS = ['intern', 'mid', 'senior', 'lead', 'director'];
const READ_ONLY = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };

export const TOOLS = [
  {
    name: 'search_jobs',
    title: 'Search jobs',
    description: 'Search open US jobs at Fortune 500 and top tech companies (newest first). Returns title, company, '
      + 'location, work mode, published pay, visa sponsorship, posting date, a job page and the employer\'s apply link. '
      + 'All filters are optional and combine.',
    inputSchema: {
      type: 'object',
      properties: {
        query: { type: 'string', description: 'Role or keywords, e.g. "data engineer", "product manager", "python". Matched against title, company and job function.' },
        location: { type: 'string', description: 'US state ("TX" or "Texas"), metro ("bay area", "nyc", "seattle"), city, or "remote".' },
        company: { type: 'string', description: 'Company name or part of it, e.g. "Microsoft".' },
        work_mode: { type: 'string', enum: ['remote', 'hybrid', 'onsite'], description: 'Work arrangement.' },
        visa_sponsorship: { type: 'boolean', description: 'Only postings that say they sponsor work visas (e.g. H-1B).' },
        min_salary_k: { type: 'number', description: 'Minimum top of the published yearly pay range, in thousands of USD (50, 75, 100, 125, 150 or 200; other values round down).' },
        posted_within_days: { type: 'integer', enum: [1, 3, 7, 30], description: 'Only jobs posted in the last N days.' },
        experience: { type: 'string', enum: LEVELS, description: 'Experience level read from the title: intern (intern/entry), mid, senior, lead (lead/staff/principal), director (director and above).' },
        software_only: { type: 'boolean', description: 'Software engineering jobs only.' },
        stack: { type: 'string', description: 'Software stack slug (implies software_only), e.g. python, java, react, aws, kubernetes.' },
        fortune500_only: { type: 'boolean', description: 'Fortune 500 employers only.' },
        limit: { type: 'integer', minimum: 1, maximum: 50, default: 10, description: 'Results to return.' },
        offset: { type: 'integer', minimum: 0, default: 0, description: 'Skip this many results (paging).' },
      },
      additionalProperties: false,
    },
    annotations: { title: 'Search jobs', ...READ_ONLY },
  },
  {
    name: 'get_job',
    title: 'Get job details',
    description: 'Full details of one job: description, location, pay, posting date and the employer\'s apply link.',
    inputSchema: {
      type: 'object',
      properties: { job_url: { type: 'string', description: 'The job_page URL from search_jobs.' } },
      required: ['job_url'],
      additionalProperties: false,
    },
    annotations: { title: 'Get job details', ...READ_ONLY },
  },
  {
    name: 'list_companies',
    title: 'List companies',
    description: 'Companies tracked, with open US roles, roles posted in the last 7 days, share of postings with pay, median pay, remote share and visa sponsorship mentions.',
    inputSchema: {
      type: 'object',
      properties: {
        query: { type: 'string', description: 'Filter by company name.' },
        sort_by: { type: 'string', enum: ['jobs', 'posted_7d', 'pay_median_k', 'pay_pct', 'remote_pct', 'visa_yes'], default: 'jobs' },
        limit: { type: 'integer', minimum: 1, maximum: 500, default: 25 },
      },
      additionalProperties: false,
    },
    annotations: { title: 'List companies', ...READ_ONLY },
  },
  {
    name: 'salary_data',
    title: 'Salary data',
    description: 'Published yearly pay quartiles (25th, median, 75th, thousands of USD) by role and US metro, from employers\' own pay ranges.',
    inputSchema: {
      type: 'object',
      properties: {
        role: { type: 'string', description: 'Role, e.g. "software engineer", "product manager", "data scientist".' },
        metro: { type: 'string', description: 'Metro, e.g. "san francisco", "new york", "seattle"; "united states" for national.' },
      },
      additionalProperties: false,
    },
    annotations: { title: 'Salary data', ...READ_ONLY },
  },
  {
    name: 'market_summary',
    title: 'Hiring market summary',
    description: 'Headline numbers: open US roles, posted this week, share with published pay, remote share, visa mentions, week-over-week trend and the top metros.',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
    annotations: { title: 'Hiring market summary', ...READ_ONLY },
  },
];

const rpcError = (id, code, message) => ({ jsonrpc: '2.0', id: id ?? null, error: { code, message } });
const rpcResult = (id, result) => ({ jsonrpc: '2.0', id, result });

async function handleOne(msg, tools, log) {
  if (!msg || typeof msg !== 'object' || msg.jsonrpc !== '2.0' || typeof msg.method !== 'string') {
    // A response or garbage: nothing to answer unless it carries an id.
    return msg && msg.id !== undefined && !('result' in msg) && !('error' in msg)
      ? rpcError(msg.id, -32600, 'Invalid Request') : null;
  }
  const { id, method, params } = msg;
  const isNotification = id === undefined;
  if (isNotification) return null;   // notifications/initialized, cancelled, ...

  switch (method) {
    case 'initialize': {
      const asked = params && params.protocolVersion;
      const client = params && params.clientInfo;
      log('initialize', { client: client && `${client.name || ''} ${client.version || ''}`.trim(), protocol: asked });
      return rpcResult(id, {
        protocolVersion: PROTOCOL_VERSIONS.includes(asked) ? asked : PROTOCOL_VERSIONS[0],
        capabilities: { tools: { listChanged: false } },
        serverInfo: SERVER_INFO,
        instructions: INSTRUCTIONS,
      });
    }
    case 'ping':
      return rpcResult(id, {});
    case 'tools/list':
      return rpcResult(id, { tools: TOOLS });
    case 'resources/list':
      return rpcResult(id, { resources: [] });
    case 'resources/templates/list':
      return rpcResult(id, { resourceTemplates: [] });
    case 'prompts/list':
      return rpcResult(id, { prompts: [] });
    case 'tools/call': {
      const name = params && params.name;
      const fn = Object.prototype.hasOwnProperty.call(tools, name) ? tools[name] : null;
      if (!fn) return rpcError(id, -32602, `Unknown tool: ${name}`);
      const args = (params && params.arguments) || {};
      if (typeof args !== 'object' || Array.isArray(args)) return rpcError(id, -32602, 'arguments must be an object');
      const started = Date.now();
      try {
        const result = await fn(args);
        log('tool', { name, ms: Date.now() - started, n: result && result.jobs ? result.jobs.length : undefined });
        return rpcResult(id, {
          content: [{ type: 'text', text: JSON.stringify(result) }],
          structuredContent: result,
        });
      } catch (e) {
        if (e instanceof ToolError) {
          return rpcResult(id, { content: [{ type: 'text', text: e.message }], isError: true });
        }
        log('tool_error', { name, error: String(e && e.message) });
        return rpcResult(id, { content: [{ type: 'text', text: 'The job data could not be read just now; try again shortly.' }], isError: true });
      }
    }
    default:
      return rpcError(id, -32601, `Method not found: ${method}`);
  }
}

export async function handleMcp(request, tools, { cors = {}, base = '' } = {}) {
  const headers = { 'Content-Type': 'application/json', ...cors };
  const log = (event, data) => console.log(JSON.stringify({ mcp: event, ...data,
    ua: (request.headers.get('User-Agent') || '').slice(0, 80) }));

  if (request.method === 'GET') {
    // No server-initiated stream. A browser gets pointed at the docs.
    const accept = request.headers.get('Accept') || '';
    if (accept.includes('text/html')) return Response.redirect(`${base}/agents`, 302);
    return new Response(null, { status: 405, headers: { ...cors, Allow: 'POST' } });
  }
  if (request.method === 'DELETE') return new Response(null, { status: 405, headers: { ...cors, Allow: 'POST' } });
  if (request.method !== 'POST') return new Response(null, { status: 405, headers: { ...cors, Allow: 'POST' } });

  let body;
  try {
    body = JSON.parse(await request.text());
  } catch {
    return new Response(JSON.stringify(rpcError(null, -32700, 'Parse error')), { status: 400, headers });
  }
  const batch = Array.isArray(body);
  const msgs = batch ? body : [body];
  if (!msgs.length) return new Response(JSON.stringify(rpcError(null, -32600, 'Invalid Request')), { status: 400, headers });
  const out = (await Promise.all(msgs.map(m => handleOne(m, tools, log)))).filter(Boolean);
  if (!out.length) return new Response(null, { status: 202, headers: cors });
  return new Response(JSON.stringify(batch ? out : out[0]), { status: 200, headers });
}
