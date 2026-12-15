// Worker entry (wrangler.jsonc `main`). The static assets serve the site; this runs first only
// for the paths in assets.run_worker_first: the agent routes in worker/agent.js (MCP server,
// JSON search API, Markdown copies of pages, MCP server card), plus, once a custom domain is
// set, the *.workers.dev -> CANONICAL_HOST redirect (worker/canonical.js).
import { redirectFor } from './canonical.js';
import { agentRoute } from './agent.js';

// An ordinary site page (the agent routes read pages through this).
const page = env => request => env.ASSETS.fetch(request);

export default {
  async fetch(request, env) {
    const to = redirectFor(request.url, env.CANONICAL_HOST);
    if (to) return Response.redirect(to, 301);
    const res = await agentRoute(request, env, page(env));
    return res || page(env)(request);
  },
};
