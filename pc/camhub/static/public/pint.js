// ---------- Pint of the day: a beer from the fridge, picked for today's weather (pint.py) ----------
// Its own file so the rest of the page can change without it: it adds a card after the beer garden
// forecast each time the page draws, just before the page's finishing touches run.
(function () {
  'use strict';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  // Beer colours by style, pale to dark.
  const COL = {lager: '#f7d44c', pilsner: '#f3cf3a', alcohol_free: '#f2d36a', cider: '#e8c25a', wheat: '#f0bf45', golden: '#eeb336',
    sour: '#e9a1a0', pale: '#e39a2b', ipa: '#d98a1e', amber: '#b85a18', bitter: '#a8541a', strong: '#7a3510', porter: '#3b1d0d', stout: '#1f0f07', other: '#d9952b'};

  function glass(style) {
    const c = COL[style] || COL.other, dark = /stout|porter|strong/.test(style);
    const shape = 'M24 10 L96 10 L88 128 Q87 136 79 136 L41 136 Q33 136 32 128 Z';
    let bubbles = '';
    if (!dark) for (let i = 0; i < 9; i++) bubbles += `<circle class="pd-bub" cx="${40 + (i * 23) % 42}" cy="${128 - (i * 11) % 30}" r="${1 + (i % 3) * .5}" style="animation-delay:${(i * .41).toFixed(2)}s"/>`;
    return `<svg class="pd-glass" viewBox="0 0 120 146" aria-hidden="true">
      <defs><clipPath id="pdc"><path d="${shape}"/></clipPath>
        <linearGradient id="pdb" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${c}"/><stop offset="1" stop-color="${c}" stop-opacity=".78"/></linearGradient></defs>
      <g clip-path="url(#pdc)"><rect x="0" y="30" width="120" height="120" fill="url(#pdb)"/>
        <path d="M10 32 q10 -14 22 -4 q10 -12 22 -2 q12 -12 24 -2 q10 -12 22 -2 q8 -6 20 0 V38 H10Z" fill="${dark ? '#f1e2c4' : '#fffaf0'}"/>${bubbles}</g>
      <path d="${shape}" fill="none" stroke="rgba(255,255,255,.6)" stroke-width="2.5"/>
      <path d="M33 24 L41 122" stroke="rgba(255,255,255,.22)" stroke-width="4" stroke-linecap="round"/></svg>`;
  }

  function card(P) {
    const head = `<header><h2>🍺 Pint of the day</h2><p>Picked from what's in the fridge, for today's weather</p></header>`;
    if (P.empty) {
      return `<section class="card span12 pintday">${head}<div class="pd-grid"><div class="pd-hero">${glass(P.style)}
        <div><div class="pd-name">Time for a shop</div><div class="pd-style">${esc(P.style_name)} would suit today</div>
        <p class="pd-why">${esc(P.why)}</p></div></div></div></section>`;
    }
    const stock = P.stock || [];
    return `<section class="card span12 pintday">${head}<div class="pd-grid${stock.length ? '' : ' two'}">
      <div class="pd-hero">${glass(P.style)}<div>
        <div class="pd-name">${esc(P.name)}</div>
        <div class="pd-style">${esc(P.style_name)}${P.abv ? ` · ${esc(P.abv)}%` : ''}</div>
        <p class="pd-why">${esc(P.why)}</p></div></div>
      <div class="pd-facts">
        ${P.serve ? `<div class="pd-fact ${P.serve_state === 'right' ? 'good' : P.serve_state ? 'warn' : ''}"><span aria-hidden="true">🌡️</span><div><b>Serve</b><span>${esc(P.serve)}</span></div></div>` : ''}
        ${P.glass ? `<div class="pd-fact"><span aria-hidden="true">🍺</span><div><b>Glass</b><span>Pour it into ${esc(P.glass)}.</span></div></div>` : ''}
        ${P.food ? `<div class="pd-fact"><span aria-hidden="true">🍽️</span><div><b>Goes with</b><span>${esc(P.food[0].toUpperCase() + P.food.slice(1))}.</span></div></div>` : ''}
        ${P.others && P.others.length ? `<div class="pd-fact"><span aria-hidden="true">🔁</span><div><b>Or try</b><span>${P.others.map(esc).join(', ')}</span></div></div>` : ''}
      </div>
      ${stock.length ? `<div class="pd-stock"><h3>In the fridge</h3><ul>${stock.map(b => `<li><span>${esc(b.name)}</span><span class="muted">${esc(b.style)}</span><b>${b.count}</b></li>`).join('')}</ul></div>` : ''}
    </div></section>`;
  }

  function insert(d) {
    const app = document.getElementById('app');
    if (!app) return;
    const old = app.querySelector('.pintday');
    if (old) old.remove();
    if (!d || !d.pint) return;
    const html = card(d.pint);
    const after = app.querySelector('.pub') || app.querySelector('.hero');
    if (after) after.insertAdjacentHTML('afterend', html);
    else app.insertAdjacentHTML('beforeend', html);
  }

  function hook() {
    const fx = window.asdFx;
    if (!fx || fx.__pint) return false;
    const orig = fx.after;
    fx.after = function (d) { try { insert(d); } catch (e) { /* the rest of the page still draws */ } return orig ? orig.call(this, d) : undefined; };
    fx.__pint = true;
    return true;
  }
  if (!hook()) {
    window.asdFx = {after: insert, __pint: true};
  }
})();
