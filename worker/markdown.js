// A Markdown copy of a rendered page, for agents and LLM crawlers (<path>.md). Our templates are
// plain and regular (headings, paragraphs, lists, tables, links inside <main>), so a small
// tag-by-tag conversion is enough; anything unrecognised is reduced to its text.

const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', ndash: '–', mdash: '—',
  hellip: '…', middot: '·', rarr: '→', larr: '←', times: '×', copy: '©', rsquo: '’', lsquo: '‘',
  rdquo: '”', ldquo: '“' };

export function decodeEntities(s) {
  return String(s).replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
    if (e[0] === '#') {
      const n = e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      return Number.isFinite(n) ? String.fromCodePoint(n) : m;
    }
    return ENTITIES[e.toLowerCase()] ?? m;
  });
}

const strip = s => s.replace(/<[^>]+>/g, '');
const oneLine = s => decodeEntities(strip(s)).replace(/\s+/g, ' ').trim();

function absolute(href, base) {
  try { return new URL(decodeEntities(href), base + '/').href; } catch { return href; }
}

function table(html) {
  const rows = [...html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/gi)].map(m => ({
    head: /<th[\s>]/i.test(m[1]),
    cells: [...m[1].matchAll(/<t[hd][^>]*>([\s\S]*?)<\/t[hd]>/gi)].map(c => oneLine(c[1]).replace(/\|/g, '\\|')),
  })).filter(r => r.cells.length);
  if (!rows.length) return '';
  const width = Math.max(...rows.map(r => r.cells.length));
  const line = cells => '| ' + Array.from({ length: width }, (_, i) => cells[i] ?? '').join(' | ') + ' |';
  const out = [line(rows[0].cells), line(Array(width).fill('---'))];
  for (const r of rows.slice(1)) out.push(line(r.cells));
  return '\n\n' + out.join('\n') + '\n\n';
}

// Remove every element whose start tag matches `start` (a regex over the tag), with its content,
// counting nested tags of the same name.
export function removeElements(html, start) {
  let out = html;
  for (let guard = 0; guard < 50; guard++) {
    const m = start.exec(out);
    if (!m) break;
    const tag = /^<([a-z0-9]+)/i.exec(m[0])[1].toLowerCase();
    const rx = new RegExp(`<(/?)${tag}\\b[^>]*>`, 'gi');
    rx.lastIndex = m.index;
    let depth = 0, end = out.length;
    for (let t; (t = rx.exec(out));) {
      if (t[0].endsWith('/>')) continue;
      depth += t[1] ? -1 : 1;
      if (depth === 0) { end = t.index + t[0].length; break; }
    }
    out = out.slice(0, m.index) + out.slice(end);
  }
  return out;
}

// A job card (app/templates/_job_card.html) as one list line.
function jobCard(card, base) {
  const title = /class="job-title"[^>]*>\s*<a href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/.exec(card);
  const company = /class="company-name"[^>]*>([\s\S]*?)<\/(?:a|span)>/.exec(card);
  const chips = [...card.matchAll(/<span class="chip[^"]*">([\s\S]*?)<\/span>/g)].map(m => oneLine(m[1]));
  const when = /<time[^>]*title="([^"]*)"[^>]*>([\s\S]*?)<\/time>/.exec(card);
  const apply = /<a class="btn btn-solid" href="([^"]+)"/.exec(card);
  if (!title) return '';
  const bits = [company && oneLine(company[1]), ...chips, /Fortune 500/.test(card) ? 'Fortune 500' : '',
    when && `posted ${when[1]}`].filter(Boolean);
  return `\n- [${oneLine(title[2])}](${absolute(title[1], base)}): ${bits.join(' · ')}`
    + (apply ? ` · [apply](${decodeEntities(apply[1])})` : '') + '\n';
}

