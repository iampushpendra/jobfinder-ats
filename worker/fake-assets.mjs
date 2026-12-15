// Test helper: an env.ASSETS that serves a built dist/ directory the way Cloudflare's static
// assets do for this site (html_handling auto-trailing-slash, 404-page), for running the Worker
// under node (test_agents.py, `node worker/fake-assets.mjs <dist> <path> [json body]`).
import { readFile, stat } from 'node:fs/promises';
import { join } from 'node:path';

const TYPES = { html: 'text/html; charset=utf-8', json: 'application/json', txt: 'text/plain; charset=utf-8',
  xml: 'application/xml', svg: 'image/svg+xml', csv: 'text/csv', css: 'text/css', js: 'text/javascript' };

async function isFile(p) {
  try { return (await stat(p)).isFile(); } catch { return false; }
}

export function fakeAssets(dist) {
  return {
    async fetch(request) {
      const path = decodeURIComponent(new URL(request.url).pathname);
      const rel = path === '/' ? 'index.html' : path.slice(1);
      for (const cand of [rel, rel + '.html']) {
        const f = join(dist, cand);
        if (!cand.includes('..') && await isFile(f)) {
          const ext = cand.split('.').pop();
          return new Response(await readFile(f), { headers: { 'Content-Type': TYPES[ext] || 'application/octet-stream' } });
        }
      }
      return new Response(await readFile(join(dist, '404.html')), { status: 404, headers: { 'Content-Type': TYPES.html } });
    },
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const [dist, path, body] = process.argv.slice(2);
  const { default: worker } = await import('./index.js');
  const init = body ? { method: 'POST', body, headers: { 'Content-Type': 'application/json',
    Accept: 'application/json, text/event-stream' } } : {};
  const res = await worker.fetch(new Request('https://fortune500-jobs.loan-book.workers.dev' + path, init),
    { ASSETS: fakeAssets(dist), CANONICAL_HOST: '' });
  console.log(res.status, res.headers.get('content-type'));
  console.log(await res.text());
}
