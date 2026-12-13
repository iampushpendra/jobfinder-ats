// Job board in the browser: decodes the JSON shards written by app/jobdata.py, filters them with
// the same rules as jobdata.filter_rows(), keeps the URL in sync with the filters, relabels dates
// relative to the visitor's clock, and stores Save / Applied / Hide in localStorage.
// The pure helpers at the top are also run under node by test_static.py.

const DAY = 86400;
const KINDS = ['posted', 'updated', 'found'];
const VERBS = { posted: 'Posted', updated: 'Updated', found: 'Found' };
const LEVELS = [['intern', 'Intern / Entry'], ['mid', 'Mid level'], ['senior', 'Senior'],
    ['lead', 'Lead / Staff / Principal'], ['director', 'Director+']];
const MODES = [['remote', 'Remote (US)'], ['hybrid', 'Hybrid'], ['onsite', 'On-site']];
const MODE_CODES = ['', 'remote', 'hybrid', 'onsite'];
const VISA_CODES = ['', 'yes', 'no'];
const VISA_LABELS = { yes: 'Sponsors visa', no: 'No visa sponsorship' };
const PAY_UNITS = ['', 'YEAR', 'HOUR'];
const PAY_STEPS = [50, 75, 100, 125, 150, 200];
const HOURS_PER_YEAR = 2080;
const WINDOWS = [1, 3, 7, 30];
const VIEWS = ['new', 'saved', 'applied', 'hidden'];
const SORTS = ['recent', 'relevance'];
const MULTI_RE = /^\s*\d+\s+locations?\s*$/i;

function norm(text) {
    return String(text || '').toLowerCase().replace(/[-.,]/g, ' ').split(/\s+/).filter(Boolean).join(' ');
}

// The query itself plus its role aliases ("pm" also finds "product manag").
function expand(query, groups) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return [];
    const terms = [q], key = norm(q);
    for (const g of groups) {
        if (g.keys.includes(key)) for (const t of g.terms) if (!terms.includes(t)) terms.push(t);
    }
    return terms;
}

// The "where" box: geo tags for a known place ("bay area" -> san-francisco, "tx" -> tx),
// [] for plain text (matched against the location), null for the whole US.
function whereTags(query, groups, usWide) {
    const key = norm(query);
    if (!key || (usWide || []).includes(key)) return null;
    const tags = [];
    for (const g of groups) if (g.keys.includes(key)) for (const t of g.geo) if (!tags.includes(t)) tags.push(t);
    return tags;
}
function whereMatch(job, query, groups, usWide) {
    const tags = whereTags(query, groups, usWide);
    if (tags === null) return true;
    if (tags.length) {
        const mine = String(job.geo || '').split(/\s+/);
        return tags.some(t => mine.includes(t));
    }
    return (job.location || '').toLowerCase().includes(String(query).trim().toLowerCase());
}

const compileLevels = rules => rules.map(([name, src]) => [name, new RegExp(src, 'i')]);

function level(title, rules) {
    for (const [name, rx] of rules) if (rx.test(title || '')) return name;
    return 'mid';
}

function workMode(title, location, workplace) {
    if (workplace === 'remote' || workplace === 'hybrid' || workplace === 'onsite') return workplace;
    const text = `${location || ''} ${title || ''}`.toLowerCase();
    if (text.includes('hybrid')) return 'hybrid';
    if (/remote|work from home|wfh|anywhere|telecommute/.test(text)) return 'remote';
    const loc = String(location || '').trim().toLowerCase();
    if (!loc || loc === 'location not specified' || MULTI_RE.test(loc)) return '';
    return 'onsite';
}

// enrich.salary_text(): "$120K–$160K a year", "$60–$75.50 an hour".
function money(x, unit) {
    const f = (v, d) => v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
    if (unit === 'HOUR') return `$${f(x, 2).replace('.00', '')}`;
    if (x >= 1000) return `$${f(x / 1000, 1)}K`.replace('.0K', 'K');
    return `$${f(x, 0)}`;
}
function payText(lo, hi, unit) {
    if (!lo || !unit) return '';
    const per = unit === 'HOUR' ? 'an hour' : 'a year';
    if (!hi || hi === lo) return `${money(lo, unit)} ${per}`;
    return `${money(lo, unit)}–${money(hi, unit)} ${per}`;
}
const annualMax = j => (j.pay_max ? j.pay_max * (j.pay_unit === 'HOUR' ? HOURS_PER_YEAR : 1) : 0);

