/* Fortune 500 Job Board job widget. Usage:
 *   <div data-f5-jobs="role:software-engineer"></div>   (or company:<key>, location:<slug>)
 *   <script src="https://<site>/static/widget.js" async></script>
 * Reads /data/v1/jobs/<kind>/<slug>.json from the same site as this script (CORS enabled).
 */
(function () {
    if (window.F5Jobs) return;
    var me = document.currentScript || document.querySelector('script[src*="/static/widget.js"]');
    var base = me ? me.src.replace(/\/static\/widget\.js.*$/, '') : '';
    var css = '.f5j{font:14px/1.45 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:inherit;border:1px solid rgba(127,127,127,.3);border-radius:10px;padding:12px 14px;max-width:640px}' +
        '.f5j h3{font-size:15px;margin:0 0 8px}.f5j ul{list-style:none;margin:0;padding:0}.f5j li{padding:7px 0;border-top:1px solid rgba(127,127,127,.18)}' +
        '.f5j li a{font-weight:600;text-decoration:none;color:inherit}.f5j li a:hover{text-decoration:underline}.f5j .m{font-size:12px;opacity:.75}' +
        '.f5j .f{font-size:12px;margin-top:8px;opacity:.85}.f5j .f a{color:inherit}';
    function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
    function render(el) {
        var spec = (el.getAttribute('data-f5-jobs') || '').split(':');
        if (!/^(company|role|location)$/.test(spec[0]) || !/^[a-z0-9-]+$/.test(spec[1] || '')) return;
        var target = (me && me.getAttribute('data-target')) || '_blank';
        fetch(base + '/data/v1/jobs/' + spec[0] + '/' + spec[1] + '.json').then(function (r) {
            if (!r.ok) throw new Error(r.status);
            return r.json();
        }).then(function (d) {
            var items = d.jobs.map(function (j) {
                var meta = [j.company, j.location, j.pay].filter(Boolean).map(esc).join(' · ');
                return '<li><a href="' + esc(j.url) + '" target="' + target + '" rel="noopener">' + esc(j.title) + '</a><div class="m">' + meta + '</div></li>';
            }).join('');
            el.innerHTML = '<div class="f5j"><h3>' + esc(d.title) + ' <span class="m">(' + d.total.toLocaleString('en-US') + ' open)</span></h3><ul>' + items +
                '</ul><div class="f"><a href="' + esc(d.url) + '" target="' + target + '" rel="noopener">See all ' + d.total.toLocaleString('en-US') +
                ' →</a> · Live jobs from <a href="' + esc(d.source_url) + '" target="' + target + '" rel="noopener">Fortune 500 Job Board</a></div></div>';
        }).catch(function () {
            el.innerHTML = '<a href="' + base + '/" target="' + target + '" rel="noopener">Browse live US jobs at top companies</a>';
        });
    }
    function init() {
        if (!document.getElementById('f5j-css')) {
            var s = document.createElement('style'); s.id = 'f5j-css'; s.textContent = css; document.head.appendChild(s);
        }
        var els = document.querySelectorAll('[data-f5-jobs]');
        for (var i = 0; i < els.length; i++) render(els[i]);
    }
    window.F5Jobs = {render: render, init: init};
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
