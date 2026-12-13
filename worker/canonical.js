// Custom-domain move: 301 every *.workers.dev request to the same path on CANONICAL_HOST, serve
// everything else from the static assets. DISABLED by default: wrangler.jsonc has no `main`, so this
// file only runs when wrangler.custom-domain.jsonc is used (see marketing/backlinks.md, "Custom domain").
// With CANONICAL_HOST unset it is a pass-through.
export function redirectFor(url, canonicalHost) {
  const u = new URL(url);
  const host = (canonicalHost || '').trim().replace(/^https?:\/\//, '').replace(/\/+$/, '');
  if (!host || u.hostname === host || !u.hostname.endsWith('.workers.dev')) return null;
  return 'https://' + host + u.pathname + u.search;
}

export default {
  async fetch(request, env) {
    const to = redirectFor(request.url, env.CANONICAL_HOST);
    if (to) return Response.redirect(to, 301);
    return env.ASSETS.fetch(request);
  },
};
