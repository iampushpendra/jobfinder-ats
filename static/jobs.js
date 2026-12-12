// Home page job feed for the static site: decodes the JSON shards written by
// app/jobdata.py and applies the same filters as jobdata.filter_jobs().
// The pure helpers at the top are also run under node by test_static.py.

function norm(text) {
    return String(text || '').toLowerCase().replace(/-/g, ' ').split(/\s+/).filter(Boolean).join(' ');
}

// The query itself plus its aliases ("bangalore" also finds Bengaluru).
function expand(query, groups) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return [];
    const terms = [q], key = norm(q);
    for (const g of groups) {
        if (g.keys.includes(key)) for (const t of g.terms) if (!terms.includes(t)) terms.push(t);
    }
    return terms;
}

// Function terms match the function or the title; location terms match the location.
function matches(job, fnTerms, locTerms) {
    if (fnTerms.length) {
        const f = (job.function || '').toLowerCase(), t = (job.title || '').toLowerCase();
        if (!fnTerms.some(x => f.includes(x) || t.includes(x))) return false;
    }
    if (locTerms.length) {
        const l = (job.location || '').toLowerCase();
        if (!locTerms.some(x => l.includes(x))) return false;
    }
    return true;
}

function decodeShard(s) {
    return s.j.map(r => ({
        id: r[0], title: r[1], company: s.c[r[2]], location: s.l[r[3]], function: s.f[r[4]],
        source: s.s[r[5]], url: s.u[r[6]] + r[7], fortune500: !!r[8],
    }));
}

if (typeof module !== 'undefined') module.exports = { norm, expand, matches, decodeShard };

