// ---------- the big link at the top to the Beer Fridge page (publicfridge.py) ----------
// Its own file, like pint.js: it fills in the link each time the page draws, and hides it when there's no fridge.
(function () {
  'use strict';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const el = document.getElementById('fridge-link');
  const GLASS = `<svg viewBox="0 0 48 60" aria-hidden="true"><defs><linearGradient id="flb" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#ffd257"/><stop offset="1" stop-color="#d9821a"/></linearGradient></defs>
    <path d="M34 20h5a6 6 0 0 1 6 6v12a6 6 0 0 1-6 6h-6" fill="none" stroke="#fff" stroke-opacity=".75" stroke-width="3.5"/>
    <path d="M6 14h29l-2 40a4 4 0 0 1-4 4H12a4 4 0 0 1-4-4z" fill="url(#flb)"/>
    <circle class="fl-b" cx="15" cy="50" r="1.8"/><circle class="fl-b" cx="22" cy="52" r="1.3"/><circle class="fl-b" cx="27" cy="49" r="1.6"/>
    <path d="M4 16a6 6 0 0 1 5-9 8 8 0 0 1 13-3 7 7 0 0 1 11 4 5 5 0 0 1 3 9c-2 3-5 1-6 3-1 3-5 3-6 0-3 2-6 2-8 0-2 2-9 2-12-4z" fill="#fff8e8"/></svg>`;

  function draw(d) {
    const F = d && d.beer_fridge;
    if (!el) return;
    el.hidden = !F;
    if (!F) return;
    const html = `<span class="fl-glass">${GLASS}</span>
      <span class="fl-words"><b>Beer Fridge</b><strong>The Most Sophisticated Fridge in Lancashire</strong>${F.ask ? `<small>Ask ${esc(F.bartender)}, the rudest bartender in Lancashire</small>` : ''}</span>
      ${F.temperature == null ? '' : `<span class="fl-now"><b>${F.temperature.toFixed(1)}°C</b>${F.score == null ? '' : `<small>${esc(F.words)}, ${F.score}/100</small>`}</span>`}
      <span class="fl-go" aria-hidden="true">Open the fridge</span>`;
    if (el.dataset.h !== html) { el.dataset.h = html; el.innerHTML = html; }
  }

  const fx = window.asdFx = window.asdFx || {};
  const after = fx.after;
  fx.after = function (d) {
    try { draw(d); } catch (e) { console.error(e); }
    return after ? after.call(this, d) : undefined;
  };
})();
