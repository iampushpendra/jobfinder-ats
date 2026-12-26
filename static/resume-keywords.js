// Compares a resume with a job description in the browser. Nothing is sent anywhere.
(function (root) {
    var STOP = new Set(('a about above across after all also am an and any are as at be because been before being below between both but by can could day days did do does doing down during each etc every few for from further get had has have having he her here hers him his how i if in including into is it its itself just know like ll make may me more most must my new no nor not now of off on once one only or other our ours out over own per plus re s same she should so some such t than that the their them then there these they this those through to too under until up upon us use used using ve very via was we well were what when where which while who whom why will with within without would you your yours ' +
        'ability able apply applicant applicants application based benefits best build building candidate candidates career client clients company compensation complex create degree deliver description disability drive employee employees employer employment ensure environment equal equivalent excellent experience experienced field great gender growth help high highly hire hiring ideal impact include includes industry job join key lead level life location looking love need needs national offer opportunities opportunity organization origin paid part passion people perform plan position preferred proven provide qualifications qualified race range related religion requirements required requires responsibilities responsible role salary sex skills status strong success successful support team teams time top understanding united states veteran want way work working world year years').split(' '));
    // Names people write in more than one way. The first spelling is the one shown.
    var ALIASES = [['JavaScript', 'js'], ['TypeScript'], ['Kubernetes', 'k8s'], ['PostgreSQL', 'postgres'], ['AWS', 'amazon web services'], ['Google Cloud', 'gcp', 'google cloud platform'], ['CI/CD', 'ci cd', 'continuous integration'],
        ['Machine learning', 'ml'], ['Node.js', 'nodejs', 'node js'], ['React', 'react.js', 'reactjs'], ['C++', 'cpp'], ['C#', 'c sharp'], ['.NET', 'dotnet'], ['Power BI', 'powerbi'], ['Microsoft Excel', 'excel', 'ms excel'], ['SEO', 'search engine optimization'],
        ['CRM', 'customer relationship management'], ['CPA', 'certified public accountant'], ['PMP', 'project management professional'], ['UX', 'user experience'], ['UI', 'user interface'], ['QA', 'quality assurance'], ['KPI', 'kpis', 'key performance indicators'],
        ['A/B testing', 'ab testing', 'split testing'], ['REST APIs', 'rest api', 'restful', 'restful api', 'restful apis'], ['P&L', 'profit and loss'], ['GAAP'], ['Salesforce', 'sfdc'], ['Project management'], ['Data analysis'], ['Customer service'], ['Stakeholder management'], ['Accounts payable'], ['Accounts receivable'], ['Supply chain'], ['Go', 'golang'], ['R']];
    var CASED = { Go: /(^|[^A-Za-z0-9])(Go|[Gg]olang)(?=$|[^A-Za-z0-9])(?!\s+(to|the|above|beyond|live)\b)/g, R: /(^|[^A-Za-z0-9&.'-])R(?=$|[^A-Za-z0-9&.'-])/g };

    function norm(t) { return ' ' + t.toLowerCase().replace(/[’‘]/g, "'").replace(/'s\b/g, '').replace(/[^a-z0-9+#.&\/%-]+/g, ' ').replace(/[.\/-]+(?=\s|$)/g, '').replace(/(^|\s)[\/-]+/g, ' ').replace(/\s+/g, ' ') + ' '; }
    function stem(w) { return w.length > 4 && /[^s]s$/.test(w) && !/(us|is)$/.test(w) ? w.replace(/ies$/, 'y').replace(/s$/, '') : w; }
    function words(t) { return norm(t).trim().split(/[\s\/]+/).filter(Boolean).map(stem); }
    function count(text, phrase) { var n = 0, i = -1, p = ' ' + phrase + ' '; while ((i = text.indexOf(p, i + 1)) > -1) n++; return n; }

    function keywords(job, limit) {
        var flat = norm(job), slashless = flat.replace(/\//g, ' '), used = new Set(), out = [];
        ALIASES.forEach(function (names) {
            var n = CASED[names[0]] ? (job.match(CASED[names[0]]) || []).length
                : names.reduce(function (a, x) { x = norm(x).trim(); return a + Math.max(count(flat, x), count(slashless, x)); }, 0);
            if (n) { out.push({ name: names[0], names: names, n: n, known: true }); names.forEach(function (x) { words(x).forEach(function (w) { used.add(w); }); }); }
        });
        var ws = words(job), single = {}, pair = {}, ok = function (w) { return w.length > 2 && !STOP.has(w) && !STOP.has(w + 's') && !/^[\d.%+-]+$/.test(w); };
        ws.forEach(function (w, i) {
            if (!ok(w)) return;
            single[w] = (single[w] || 0) + 1;
            var next = ws[i + 1]; if (next && ok(next) && next !== w) pair[w + ' ' + next] = (pair[w + ' ' + next] || 0) + 1;
        });
        Object.keys(pair).forEach(function (p) {
            var a = p.split(' ');
            if (pair[p] > 1 && !a.some(function (w) { return used.has(w); })) { out.push({ name: p, names: [p], n: pair[p] }); a.forEach(function (w) { single[w] -= pair[p]; }); }
        });
        Object.keys(single).forEach(function (w) { if (!used.has(w) && single[w] > 1) out.push({ name: w, names: [w], n: single[w] }); });
        return out.sort(function (a, b) { return (b.known ? 1 : 0) - (a.known ? 1 : 0) || b.n - a.n || (a.name < b.name ? -1 : 1); }).slice(0, limit || 30);
    }
    function check(resume, job) {
        var flat = norm(resume), slashless = flat.replace(/\//g, ' '), stems = ' ' + words(resume).join(' ') + ' ';
        var list = keywords(job).map(function (k) {
            k.found = CASED[k.name] ? new RegExp(CASED[k.name].source).test(resume) : k.names.some(function (x) { var y = norm(x).trim(); return count(flat, y) || count(slashless, y) || count(stems, words(x).join(' ')); });
            return k;
        });
        return { found: list.filter(function (k) { return k.found; }), missing: list.filter(function (k) { return !k.found; }), total: list.length };
    }
    if (typeof module !== 'undefined') { module.exports = { keywords: keywords, check: check }; return; }

    var form = document.getElementById('resume-form'), out = document.getElementById('resume-result');
    if (!form) return;
    function add(tag, text, parent) { var e = document.createElement(tag); if (text) e.textContent = text; (parent || out).appendChild(e); return e; }
    function list(title, items) {
        if (!items.length) return;
        add('h3', title + ' (' + items.length + ')'); var ul = add('ul');
        items.forEach(function (k) { add('li', k.name + (k.n > 1 ? ' – in the job ad ' + k.n + ' times' : ''), ul); });
    }
    form.addEventListener('submit', function (e) {
        e.preventDefault(); out.textContent = '';
        var resume = form.elements.resume.value, job = form.elements.job.value;
        if (resume.trim().length < 100 || job.trim().length < 100) { add('p', 'Paste the full text of both. Each needs at least 100 characters.'); return; }
        var r = check(resume, job);
        if (!r.total) { add('p', 'No repeated terms or known skills turned up in that job description. Paste the whole posting, including the requirements.'); return; }
        add('strong', 'Your resume mentions ' + r.found.length + ' of ' + r.total + ' key terms from this job.', add('p'));
        list('Missing from your resume', r.missing); list('Already there', r.found);
        add('p', 'Add a missing term only if it is true of you, and use it where you describe the work.');
    });
})(this);
