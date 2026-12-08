'use strict';
// The Weather tab's fun part: the barbecue outlook (bbq.py, /api/bbq) and weather badges
// (badges.py, /api/badges). weather.js calls window.weatherFunInto(el) when it draws the tab.
// Uses api, esc and toast from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const st = {bbq: null, badges: null, day: null, all: false};
  const dayName = (iso, i) => i === 0 ? 'Tonight' : i === 1 ? 'Tomorrow' : new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {weekday: 'short'});
  const dateNum = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short'});
  const longDay = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {weekday: 'long', day: 'numeric', month: 'long'});
  const shortDate = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  const heat = (s) => s >= 9 ? '#ff5f2e' : s >= 7 ? '#ff922b' : s >= 5 ? '#f2b705' : s >= 3 ? '#4dabf7' : '#5c7cfa';
  const sky = (w) => /thunder/i.test(w) ? '⛈️' : /snow|sleet/i.test(w) ? '🌨️' : /rain|shower|drizzle/i.test(w) ? '🌧️' : /fog|mist/i.test(w) ? '🌫️'
    : /overcast|cloudy/i.test(w) && !/partly/i.test(w) ? '☁️' : /partly|mostly/i.test(w) ? '⛅' : /clear|sunny/i.test(w) ? '☀️' : '🌤️';
  const pad = (n) => String(n).padStart(2, '0');

  function bbqBody(B) {
    const days = B.days || [];
    if (!days.length) {
      const e = B.errors || {};
      return `<p class="muted">${esc(e.area || e.om || e.mo || (B.settings && !B.settings.enabled ? 'Switched off.' : 'Getting the forecast…'))}</p>`;
    }
    if (!st.day || !days.some(d => d.day === st.day)) st.day = B.best || days[0].day;
    const sel = days.find(d => d.day === st.day) || days[0], best = days.find(d => d.day === B.best);
    return `${best ? `<p class="wf-best">Best evening: <b>${esc(longDay(best.day))}</b>, ${best.score}/10${best.best ? ' around ' + esc(best.best) : ''}.</p>` : ''}
      <div class="wf-days">${days.map((d, i) => `<button class="wf-day${d.day === sel.day ? ' on' : ''}" data-d="${esc(d.day)}" style="--h:${heat(d.score)}"
          aria-label="${esc(dayName(d.day, i))}: ${d.score} out of 10">${d.day === B.best ? '<span class="crown" aria-hidden="true">👑</span>' : ''}
          <span class="dn">${esc(dayName(d.day, i))}</span><span class="dd">${esc(dateNum(d.day))}</span>
          <span class="bar"><i style="height:${Math.max(6, d.score * 10)}%"></i></span><b>${d.score}</b>
          <span class="wx" aria-hidden="true">${sky(d.words)}</span><span class="small">${d.temp != null ? Math.round(d.temp) + '°' : '–'}${d.rain != null ? ` · ${d.rain}%` : ''}</span></button>`).join('')}</div>
      <div class="wf-detail" style="--h:${heat(sel.score)}"><div class="big"><b>${sel.score}</b>/10</div><div>
        <b>${esc(longDay(sel.day))}: ${esc(sel.word)}</b>
        <p class="muted small">${sel.best ? `Best around ${esc(sel.best)}` : ''}${sel.temp != null ? ` · ${Math.round(sel.low)}–${Math.round(sel.temp)}°C` : ''}${sel.feels != null ? `, feels like ${Math.round(sel.feels)}°C` : ''}${sel.sunset ? ` · sunset ${esc(sel.sunset)}` : ''}${sel.words ? ` · ${esc(sel.words)}` : ''}${sel.src ? ` · ${esc(sel.src)}` : ''}</p>
        <div class="wf-why">${(sel.why || []).map(w => `<span class="${w.sign === '+' ? 'good' : w.sign === '−' ? 'bad' : ''}">${w.sign === '+' ? '✓' : w.sign === '−' ? '✗' : '·'} ${esc(w.text)}</span>`).join('')}</div>
      </div></div>`;
  }

  function bbqCard() {
    const card = h(`<div class="card wide wf-bbq"><h2>Barbecue outlook</h2>
      <p class="muted">Each evening for the next 10 days, scored out of 10 for eating outside: warmth, rain, wind, cloud and how long it stays light.</p>
      <div class="wf-body"></div><p class="hint wf-src"></p>
      <details><summary class="muted">Barbecue settings</summary>
        <div class="st-row">
          <label class="check"><input type="checkbox" class="bb-on"> Work out the barbecue outlook</label>
          <label class="check">Evening from <select class="bb-from">${[15, 16, 17, 18, 19].map(v => `<option value="${v}">${pad(v)}:00</option>`).join('')}</select></label>
          <label class="check">to <select class="bb-to">${[20, 21, 22, 23, 24].map(v => `<option value="${v}">${pad(v % 24)}:00</option>`).join('')}</select></label>
        </div>
        <div class="st-row">
          <label class="check"><input type="checkbox" class="bb-om"> Use Open-Meteo too (free, no account)</label>
          <label class="check"><input type="checkbox" class="bb-web"> Show on the weather website</label>
          <button class="link bb-now">Check the forecast now</button>
        </div>
        <p class="hint">The Met Office forecast (your key in Settings › Your area) covers about 7 days. Open-Meteo fills in the rest of the 10, or all of them
          without a Met Office key; it's only told your home to about 1 km. Untick it to use the Met Office alone.</p>
      </details></div>`);
    const body = q('.wf-body', card), src = q('.wf-src', card);
    const f = {on: q('.bb-on', card), from: q('.bb-from', card), to: q('.bb-to', card), om: q('.bb-om', card), web: q('.bb-web', card)};
    function show(B) {
      st.bbq = B;
      const s = B.settings || {};
      f.on.checked = s.enabled; f.from.value = s.from; f.to.value = s.to; f.om.checked = s.open_meteo; f.web.checked = s.website;
      body.innerHTML = bbqBody(B);
      const parts = [];
      if (B.source) parts.push(`Forecast from ${esc(B.source)}${B.at ? `, checked ${esc(B.at.slice(11, 16))}` : ''}.`);
      if (!B.metoffice && B.located) parts.push('No Met Office key, so Open-Meteo gives all ten days.');
      const e = B.errors || {};
      if (e.mo) parts.push(`⚠ Met Office: ${esc(e.mo)}.`);
      if (e.om) parts.push(`⚠ Open-Meteo: ${esc(e.om)}.`);
      src.innerHTML = parts.join(' ');
    }
    body.addEventListener('click', (e) => {
      const b = e.target.closest('.wf-day'); if (!b || !st.bbq) return;
      st.day = b.dataset.d; body.innerHTML = bbqBody(st.bbq);
    });
    const save = async () => {
      try {
        show(await api('/api/bbq/settings', {method: 'PUT', body: JSON.stringify({enabled: f.on.checked, from: Number(f.from.value),
          to: Number(f.to.value), open_meteo: f.om.checked, website: f.web.checked})}));
        toast('Saved');
      } catch (e) { toast(e.message); }
    };
    Object.values(f).forEach(x => x.addEventListener('change', save));
    q('.bb-now', card).addEventListener('click', async () => {
      body.innerHTML = '<p class="muted">Checking the forecast…</p>';
      try { show(await api('/api/bbq/refresh', {method: 'POST', body: '{}'})); } catch (e) { toast(e.message); }
    });
    if (st.bbq) show(st.bbq);
    api('/api/bbq').then(show).catch(e => { body.textContent = e.message; });
    return card;
  }

  const tone = (b) => /frost|ice|snow|coldest|record-low/.test(b.id) ? 'cold' : /warm|first2|first3|heat|tropical|sunniest|record-high/.test(b.id) ? 'warm'
    : /wet|soggy/.test(b.id) ? 'wet' : /dry/.test(b.id) ? 'dry' : 'gold';
  const badge = (b) => `<div class="wf-badge ${tone(b)}${b.new ? ' new' : ''}"><span class="medal" aria-hidden="true">${b.icon}</span>
    <div><b>${esc(b.title)}</b>${b.new ? '<em>New</em>' : ''}<p>${esc(b.text)}</p><span class="small muted">${esc(shortDate(b.day))}</span></div></div>`;

  function badgesBody(G) {
    if (!G.earned.length && !G.next.length) return '<p class="muted">No badges yet: they come as the weather log builds up.</p>';
    const shown = st.all ? G.earned : G.earned.slice(0, 12);
    let html = '';
    if (st.all) {
      for (const g of G.groups) {
        const list = G.earned.filter(b => b.group === g);
        html += `<h3 class="wf-gh">${esc(/^\d{4}$/.test(g) ? g : g)}</h3><div class="wf-badges">${list.map(badge).join('')}</div>`;
      }
    } else html = `<div class="wf-badges">${shown.map(badge).join('')}</div>`;
    if (G.earned.length > 12) html += `<button class="link wf-all">${st.all ? 'Show the latest only' : `Show all ${G.earned.length}, by year`}</button>`;
    if (G.next.length) html += `<h3 class="wf-gh">Still to come</h3><div class="wf-badges">${G.next.map(n => `<div class="wf-badge next">
      <span class="medal" aria-hidden="true">${n.icon}</span><div><b>${esc(n.title)}</b><p>${esc(n.text)}</p>
      <span class="wf-prog"><i style="width:${Math.round((n.progress || 0) * 100)}%"></i></span></div></div>`).join('')}</div>`;
    return html;
  }

  function badgesCard() {
    const card = h(`<div class="card wide wf-bdg"><h2>Weather badges</h2>
      <p class="muted wf-bsub">Milestones from the garden's own log: first frost, warmest day of the year, heatwaves, first snow and more. Also on the weather website.</p>
      <div class="wf-body"></div></div>`);
    const body = q('.wf-body', card), sub = q('.wf-bsub', card);
    function show(G) {
      st.badges = G;
      body.innerHTML = badgesBody(G);
      if (G.count) sub.textContent = `${G.count} earned${G.new ? `, ${G.new} new this week` : ''}. Milestones from the garden's own log, also shown on the weather website.`;
    }
    body.addEventListener('click', (e) => { if (e.target.closest('.wf-all')) { st.all = !st.all; show(st.badges); } });
    if (st.badges) show(st.badges);
    api('/api/badges').then(show).catch(e => { body.textContent = e.message; });
    return card;
  }

  window.weatherFunInto = (el) => { el.append(bbqCard(), badgesCard()); };
})();
