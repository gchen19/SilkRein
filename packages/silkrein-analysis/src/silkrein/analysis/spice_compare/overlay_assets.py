"""#596 — the style and the script of the overlay page, which loads nothing."""

STYLE = """
:root{color-scheme:light dark}
body{--bg:#fff;--ink:#191919;--ink2:#6b6b6b;--line:#dcdcdc;--s1:#257de0;--s2:#f47230;--s3:#00b894;
--s4:#f2a600;--s5:#ee7fac;--s6:#008a17;--s7:#6a4ce2;--s8:#ec4647;background:var(--bg);
color:var(--ink);font:14px/1.45 system-ui,sans-serif;margin:0 auto;padding:20px;max-width:1240px}
@media (prefers-color-scheme:dark){body{--bg:#191919;--ink:#efefef;--ink2:#9c9c9c;--line:#3a3a3a;
--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--s5:#e24d8b;--s6:#0aac23;--s7:#9887ef;
--s8:#eb6263}}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 2px}p{margin:4px 0 10px}
h2.gap{margin-top:22px}
.sub,.note{color:var(--ink2)}
.key{display:flex;flex-wrap:wrap;gap:6px 18px;margin:12px 0;padding:0;list-style:none}
.key i{display:inline-block;width:18px;height:3px;border-radius:2px;margin-right:7px;
vertical-align:middle}
.panels{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr));gap:22px}
figure{margin:0;position:relative}
svg{display:block;width:100%;height:auto}
svg text{fill:var(--ink2);font:12px system-ui,sans-serif}
svg:focus-visible{outline:2px solid var(--s1)}
.grid{stroke:var(--line);stroke-width:1}
.curve{fill:none;stroke-width:2;stroke-linejoin:round}
.c1{stroke:var(--s1)}.c2{stroke:var(--s2)}.c3{stroke:var(--s3)}.c4{stroke:var(--s4)}
.c5{stroke:var(--s5)}.c6{stroke:var(--s6)}.c7{stroke:var(--s7)}.c8{stroke:var(--s8)}
.b1{background:var(--s1)}.b2{background:var(--s2)}.b3{background:var(--s3)}.b4{background:var(--s4)}
.b5{background:var(--s5)}.b6{background:var(--s6)}.b7{background:var(--s7)}.b8{background:var(--s8)}
.hair{stroke:var(--ink2);stroke-width:1;visibility:hidden}
.tip{position:absolute;top:30px;pointer-events:none;background:var(--bg);color:var(--ink);
border:1px solid var(--line);border-radius:6px;padding:6px 9px;font-size:12px;display:none;
white-space:nowrap}
.tip i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px}
.scroll{overflow-x:auto;margin:22px 0 8px}
table{border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 14px 6px 0;border-bottom:1px solid var(--line);vertical-align:top}
td small{display:block;color:var(--ink2);max-width:230px}
"""

SCRIPT = """
for (const fig of document.querySelectorAll('figure')) {
  const svg = fig.querySelector('svg'), hair = fig.querySelector('.hair');
  const tip = fig.querySelector('.tip');
  const d = JSON.parse(fig.querySelector('script').textContent);
  let at = null;
  const show = (x) => {
    at = Math.min(Math.max(x, d.x0), d.x1);
    const px = d.left + (at - d.x0) / (d.x1 - d.x0) * d.width;
    hair.setAttribute('x1', px); hair.setAttribute('x2', px);
    hair.style.visibility = 'visible';
    tip.replaceChildren();
    const head = document.createElement('div');
    head.textContent = at.toFixed(d.digits) + ' ' + d.unit;
    tip.append(head);
    for (const s of d.series) {
      let lo = 0, hi = s.x.length - 1;
      if (at < s.x[0] || at > s.x[hi]) continue;
      while (hi - lo > 1) { const m = (lo + hi) >> 1; if (s.x[m] <= at) lo = m; else hi = m; }
      const f = s.x[hi] === s.x[lo] ? 0 : (at - s.x[lo]) / (s.x[hi] - s.x[lo]);
      const row = document.createElement('div'), chip = document.createElement('i');
      chip.className = 'b' + s.slot;
      row.append(chip, (s.y[lo] + f * (s.y[hi] - s.y[lo])).toFixed(4) + ' V  ' + s.name);
      tip.append(row);
    }
    tip.style.display = 'block';
    const w = fig.clientWidth, left = px / d.full * w;
    tip.style.left = Math.max(0, left + 14 + tip.offsetWidth > w ? left - 14 - tip.offsetWidth
                                                               : left + 14) + 'px';
  };
  const hide = () => { hair.style.visibility = 'hidden'; tip.style.display = 'none'; at = null; };
  svg.addEventListener('pointermove', (e) => {
    const r = svg.getBoundingClientRect();
    const px = (e.clientX - r.left) / r.width * d.full;
    show(d.x0 + (px - d.left) / d.width * (d.x1 - d.x0));
  });
  svg.addEventListener('pointerleave', hide);
  svg.addEventListener('blur', hide);
  svg.addEventListener('keydown', (e) => {
    const by = {ArrowLeft: -1, ArrowRight: 1}[e.key];
    if (!by) return;
    e.preventDefault();
    show((at === null ? d.x0 : at) + by * (d.x1 - d.x0) / 50);
  });
}
"""
