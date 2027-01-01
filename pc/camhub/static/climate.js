/* The Room Climate app: temperature and humidity around the house.
   Tabs: Rooms (now), Graphs (day, week, month, year), Insights (how each room has done) and Sensors
   (adding and naming them, alerts). Data from /api/climateapp (climateapp.py); adding and changing
   sensors uses the same addresses as the security app's Sensors tab (doors.py).
   "Example" shows made-up readings, for before there are any sensors. Charts: fridgecharts.js. */
(function () {
  'use strict';
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const esc = FC.esc;
  // In this order, neighbours stay distinct with any colour vision. A place keeps its colour.
  const COLOURS = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'];
  const SPARE = '#93aca5';
  const NAMES = ['Living room', 'Kitchen', 'Hall', 'Dining room', 'Main bedroom', 'Bedroom 2', 'Bedroom 3',
    'Bathroom', 'Landing', 'Office', 'Utility', 'Loft', 'Garage'];
  const FEEL = { cold: 'Cold', cool: 'Cool', comfortable: 'Comfortable', warm: 'Warm', hot: 'Hot', damp: 'Damp' };
  const HOUSE = { cold: 'The house is cold', cool: 'The house is a bit cool', comfortable: 'The house is comfortable',
    warm: 'The house is warm', hot: 'The house is hot', damp: 'The house is damp' };
  const PERIODS = [['day', 'Day', 24], ['week', 'Week', 168], ['month', 'Month', 720], ['year', 'Year', 8760]];
  const ICONS = {
    cold: '<path d="M12 2v20M4 7l16 10M20 7L4 17"/>',
    damp: '<path d="M12 3c4 5 6.5 8.4 6.5 11.5a6.5 6.5 0 0 1-13 0C5.5 11.4 8 8 12 3z"/>',
    window: '<rect x="4" y="3" width="16" height="18" rx="1.5"/><path d="M12 3v18M4 12h16"/>',
    battery: '<rect x="2" y="8" width="17" height="9" rx="2"/><path d="M22 11v3M6 11v3"/>',
    quiet: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5v.1"/>',
  };
  let S = null, tab = 'rooms', timer = null, loadNo = 0;
  let example = false;
  let g = { period: 'day', end: 0, off: new Set(), only: null, data: null };
  let ins = { days: 7, data: null };

  // ---- helpers ------------------------------------------------------------------------

  async function api(path, opt) {
    const r = await fetch(path, Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, opt || {}));
    if (r.status === 401) { location.href = '/login?next=/climate'; throw new Error('Sign in'); }
    let j = null;
    try { j = await r.json(); } catch (e) { /* not JSON */ }
    if (!r.ok) throw new Error((j && (j.detail || j.error)) || ('Error ' + r.status));
    return j;
  }
  const get = (path, q) => api('/api/climateapp' + path + '?' + new URLSearchParams(Object.assign({}, q, example ? { example: '1' } : {})));
  const send = (method, path, body) => api(path, { method, body: body ? JSON.stringify(body) : undefined });
  const t1 = v => v == null ? '–' : (+v).toFixed(1);
  const at = (t, o) => new Date(t * 1000).toLocaleString('en-GB', o);
  const hm = t => at(t, { hour: '2-digit', minute: '2-digit' });
  const ago = t => {
    if (!t) return 'no reading yet';
    const s = Math.max(0, Date.now() / 1000 - t);
    return s < 90 ? 'just now' : s < 3600 ? Math.round(s / 60) + ' min ago' : s < 86400 ? Math.round(s / 3600) + ' h ago'
      : at(t, { day: 'numeric', month: 'short' });
  };
  function toast(msg) {
    const t = $('#toast');
    t.textContent = msg;
    t.classList.add('on');
    clearTimeout(toast.h);
    toast.h = setTimeout(() => t.classList.remove('on'), 2800);
  }
  const places = () => (S ? S.places : []);
  const rooms = () => places().filter(p => p.kind === 'room');
  // A colour goes with the place, in the order first seen on this device, so adding one repaints nothing.
  const colour = (() => {
    let order = {};
    try { order = JSON.parse(localStorage.getItem('climate-colours')) || {}; } catch (e) { /* none kept */ }
    return id => {
      if (!(id in order)) {
        const ex = /^(ex\d|garden$|garage$)/;
        const used = Object.keys(order).filter(k => ex.test(k) === ex.test(id)).map(k => order[k]);
        let n = 0;
        while (used.includes(n)) n++;
        order[id] = n;
        try { localStorage.setItem('climate-colours', JSON.stringify(order)); } catch (e) { /* private window */ }
      }
      return COLOURS[order[id]] || SPARE;
    };
  })();

  // ---- tabs and loading -------------------------------------------------------------------

  function showTab(name) {
    tab = name;
    $$('#tabs button').forEach(b => {
      b.classList.toggle('on', b.dataset.tab === name);
      if (b.dataset.tab === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    });
    $$('.tab').forEach(s => s.classList.toggle('on', s.id === 'tab-' + name));
    history.replaceState(null, '', '#' + name);
    FC.hideTip();
    window.scrollTo({ top: 0 });
    draw(true);
  }
  $$('#tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
  window.addEventListener('hashchange', () => { const h = location.hash.slice(1); if (h !== tab && /^\w+$/.test(h) && $('#tab-' + h)) showTab(h); });
  window.appBack = () => { if (tab !== 'rooms') { showTab('rooms'); return true; } return false; };
  window.openTarget = t => { if (t !== 'climate') return false; showTab('rooms'); load(); return true; };

  function draw(opened) {
    if (!S) return;
    exampleBar();
    if (tab === 'rooms') drawRooms();
    else if (tab === 'graphs') loadGraphs();
    else if (tab === 'insights') loadInsights();
    else drawSensors(opened);
  }

  async function load(opened) {
    const no = ++loadNo, live = $('#live');
    try {
      const s = await get('');
      if (no !== loadNo) return;
      S = s;
      S.places.slice().sort((a, b) => a.kind === b.kind ? 0 : a.kind === 'room' ? -1 : 1).forEach(p => colour(p.id));
      live.classList.toggle('ok', !example);
      live.lastElementChild.textContent = example ? 'Example' : 'Live · ' + hm(S.now);
      // Insights change slowly, and redrawing a graph would take away the reading being looked at.
      if (opened || !['graphs', 'insights'].includes(tab) || (tab === 'graphs' && !(Date.now() - g.at < 300000))) draw(opened);
    } catch (e) {
      if (no !== loadNo) return;
      live.classList.remove('ok');
      live.lastElementChild.textContent = "Can't reach the PC";
      if (!S) $('#tab-' + tab).innerHTML = `<div class="card bad">Can't get the readings: ${esc(e.message)}</div>`;
    }
    clearTimeout(timer);
    // Quicker while a new sensor is joining or the stick is starting.
    const r = (S && S.setup.radio) || {};
    const busy = tab === 'sensors' && S && S.setup.enabled && !example && (r.pairing_seconds > 0 || r.state !== 'running');
    timer = setTimeout(tick, busy ? 3000 : 30000);
  }
  function tick() { if (document.hidden) timer = setTimeout(tick, 30000); else load(); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });

  function setExample(on) {
    example = on;
    g = { period: 'day', end: 0, off: new Set(), only: null, data: null };
    S = null;
    $$('.tab').forEach(s => { s.innerHTML = ''; });
    $('#tab-rooms').innerHTML = '<div class="loading">Reading the sensors…</div>';
    showTab('rooms');
    load(true);
  }
  function exampleBar() {
    $('#example').innerHTML = example
      ? '<div class="exbar"><span><b>Example.</b> These readings are made up, to show what the app does.</span><button class="btn small" data-do="real">Back to my house</button></div>'
      : S.setup.pretend ? '<div class="exbar"><span><b>Pretend sensors are on.</b> The rooms here aren\'t real until you switch to the real stick in the security app.</span><a class="btn small" href="/#tab=doors">Open Sensors</a></div>' : '';
  }

  // ---- Rooms --------------------------------------------------------------------------------

  function card(p) {
    const word = p.stale ? 'Old reading' : p.t == null ? 'Waiting' : p.kind === 'room' ? FEEL[p.feel] || '' : p.kind === 'garden' ? 'Outside' : '';
    const tr = p.trend == null ? '' : p.trend >= .3 ? `Up ${t1(p.trend)}° in an hour` : p.trend <= -.3 ? `Down ${t1(-p.trend)}° in an hour` : 'Steady';
    const risk = { high: 'Mould risk: high', watch: 'Mould risk: keep an eye on it' }[p.mould];
    return `<button class="card room ${p.stale || p.t == null ? 'old' : p.feel || ''}" data-room="${esc(p.id)}" aria-label="${esc(p.name)}: show its graph">
      <span class="rh"><b>${esc(p.name)}</b>${word ? `<span class="feel"><i></i>${esc(word)}</span>` : ''}</span>
      <span class="rn"><span class="t">${t1(p.temperature)}<small>°C</small></span>
        ${p.humidity != null ? `<span class="h">${p.humidity}%<small>humidity</small></span>` : ''}</span>
      ${FC.spark(p.day, colour(p.id), 260, 40)}
      <span class="rf"><span>${p.low != null ? `Today ${t1(p.low)}° to ${t1(p.high)}°` : ''}</span><span>${p.stale || p.t == null ? esc(ago(p.t)) : tr}</span></span>
      ${risk ? `<span class="rf"><span>${risk}</span></span>` : ''}</button>`;
  }

  function drawRooms() {
    const el = $('#tab-rooms'), H = S.house;
    const inside = rooms(), rest = places().filter(p => p.kind !== 'room');
    let html = '';
    if (H) {
      html += `<div class="card house"><div class="ht">${t1(H.temperature)}<small>°C</small></div>
        <div class="hw"><b>${HOUSE[H.feel] || ''}</b><span class="muted">${H.humidity != null ? `${H.humidity}% humidity. ` : ''}${H.rooms > 1
          ? `${esc(H.warmest.name)} is warmest at ${t1(H.warmest.temperature)}°, ${esc(H.coolest.name)} coolest at ${t1(H.coolest.temperature)}°.` : ''}</span></div></div>`;
    }
    if (S.notes.length) {
      html += `<div class="notes">` + S.notes.map(n => `<div class="note ${n.level}"><svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[n.icon] || ICONS.quiet}</svg>
        <div><b>${esc(n.title)}</b><p>${esc(n.text)}</p></div></div>`).join('') + `</div>`;
    }
    const fresh = inside.filter(p => !p.named);
    if (fresh.length) {
      html += `<div class="banner">${fresh.length === 1 ? 'A new sensor is' : fresh.length + ' new sensors are'} ready. <button class="btn small" data-do="sensors">Say which room</button></div>`;
    }
    if (inside.length) html += `<h2>Rooms</h2><div class="rooms">${inside.map(card).join('')}</div>`;
    else {
      html += `<div class="card" style="margin-top:12px"><h2 style="margin:0 0 6px">${S.setup.enabled ? 'No room sensors added yet' : 'Ready for your room sensors'}</h2>
        <p class="muted" style="margin:0">Put a small Zigbee sensor in each room and this page shows how warm and how humid it is, with graphs, damp warnings and tips.
        ${rest.length ? 'The places below are already being measured.' : ''}</p>
        <div class="btns"><button class="btn" data-do="sensors">${S.setup.enabled ? 'Add sensors' : 'Set up sensors'}</button><button class="btn ghost" data-do="example">See an example</button></div></div>`;
    }
    if (rest.length) html += `<h2>${inside.length ? 'Elsewhere' : 'Measured now'}</h2><div class="rooms">${rest.map(card).join('')}</div>`;
    el.innerHTML = html;
  }

  // ---- Graphs -------------------------------------------------------------------------------

  const hours = () => PERIODS.find(p => p[0] === g.period)[2];
  async function loadGraphs() {
    const el = $('#tab-graphs');
    if (!places().length) { el.innerHTML = nothing(); return; }
    if (!g.data) el.innerHTML = '<div class="loading">Drawing the graphs…</div>';
    const want = [g.period, g.end, example].join();
    try {
      const d = await get('/history', { hours: hours(), end: g.end });
      if (want !== [g.period, g.end, example].join()) return;
      g.data = d;
      g.at = Date.now();
      if (tab === 'graphs') drawGraphs();
    } catch (e) { if (g.data) toast(e.message); else el.innerHTML = `<div class="card bad">${esc(e.message)}</div>`; }
  }
  const nothing = () => `<div class="card" style="margin-top:12px"><p class="muted">There's nothing to show until a sensor is added.</p>
    <div class="btns"><button class="btn" data-do="sensors">Set up sensors</button><button class="btn ghost" data-do="example">See an example</button></div></div>`;

  function periodLabel(d) {
    const a = d.end - d.hours * 3600, o = { day: 'numeric', month: 'short' };
    if (d.live) return { day: 'Last 24 hours', week: 'Last 7 days', month: 'Last 30 days', year: 'Last 12 months' }[g.period];
    if (g.period === 'year') { o.year = 'numeric'; delete o.day; }
    return `${at(a, o)} to ${at(d.end, o)}`;
  }

  function drawGraphs() {
    const el = $('#tab-graphs'), d = g.data;
    const list = d.places, on = list.filter(p => g.only ? p.id === g.only : !g.off.has(p.id));
    const any = k => on.some(p => p.points.some(x => x[k] != null));
    el.innerHTML = `<div class="histbar"><div class="seg" role="group" aria-label="Period">${PERIODS.map(([k, l]) =>
      `<button data-period="${k}" class="${k === g.period ? 'on' : ''}" aria-pressed="${k === g.period}">${l}</button>`).join('')}</div>
      <div class="hnav"><button data-move="-1" aria-label="Earlier" ${d.first != null && d.end - d.hours * 3600 > d.first ? '' : 'disabled'}>‹</button>
        <span>${esc(periodLabel(d))}</span><button data-move="1" aria-label="Later" ${d.live ? 'disabled' : ''}>›</button></div></div>
      <div class="picks" role="group" aria-label="Places to show">${list.map(p => {
        const shown = on.includes(p);
        return `<button class="pick ${shown ? 'on' : ''}" aria-pressed="${shown}" data-pick="${esc(p.id)}" style="--c:${colour(p.id)}"><i></i>${esc(p.name)}</button>`;
      }).join('')}${on.length < list.length ? '<button class="pick" data-pick="">Show all</button>' : ''}</div>
      <div class="card"><h3>Temperature (°C)</h3><div id="g-t"></div></div>
      ${any(2) ? '<div class="card"><h3>Humidity (%)</h3><div id="g-h"></div></div>' : ''}
      <p class="muted small">${d.daily ? 'Each point is a day\'s average. ' + (on.length === 1 ? 'The shaded band is that day\'s low to high.' : 'Pick one place to see each day\'s low and high.') : 'Touch or hover over a graph for the readings.'}</p>`;
    const x1 = d.end, x0 = d.end - d.hours * 3600;
    const start = d.first != null && d.first > x0 && d.live ? Math.min(d.first, x1 - 3600) : x0;
    const draw1 = (sel, k, o) => {
      const box = $(sel, el);
      if (!box) return;
      const series = on.filter(p => p.points.some(x => x[k] != null)).map(p => ({
        name: p.name, color: colour(p.id), points: p.points.map(x => [x[0], x[k]]),
        band: k === 1 && d.daily && on.length === 1 ? p.points.filter(x => x[3] != null).map(x => [x[0], x[3], x[4]]) : null }));
      FC.line(box, Object.assign({ series, x0: start, x1, dots: false,
        gap: d.daily ? 3 * 86400 : d.hours > 24 ? 3 * 3600 : 2 * 3600,
        fmtTip: d.daily ? t => at(t, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }) : undefined }, o));
    };
    draw1('#g-t', 1, { unit: '°', label: 'Temperature over time: ' + on.map(p => p.name).join(', ') });
    draw1('#g-h', 2, { unit: '%', dp: 0, label: 'Humidity over time: ' + on.map(p => p.name).join(', ') });
  }

  function pick(id) {
    const ids = g.data.places.map(p => p.id);
    if (!id) { g.only = null; g.off.clear(); } else {
      if (g.only) { g.off = new Set(ids.filter(x => x !== g.only)); g.only = null; }
      if (g.off.has(id)) g.off.delete(id); else g.off.add(id);
      if (ids.every(x => g.off.has(x))) g.off.clear();
    }
    drawGraphs();
  }

  // ---- Insights --------------------------------------------------------------------------------

  async function loadInsights() {
    const el = $('#tab-insights');
    if (!places().length) { el.innerHTML = nothing(); return; }
    const want = [ins.days, example].join();
    try {
      const d = await get('/insights', { days: ins.days });
      if (want !== [ins.days, example].join()) return;
      ins.data = d;
      if (tab === 'insights') drawInsights();
    } catch (e) { el.innerHTML = `<div class="card bad">${esc(e.message)}</div>`; }
  }

  function drawInsights() {
    const el = $('#tab-insights'), list = ins.data.places;
    const seg = `<div class="histbar"><div class="seg" role="group" aria-label="Over the last">${[[7, '7 days'], [30, '30 days'], [365, 'Year']].map(([n, l]) =>
      `<button data-days="${n}" class="${n === ins.days ? 'on' : ''}" aria-pressed="${n === ins.days}">${l}</button>`).join('')}</div></div>`;
    if (!list.length) { el.innerHTML = seg + '<div class="card"><p class="muted">This fills in once there are a few hours of readings.</p></div>'; return; }
    const rm = list.filter(p => p.kind === 'room');
    const best = (k, high) => rm.filter(p => p[k] != null).sort((a, b) => high ? b[k] - a[k] : a[k] - b[k])[0];
    const tile = (label, p, v, sub) => p ? `<div class="tile"><span>${label}</span><b style="font-size:19px">${esc(p.name)}</b><small>${v}${sub ? ' ' + sub : ''}</small></div>` : '';
    let tiles = '';
    if (rm.length > 1) {
      const comfy = best('comfy', true), damp = best('humidity', true), holds = best('overnight'), loses = best('overnight', true);
      tiles = `<div class="tiles">${tile('Most comfortable', comfy, comfy && comfy.comfy + '%', 'of the time')}
        ${tile('Dampest', damp, damp && damp.humidity + '%', 'on average')}
        ${tile('Loses least heat overnight', holds, holds && t1(holds.overnight) + '°', 'drop')}
        ${loses !== holds ? tile('Loses most heat overnight', loses, loses && t1(loses.overnight) + '°', 'drop') : ''}</div>`;
    }
    const when = t => at(t, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    el.innerHTML = seg + tiles + `<div class="card"><h3>Room by room</h3><div class="scroll"><table class="ins">
      <thead><tr><th>Place</th><th>Average</th><th>Humidity</th><th>Lowest</th><th>Highest</th><th>Comfortable</th><th>Under 18°</th><th>Over 70% humid</th><th>Overnight drop</th></tr></thead>
      <tbody>${list.map(p => `<tr><td>${esc(p.name)}</td><td>${t1(p.avg)}°</td><td>${p.humidity != null ? p.humidity + '%' : '–'}</td>
        <td>${t1(p.low.v)}°<small>${when(p.low.t)}</small></td><td>${t1(p.high.v)}°<small>${when(p.high.t)}</small></td>
        ${p.kind === 'room' ? `<td>${p.comfy}%</td><td>${p.chilly}%</td><td>${p.damp != null ? p.damp + '%' : '–'}</td><td>${p.overnight != null ? t1(p.overnight) + '°' : '–'}</td>`
          : '<td>–</td><td>–</td><td>–</td><td>–</td>'}</tr>`).join('')}</tbody></table></div>
      <p class="muted small">Comfortable is 18 to 23.5°C and no more than 70% humid. The percentages are shares of the time. Overnight drop is from 11pm to the coldest hour before 7am, so heating left on hides it.</p></div>
      ${rm.length ? '<div class="card"><h3>A usual day in each room</h3><div class="scale" id="i-scale"></div><div id="i-heat" class="scroll"></div></div>' : ''}`;
    if (!rm.length) return;
    const all = rm.flatMap(p => p.day).filter(v => v != null), lo = Math.min(...all), hi = Math.max(...all);
    const mix = v => { const k = (v - lo) / Math.max(.1, hi - lo); return `rgb(${[[34, 255], [51, 154], [47, 92]].map(([a, b]) => Math.round(a + (b - a) * k)).join()})`; };
    $('#i-scale').innerHTML = `${t1(lo)}° <i></i> ${t1(hi)}°`;
    FC.heat($('#i-heat'), { rows: rm.map(p => p.name), cols: [...Array(24).keys()].map(h => String(h).padStart(2, '0')), colEvery: 3,
      values: rm.map(p => p.day), color: v => v == null ? 'transparent' : mix(v),
      tip: (i, j, v) => `<div class="tt">${esc(rm[i].name)}, ${String(j).padStart(2, '0')}:00 to ${String(j + 1).padStart(2, '0')}:00</div>${v == null ? 'No readings' : `<b>${t1(v)}°C</b> on average`}` });
  }

  // ---- Sensors ------------------------------------------------------------------------------------

  function drawSensors(opened) {
    const el = $('#tab-sensors');
    // Don't redraw under someone typing a name or a number.
    if (!opened && el.contains(document.activeElement) && document.activeElement.matches('input')) return;
    const u = S.setup, r = u.radio || {}, rm = rooms(), set = S.settings;
    if (example) { el.innerHTML = `<div class="card" style="margin-top:12px"><p>This is where you add sensors and choose alerts. Go back to your own house to do that.</p><div class="btns"><button class="btn" data-do="real">Back to my house</button></div></div>`; return; }
    let html = '';
    if (!u.available) html = '<div class="card" style="margin-top:12px">Sensors aren\'t available on this PC.</div>';
    else if (!u.enabled) {
      html = `<div class="card" style="margin-top:12px"><h2 style="margin:0 0 6px">Add room sensors</h2>
        <ol class="steps"><li><b>Plug a Sonoff Zigbee stick into the PC.</b> It's found and turned on by itself.</li>
        <li><b>Hold the button on each sensor</b> for about 5 seconds, until its light flashes.</li><li><b>Say which room it's in.</b></li></ol>
        <p class="muted small">Sonoff SNZB-02B, 02P and 02D sensors all work. Everything stays on your home network, with no account.</p>
        ${u.stick ? `<p>Found: ${esc(u.stick)}</p>` : ''}
        <div class="btns"><button class="btn" data-do="enable">Turn on sensors</button><button class="btn ghost" data-do="example">See an example</button></div></div>`;
    } else {
      const pairing = r.pairing_seconds > 0, ok = r.state === 'running';
      html = `<div class="card" style="margin-top:12px"><h2 style="margin:0 0 4px">${pairing ? 'Looking for sensors…' : rm.length ? `${rm.length} room sensor${rm.length === 1 ? '' : 's'}` : 'No room sensors yet'}</h2>
        <p class="muted" style="margin:0">${esc(r.message || '')}</p>
        ${pairing ? `<p><b>Hold the button on the new sensor for about 5 seconds, until its light flashes.</b> Keep it near the PC while it joins. If it's brand new, pull out the plastic battery tab first. You can add several, one after another.</p>` : ''}
        ${u.joining.map(j => `<div class="banner ${j.failed ? 'warn' : ''}">${j.failed ? 'A sensor joined but went to sleep too soon. Move it closer to the PC and hold its button again.' : 'Found a sensor. Checking what it is…'}</div>`).join('')}
        <div class="btns"><button class="btn" data-do="pair" ${ok && !pairing ? '' : 'disabled'}>${pairing ? `Looking, ${r.pairing_seconds}s left` : 'Add sensors'}</button></div></div>`;
    }
    if (rm.length) {
      html += `<div class="card"><h3>Your rooms</h3><datalist id="names">${NAMES.filter(n => !rm.some(p => p.name === n)).map(n => `<option value="${esc(n)}">`).join('')}</datalist>
        ${rm.slice().sort((a, b) => a.named - b.named).map(p => `<div class="srow" data-id="${esc(p.id)}">
          <input type="text" maxlength="40" list="names" value="${p.named ? esc(p.name) : ''}" placeholder="Which room is it in?" aria-label="Room name for ${esc(p.name)}">
          <span>${t1(p.temperature)}°${p.humidity != null ? ` · ${p.humidity}%` : ''}</span>
          <span class="muted small">${p.battery != null ? `Battery ${p.battery}%${p.battery_low ? ', low' : ''} · ` : ''}${esc(ago(p.t))}</span>
          <button class="btn danger small" data-remove="${esc(p.id)}" aria-label="Remove ${esc(p.name)}">Remove</button>
          <label class="sw" style="grid-column:1/-1"><input type="checkbox" data-alert ${p.alert ? 'checked' : ''}><i></i><span class="small">Alert me if this room gets cold or damp</span></label>
        </div>`).join('')}</div>`;
    }
    if (u.available && (u.enabled || rm.length)) {
      html += `<div class="card"><h3>Phone alerts</h3><div class="sets" id="sets">
        <div class="ln2"><label class="sw"><input type="checkbox" name="cold_alert" ${set.cold_alert ? 'checked' : ''}><i></i><span>When a room drops below</span></label>
          <input type="number" name="cold_below" step="0.5" min="-10" max="25" value="${set.cold_below}" aria-label="Cold alert, degrees"> °C</div>
        <div class="ln2"><label class="sw"><input type="checkbox" name="damp_alert" ${set.damp_alert ? 'checked' : ''}><i></i><span>When a room stays above</span></label>
          <input type="number" name="damp_above" min="40" max="95" value="${set.damp_above}" aria-label="Damp alert, percent"> % for
          <input type="number" name="damp_hours" min="1" max="48" value="${set.damp_hours}" aria-label="Hours"> hours</div></div></div>`;
    }
    const rest = places().filter(p => p.kind !== 'room');
    if (rest.length) html += `<div class="card"><h3>Also shown here</h3><p style="margin:0">${esc(rest.map(p => p.name).join(', '))}</p>
      <p class="muted small">From the garden switch and your Extra readings. Change them in the security app's Weather tab and Settings.</p></div>`;
    html += `<p class="muted small">Door and window sensors, and the USB stick's settings, are in the <a href="/#tab=doors">security app's Sensors tab</a>.</p>`;
    el.innerHTML = html;
  }

  const sensor = id => '/api/doors/sensors/' + encodeURIComponent(id);
  async function act(fn, done) {
    try { await fn(); if (done) toast(done); } catch (e) { toast(e.message); }
    if (document.activeElement) document.activeElement.blur();
    await load();
  }

  document.addEventListener('change', e => {
    const row = e.target.closest('.srow');
    if (row && e.target.type === 'text') {
      const name = e.target.value.trim();
      if (name) act(() => send('PUT', sensor(row.dataset.id), { name }), 'Saved'); else load();
    } else if (row && 'alert' in e.target.dataset) {
      act(() => send('PUT', sensor(row.dataset.id), { alert: e.target.checked ? 'on' : 'never' }), 'Saved');
    } else if (e.target.closest('#sets')) {
      const v = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
      if (v === '') { load(); return; }
      act(() => send('PUT', '/api/rooms/settings', { [e.target.name]: v }), 'Saved');
    }
  });

  document.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.room) { g.only = d.room; g.end = 0; g.data = null; showTab('graphs'); } else if (d.period) { g.period = d.period; loadGraphs(); } else if (d.move) {
      const end = g.data.end + d.move * hours() * 3600;
      g.end = end >= Date.now() / 1000 - 60 ? 0 : Math.round(end);
      loadGraphs();
    } else if ('pick' in d) pick(d.pick);
    else if (d.days) { ins.days = +d.days; loadInsights(); } else if (d.remove) {
      const p = rooms().find(x => x.id === d.remove);
      if (p && confirm(`Remove ${p.name}? Its past readings are kept. To use the sensor again, add it again.`)) act(() => send('DELETE', sensor(p.id)), 'Removed');
    } else if (d.do === 'example') setExample(true);
    else if (d.do === 'real') setExample(false);
    else if (d.do === 'sensors') showTab('sensors');
    else if (d.do === 'enable') act(() => send('PUT', '/api/doors/settings', { enabled: true, port: 'auto' }));
    else if (d.do === 'pair') act(() => send('POST', '/api/doors/pair'));
  });

  let width = window.innerWidth;
  window.addEventListener('resize', () => {
    if (window.innerWidth === width) return;
    width = window.innerWidth;
    if (tab === 'graphs' && g.data) drawGraphs();
  });

  if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('/climate/sw.js', { scope: '/climate/' }).catch(() => {});
  const h = location.hash.slice(1);
  if (/^\w+$/.test(h) && $('#tab-' + h)) showTab(h);
  load(true);
})();
