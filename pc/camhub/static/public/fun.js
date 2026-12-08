// The fun part of the weather website: the barbecue outlook (bbq.py) and weather badges (badges.py).
// Kept apart from site.js: it adds its two cards just before site.js's finishing touches run
// (window.asdFx.after), so the reveal, the chapters and the dock pick them up like any other card.
(function () {
  'use strict';
  const app = document.getElementById('app');
  if (!app || !window.asdFx) return;
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const st = {day: null, all: false};
  const dayName = (iso, i) => i === 0 ? 'Tonight' : i === 1 ? 'Tomorrow' : new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {weekday: 'short'});
  const dateNum = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short'});
  const longDay = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {weekday: 'long', day: 'numeric', month: 'long'});
  const shortDate = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  const heat = (s) => s >= 9 ? '#ff5f2e' : s >= 7 ? '#ff922b' : s >= 5 ? '#fcc419' : s >= 3 ? '#74c0fc' : '#5c7cfa';
  const sky = (w) => /thunder/i.test(w) ? '⛈️' : /snow|sleet/i.test(w) ? '🌨️' : /rain|shower|drizzle/i.test(w) ? '🌧️' : /fog|mist/i.test(w) ? '🌫️'
    : /overcast|cloudy/i.test(w) && !/partly/i.test(w) ? '☁️' : /partly|mostly/i.test(w) ? '⛅' : /clear|sunny/i.test(w) ? '☀️' : '🌤️';
  const sign = (s) => s === '+' ? 'good' : s === '−' ? 'bad' : 'meh';

  // ---------- barbecue outlook ----------
  function grill(score) {
    // A flame that grows with the score.
    const f = Math.max(0.08, score / 10), h = 64 * f, y = 70 - h;
    return `<svg class="bbq-flame" viewBox="0 0 40 74" aria-hidden="true">
      <rect x="6" y="4" width="28" height="66" rx="14" fill="rgba(127,150,210,.10)"/>
      <path d="M20 ${y.toFixed(1)} C ${(31).toFixed(1)} ${(y + h * .35).toFixed(1)}, 33 ${(y + h * .7).toFixed(1)}, 20 70 C 7 ${(y + h * .7).toFixed(1)}, 9 ${(y + h * .35).toFixed(1)}, 20 ${y.toFixed(1)} Z" fill="${heat(score)}" class="fl"/>
      <path d="M20 ${(y + h * .45).toFixed(1)} C 26 ${(y + h * .62).toFixed(1)}, 26 ${(y + h * .85).toFixed(1)}, 20 70 C 14 ${(y + h * .85).toFixed(1)}, 14 ${(y + h * .62).toFixed(1)}, 20 ${(y + h * .45).toFixed(1)} Z" fill="#ffe8a3" opacity=".85" class="fl2"/>
    </svg>`;
  }
  function bbqCard(B) {
    if (!B || !B.days || !B.days.length) return '';
    const days = B.days;
    if (!st.day || !days.some(d => d.day === st.day)) st.day = B.best || days[0].day;
    const sel = days.find(d => d.day === st.day) || days[0];
    const best = days.find(d => d.day === B.best);
    const pad = (n) => String(n).padStart(2, '0');
    return `<section class="card span12 bbq" id="bbq"><header><h2>🔥 Barbecue outlook</h2>
        <p>Each evening for the next ${days.length} days, ${pad(B.from)}:00–${pad(B.to)}:00${B.source ? ' · forecast from ' + esc(B.source) : ''}</p></header>
      ${best ? `<p class="bbq-best">Best evening to eat outside: <b>${esc(longDay(best.day))}</b>, ${best.score}/10${best.best ? ' around ' + esc(best.best) : ''}.</p>` : ''}
      <div class="bbq-days" role="list">${days.map((d, i) => `<button role="listitem" class="bbq-day${d.day === sel.day ? ' sel' : ''}${d.day === B.best ? ' best-ev' : ''}" data-d="${esc(d.day)}"
          aria-label="${esc(dayName(d.day, i))} ${esc(dateNum(d.day))}: ${d.score} out of 10, ${esc(d.word)}" style="--h:${heat(d.score)}">
          ${d.day === B.best ? '<span class="crown" aria-hidden="true">👑</span>' : ''}
          <span class="dn">${esc(dayName(d.day, i))}</span><span class="dd">${esc(dateNum(d.day))}</span>
          ${grill(d.score)}<b class="sc">${d.score}</b>
          <span class="wx" aria-hidden="true">${sky(d.words)}</span>
          <span class="tt">${d.temp != null ? Math.round(d.temp) + '°' : '–'}</span>
          <span class="rn">${d.rain != null ? '💧' + d.rain + '%' : ''}</span></button>`).join('')}</div>
      <div class="bbq-detail" style="--h:${heat(sel.score)}">
        <div class="bbq-big"><b>${sel.score}</b><span>/10</span></div>
        <div><h3>${esc(longDay(sel.day))}: ${esc(sel.word)}</h3>
          <p class="muted">${sel.best ? `Best around ${esc(sel.best)}` : ''}${sel.temp != null ? ` · ${Math.round(sel.low)}–${Math.round(sel.temp)}°C` : ''}${sel.feels != null ? `, feels like ${Math.round(sel.feels)}°C` : ''}${sel.sunset ? ` · sunset ${esc(sel.sunset)}` : ''}${sel.words ? ` · ${esc(sel.words)}` : ''}</p>
          <div class="bbq-why">${(sel.why || []).map(w => `<span class="why ${sign(w.sign)}">${w.sign === '+' ? '✓' : w.sign === '−' ? '✗' : '·'} ${esc(w.text)}</span>`).join('')}</div>
          ${sel.hours && sel.hours.length > 1 ? `<div class="bbq-hours">${sel.hours.map(h => `<span title="${esc(h.at)}: ${h.score}/10${h.temp != null ? ', ' + h.temp + '°C' : ''}${h.rain != null ? ', ' + h.rain + '% rain' : ''}"><b>${Math.round(h.score)}</b><i style="height:${Math.max(8, h.score * 10)}%;background:${heat(h.score)}"></i><em>${esc(h.at)}</em></span>`).join('')}</div>` : ''}
        </div></div>
    </section>`;
  }

  // ---------- badges ----------
  const tone = (b) => /frost|ice|snow|coldest|record-low/.test(b.id) ? 'cold' : /warm|first2|first3|heat|tropical|sunniest|record-high/.test(b.id) ? 'warm'
    : /wet|soggy/.test(b.id) ? 'wet' : /dry/.test(b.id) ? 'dry' : 'gold';
  function ring(p) {
    const r = 21, c = 2 * Math.PI * r;
    return `<svg viewBox="0 0 50 50" class="bdg-ring" aria-hidden="true"><circle cx="25" cy="25" r="${r}" fill="none" stroke="rgba(127,150,210,.18)" stroke-width="4"/>
      <circle cx="25" cy="25" r="${r}" fill="none" stroke="var(--accent)" stroke-width="4" stroke-linecap="round" stroke-dasharray="${(c * p).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 25 25)"/></svg>`;
  }
  function badgeCard(G) {
    if (!G || (!G.earned.length && !G.next.length)) return '';
    const show = st.all ? G.earned : G.earned.slice(0, 10);
    return `<section class="card span12 badges" id="badges"><header><h2>🏅 Weather badges</h2>
        <p>${G.count} earned${G.new ? ` · <b class="new-n">${G.new} new this week</b>` : ''} · milestones from the garden's own log</p></header>
      ${G.earned.length ? `<div class="bdg-grid">${show.map(b => `<div class="bdg ${tone(b)}${b.new ? ' new' : ''}">
          <div class="medal" aria-hidden="true"><span>${b.icon}</span></div>
          <div><b>${esc(b.title)}</b>${b.new ? '<em class="tag">New</em>' : ''}<p>${esc(b.text)}</p><small>${esc(shortDate(b.day))}</small></div></div>`).join('')}</div>
        ${G.earned.length > 10 ? `<button class="bdg-more">${st.all ? 'Show fewer' : `Show all ${G.earned.length}`}</button>` : ''}`
        : '<p class="muted">No badges yet: the first ones come as the log builds up.</p>'}
      ${G.next.length ? `<h3 class="bdg-h">Still to come</h3><div class="bdg-next">${G.next.map(n => `<div class="nx">${ring(n.progress || 0)}<span class="ic" aria-hidden="true">${n.icon}</span>
          <div><b>${esc(n.title)}</b><p>${esc(n.text)}</p></div></div>`).join('')}</div>` : ''}
    </section>`;
  }

  function place(d) {
    app.querySelectorAll('#bbq, #badges').forEach(e => e.remove());
    const html = bbqCard(d.bbq) + badgeCard(d.badges);
    if (!html) return;
    const anchor = app.querySelector('.pub') || app.querySelector('#core');
    if (anchor) anchor.insertAdjacentHTML('afterend', html); else app.insertAdjacentHTML('beforeend', html);
    place.wire(d);
    const g = app.querySelector('#badges');
    if (g) {
      const m = g.querySelector('.bdg-more');
      if (m) m.addEventListener('click', () => { st.all = !st.all; const y = scrollY; place(d); app.querySelectorAll('#bbq, #badges').forEach(e => e.classList.add('in')); scrollTo(0, y); });
    }
  }
  place.wire = (d) => {
    const b = app.querySelector('#bbq');
    if (b) b.addEventListener('click', (e) => {
      const btn = e.target.closest('.bbq-day'); if (!btn) return;
      st.day = btn.dataset.d;
      const fresh = document.createElement('div'); fresh.innerHTML = bbqCard(d.bbq);
      const nb = fresh.firstElementChild; nb.classList.add('in');
      b.replaceWith(nb); place.wire(d);
    });
  };

  const after = window.asdFx.after;
  window.asdFx.after = function (d) {
    try { place(d); } catch (e) { console.error(e); }
    return after.call(this, d);
  };
})();