if (typeof document !== 'undefined' && window.JOB_FEED) (function () {
    const feed = window.JOB_FEED;
    const $ = id => document.getElementById(id);
    const list = $('jobsList'), more = $('loadMore'), wrap = $('loadMoreWrap');
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => (
        {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    const fmt = n => Number(n || 0).toLocaleString('en-US');
    const host = url => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; } };

    // Favorites live in this browser only.
    const FAV_KEY = 'favorites';
    let favorites = [];
    try { favorites = JSON.parse(localStorage.getItem(FAV_KEY) || '[]').map(String); } catch { favorites = []; }
    const saveFavorites = () => { try { localStorage.setItem(FAV_KEY, JSON.stringify(favorites)); } catch {} };

    // Shards load in order; jobs[] holds every job from the shards loaded so far.
    const jobs = [];
    const shardPromises = [];
    function loadShard(i) {
        if (!shardPromises[i]) {
            shardPromises[i] = fetch(`/data/jobs-${i}.json?v=${encodeURIComponent(feed.version)}`)
                .then(r => { if (!r.ok) throw new Error(`jobs-${i}.json: HTTP ${r.status}`); return r.json(); })
                .then(decodeShard)
                .catch(e => { shardPromises[i] = null; throw e; });
        }
        return shardPromises[i];
    }
    const shardRows = [];
    let loadedShards = 0;  // shards appended to jobs[], always a prefix
    async function ensureShards(n) {
        n = Math.min(n, feed.shards.length);
        const tasks = [];
        for (let i = 0; i < n; i++) {
            if (!shardRows[i]) tasks.push(loadShard(i).then(rows => { shardRows[i] = rows; }));
        }
        await Promise.all(tasks);
        while (loadedShards < n && shardRows[loadedShards]) jobs.push(...shardRows[loadedShards++]);
    }
    const shardsFor = rows => {  // shards needed to hold the first `rows` jobs
        let n = 0, sum = 0;
        while (n < feed.shards.length && sum < rows) sum += feed.shards[n++];
        return n;
    };

    const state = { fn: '', loc: '', fav: false };
    const filtered = () => !!(state.fn || state.loc || state.fav);
    let shown = list.querySelectorAll('.job-card').length;  // server-rendered first page
    let matchesCache = null, seq = 0;

    function card(job) {
        const isFav = favorites.includes(String(job.id));
        const initial = (job.company || '?').trim().charAt(0).toUpperCase();
        return `
        <article class="card job-card${isFav ? ' is-fav' : ''}" data-id="${esc(job.id)}">
            <div class="card-top">
                <div class="company">
                    <span class="monogram" aria-hidden="true">${esc(initial)}</span>
                    <span class="company-name">${esc(job.company)}</span>
                </div>
                ${job.fortune500 ? '<span class="pill pill-f500">Fortune 500</span>' : ''}
            </div>
            <h2 class="job-title"><a href="${esc(job.url)}" target="_blank" rel="noopener">${esc(job.title)}</a></h2>
            <div class="meta">
                <span class="chip">${esc(job.location)}</span>
                ${job.function ? `<span class="chip">${esc(job.function)}</span>` : ''}
                <span class="chip chip-source">${esc(job.source)}</span>
            </div>
            <div class="card-foot">
                <span class="host">${esc(host(job.url))}</span>
                <div class="card-actions">
                    <button class="fav-btn" type="button" aria-pressed="${isFav}"
                            aria-label="${isFav ? 'Remove from favorites' : 'Save to favorites'}">${isFav ? '★' : '☆'}</button>
                    <a class="btn btn-solid" href="${esc(job.url)}" target="_blank" rel="noopener">Apply <span class="btn-icon">↗</span></a>
                </div>
            </div>
        </article>`;
    }

    function renderPager(total) {
        wrap.hidden = !total;
        $('resultsCount').textContent = `Showing ${fmt(shown)} of ${fmt(total)} roles`;
        more.hidden = shown >= total;
    }

    function showError() {
        $('resultsCount').textContent = 'Could not load more jobs. Check your connection and try again.';
        wrap.hidden = false;
        more.hidden = false;
    }

    // Next page of the current view (append) or the first page of a new filter.
    async function page(append) {
        const mySeq = ++seq;
        more.disabled = true;
        list.setAttribute('aria-busy', 'true');
        try {
            let rows, total;
            if (!filtered()) {
                total = feed.total;
                const want = append ? shown + feed.pageSize : feed.pageSize;
                await ensureShards(shardsFor(want));
                rows = jobs;
            } else {
                await ensureShards(feed.shards.length);  // a filter needs every job
                if (!matchesCache) {
                    const fn = expand(state.fn, feed.roles), loc = expand(state.loc, feed.locations);
                    matchesCache = jobs.filter(j => matches(j, fn, loc)
                        && (!state.fav || favorites.includes(String(j.id))));
                }
                rows = matchesCache;
                total = rows.length;
            }
            if (mySeq !== seq) return;
            const start = append ? shown : 0;
            const next = rows.slice(start, start + feed.pageSize);
            if (!append && !next.length) {
                list.innerHTML = `<div class="empty"><p class="empty-title">No roles match those filters.</p>
                    <p class="empty-hint">Try a broader function or location.</p></div>`;
            } else {
                const html = next.map(card).join('');
                if (append) list.insertAdjacentHTML('beforeend', html); else list.innerHTML = html;
            }
            shown = start + next.length;
            renderPager(total);
        } catch (e) {
            if (mySeq === seq) showError();
        } finally {
            if (mySeq === seq) { more.disabled = false; list.setAttribute('aria-busy', 'false'); }
        }
    }

    let timer;
    function onFilter() {
        clearTimeout(timer);
        timer = setTimeout(() => {
            state.fn = $('filterFunction').value;
            state.loc = $('filterLocation').value;
            state.fav = $('favoriteFilter').checked;
            matchesCache = null;
            page(false);
        }, 250);
    }

    function paintFavorite(el, on) {
        el.classList.toggle('is-fav', on);
        const btn = el.querySelector('.fav-btn');
        btn.textContent = on ? '★' : '☆';
        btn.setAttribute('aria-pressed', String(on));
        btn.setAttribute('aria-label', on ? 'Remove from favorites' : 'Save to favorites');
    }

    list.addEventListener('click', e => {
        const btn = e.target.closest('.fav-btn');
        const el = btn && btn.closest('.job-card');
        if (!el) return;
        const id = String(el.dataset.id), i = favorites.indexOf(id);
        if (i >= 0) favorites.splice(i, 1); else favorites.push(id);
        saveFavorites();
        paintFavorite(el, i < 0);
        $('fav-count').textContent = fmt(favorites.length);
        if (state.fav) matchesCache = null;
    });

    $('filterFunction').addEventListener('input', onFilter);
    $('filterLocation').addEventListener('input', onFilter);
    $('favoriteFilter').addEventListener('change', onFilter);
    more.addEventListener('click', () => page(true));
    // Infinite scroll: load the next page when the button scrolls into view.
    if ('IntersectionObserver' in window) {
        new IntersectionObserver(entries => {
            if (entries.some(e => e.isIntersecting) && !more.hidden && !more.disabled) page(true);
        }, { rootMargin: '400px 0px' }).observe(more);
    }

    list.querySelectorAll('.job-card').forEach(el => paintFavorite(el, favorites.includes(String(el.dataset.id))));
    $('fav-count').textContent = fmt(favorites.length);
    renderPager(feed.total);
})();