const ageDays = (ts, now) => Math.max(0, Math.floor((now - ts) / DAY));
function dateLabel(kind, ts, now) {
    const verb = VERBS[kind] || 'Posted';
    if (!ts) return '';
    const d = ageDays(ts, now);
    if (d === 0) return `${verb} today`;
    return d >= 30 ? `${verb} 30+ days ago` : `${verb} ${d}d ago`;
}

function slugify(text, limit = 60) {
    const s = String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    return s.slice(0, limit).replace(/^-+|-+$/g, '');
}
function detailPath(title, company, key) {
    const slug = slugify(`${title} ${company}`);
    return slug ? `/jobs/${slug}-${key}` : `/jobs/${key}`;
}

// Indeed's "what" box: role aliases in title/function, or every word in title + company + function.
function keywordMatch(job, q, roles) {
    if (!String(q || '').trim()) return true;
    const title = (job.title || '').toLowerCase(), func = (job.function || '').toLowerCase();
    if (expand(q, roles).some(t => func.includes(t) || title.includes(t))) return true;
    const hay = norm(`${job.title} ${job.company} ${job.function}`);
    return norm(q).split(' ').every(tok => hay.includes(tok));
}

function relevance(job, q) {
    const nq = norm(q), title = norm(job.title);
    const toks = nq ? nq.split(' ') : [];
    let score = 0;
    if (nq && title.includes(nq)) score += 4;
    if (toks.length && toks.every(t => title.includes(t))) score += 2;
    if (nq && norm(job.company).includes(nq)) score += 1;
    return score;
}

const effectiveSort = crit => (String(crit.q || '').trim() ? (crit.sort || 'relevance') : 'recent');

// The browser copy of jobdata.filter_rows(): jobs come newest first.
function filterJobs(jobs, crit, now, ctx) {
    const q = crit.q || '', co = norm(crit.co), loc = String(crit.loc || '').trim();
    const windowSecs = (Number(crit.posted) || 0) * DAY;
    const levels = new Set(crit.exp || []), modes = new Set(crit.mode || []);
    const pay = (Number(crit.pay) || 0) * 1000;
    const out = jobs.filter(j => {
        if (windowSecs && now - j.posted > windowSecs) return false;
        if (crit.f500 && !j.fortune500) return false;
        if (crit.visa && j.visa !== 'yes') return false;
        if (crit.dev && !j.family) return false;
        if (crit.fam && j.family !== crit.fam) return false;
        if (crit.stack && !(j.stacks || []).includes(crit.stack)) return false;
        if (pay && annualMax(j) < pay) return false;
        if (co && !norm(j.company).includes(co)) return false;
        if (loc && !whereMatch(j, loc, ctx.locations, ctx.usWide)) return false;
        if (levels.size && !levels.has(level(j.title, ctx.levels))) return false;
        if (modes.size && !modes.has(j.mode)) return false;
        return keywordMatch(j, q, ctx.roles);
    });
    if (effectiveSort(crit) === 'relevance') {
        const score = new Map(out.map(j => [j, relevance(j, q)]));
        out.sort((a, b) => score.get(b) - score.get(a));  // stable: ties stay newest first
    }
    return out;
}

// ?q=&loc=&posted=7&exp=senior,lead&mode=remote&co=&f500=1&pay=100&visa=1&dev=1&fam=&stack=&sort=&view= <-> criteria
function parseQuery(search) {
    const p = new URLSearchParams(search || '');
    const list = (name, allowed) => (p.get(name) || '').split(',').filter(x => allowed.includes(x))
        .filter((x, i, a) => a.indexOf(x) === i);
    const posted = Number(p.get('posted')), pay = Number(p.get('pay'));
    return {
        q: (p.get('q') || '').trim(),
        loc: (p.get('loc') || '').trim(),
        posted: WINDOWS.includes(posted) ? posted : 0,
        exp: list('exp', LEVELS.map(l => l[0])),
        mode: list('mode', MODES.map(m => m[0])),
        co: (p.get('co') || '').trim(),
        f500: p.get('f500') === '1',
        pay: PAY_STEPS.includes(pay) ? pay : 0,
        visa: p.get('visa') === '1',
        dev: p.get('dev') === '1',
        fam: /^[a-z0-9-]{1,40}$/.test(p.get('fam') || '') ? p.get('fam') : '',
        stack: /^[a-z0-9-]{1,40}$/.test(p.get('stack') || '') ? p.get('stack') : '',
        sort: SORTS.includes(p.get('sort')) ? p.get('sort') : '',
        view: VIEWS.includes(p.get('view')) ? p.get('view') : '',
    };
}