// HTML fragment -> Markdown. base resolves relative links.
export function toMarkdown(html, base) {
  let s = removeElements(String(html), /<[a-z0-9]+\b[^>]*(?:aria-hidden="true"|class="(?:filter-panel|sheet-backdrop|search-wrap|stat-saved)[^"]*"|\shidden(?=[\s>]))[^>]*>/i);
  s = s.replace(/<article class="card job-card"[\s\S]*?<\/article>/g, c => jobCard(c, base));
  s = s
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<(script|style|svg|noscript|template|button|select|form|dialog)\b[\s\S]*?<\/\1>/gi, '')
    .replace(/<(input|img)\b[^>]*>/gi, (m) => {
      const alt = /alt="([^"]*)"/i.exec(m);
      return alt && alt[1] ? alt[1] : '';
    });
  s = s.replace(/<table\b[\s\S]*?<\/table>/gi, t => table(t));
  s = s.replace(/<textarea\b[^>]*>([\s\S]*?)<\/textarea>/gi, (_, t) => '\n\n```\n' + decodeEntities(t).trim() + '\n```\n\n');
  s = s.replace(/<pre\b[^>]*>([\s\S]*?)<\/pre>/gi, (_, t) => '\n\n```\n' + decodeEntities(strip(t)).trim() + '\n```\n\n');
  s = s.replace(/<h([1-6])\b[^>]*>([\s\S]*?)<\/h\1>/gi, (_, n, t) => `\n\n${'#'.repeat(+n)} ${oneLine(t)}\n\n`);
  s = s.replace(/<a\b[^>]*?href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/gi, (_, href, t) => {
    const text = oneLine(t);
    if (!text) return '';
    if (href.startsWith('#') || href.startsWith('javascript:')) return text;
    return `[${text}](${absolute(href, base)}) `;
  });
  s = s.replace(/<(strong|b)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_, __, t) => (oneLine(t) ? `**${oneLine(t)}**` : ''));
  s = s.replace(/<(em|i)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_, __, t) => (oneLine(t) ? `*${oneLine(t)}*` : ''));
  s = s.replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, (_, t) => '`' + decodeEntities(strip(t)) + '`');
  s = s.replace(/<li\b[^>]*>/gi, '\n- ').replace(/<\/li>/gi, '');
  s = s.replace(/<\/(span|time|a)>/gi, '</$1> ');
  s = s.replace(/<br\s*\/?>/gi, '\n');
  s = s.replace(/<\/?(p|div|section|article|header|footer|nav|aside|ul|ol|dl|dt|dd|figure|figcaption|blockquote|details|summary|main|label)\b[^>]*>/gi, '\n\n');
  s = decodeEntities(strip(s));
  return s.split('\n').map(l => l.replace(/[ \t]+/g, ' ').replace(/^ (?!-)/, '').trimEnd())
    .join('\n').replace(/\n(- [^\n]*)\n\n(?=- )/g, '\n$1\n').replace(/\n{3,}/g, '\n\n').trim() + '\n';
}

// The page's <main> as Markdown, headed by its title and canonical URL.
export function pageMarkdown(html, url) {
  const base = new URL(url).origin;
  const title = /<title>([\s\S]*?)<\/title>/i.exec(html);
  const desc = /<meta name="description" content="([^"]*)"/i.exec(html);
  const main = /<main\b[^>]*>([\s\S]*?)<\/main>/i.exec(html);
  const head = [`---`, `title: ${title ? oneLine(title[1]) : ''}`, `url: ${url}`];
  if (desc) head.push(`description: ${oneLine(desc[1])}`);
  head.push('---', '');
  return head.join('\n') + '\n' + toMarkdown(main ? main[1] : html, base);
}

// schema.org objects in the page's JSON-LD blocks.
export function jsonLd(html) {
  const out = [];
  for (const m of html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/gi)) {
    try {
      const v = JSON.parse(m[1]);
      out.push(...(Array.isArray(v) ? v : [v]));
    } catch { /* not ours to fix here */ }
  }
  return out;
}