function buildQuery(crit) {
    const p = new URLSearchParams();
    if (crit.q) p.set('q', crit.q);
    if (crit.loc) p.set('loc', crit.loc);
    if (crit.posted) p.set('posted', String(crit.posted));
    if (crit.exp && crit.exp.length) p.set('exp', crit.exp.join(','));
    if (crit.mode && crit.mode.length) p.set('mode', crit.mode.join(','));
    if (crit.co) p.set('co', crit.co);
    if (crit.f500) p.set('f500', '1');
    if (crit.pay) p.set('pay', String(crit.pay));
    if (crit.visa) p.set('visa', '1');
    if (crit.dev) p.set('dev', '1');
    if (crit.fam) p.set('fam', crit.fam);
    if (crit.stack) p.set('stack', crit.stack);
    if (crit.sort) p.set('sort', crit.sort);
    if (crit.view) p.set('view', crit.view);
    const s = p.toString().replace(/%2C/g, ',');
    return s ? `?${s}` : '';
}

// jobdata.decode(): shard v4 rows (see the jobdata docstring).
const wdSlug = t => String(t || '').replace(/[^A-Za-z0-9]/g, '-');
const lowerSlug = t => String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
const fillUrl = (u, id, t) => u.replace(/`/g, () => id).replace(/\^/g, () => wdSlug(t)).replace(/\|/g, () => lowerSlug(t));
function decodeShard(s) {
    const heads = s.u.map(([b, seg]) => s.b[b] + seg);
    return s.j.map(r => {
        const paid = r.length > 19, native = r[1], title = r[2], first = s.t[r[10]] || null;
        return {
            id: s.p[r[0]] + native, title, company: s.c[r[3]], location: s.l[r[4]], function: s.f[r[5]],
            source: s.s[r[6]], url: r[7] < 0 ? r[8] : fillUrl(heads[r[7]] + r[8], native, title), fortune500: !!r[9],
            posted: ((first || 0) - r[11]) || null, first_seen: first, kind: KINDS[r[12]], key: r[13],
            geo: s.g[r[14]], mode: MODE_CODES[r[15]], visa: VISA_CODES[r[16]],
            family: r[17] ? s.d[r[17] - 1] : '', stacks: s.k.filter((_, i) => Math.floor(r[18] / 2 ** i) % 2),
            pay_min: paid ? r[19] : null, pay_max: paid ? r[20] : null, pay_unit: PAY_UNITS[paid ? r[21] : 0],
        };
    });
}

if (typeof module !== 'undefined') {
    module.exports = { norm, expand, whereTags, whereMatch, compileLevels, level, workMode, payText, annualMax,
        dateLabel, slugify, detailPath, keywordMatch, relevance, filterJobs, parseQuery, buildQuery, decodeShard };
}

// ── Every page: dates, Save / Applied / Hide ─────────────────────────
if (typeof document !== 'undefined') (function () {
    const $ = id => document.getElementById(id);
    const nowSecs = () => Math.floor(Date.now() / 1000);
    const fmt = n => Number(n || 0).toLocaleString('en-US');
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => (
        {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    const host = url => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; } };
    const absDate = ts => new Date(ts * 1000).toLocaleDateString('en-US', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

    function relabel(root) {
        const now = nowSecs();
        root.querySelectorAll('[data-ts]').forEach(el => {
            const ts = Number(el.dataset.ts);
            el.textContent = dateLabel(el.dataset.kind, ts, now);
            el.title = absDate(ts);
        });
    }

    // Personal lists live in this browser only.
    const read = (k, d) => { try { const v = JSON.parse(localStorage.getItem(k)); return v ?? d; } catch { return d; } };
    const write = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} };
    const me = {
        saved: new Set(read('favorites', []).map(String)),
        applied: read('applied', {}),
        hidden: new Set(read('hidden', []).map(String)),
        version: 0,
    };
    if (typeof me.applied !== 'object' || Array.isArray(me.applied)) me.applied = {};
    const persist = () => {
        write('favorites', [...me.saved]);
        write('applied', me.applied);
        write('hidden', [...me.hidden]);
        me.version++;
    };
    // "New since your last visit": a visit ends after 30 minutes away.
    let visit = read('visit', null);
    const t0 = nowSecs();
    if (!visit || typeof visit.cur !== 'number') visit = { prev: 0, cur: t0 };
    else if (t0 - visit.cur > 1800) visit = { prev: visit.cur, cur: t0 };
    else visit.cur = t0;
    write('visit', visit);

    function paint(el) {
        const id = String(el.dataset.id);
        const set = (act, on, onLabel, offLabel) => {
            const b = el.querySelector(`[data-act="${act}"]`);
            if (!b) return;
            b.setAttribute('aria-pressed', String(on));
            b.setAttribute('aria-label', on ? onLabel : offLabel);
            b.title = on ? onLabel : offLabel;
            if (b.classList.contains('act-wide')) {
                b.textContent = act === 'save' ? (on ? '★ Saved' : '☆ Save') : (on ? '✓ Applied' : 'Mark applied');
            } else if (act === 'save') b.textContent = on ? '★' : '☆';
        };
        const saved = me.saved.has(id), applied = id in me.applied, hidden = me.hidden.has(id);
        el.classList.toggle('is-fav', saved);
        el.classList.toggle('is-applied', applied);
        set('save', saved, 'Saved (tap to remove)', 'Save job');
        set('applied', applied, 'Applied (tap to undo)', 'Mark as applied');
        const note = el.querySelector('.hidden-note');
        if (hidden && el.classList.contains('job-card') && !note) {
            el.insertAdjacentHTML('beforeend', '<p class="hidden-note">Hidden from your results. ' +
                '<button type="button" class="link-btn" data-act="unhide">Undo</button></p>');
        } else if (!hidden && note) note.remove();
        el.classList.toggle('is-hidden', hidden && el.classList.contains('job-card'));
        const seen = Number(el.dataset.seen || 0);
        if (visit.prev && seen > visit.prev && !el.querySelector('.pill-new')) {
            el.querySelector('.card-top')?.insertAdjacentHTML('beforeend', '<span class="pill pill-new">New</span>');
        }
        const tag = el.querySelector('.applied-tag');
        if (applied && !tag) el.querySelector('.card-top, .detail-top')?.insertAdjacentHTML('beforeend',
            '<span class="pill pill-applied applied-tag">Applied</span>');
        else if (!applied && tag) tag.remove();
    }

    async function share(title, url) {
        try {
            if (navigator.share) { await navigator.share({ title, url }); return; }
            await navigator.clipboard.writeText(url);
            toast('Link copied');
        } catch (e) { if (e && e.name !== 'AbortError') toast(url); }
    }
    function toast(text) {
        let t = document.querySelector('.toast');
        if (!t) { t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); document.body.append(t); }
        t.textContent = text;
        t.classList.add('show');
        clearTimeout(toast.timer);
        toast.timer = setTimeout(() => t.classList.remove('show'), 2200);
    }

    document.addEventListener('click', e => {
        const sh = e.target.closest('[data-share]');
        if (sh) { share(sh.dataset.shareTitle || document.title, location.href); return; }
        const btn = e.target.closest('[data-act]');
        const el = btn && btn.closest('[data-id]');
        if (!el) return;
        const id = String(el.dataset.id), act = btn.dataset.act;
        if (act === 'save') me.saved.has(id) ? me.saved.delete(id) : me.saved.add(id);
        else if (act === 'applied') { if (id in me.applied) delete me.applied[id]; else me.applied[id] = nowSecs(); }
        else if (act === 'hide') me.hidden.add(id);
        else if (act === 'unhide') me.hidden.delete(id);
        else return;
        persist();
        paint(el);
        document.dispatchEvent(new CustomEvent('jobs:personal', { detail: { act, id } }));
    });

    document.querySelectorAll('[data-id]').forEach(paint);
    relabel(document);

    // ── Home page: search, filters, shards ───────────────────────────
    const feed = window.JOB_FEED;
    if (!feed) return;
    const list = $('jobsList'), more = $('loadMore'), wrap = $('loadMoreWrap');
    const ctx = { roles: feed.roles, locations: feed.locations, usWide: feed.usWide || [], levels: compileLevels(feed.levels) };
    const companyPages = feed.companyPages || {};

    let crit = parseQuery(location.search);
    let shown = list.querySelectorAll('.job-card').length;  // server-rendered first page
    let seq = 0, cache = null;

    // Two shard streams: every job, and the software jobs alone (the "Software" filters need only those).
    // Each loads in order; all holds every job from the shards loaded so far.
    function makeStream(name, sizes) {
        const st = { name, sizes, all: [], rows: [], promises: [], loaded: 0 };
        st.loadShard = i => {
            if (!st.promises[i]) {
                st.promises[i] = fetch(`/data/${name}-${i}.json?v=${encodeURIComponent(feed.version)}`)
                    .then(r => { if (!r.ok) throw new Error(`${name}-${i}.json: HTTP ${r.status}`); return r.json(); })
                    .then(decodeShard)
                    .catch(e => { st.promises[i] = null; throw e; });
            }
            return st.promises[i];
        };
        st.loadUpTo = async n => {
            n = Math.min(n, sizes.length);
            const tasks = [];
            for (let i = st.loaded; i < n; i++) if (!st.rows[i]) tasks.push(st.loadShard(i).then(rows => { st.rows[i] = rows; }));
            await Promise.all(tasks);
            while (st.loaded < n && st.rows[st.loaded]) st.all.push(...st.rows[st.loaded++]);
        };
        return st;
    }
    const streams = { jobs: makeStream('jobs', feed.shards), dev: makeStream('dev', feed.devShards || [0]) };
    const devScope = () => !!(crit.dev || crit.fam || crit.stack);
    const stream = () => streams[devScope() ? 'dev' : 'jobs'];
    const loadUpTo = n => stream().loadUpTo(n);
    const allLoaded = () => stream().loaded >= stream().sizes.length;
    const shardCount = () => stream().sizes.length;

    const personalActive = () => !!crit.view || me.hidden.size > 0;
    const filtered = () => !!(crit.q || crit.loc || crit.posted || crit.exp.length || crit.mode.length || crit.co
        || crit.f500 || crit.pay || crit.visa || crit.dev || crit.fam || crit.stack || crit.view);
    const needsAll = () => effectiveSort(crit) === 'relevance';

    function keep(j) {
        const id = String(j.id);
        if (crit.view === 'hidden') return me.hidden.has(id);
        if (me.hidden.has(id)) return false;
        if (crit.view === 'saved') return me.saved.has(id);
        if (crit.view === 'applied') return id in me.applied;
        if (crit.view === 'new') return visit.prev > 0 && j.first_seen > visit.prev;
        return true;
    }

    // Matches among the loaded jobs, scanned incrementally (newest first) as shards arrive.
    function current() {
        const key = buildQuery(crit) + '|' + me.version;
        const all = stream().all;
        if (!cache || cache.key !== key) cache = { key, scanned: 0, rows: [], sorted: null };
        if (cache.scanned < all.length) {
            const chunk = all.slice(cache.scanned);
            cache.rows.push(...filterJobs(chunk, Object.assign({}, crit, { sort: 'recent', q: crit.q }), nowSecs(), ctx)
                .filter(keep));
            cache.scanned = all.length;
            cache.sorted = null;
        }
        if (needsAll() && allLoaded()) {
            if (!cache.sorted) {
                const score = new Map(cache.rows.map(j => [j, relevance(j, crit.q)]));
                cache.sorted = cache.rows.slice().sort((a, b) => score.get(b) - score.get(a));
            }
            return cache.sorted;
        }
        return cache.rows;
    }

    function card(job) {
        const now = nowSecs();
        const initial = (job.company || '?').trim().charAt(0).toUpperCase();
        const mode = job.mode, lvl = level(job.title, ctx.levels);
        const pay = payText(job.pay_min, job.pay_max, job.pay_unit);
        const detail = job.key ? detailPath(job.title, job.company, job.key) : '';
        const ck = companyPages[job.company];
        const company = ck ? `<a class="company-name" href="/companies/${esc(ck)}">${esc(job.company)}</a>`
            : `<span class="company-name">${esc(job.company)}</span>`;
        return `
        <article class="card job-card" data-id="${esc(job.id)}" data-seen="${job.first_seen || 0}">
            <div class="card-top">
                <div class="company">
                    <span class="monogram" aria-hidden="true">${esc(initial)}</span>
                    ${company}
                </div>
                ${job.fortune500 ? '<span class="pill pill-f500">Fortune 500</span>' : ''}
            </div>
            <h2 class="job-title"><a href="${esc(detail || job.url)}"${detail ? '' : ' target="_blank" rel="noopener nofollow"'}>${esc(job.title)}</a></h2>
            <div class="meta">
                <span class="chip chip-loc">${esc(job.location)}</span>
                ${mode === 'remote' || mode === 'hybrid' ? `<span class="chip chip-mode">${esc(MODES.find(m => m[0] === mode)[1])}</span>` : ''}
                ${lvl !== 'mid' ? `<span class="chip">${esc(LEVELS.find(l => l[0] === lvl)[1])}</span>` : ''}
                ${pay ? `<span class="chip chip-pay">${esc(pay)}</span>` : ''}
                ${job.visa ? `<span class="chip chip-visa-${job.visa}">${esc(VISA_LABELS[job.visa])}</span>` : ''}
            </div>
            <div class="card-foot">
                <span class="foot-meta">${job.posted ? `<time class="posted" data-ts="${job.posted}" data-kind="${job.kind}"
                    datetime="${new Date(job.posted * 1000).toISOString().slice(0, 10)}" title="${esc(absDate(job.posted))}">${esc(dateLabel(job.kind, job.posted, now))}</time>` : ''}<span class="host">${esc(host(job.url))}</span></span>
                <div class="card-actions">
                    <button class="act fav-btn" data-act="save" type="button" aria-pressed="false" aria-label="Save job" title="Save job">☆</button>
                    <button class="act" data-act="applied" type="button" aria-pressed="false" aria-label="Mark as applied" title="Mark as applied">✓</button>
                    <button class="act" data-act="hide" type="button" aria-label="Hide this job" title="Hide this job">✕</button>
                    <a class="btn btn-solid" href="${esc(job.url)}" target="_blank" rel="noopener nofollow">Apply <span class="btn-icon">↗</span></a>
                </div>
            </div>
        </article>`;
    }

    const skeletons = n => Array.from({ length: n }, () => '<div class="card skeleton" aria-hidden="true"></div>').join('');

    function setCount(text) {
        $('resultCount').textContent = text;
        const done = $('sheetDone');
        if (done) done.textContent = /^\d/.test(text) ? `Show ${text}` : 'Show results';
    }

    function emptyState() {
        const views = {
            saved: ['No saved jobs yet.', 'Tap ☆ on a job to save it here. Saved jobs stay in this browser.'],
            applied: ['Nothing marked as applied.', 'Tap ✓ on a job after you apply to keep track of it.'],
            hidden: ['No hidden jobs.', 'Tap ✕ on a job to hide it from your results.'],
            new: [visit.prev ? 'Nothing new since your last visit.' : 'This is your first visit.',
                'New jobs are added every night. Check back tomorrow.'],
        };
        const [title, hint] = views[crit.view] && !(crit.q || crit.loc || crit.posted || crit.exp.length
            || crit.mode.length || crit.co || crit.f500 || crit.pay || crit.visa || devScope()) ? views[crit.view]
            : ['No jobs match these filters.', 'Try a wider date range, fewer filters, a lower salary, or another US city or state.'];
        return `<div class="empty"><p class="empty-title">${esc(title)}</p><p class="empty-hint">${esc(hint)}</p>
            ${filtered() ? '<button type="button" class="btn btn-ghost" data-clear>Clear filters</button>' : ''}</div>`;
    }

    function totalText(rows) {
        if (!filtered() && !personalActive()) return `${fmt(feed.total)} jobs`;
        if (!filtered()) return `${fmt(Math.max(0, feed.total - me.hidden.size))} jobs`;
        if (allLoaded()) return `${fmt(rows.length)} job${rows.length === 1 ? '' : 's'}`;
        return `${fmt(rows.length)}+ jobs, counting…`;
    }

    function renderPager(rows) {
        // Known total: every match once all shards are in; unfiltered, the whole feed minus hidden jobs.
        const total = allLoaded() ? rows.length : filtered() ? Infinity : feed.total - me.hidden.size;
        wrap.hidden = false;
        more.hidden = shown >= total;
        setCount(totalText(rows));
    }

    async function render(append) {
        const my = ++seq;
        const need = append ? shown + feed.pageSize : feed.pageSize;
        more.disabled = true;
        list.setAttribute('aria-busy', 'true');
        if (!append && !allLoaded() && (needsAll() || current().length < need)) {
            list.innerHTML = skeletons(4);
            setCount('Loading jobs…');
        }
        try {
            let rows = current();
            while (!allLoaded() && (needsAll() || rows.length < need)) {
                await loadUpTo(needsAll() ? shardCount() : stream().loaded + (filtered() ? 2 : 1));
                if (my !== seq) return;
                rows = current();
            }
            if (my !== seq) return;
            const start = append ? shown : 0;
            const next = rows.slice(start, need);
            if (!append && !next.length) list.innerHTML = emptyState();
            else {
                const html = next.map(card).join('');
                if (append) list.insertAdjacentHTML('beforeend', html); else list.innerHTML = html;
                list.querySelectorAll('.job-card').forEach(el => { if (!el.dataset.painted) { paint(el); el.dataset.painted = '1'; } });
            }
            shown = start + next.length;
            renderPager(rows);
            renderChips(rows);
            if (filtered() && !allLoaded()) finishCount(my);
        } catch (e) {
            if (my === seq) {
                setCount('Could not load jobs. Check your connection and try again.');
                wrap.hidden = false; more.hidden = false;
            }
        } finally {
            if (my === seq) { more.disabled = false; list.setAttribute('aria-busy', 'false'); }
        }
    }

    // Keep loading in the background so the count becomes exact.
    async function finishCount(my) {
        try { await loadUpTo(shardCount()); } catch { return; }
        if (my !== seq) return;
        const rows = current();
        renderPager(rows);
        renderChips(rows);
        fillCompanies();
    }

    // ── Quick company chips (top companies in the current results) ──
    function renderChips(rows) {
        const box = $('companyChips');
        if (!box) return;
        let names;
        if (!filtered() || !rows) names = feed.topCompanies;
        else {
            const counts = new Map();
            for (const j of rows) counts.set(j.company, (counts.get(j.company) || 0) + 1);
            names = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 10).map(e => e[0]);
        }
        if (crit.co && !names.some(n => norm(n) === norm(crit.co))) names = [crit.co, ...names].slice(0, 10);
        box.innerHTML = names.map(n => `<button type="button" class="chip-btn" data-co="${esc(n)}"
            aria-pressed="${norm(n) === norm(crit.co)}">${esc(n)}</button>`).join('');
    }

    let companiesFilled = false;
    function fillCompanies() {
        if (companiesFilled === stream().name || !allLoaded()) return;
        const counts = new Map();
        for (const j of stream().all) counts.set(j.company, (counts.get(j.company) || 0) + 1);
        $('companyList').innerHTML = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 400)
            .map(e => `<option value="${esc(e[0])}">`).join('');
        companiesFilled = stream().name;
    }

    // ── Controls <-> criteria <-> URL ──
    const panelCount = () => (crit.posted ? 1 : 0) + crit.exp.length + crit.mode.length + (crit.co ? 1 : 0)
        + (crit.f500 ? 1 : 0) + (crit.pay ? 1 : 0) + (crit.visa ? 1 : 0) + (crit.sort ? 1 : 0)
        + (crit.dev ? 1 : 0) + (crit.fam ? 1 : 0) + (crit.stack ? 1 : 0);

    function writeControls() {
        $('q').value = crit.q;
        $('loc').value = crit.loc;
        $('posted').value = String(crit.posted || '');
        $('sort').value = effectiveSort(crit);
        $('sort').querySelector('option[value="relevance"]').disabled = !crit.q;
        document.querySelectorAll('input[name="exp"]').forEach(i => { i.checked = crit.exp.includes(i.value); });
        document.querySelectorAll('input[name="mode"]').forEach(i => { i.checked = crit.mode.includes(i.value); });
        $('co').value = crit.co;
        $('f500').checked = crit.f500;
        $('pay').value = String(crit.pay || '');
        $('visa').checked = crit.visa;
        $('dev').checked = crit.dev;
        $('fam').value = crit.fam;
        $('stack').value = crit.stack;
        document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === crit.view)));
        const n = panelCount();
        $('filterCount').textContent = String(n);
        $('filterCount').hidden = !n;
        $('clearFilters').hidden = !filtered();
        updateViewCounts();
    }

    function readControls() {
        const checked = name => [...document.querySelectorAll(`input[name="${name}"]:checked`)].map(i => i.value);
        const q = $('q').value.trim();
        let sort = $('sort').value;
        if (!q || sort === 'relevance') sort = '';  // relevance is the default with a keyword
        return Object.assign({}, crit, {
            q, loc: $('loc').value.trim(), posted: Number($('posted').value) || 0,
            exp: checked('exp'), mode: checked('mode'), co: $('co').value.trim(), f500: $('f500').checked,
            pay: Number($('pay').value) || 0, visa: $('visa').checked, sort,
            dev: $('dev').checked, fam: $('fam').value, stack: $('stack').value,
        });
    }

    let typing = false;
    function apply(next, how) {
        const before = buildQuery(crit);
        crit = next;
        const qs = buildQuery(crit);
        if (qs !== before) {
            const url = location.pathname + qs + location.hash;
            if (how === 'replace' || (how === 'type' && typing)) history.replaceState(null, '', url);
            else history.pushState(null, '', url);
            if (how === 'type') typing = true;
        }
        writeControls();
        if (qs !== before || how === 'force') render(false);
    }

    let timer;
    const onType = () => { clearTimeout(timer); timer = setTimeout(() => apply(readControls(), 'type'), 250); };
    const endTyping = () => { typing = false; };
    ['q', 'loc', 'co'].forEach(id => {
        $(id).addEventListener('input', onType);
        $(id).addEventListener('change', endTyping);
        $(id).addEventListener('blur', endTyping);
    });
    $('searchForm').addEventListener('submit', e => {
        e.preventDefault();
        clearTimeout(timer);
        typing = false;
        apply(readControls(), 'push');
        document.activeElement && document.activeElement.blur();  // close the phone keyboard
    });
    ['posted', 'sort', 'f500', 'pay', 'visa', 'dev', 'fam', 'stack'].forEach(id => $(id).addEventListener('change', () => apply(readControls(), 'push')));
    document.querySelectorAll('input[name="exp"], input[name="mode"]').forEach(i =>
        i.addEventListener('change', () => apply(readControls(), 'push')));
    $('companyChips').addEventListener('click', e => {
        const b = e.target.closest('[data-co]');
        if (!b) return;
        const on = norm(b.dataset.co) === norm(crit.co);
        apply(Object.assign({}, crit, { co: on ? '' : b.dataset.co }), 'push');
    });
    document.querySelectorAll('[data-view]').forEach(b => b.addEventListener('click', () =>
        apply(Object.assign({}, crit, { view: crit.view === b.dataset.view ? '' : b.dataset.view }), 'push')));
    const clear = () => apply(parseQuery(''), 'push');
    $('clearFilters').addEventListener('click', clear);
    $('sheetClear').addEventListener('click', clear);
    list.addEventListener('click', e => { if (e.target.closest('[data-clear]')) clear(); });
    window.addEventListener('popstate', () => { crit = parseQuery(location.search); typing = false; writeControls(); render(false); });

    // Filter sheet (phones): the panel is inline on wider screens.
    const panel = $('filterPanel'), toggle = $('filtersBtn'), backdrop = $('sheetBackdrop');
    function sheet(open) {
        panel.classList.toggle('open', open);
        backdrop.hidden = !open;
        toggle.setAttribute('aria-expanded', String(open));
        document.body.classList.toggle('sheet-open', open);
        if (open) panel.querySelector('select, input')?.focus({ preventScroll: true });
    }
    toggle.addEventListener('click', () => sheet(!panel.classList.contains('open')));
    backdrop.addEventListener('click', () => sheet(false));
    $('sheetClose').addEventListener('click', () => sheet(false));
    $('sheetDone').addEventListener('click', () => sheet(false));
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && panel.classList.contains('open')) sheet(false); });
    $('co').addEventListener('focus', () => { if (!allLoaded()) loadUpTo(shardCount()).then(fillCompanies).catch(() => {}); else fillCompanies(); });

    // ── Saved / Applied / Hidden / New counts ──
    const newCount = visit.prev ? (feed.newHist || []).reduce((n, [ts, c]) => n + (ts > visit.prev ? c : 0), 0) : 0;
    function updateViewCounts() {
        const counts = { saved: me.saved.size, applied: Object.keys(me.applied).length, hidden: me.hidden.size, new: newCount };
        document.querySelectorAll('[data-view]').forEach(b => {
            const n = counts[b.dataset.view] || 0;
            b.querySelector('.n').textContent = n ? fmt(n) : '';
            b.hidden = !n && b.dataset.view !== crit.view && b.dataset.view !== 'saved';
        });
        $('fav-count').textContent = fmt(me.saved.size);
    }
    document.addEventListener('jobs:personal', e => {
        updateViewCounts();
        cache = null;
        // A card that no longer belongs to the current view goes away; hiding keeps an Undo note in place.
        if (crit.view && e.detail.act !== 'hide') render(false);
        else setCount(totalText(current()));
    });

    more.addEventListener('click', () => render(true));
    if ('IntersectionObserver' in window) {
        new IntersectionObserver(entries => {
            if (entries.some(e => e.isIntersecting) && !more.hidden && !more.disabled) render(true);
        }, { rootMargin: '600px 0px' }).observe(more);
    }

    writeControls();
    if (filtered() || me.hidden.size) render(false);
    else { renderPager([]); renderChips(null); }
})();
