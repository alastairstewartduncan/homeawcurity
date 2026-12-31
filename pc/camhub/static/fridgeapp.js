/* The Beer Fridge app: the most sophisticated fridge in Lancashire.
   Tabs: Bar (now), Stats (door + compressor), History (day/week/month/year), Stock, Ask (the
   bartender locked in the fridge) and Alerts (alerts, notifications, settings).
   Data from /api/fridgeapp (fridgeapp.py), /api/fridgeapp/ask (fridgebar.py) and the beer stock
   at /api/fridge/stock (beerfridge.py).
   The weather website's Beer Fridge page (public/beer-fridge.html, publicfridge.py) is this same
   script with <body data-public>: read-only, its own data addresses, no settings and no location. */
(function () {
  'use strict';
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const esc = FC.esc;
  const PUB = document.body.hasAttribute('data-public');
  const COL = { fridge: '#2e9ad0', garage: '#c97a22', garden: '#b366d6' };
  const NAME = { fridge: 'Fridge', garage: 'Garage', garden: 'Garden' };
  const ICON = { fridge: '❄️', garage: '🏠', garden: '🌳' };
  const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const LONG_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  let S = null;               // the summary
  let tab = 'bar';
  let hist = { period: 'day', offset: 0 };
  let chat = [];
  let askInfo = null;
  let timer = null;

  // ---- helpers ------------------------------------------------------------------------

  async function api(path, opt) {
    if (PUB) path = path.replace(/^\/api\/fridgeapp/, 'api/beer-fridge');
    const r = await fetch(path, Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, opt || {}));
    if (r.status === 401 && !PUB) { location.href = '/login?next=/fridge'; throw new Error('Sign in'); }
    let j = null;
    try { j = await r.json(); } catch (e) { /* not JSON */ }
    if (!r.ok) throw new Error((j && (j.detail || j.error)) || ('Error ' + r.status));
    return j;
  }
  const put = (p, b) => api(p, { method: 'PUT', body: JSON.stringify(b) });
  const post = (p, b) => api(p, { method: 'POST', body: JSON.stringify(b) });
  const t1 = v => v == null ? '–' : (+v).toFixed(1);
  const hm = t => new Date(t * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  const dayName = iso => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
  const ago = t => {
    if (!t) return 'never';
    const s = Math.max(0, Date.now() / 1000 - t);
    if (s < 90) return 'just now';
    if (s < 3600) return Math.round(s / 60) + ' min ago';
    if (s < 86400) return Math.round(s / 3600) + ' h ago';
    return new Date(t * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ' ' + hm(t);
  };
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  function toast(msg) {
    const t = $('#toast');
    t.textContent = msg;
    t.classList.add('on');
    clearTimeout(toast.h);
    toast.h = setTimeout(() => t.classList.remove('on'), 2600);
  }
  const scoreCol = s => s == null ? '#26384a' : s >= 90 ? '#ffcf4a' : s >= 75 ? '#e8a93a' : s >= 55 ? '#a8782e' : s >= 35 ? '#6b5530' : s >= 15 ? '#3f3a33' : '#2a2c31';
  function tempCol(v) {
    if (v == null) return '#6b7c8c';
    if (v < 1) return '#7fd3ff';
    if (v <= 8) return '#4fc3f7';
    if (v <= 12) return '#ffcf4a';
    return '#ff7a59';
  }

  // ---- tabs -----------------------------------------------------------------------------

  function showTab(name) {
    tab = name;
    if (!PUB) $('#tab-alerts').dataset.ready = '';      // settings are drawn afresh each time the tab is opened
    $$('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
    $$('.tab').forEach(s => s.classList.toggle('on', s.id === 'tab-' + name));
    history.replaceState(null, '', '#' + name);
    render();
    window.scrollTo({ top: 0 });
  }
  $$('#tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
  window.addEventListener('hashchange', () => { const h = location.hash.replace('#', ''); if (h && h !== tab && $('#tab-' + h)) showTab(h); });
  window.appBack = () => { if (tab !== 'bar') { showTab('bar'); return true; } return false; };
  window.openTarget = t => { const m = /^(?:fridge[:=])?(\w+)$/.exec(t || ''); if (m && $('#tab-' + m[1])) { showTab(m[1]); return true; } return false; };

  function render() {
    if (!S) return;
    try {
      ({ bar: renderBar, stats: renderStats, history: renderHistory, stock: renderStock, ask: renderAsk, alerts: renderAlerts })[tab]();
    } catch (e) {
      console.error(e);
      $('#tab-' + tab).innerHTML = `<div class="card bad">Something went wrong drawing this page: ${esc(e.message)}</div>`;
    }
  }

  async function load() {
    try {
      S = await api('/api/fridgeapp');
      if (PUB) publicTabs();
      const live = $('#live');
      live.classList.add('ok');
      live.querySelector('span').textContent = 'Live · ' + hm(S.now);
      frost(S.temps.fridge);
      ticker(S.facts || []);
      // Settings and Ask are only drawn when opened: redrawing them would close an open list or
      // the keyboard while someone is choosing or typing.
      if (tab === 'alerts' && $('#tab-alerts').dataset.ready) liveTiles();
      else if (tab !== 'ask' || !$('#tab-ask').innerHTML) render();
      else skillsStrip();
    } catch (e) {
      const live = $('#live');
      live.classList.remove('ok');
      live.querySelector('span').textContent = PUB ? "Can't reach the fridge" : "Can't reach the PC";
      if (!S) $('#tab-bar').innerHTML = `<div class="card bad">Can't reach the fridge: ${esc(e.message)}</div>`;
    }
  }
  function schedule() {
    clearInterval(timer);
    timer = setInterval(() => { if (!document.hidden && ['bar', 'stats', 'alerts'].includes(tab)) load(); }, PUB ? 60000 : 30000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });

  function frost(f) {
    const el = $('#frost');
    const k = f == null ? 0 : Math.max(0, Math.min(1, (6 - f) / 7));
    el.style.opacity = (0.15 + k * 0.6).toFixed(2);
  }
  function ticker(facts) {
    const el = $('#ticker');
    const txt = facts.map(f => `<span>🍺 ${esc(f)}</span>`).join('');
    if (el.dataset.t === txt) return;
    el.dataset.t = txt;
    el.innerHTML = txt + txt;
    el.style.animationDuration = Math.max(30, facts.length * 9) + 's';
  }

  // What the owner has switched off on the website loses its tab.
  function publicTabs() {
    const off = { stock: !S.shows.stock, ask: !S.shows.ask };
    $$('#tabs button').forEach(b => { b.hidden = !!off[b.dataset.tab]; });
    if (off[tab]) showTab('bar');
  }

  // ---- Bar tab --------------------------------------------------------------------------

  function pint(score) {
    const fill = score == null ? 0 : Math.max(0.06, score / 100);
    const top = 40 + (1 - fill) * 196;
    let bubbles = '';
    for (let i = 0; i < 14; i++) {
      const x = 62 + ((i * 37) % 96), d = 2 + (i % 4) * 0.8, dur = 2.4 + (i % 5) * 0.7;
      bubbles += `<circle cx="${x}" cy="236" r="${(1.6 + (i % 3)).toFixed(1)}" class="bub" style="animation-duration:${dur}s;animation-delay:${(i * 0.37).toFixed(2)}s;--rise:${(236 - top).toFixed(0)}px"/>`;
    }
    return `<svg viewBox="0 0 220 280" class="pint" role="img" aria-label="Drinkability ${score == null ? 'unknown' : score}">
      <defs><linearGradient id="beerg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#ffd257"/><stop offset="1" stop-color="#d9821a"/></linearGradient>
      <clipPath id="glass"><path d="M48 36 h124 l-14 206 a10 10 0 0 1 -10 9 h-76 a10 10 0 0 1 -10 -9 z"/></clipPath></defs>
      <g clip-path="url(#glass)">
        <rect x="40" y="${top}" width="140" height="240" fill="url(#beerg)" class="beer"/>
        <path d="M40 ${top} q18 -14 36 0 t36 0 t36 0 t36 0 v-20 h-144 z" fill="#fff7e6" class="foam"/>
        ${bubbles}
      </g>
      <path d="M48 36 h124 l-14 206 a10 10 0 0 1 -10 9 h-76 a10 10 0 0 1 -10 -9 z" class="glassline"/>
      <path d="M62 52 l8 170" class="shine"/>
      <g class="drops">${[0, 1, 2, 3, 4].map(i => `<ellipse cx="${60 + i * 25}" cy="${90 + (i * 41) % 120}" rx="2.2" ry="3.4" style="animation-delay:${i * 1.3}s"/>`).join('')}</g>
    </svg>`;
  }

  function renderBar() {
    const el = $('#tab-bar');
    const T = S.temps, D = S.drinkability, M = S.mood, I = S.index;
    const alerts = Object.entries(S.state || {}).filter(([k, v]) => v && k !== 'opening');
    let html = '';
    if (alerts.length) {
      html += `<div class="banner bad">⚠️ ${alerts.map(([k]) => ({ door: 'The door looks left open!', warm: 'The fridge is too warm!', cold: 'The fridge is freezing!' }[k] || k)).join(' ')}</div>`;
    }
    if (!S.has.fridge) {
      html += `<div class="banner">No fridge sensor yet. In the security app, open Weather › Extra readings and add the fridge (its name needs "fridge" or "beer" in it). Then this page fills up.</div>`;
    }
    if (!PUB) html += `<div class="card dist" id="distcard">${distHtml()}</div>`;
    html += `<div class="hero">
      <div class="card heroc pintc">
        <h3>Drinkability</h3>
        ${pint(D ? D.score : null)}
        <div class="big"><b>${D ? D.score : '–'}</b><span>/100</span></div>
        <div class="word">${D ? esc(D.words) : 'Unknown'}</div>
        <p class="quip">${D ? esc(D.quip) : ''}</p>
        <p class="muted small">${D && D.by_stock ? 'For what\'s in stock, by the bottle' : PUB ? 'For a lager' : 'For a lager (add your stock to make it yours)'}</p>
      </div>
      <div class="card heroc">
        <h3>Fridge now</h3>
        ${FC.gauge(T.fridge, -2, 16, { id: 'gf', needle: true, zone: [1, 8], ticks: [0, 4, 8, 12, 16], text: T.fridge == null ? '–' : t1(T.fridge) + '°', sub: S.in_range_pct != null ? S.in_range_pct + '% in range today' : '', c0: '#7fd3ff', c1: '#ff7a59', label: 'Fridge temperature' })}
        <div class="mood"><span class="memo">${M.emoji}</span><div><b>${esc(M.mood)}</b><p>${esc(M.line)}</p></div></div>
      </div>
      <div class="card heroc">
        <h3>Lancashire Fridge Index</h3>
        ${FC.gauge(I.score, 0, 1000, { id: 'gi', thick: 18, text: I.score, sub: 'out of 1000', c0: '#b366d6', c1: '#ffcf4a', label: 'Fridge index' })}
        <div class="title">🌹 ${esc(I.title)}</div>
        <div class="parts">${Object.entries(I.parts).map(([k, v]) => `<div><span>${({ in_range: 'In range', steady: 'Steady', door: 'Door discipline', efficiency: 'Efficiency' })[k]}</span><i style="--w:${Math.round(v / (k === 'in_range' ? 4 : 2))}%"></i><b>${v}</b></div>`).join('')}</div>
      </div>
    </div>`;

    // The three cellars
    html += `<div class="cellars">` + ['fridge', 'garage', 'garden'].map(c => {
      const v = T[c], r = S.range24[c] || {};
      const best = (S.best_cellars || []).filter(b => b.cellar === c).sort((a, b) => b.score - a.score).slice(0, 3);
      const pts = (S.h24[c] || []).map(p => [p.t, p.avg]);
      return `<div class="card cellar" style="--c:${COL[c]}">
        <div class="ch"><span>${ICON[c]} ${NAME[c]}</span><span class="muted small">${S.has[c] ? '24 h' : 'no sensor'}</span></div>
        <div class="ct" style="color:${tempCol(v)}">${v == null ? '–' : t1(v)}<small>°C</small></div>
        <div class="muted small">${r.low != null ? `Low ${t1(r.low)}° · High ${t1(r.high)}°` : '&nbsp;'}</div>
        ${FC.spark(pts, COL[c], 260, 46)}
        <div class="bestfor">${best.length ? 'Best place for: ' + best.map(b => `<span title="${esc(b.words)} (${b.score})">${b.emoji} ${esc(b.name)}</span>`).join(' ') : '<span class="muted">Not the best place for anything right now</span>'}</div>
      </div>`;
    }).join('') + `</div>`;

    // What to pour
    if ((S.recommend || []).length) {
      html += `<h2>What the bartender would pour</h2><div class="recs">` + S.recommend.map((r, i) => `
        <div class="card rec${i === 0 ? ' top' : ''}">
          <div class="remo">${r.emoji}</div>
          <div class="rbody"><b>${esc(r.name)}</b>${r.in_stock ? `<span class="pill">${r.in_stock} in</span>` : ''}
            <div class="meter"><i style="--w:${r.score}%;background:${scoreCol(r.score)}"></i></div>
            <div class="small"><b>${r.score}</b> ${esc(r.words)} · ${esc(r.why)}</div>
            <div class="muted small">Serve in ${esc(r.glass)}${r.beers.length ? ' · ' + esc(r.beers.join(', ')) : ''}</div>
            <div class="quip small">“${esc(r.quip)}”</div>
          </div></div>`).join('') + `</div>`;
    }
    if (S.hot) {
      html += `<div class="card hot"><b>♨️ ${esc(S.hot.title)}</b><p>${esc(S.hot.text)}</p><div class="chips">${S.hot.drinks.map(d => `<span class="chip">${esc(d)}</span>`).join('')}</div></div>`;
    }
    if (S.pint && S.pint.name) {
      html += `<div class="card pod"><span class="memo">🏆</span><div><div class="muted small">Pint of the day</div><b>${esc(S.pint.name)}</b><p class="small">${esc(S.pint.why || S.pint.text || '')}</p></div></div>`;
    }

    // The matrix
    html += `<h2>The drink matrix <span class="muted small">how good each drink is at each temperature</span></h2>
      <div class="card"><div class="mlegend">${['fridge', 'garage', 'garden'].filter(c => T[c] != null).map(c => `<span><i style="background:${COL[c]}"></i>${ICON[c]} ${NAME[c]} ${t1(T[c])}°C</span>`).join('')}
      <span class="scale">Criminal ${[0, 20, 40, 60, 80, 95].map(s => `<i style="background:${scoreCol(s)}"></i>`).join('')} Perfect</span></div>
      <div id="matrix" class="matrixwrap"></div></div>`;

    // Achievements
    html += `<h2>Achievements</h2><div class="badges">` + (S.achievements || []).map(a =>
      `<div class="badge${a.got ? ' got' : ''}" title="${esc(a.text)}"><span>${a.emoji}</span><b>${esc(a.name)}</b><small>${esc(a.text)}</small></div>`).join('') + `</div>`;
    el.innerHTML = html;
    drawMatrix();
    autoDist();
  }

  // ---- Distance to the fridge ----------------------------------------------------------------
  // The phone app finds where it is (HomeCamera.whereAmI -> window.onWhereAmI); a browser uses
  // navigator.geolocation. The fridge is where it was set in this app, else the phone's home spot,
  // else the postcode in Settings > Your area.

  let dist = { state: 'idle' };   // idle | finding | ok | error
  let distAsked = false;

  function metres(a, b, c, d) {
    const R = 6371000, r = x => x * Math.PI / 180;
    const dLa = r(c - a), dLo = r(d - b);
    const h = Math.sin(dLa / 2) ** 2 + Math.cos(r(a)) * Math.cos(r(c)) * Math.sin(dLo / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }
  function fridgeSpot(home) {
    const w = S && S.where;
    if (w && w.source === 'set') return { lat: w.lat, lon: w.lon, how: 'where you set it' };
    if (home) return { lat: home.lat, lon: home.lon, how: 'your phone\'s home spot' };
    if (w) return { lat: w.lat, lon: w.lon, how: 'your postcode' + (w.place ? ' (' + w.place + ')' : '') };
    return null;
  }
  function distWords(m, lat) {
    const pick = a => a[Math.floor(Date.now() / 60000) % a.length];
    if (m < 8) return pick(['You\'re basically hugging it. Open the door, you coward.', 'Any closer and you\'d be in the salad drawer.', 'Arm\'s length. The perfect relationship.']);
    if (m < 40) return pick(['Same building. No excuses.', 'Close enough to hear it hum. It\'s humming your name.', 'A short shuffle in your slippers. Go on.']);
    if (m < 250) return pick(['Within staggering distance.', 'The fridge can see you from here. It\'s disappointed you\'re not closer.', 'Just down the road. Thirsty work, walking back.']);
    if (m < 1500) return pick(['A brisk stagger home. You\'ll have earned it.', 'Close enough to jog. Nobody has ever jogged to a fridge.', 'Near enough to smell the hops on a good day.']);
    if (m < 10000) return pick(['Taxi distance. Tell the driver it\'s urgent.', 'The beers are getting lonely.', S.bartender + '\'s keeping one cold for you. Probably.']);
    if (lat != null && lat < 53.0 && m > 60000) return pick(['You\'re down South. They call a bread roll a "bap" there. Come home.', 'South of Crewe. Thoughts and prayers. The fridge misses you.', 'Southern territory. Pints cost a fortune down there. Come home.']);
    if (m < 60000) return pick(['Still in the county, probably. The fridge is doing fine without you.', 'Close enough to come home tonight.', 'The fridge has started talking to the garage about you.']);
    if (m < 600000) return pick(['A proper trip. The fridge has started rationing.', 'Far enough that ' + S.bartender + ' has opened your beers "to keep them fresh".', 'Long way from Lancashire. Hope the beer\'s decent where you are.']);
    return pick(['Abroad?! The fridge is sobbing into the ice tray.', 'Another country. ' + S.bartender + '\'s put your face on a milk carton.', 'Out of range. The fridge is writing you a sad letter.']);
  }
  function fmtDist(m) {
    if (m < 1000) return Math.round(m) + ' m';
    if (m < 10000) return (m / 1000).toFixed(1) + ' km';
    return Math.round(m / 1000).toLocaleString('en-GB') + ' km';
  }
  function walk(m) {
    const min = m / 1000 / 5 * 60;   // 5 km/h, thirsty pace
    if (m < 40) return 'A few seconds away';
    if (min < 60) return Math.max(1, Math.round(min)) + ' min walk at thirsty pace';
    if (m < 150000) return (min / 60).toFixed(1) + ' hours on foot, or a taxi';
    return 'Not walkable. Even for a cold one.';
  }
  function distHtml() {
    const btn = `<button class="btn small" data-dist="go">${dist.state === 'finding' ? 'Finding you…' : '↻ Refresh'}</button>`;
    if (dist.state === 'ok') {
      const set = dist.acc != null && dist.acc < 60 && dist.m < 2000 ? `<button class="btn small ghost" data-dist="here">📍 The fridge is here</button>` : '';
      return `<div class="dh"><span class="memo">📍</span><div class="dbody">
        <div class="muted small">Distance to the fridge</div>
        <div class="dbig">${fmtDist(dist.m)}</div>
        <div class="quip">${esc(distWords(dist.m, dist.lat))}</div>
        <div class="muted small">${esc(walk(dist.m))} · measured to ${esc(dist.how)}</div>
      </div><div class="dbtns">${btn}${set}</div></div>`;
    }
    const msg = dist.state === 'finding' ? 'Working out how far you are from a cold one…'
      : dist.state === 'error' ? esc(dist.error) : 'Tap refresh to see how far you are from a cold one.';
    return `<div class="dh"><span class="memo">📍</span><div class="dbody">
      <div class="muted small">Distance to the fridge</div><div class="small">${msg}</div></div><div class="dbtns">${btn}</div></div>`;
  }
  function paintDist() { const c = $('#distcard'); if (c) c.innerHTML = distHtml(); }
  function gotWhere(o) {
    if (!o || !o.ok) {
      dist = { state: 'error', error: (o && o.error) || 'Couldn\'t find where you are.' };
      return paintDist();
    }
    const home = o.homeLat != null ? { lat: o.homeLat, lon: o.homeLon } : null;
    const f = fridgeSpot(home);
    if (!f) {
      dist = { state: 'error', error: 'The fridge doesn\'t know where it lives. Stand next to it and tap "The fridge is here", or set your postcode in Settings › Your area.', lat: o.lat, lon: o.lon, acc: o.acc };
      paintDist();
      const c = $('#distcard .dbtns');
      if (c) c.insertAdjacentHTML('beforeend', `<button class="btn small ghost" data-dist="here">📍 The fridge is here</button>`);
      return;
    }
    dist = { state: 'ok', m: metres(o.lat, o.lon, f.lat, f.lon), how: f.how, lat: o.lat, lon: o.lon, acc: o.acc };
    paintDist();
  }
  window.onWhereAmI = json => { try { gotWhere(JSON.parse(json)); } catch (e) { gotWhere(null); } };
  function findMe() {
    dist = Object.assign({}, dist, { state: 'finding' });
    paintDist();
    if (window.HomeCamera && HomeCamera.whereAmI) { HomeCamera.whereAmI(); return; }
    if (!navigator.geolocation) return gotWhere({ ok: false, error: 'This browser can\'t tell where you are. The phone app can.' });
    navigator.geolocation.getCurrentPosition(
      p => gotWhere({ ok: true, lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy }),
      e => gotWhere({ ok: false, error: e.code === 1 ? 'Location wasn\'t allowed.' : (window.isSecureContext ? 'Couldn\'t find where you are.' : 'This browser only shares location on a secure (https) page. The phone app can.') }),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  }
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-dist]');
    if (!b) return;
    if (b.dataset.dist === 'go') return findMe();
    if (b.dataset.dist === 'here' && dist.lat != null) {
      try {
        await put('/api/fridgeapp/settings', { fridge_lat: dist.lat, fridge_lon: dist.lon });
        S.where = { lat: dist.lat, lon: dist.lon, source: 'set' };
        toast('Got it. The fridge now knows where it lives.');
        gotWhere({ ok: true, lat: dist.lat, lon: dist.lon, acc: dist.acc });
      } catch (err) { toast(err.message); }
    }
  });
  function autoDist() {
    if (PUB || distAsked) return;
    distAsked = true;
    // In the phone app ask straight away; a browser asks only when tapped (no surprise prompts).
    if (window.HomeCamera && HomeCamera.whereAmI) findMe();
  }

  function drawMatrix() {
    const m = S.matrix, T = S.temps;
    const el = $('#matrix');
    if (!el || !m) return;
    const near = c => T[c] == null ? -1 : m.temps.indexOf(Math.max(m.temps[0], Math.min(m.temps[m.temps.length - 1], Math.round(T[c]))));
    const marks = { fridge: near('fridge'), garage: near('garage'), garden: near('garden') };
    FC.heat(el, {
      rows: m.rows.map(r => `${r.emoji} ${r.name}`), cols: m.temps.map(t => t + '°'), colEvery: 2,
      values: m.rows.map(r => r.scores),
      color: v => scoreCol(v),
      mark: (i, j) => Object.values(marks).includes(j),
      cell: (v, i, j) => Object.entries(marks).filter(([, k]) => k === j).map(([c]) => i === 0 ? `<em style="background:${COL[c]}" title="${NAME[c]}"></em>` : `<u style="background:${COL[c]}"></u>`).join(''),
      tip: (i, j, v) => {
        const r = m.rows[i];
        const where = Object.entries(marks).filter(([, k]) => k === j).map(([c]) => `${ICON[c]} ${NAME[c]} is about here`).join('<br>');
        return `<div class="tt">${esc(r.emoji + ' ' + r.name)} at ${m.temps[j]}°C</div><b>${v}/100</b> ${esc(words(v))}<div class="muted">Best ${r.lo} to ${r.hi}°C</div>${where ? '<div>' + where + '</div>' : ''}`;
      },
    });
  }
  const words = s => s >= 90 ? 'Perfect' : s >= 75 ? 'Lovely' : s >= 55 ? 'Drinkable' : s >= 35 ? 'Meh' : s >= 15 ? 'Grim' : 'Criminal';

  // ---- Stats tab ------------------------------------------------------------------------

  function tile(label, value, sub, cls) {
    return `<div class="tile ${cls || ''}"><span>${esc(label)}</span><b>${value}</b>${sub ? `<small>${sub}</small>` : ''}</div>`;
  }

  function renderStats() {
    const el = $('#tab-stats');
    const d = S.doors || {}, c = S.compressor || {};
    const l24 = c.last24 || {};
    const wkCh = d.prev_week ? Math.round(100 * (d.week - d.prev_week) / d.prev_week) : null;
    // The public page shows the door a week behind (d.as_of), so the tiles name the day they stop at.
    const late = d.as_of ? new Date(d.as_of + 'T12:00:00') : null;
    const lateDay = late ? late.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) : '';
    let html = `<h2>🚪 The door${late ? ` <span class="muted small">up to ${lateDay}: shown a week behind</span>` : ''}</h2><div class="tiles">
      ${late ? tile(dayName(d.as_of), d.today ?? '–', '', 'hl') : tile('Today', d.today ?? '–', d.last ? 'Last opened ' + ago(d.last) : '', 'hl')}
      ${tile(late ? 'Week to ' + lateDay : 'This week', d.week ?? '–', wkCh == null ? '' : (wkCh >= 0 ? '▲ ' : '▼ ') + Math.abs(wkCh) + (late ? '% on the week before' : '% on last week'))}
      ${tile(late ? late.toLocaleDateString('en-GB', { month: 'long' }) : 'This month', d.month ?? '–', late ? 'to ' + lateDay : '')}
      ${tile(late ? String(late.getFullYear()) : 'This year', (d.year ?? 0).toLocaleString('en-GB'))}
      ${tile('All time', (d.all_time ?? 0).toLocaleString('en-GB'), (d.per_day_avg ?? 0) + ' a day on average')}
      ${tile('Record day', d.record ? d.record.count : '–', d.record ? dayName(d.record.day) : '')}
      ${tile('Open for', d.avg_open_minutes != null ? d.avg_open_minutes + ' min' : '–', d.longest_open != null ? 'Longest ' + d.longest_open + ' min' : 'to cool back down')}
      ${tile('Night raids', d.night_raids ?? 0, 'midnight to 5am, 30 days')}
    </div>
    <div class="card"><p class="persona">🕵️ ${esc(d.personality || '')}</p></div>
    <div class="grid2">
      <div class="card"><h3>Openings a day (60 days)</h3><div id="c-doordays"></div></div>
      <div class="card"><h3>When the door gets opened <span class="muted small">last 90 days</span></h3><div id="c-doorheat"></div></div>
      <div class="card"><h3>Thirstiest hours</h3><div id="c-doorhours"></div></div>
      <div class="card"><h3>By month</h3><div id="c-doormonths"></div></div>
    </div>
    <h2>⚙️ The compressor <span class="muted small">worked out from the fridge's temperature</span></h2>
    <div class="banner ${c.verdict ? c.verdict.level : ''}">${c.verdict ? esc(c.verdict.text) : 'Not enough readings yet.'}</div>
    <div class="tiles">
      ${tile('Runs (24 h)', l24.runs ?? '–', l24.per_hour != null ? l24.per_hour + ' an hour' : '', 'hl')}
      ${tile('Average run', l24.avg_on != null ? l24.avg_on + ' min' : '–', 'cooling')}
      ${tile('Average rest', l24.avg_off != null ? l24.avg_off + ' min' : '–', 'warming back up')}
      ${tile('Working', l24.duty != null ? l24.duty + '%' : '–', 'of the time (duty)')}
      ${tile('Today', c.today ? c.today.runs : '–', c.today ? c.today.on_minutes + ' min running' : '')}
      ${tile('This month', c.month ? c.month.kwh + ' kWh' : '–', c.month ? '≈ £' + c.month.cost.toFixed(2) : '')}
      ${tile('Last 365 days', c.year ? '£' + c.year.cost.toFixed(2) : '–', c.year ? c.year.kwh + ' kWh, ' + c.year.hours + ' h running' : '')}
      ${tile('Longest run', c.record_run ? c.record_run.minutes + ' min' : '–', c.record_run ? dayName(c.record_run.day) : '')}
    </div>
    <div class="card"><h3>Last 24 hours <span class="muted small">each block is one run${PUB && !S.shows.live ? '' : ' (orange: after the door was opened)'}</span></h3><div id="c-runs"></div></div>
    <div class="grid2">
      <div class="card"><h3>Runs a day</h3><div id="c-perday"></div></div>
      <div class="card"><h3>Working % a day</h3><div id="c-duty"></div></div>
      <div class="card"><h3>How long each run lasts <span class="muted small">24 h</span></h3><div id="c-len"></div></div>
      <div class="card"><h3>Runs by hour <span class="muted small">24 h</span></h3><div id="c-hour"></div></div>
    </div>
    <p class="muted small">Electricity assumes the compressor draws ${c.watts || 70} W at ${c.price || 24.5}p a kWh${PUB ? '' : ' (change it in Settings)'}. ${c.total ? `${c.total.runs.toLocaleString('en-GB')} runs and ${c.total.hours} hours of running since records began.` : ''}</p>`;
    el.innerHTML = html;

    const bd = (d.by_day || []);
    FC.bars($('#c-doordays'), { data: bd.map(([day, n]) => [day, n, null, new Date(day + 'T12:00').getDate()]), color: '#2e9ad0', highlight: bd.length - 1, fmt: n => plural(n, 'opening'), label: 'Door openings a day' });
    if (d.grid) {
      FC.heat($('#c-doorheat'), {
        rows: DAYS, cols: Array.from({ length: 24 }, (_, h) => String(h).padStart(2, '0')), colEvery: 3, values: d.grid,
        color: (v, max) => v ? `rgba(46,154,208,${(0.18 + 0.82 * v / max).toFixed(2)})` : '#132230',
        tip: (i, j, v) => `<div class="tt">${LONG_DAYS[i]}s, ${String(j).padStart(2, '0')}:00</div><b>${plural(v, 'opening')}</b>`,
      });
    }
    FC.bars($('#c-doorhours'), { data: (d.hours || []).map((n, h) => [String(h).padStart(2, '0') + ':00', n, null, String(h).padStart(2, '0')]), color: '#2e9ad0', highlight: d.busiest_hour, fmt: n => plural(n, 'opening') });
    FC.bars($('#c-doormonths'), { data: (d.by_month || []).map(([m, n]) => [m, n, null, new Date(m + '-15').toLocaleDateString('en-GB', { month: 'short' })]), color: '#2e9ad0', fmt: n => plural(n, 'opening') });
    const now = S.now;
    FC.strip($('#c-runs'), {
      x0: now - 86400, x1: now,
      spans: (S.compressor_runs || []).map(r => [r.start, r.end, `<div class="tt">${hm(r.start)} to ${hm(r.end)}</div><b>${Math.round(r.on / 60)} min</b> running, ${t1(r.top)}° down to ${t1(r.bottom)}°${r.off != null ? `<div class="muted">then rested ${Math.round(r.off / 60)} min</div>` : ''}${r.door ? '<div>After the door was opened</div>' : ''}`, r.door ? 'door' : '']),
    });
    const pd = (c.per_day || []);
    FC.bars($('#c-perday'), { data: pd.map(x => [x.day, x.runs, `<div class="tt">${dayName(x.day)}</div><b>${x.runs} runs</b><div>${x.on_minutes} min running, longest ${x.longest} min</div><div class="muted">${x.kwh} kWh</div>`, new Date(x.day + 'T12:00').getDate()]), color: '#2e9ad0', highlight: pd.length - 1 });
    FC.bars($('#c-duty'), { data: pd.map(x => [x.day, x.duty || 0, null, new Date(x.day + 'T12:00').getDate()]), color: (x) => (x[1] >= 85 ? '#e0603a' : x[1] >= 65 ? '#c97a22' : '#2e9ad0'), fmt: v => v + '% of the time', fmtAxis: v => v + '%' });
    FC.bars($('#c-len'), { data: (c.run_lengths || []).map(([m, n]) => [m >= 60 ? '60+ min' : `${m}-${m + 5} min`, n, null, m >= 60 ? '60+' : m]), color: '#2e9ad0', fmt: n => plural(n, 'run') });
    FC.bars($('#c-hour'), { data: (c.by_hour || []).map((n, h) => [String(h).padStart(2, '0') + ':00', n, null, String(h).padStart(2, '0')]), color: '#2e9ad0', fmt: n => plural(n, 'run') });
  }

  // ---- History tab ----------------------------------------------------------------------

  async function renderHistory() {
    const el = $('#tab-history');
    if (!el.dataset.ready) {
      el.dataset.ready = '1';
      el.innerHTML = `<div class="histbar"><div class="seg" id="hseg">${['day', 'week', 'month', 'year'].map(p => `<button data-p="${p}">${p[0].toUpperCase() + p.slice(1)}</button>`).join('')}</div>
        <div class="hnav"><button id="hprev" aria-label="Earlier">‹</button><b id="hlabel">…</b><button id="hnext" aria-label="Later">›</button></div></div>
        <div id="hbody"><div class="loading">Rewinding the tape…</div></div>`;
      $$('#hseg button').forEach(b => b.addEventListener('click', () => { hist = { period: b.dataset.p, offset: 0 }; renderHistory(); }));
      $('#hprev').addEventListener('click', () => { hist.offset -= 1; renderHistory(); });
      $('#hnext').addEventListener('click', () => { if (hist.offset < 0) { hist.offset += 1; renderHistory(); } });
    }
    $$('#hseg button').forEach(b => b.classList.toggle('on', b.dataset.p === hist.period));
    $('#hnext').disabled = hist.offset >= 0;
    let H;
    try {
      H = await api(`/api/fridgeapp/history?period=${hist.period}&offset=${hist.offset}`);
    } catch (e) {
      $('#hbody').innerHTML = `<div class="card bad">${esc(e.message)}</div>`;
      return;
    }
    $('#hlabel').textContent = H.label;
    $('#hprev').disabled = !H.has_older;
    const daily = H.step === 'day';
    const series = ['fridge', 'garage', 'garden'].filter(w => (H.series[w] || []).length).map(w => ({
      name: NAME[w], color: COL[w], points: H.series[w].map(p => [p.t, p.avg]),
      band: daily ? H.series[w].map(p => [p.t, p.lo, p.hi]) : null,
    }));
    const st = H.stats || {}, cp = H.compressor || {};
    let html = `<div class="card"><div class="legend">${series.map(s => `<span><i style="background:${s.color}"></i>${s.name}</span>`).join('')}${daily ? '<span class="muted small">Lines are daily averages, shading each day\'s low to high</span>' : ''}</div><div id="hchart"></div></div>
      <div class="tiles">` + ['fridge', 'garage', 'garden'].filter(w => st[w]).map(w => tile(`${ICON[w]} ${NAME[w]} average`, t1(st[w].avg) + '°', `Low ${t1(st[w].low)}° · High ${t1(st[w].high)}°`)).join('') +
      tile('Fridge in range', H.in_range_pct != null ? H.in_range_pct + '%' : '–', '1 to 8°C', 'hl') +
      tile('Door openings', H.doors_hidden && !H.doors_total ? '–' : H.doors_total, H.doors_hidden ? 'shown a week behind' : '') +
      tile('Compressor runs', cp.runs ?? '–', cp.on_minutes != null ? `${Math.round(cp.on_minutes / 6) / 10} h running${cp.duty != null ? ', ' + cp.duty + '%' : ''}` : '') +
      tile('Electricity', cp.kwh != null ? cp.kwh + ' kWh' : '–', cp.cost != null ? '≈ £' + (cp.cost / 100).toFixed(2) : '') +
      (H.drunk == null ? '' : tile('Drinks taken out', H.doors_hidden && !H.drunk ? '–' : H.drunk, H.doors_hidden ? 'shown a week behind' : '')) + `</div>
      <div class="grid2"><div class="card"><h3>Door openings${H.doors_hidden ? ' <span class="muted small">shown a week behind</span>' : ''}</h3><div id="hdoors"></div></div>
      <div class="card"><h3>Compressor runs</h3><div id="hcomp"></div></div></div>`;
    $('#hbody').innerHTML = html;
    FC.line($('#hchart'), {
      series, x0: H.from, x1: Math.min(H.to, Date.now() / 1000 + 60), unit: '°', h: 280, refBand: [1, 8, 'Fridge right range'],
      gap: H.step === 600 ? 1800 : H.step === 3600 ? 7200 : 3 * 86400, marks: H.run_marks,
      fmtTip: t => daily ? new Date(t * 1000).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }) : undefined,
      label: 'Temperatures',
    });
    const fmtB = k => {
      const d = new Date(k * 1000);
      return H.period === 'day' ? String(d.getHours()).padStart(2, '0') : H.period === 'week' ? DAYS[(d.getDay() + 6) % 7] + ' ' + String(d.getHours()).padStart(2, '0') : String(d.getDate());
    };
    const bucket = (list) => {
      if (H.period === 'year') {
        const by = {};
        list.forEach(([k, v]) => { const m = new Date(k * 1000).getMonth(); by[m] = (by[m] || 0) + v; });
        return Array.from({ length: 12 }, (_, m) => [new Date(2000, m, 1).toLocaleDateString('en-GB', { month: 'long' }), by[m] || 0, null, new Date(2000, m, 1).toLocaleDateString('en-GB', { month: 'short' })]);
      }
      if (H.period === 'day') {
        const by = {};
        list.forEach(([k, v]) => { const hr = new Date(k * 1000).getHours(); by[hr] = (by[hr] || 0) + v; });
        return Array.from({ length: 24 }, (_, hr) => [String(hr).padStart(2, '0') + ':00', by[hr] || 0, null, String(hr).padStart(2, '0')]);
      }
      if (H.period === 'week') {
        const by = {};
        list.forEach(([k, v]) => { const d = new Date(k * 1000); const key = d.toDateString(); by[key] = (by[key] || 0) + v; });
        return Array.from({ length: 7 }, (_, i) => { const d = new Date((H.from + i * 86400 + 43200) * 1000); return [d.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'short' }), by[d.toDateString()] || 0, null, DAYS[(d.getDay() + 6) % 7]]; });
      }
      return list.map(([k, v]) => [new Date(k * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }), v, null, fmtB(k)]);
    };
    FC.bars($('#hdoors'), { data: bucket(H.doors || []), color: '#2e9ad0', fmt: n => plural(n, 'opening') });
    FC.bars($('#hcomp'), { data: bucket(H.compressor_by || []), color: '#2e9ad0', fmt: n => plural(n, 'run') });
  }

  // ---- Stock tab ------------------------------------------------------------------------

  function renderStock() {
    const el = $('#tab-stock');
    const st = S.stock || [];
    const f = S.temps.fridge;
    const total = S.stock_total;
    let html = PUB ? `<div class="tiles">${tile('Drinks in', total, plural(st.length, 'kind'), 'hl')}</div>` : `<div class="tiles">${tile('Drinks in', total, plural(st.length, 'kind'), 'hl')}${tile('Drunk this week', S.drunk_week)}${tile('Low stock warning at', (S.fridge_settings || {}).low_stock ?? 2)}</div>
      <div class="card"><h3>Put some in</h3><form id="addf" class="addf">
        <input name="name" placeholder="Beer or drink, like Peroni" required maxlength="50">
        <select name="style"><option value="">Style (guess it)</option>${(S.styles || []).map(s => `<option value="${s.key}">${esc(s.name)}</option>`).join('')}</select>
        <input name="count" type="number" min="1" max="200" value="4" aria-label="How many">
        <input name="abv" placeholder="ABV %" inputmode="decimal" maxlength="5">
        <button class="btn">Add to the fridge</button></form></div>`;
    html += `<div class="shelf">` + (st.length ? st.map(b => {
        const dk = { other: 'lager' }[b.style] || b.style;
        const row = (S.matrix.rows || []).find(r => r.key === dk) || (S.matrix.rows || [])[0];
        const sc = row && f != null ? row.now.fridge : null;
        return `<div class="card can" data-id="${b.id}">
          <div class="canemo">${row ? row.emoji : '🍺'}</div>
          <div class="canbody"><b>${esc(b.name)}</b><div class="muted small">${esc(b.style_name)}${b.abv != null ? ' · ' + b.abv + '%' : ''}</div>
          ${sc != null ? `<div class="meter"><i style="--w:${sc}%;background:${scoreCol(sc)}"></i></div><div class="small">${sc}/100 ${words(sc)} at ${t1(f)}°C</div>` : ''}</div>
          <div class="cnt">${PUB ? `<b>${b.count}</b>` : `<button class="round" data-d="-1" aria-label="Take one out">−</button><b>${b.count}</b><button class="round" data-d="1" aria-label="Put one in">+</button>`}</div>
        </div>`;
      }).join('') : `<div class="card empty">The fridge is empty. Just a lonely lemon and a bartender.${PUB ? '' : ' Add something above.'}</div>`) + `</div>`;
    if ((S.drunk || []).length) html += `<div class="card"><h3>Drunk in the last 30 days</h3><div id="c-drunk"></div></div>`;
    el.innerHTML = html;
    if (PUB) return;
    $('#addf').addEventListener('submit', async ev => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const body = Object.fromEntries(fd.entries());
      if (!body.style) delete body.style;
      try { await post('/api/fridge/stock', body); toast(`${body.name} in. ${S.bartender} will let you know when they're cold.`); await load(); } catch (e) { toast(e.message); }
    });
    $$('.can .round').forEach(b => b.addEventListener('click', async () => {
      const id = b.closest('.can').dataset.id;
      try { await put('/api/fridge/stock/' + id, { delta: +b.dataset.d }); if (+b.dataset.d < 0) toast('Cheers! 🍻'); await load(); } catch (e) { toast(e.message); }
    }));
    if ((S.drunk || []).length) FC.bars($('#c-drunk'), { data: S.drunk.slice(0, 12).map(d => [d.name, d.count, null, d.name.slice(0, 8)]), color: '#c97a22', fmt: n => plural(n, 'drink'), labelEvery: 1 });
  }

  // ---- Ask tab ---------------------------------------------------------------------------

  function keep(size) {
    return `<svg viewBox="0 0 64 64" width="${size}" height="${size}" class="keep" aria-hidden="true">
      <rect x="10" y="4" width="44" height="56" rx="8" fill="#dcecf6"/><rect x="14" y="8" width="36" height="48" rx="5" fill="#0d2233"/>
      <path d="M19 42 q-2 -14 1 -20 q4 -9 12 -9 q8 0 12 9 q3 6 1 20z" fill="#8a4b2a"/><circle cx="32" cy="27" r="10" fill="#f2c39b"/><path d="M22 25 q3 -9 12 -9 q7 1 8 9 q-7 -1 -10 -5 q-4 4 -10 5z" fill="#8a4b2a"/>
      <circle cx="28" cy="27" r="1.6" fill="#1b1b1b" class="blink"/><circle cx="36" cy="27" r="1.6" fill="#1b1b1b" class="blink"/>
      <path d="M28 32 q4 3.5 8 0" fill="none" stroke="#b3122e" stroke-width="1.6" stroke-linecap="round"/><path d="M22 38 h20 l2 12 h-24z" fill="#fff"/><path d="M30 38 l2 5 l2 -5" fill="#b3122e"/>
      <path d="M16 12 l4 4 M18 10 v8 M14 14 h8" stroke="#7fd3ff" stroke-width="1.2"/></svg>`;
  }

  async function renderAsk() {
    const el = $('#tab-ask');
    if (!askInfo) {
      try { askInfo = await api('/api/fridgeapp/ask'); } catch (e) { askInfo = { suggestions: [], skills: [], bartender: S.bartender }; }
    }
    if (el.dataset.ready) { skillsStrip(); return; }
    el.dataset.ready = '1';
    el.innerHTML = `<div class="card askhead">${keep(72)}<div><h2>Ask the fridge</h2><p>${esc(askInfo.bartender)} is a bartender who's somehow locked in ${PUB ? 'this' : 'your'} fridge. Bossy, rude and nearly always right. Superb at cocktails, knows everything about fridges and bars, and every reading${PUB && !S.shows.stock ? '' : " and what's in stock"} too. ${PUB ? 'Ask anything about the fridge, or what to drink.' : 'Say when you take one and the stock gets updated.'}</p>
        <p class="muted small">${PUB ? (askInfo.source ? 'Questions are answered by an AI service, so don\'t type anything private.' : 'Answers come from the fridge\'s own readings.') : askInfo.source ? `Thinking with ${esc(askInfo.source.name)}${askInfo.source.model ? ' (' + esc(askInfo.source.model) + ')' : ''}` : 'No AI source set up, so the answers come from the numbers with plain rules. Choose or add one in this app\'s Settings tab for proper chat.'}</p></div></div>
      <div class="skills" id="skills"></div>
      <div class="chat" id="chat"></div>
      <div class="chips" id="sugg">${(askInfo.suggestions || []).map(s => `<button class="chip">${esc(s)}</button>`).join('')}</div>
      <form class="askf" id="askf"><input id="askq" placeholder="Ask ${esc(askInfo.bartender)} anything…" maxlength="400" autocomplete="off"><button class="btn">Ask</button></form>`;
    skillsStrip();
    drawChat();
    $$('#sugg .chip').forEach(c => c.addEventListener('click', () => ask(c.textContent)));
    $('#askf').addEventListener('submit', ev => { ev.preventDefault(); const q = $('#askq').value.trim(); if (q) ask(q); });
  }
  function skillsStrip(used) {
    const el = $('#skills');
    if (!el || !askInfo) return;
    used = used || [];
    el.innerHTML = '<span class="muted small">Skills:</span>' + (askInfo.skills || []).map(s => `<span class="skill${used.includes(s.key) ? ' on' : ''}" title="${esc(s.name)}">${s.emoji} ${esc(s.name)}</span>`).join('');
  }
  function drawChat() {
    const el = $('#chat');
    if (!el) return;
    if (!chat.length) {
      el.innerHTML = `<div class="msg them">${keep(36)}<div class="bub">Oh, finally. It's ${t1(S.temps.fridge)}°C in here and I've been waiting. What are you drinking? Quickly, and don't say “whatever”.</div></div>`;
      return;
    }
    el.innerHTML = chat.map(m => m.who === 'me' ? `<div class="msg me"><div class="bub">${esc(m.text)}</div></div>` :
      `<div class="msg them">${keep(36)}<div class="bub">${m.pending ? `<span class="typing"><i></i><i></i><i></i></span> <span class="muted small">${esc(m.step || '')}</span>` : esc(m.text).replace(/\n/g, '<br>')}
        ${m.skills && m.skills.length ? `<div class="used">${m.skills.map(s => `<span class="skill on">${s.emoji} ${esc(s.name)}</span>`).join('')}</div>` : ''}
        ${m.by && !m.pending ? `<div class="muted small">${esc(m.by)}</div>` : ''}</div></div>`).join('');
    el.scrollTop = el.scrollHeight;
    const last = el.lastElementChild;
    if (last && last.scrollIntoView) last.scrollIntoView({ block: 'nearest' });
  }
  async function ask(q) {
    $('#askq').value = '';
    const history = chat.filter(m => !m.pending && m.text).slice(-6).map(m => ({ who: m.who, text: m.text }));
    chat.push({ who: 'me', text: q });
    const reply = { who: 'them', pending: true, step: 'Polishing a glass…' };
    chat.push(reply);
    drawChat();
    try {
      const { id } = await post('/api/fridgeapp/ask', { q, history });
      for (let i = 0; i < 400; i++) {
        await new Promise(r => setTimeout(r, i < 10 ? 600 : 1500));
        const j = await api('/api/fridgeapp/ask/' + id);
        reply.step = (j.steps || []).slice(-1)[0] ? j.steps.slice(-1)[0].text : reply.step;
        reply.skills = j.skills;
        skillsStrip((j.skills || []).map(s => s.key));
        if (j.done) {
          reply.pending = false;
          reply.text = j.answer || j.error || 'No answer. Just a long stare at the cheese.';
          reply.by = j.by ? `${j.by.source}${j.by.model ? ' · ' + j.by.model : ''} · ${j.seconds}s` : '';
          if (j.changed) load();
          break;
        }
        drawChat();
      }
    } catch (e) {
      reply.pending = false;
      reply.text = "Speak up, I can't hear you through the door: " + e.message;
    }
    drawChat();
  }

  // ---- Alerts tab ------------------------------------------------------------------------

  function liveTiles() {
    const st = S.state || {};
    $$('#tab-alerts [data-live]').forEach(t => {
      const on = !!st[t.dataset.live];
      t.className = 'tile ' + (on ? 'badt' : 'goodt');
      t.querySelector('b').textContent = on ? 'NOW' : 'OK';
    });
  }

  async function renderAlerts() {
    const el = $('#tab-alerts');
    el.dataset.ready = '1';
    if (!askInfo) { try { askInfo = await api('/api/fridgeapp/ask'); } catch (e) { askInfo = { sources: [] }; } }
    const fs = S.fridge_settings || {}, as = S.settings || {};
    const st = S.state || {};
    const live = [['door', '🚪 Door left open'], ['warm', '🥵 Too warm'], ['cold', '🥶 Freezing']];
    const sw = (k, on, label, sub, group) => `<label class="sw"><input type="checkbox" data-k="${k}" data-g="${group}" ${on ? 'checked' : ''}><i></i><span><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</span></label>`;
    const num = (k, v, label, unit, group, step) => `<label class="num"><span>${esc(label)}</span><input type="number" step="${step || 0.5}" data-k="${k}" data-g="${group}" value="${v}"><em>${unit}</em></label>`;
    let html = `<div class="tiles">${live.map(([k, l]) => tile(l, st[k] ? 'NOW' : 'OK', '', st[k] ? 'badt' : 'goodt').replace('<div class="tile', `<div data-live="${k}" class="tile`)).join('')}</div>
      <div class="grid2">
      <div class="card"><h3>Alerts</h3><ul class="log">${(S.alerts || []).map(a => `<li><b>${esc(a.words)}</b> ${a.temp != null ? t1(a.temp) + '°C' : ''}<span class="muted small">${ago(a.t)}</span></li>`).join('') || '<li class="muted">No alerts yet. Lovely.</li>'}</ul></div>
      <div class="card"><h3>Notifications</h3><ul class="log">${(S.notes || []).map(n => `<li><b>${esc(n.title)}</b><span class="muted small">${ago(n.t)}</span><div class="small">${esc(n.message)}</div></li>`).join('') || '<li class="muted">None yet. Beer o\'clock is coming.</li>'}</ul></div>
      </div>
      <h2>Settings</h2>
      <div class="grid2">
      <div class="card set"><h3>Fridge alerts <span class="muted small">to your phone, and on Alexa through a smart home rule</span></h3>
        ${sw('door_alert', fs.door_alert, 'Door left open', 'A quick rise that hasn\'t come back down', 'fridge')}
        ${num('door_minutes', fs.door_minutes, 'after', 'min', 'fridge', 1)}
        ${sw('warm_alert', fs.warm_alert, 'Too warm', '', 'fridge')}
        ${num('warm_above', fs.warm_above, 'above', '°C', 'fridge')}${num('warm_minutes', fs.warm_minutes, 'for', 'min', 'fridge', 1)}
        ${sw('cold_alert', fs.cold_alert, 'Freezing', 'Cans can burst below -2°C', 'fridge')}
        ${num('cold_below', fs.cold_below, 'at or below', '°C', 'fridge')}
        ${sw('garage_alert', fs.garage_alert, 'Garage near freezing', '', 'fridge')}
        ${num('garage_below', fs.garage_below, 'at or below', '°C', 'fridge')}
        ${num('low_stock', fs.low_stock, 'Low stock at', 'drinks', 'fridge', 1)}
      </div>
      <div class="card set"><h3>Fun notifications</h3>
        ${sw('beer_oclock', as.beer_oclock, "Beer o'clock", 'Once a week, with tonight\'s pick', 'app')}
        <label class="num"><span>on</span><select data-k="beer_oclock_day" data-g="app">${LONG_DAYS.map((d, i) => `<option value="${i}" ${as.beer_oclock_day === i ? 'selected' : ''}>${d}</option>`).join('')}</select><input type="time" data-k="beer_oclock_time" data-g="app" value="${esc(as.beer_oclock_time)}"></label>
        ${sw('note_ready', as.note_ready, 'The beers are ready', 'When new stock has chilled', 'app')}
        ${sw('note_low', as.note_low, 'Last orders', 'Running low on drinks', 'app')}
        ${sw('note_hard_work', as.note_hard_work, 'Compressor working flat out', 'Running 85% of 6 hours', 'app')}
        ${sw('note_door_record', as.note_door_record, 'New door record', '', 'app')}
        ${sw('note_garage_tip', as.note_garage_tip, 'The garage is colder than the fridge', '', 'app')}
      </div>
      <div class="card set"><h3>The bartender and the compressor</h3>
        <label class="num wide"><span>Bartender's name</span><input data-k="bartender" data-g="app" value="${esc(as.bartender)}" maxlength="24" enterkeyhint="done" autocomplete="off"></label>
        ${num('watts', as.watts, 'Compressor power', 'W', 'app', 5)}
        ${num('price', as.price, 'Electricity price', 'p/kWh', 'app', 0.1)}
      </div>
      <div class="card set"><h3>Sensors</h3>
        <label class="num wide"><span>Fridge reading</span><select data-k="fridge" data-g="fridge"><option value="">Find by name</option>${(S.readings || []).map(r => `<option value="${esc(r.id)}" ${fs.fridge === r.id ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}</select></label>
        <label class="num wide"><span>Garage reading</span><select data-k="garage" data-g="fridge"><option value="">Find by name</option>${(S.readings || []).map(r => `<option value="${esc(r.id)}" ${fs.garage === r.id ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}</select></label>
        <p class="muted small">Fridge and garage come from Extra readings in the security app (Weather tab). The garden is the Sonoff switch's temperature. Install this page as its own app from the browser menu (Install app / Add to Home screen).</p>
        <a class="btn ghost" href="/#tab=weather">Open Extra readings</a>
      </div>
      <div class="card set aicard" id="aicard"><h3>AI for Ask the fridge</h3><div class="muted small">Loading…</div></div>
      </div>`;
    el.innerHTML = html;
    aiCard();
    const bn = $('#tab-alerts [data-k="bartender"]');
    bn.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); bn.blur(); } });
    $$('#tab-alerts [data-k]').forEach(inp => inp.addEventListener('change', async () => {
      const k = inp.dataset.k;
      let v = inp.type === 'checkbox' ? inp.checked : inp.value;
      if (inp.type === 'number' || k === 'beer_oclock_day') v = +v;
      try {
        await put(inp.dataset.g === 'fridge' ? '/api/fridge/settings' : '/api/fridgeapp/settings', { [k]: v });
        const g = inp.dataset.g === 'fridge' ? S.fridge_settings : S.settings;
        if (g) g[k] = v;
        if (k === 'bartender') { S.bartender = v; forgetAsk(); }
        toast(k === 'bartender' ? `Saved: the bartender is now ${v}` : 'Saved');
      } catch (e) { toast(e.message); }
    }));
  }

  function forgetAsk() {
    askInfo = null;
    $('#tab-ask').dataset.ready = '';
  }

  // The AI the bartender thinks with: pick one of the security app's AI services, or add one here.
  async function aiCard() {
    const box = $('#aicard');
    let A;
    try { A = await api('/api/ai'); } catch (e) { box.innerHTML = `<h3>AI for Ask the fridge</h3><p class="muted">${esc(e.message)}</p>`; return; }
    const as = S.settings || {};
    const kinds = A.kinds || {};
    const srcs = A.sources || [];
    const order = Object.keys(kinds).filter(k => !kinds[k].retired).sort((a, b) => (kinds[b].free ? 1 : 0) - (kinds[a].free ? 1 : 0));
    box.innerHTML = `<h3>AI for Ask the fridge</h3>
      <label class="num wide"><span>The bartender uses</span><select id="ai-use">
        <option value="">Same as the security app's Ask AI</option>
        ${srcs.map(s => `<option value="${esc(s.id)}" ${as.ai_source === s.id ? 'selected' : ''}>${esc(s.name || s.id)}${(kinds[s.kind] || {}).retired ? ' (shut down)' : s.model ? ' (' + esc(s.model) + ')' : ''}</option>`).join('')}
      </select></label>
      <p class="muted small">${srcs.length ? `${srcs.length} AI service${srcs.length === 1 ? '' : 's'} set up.` : 'No AI services set up yet, so the bartender answers from the numbers with plain rules.'} Keys are kept on the PC and never shown again.</p>
      <details class="addai"${srcs.length ? '' : ' open'}><summary>Add an AI service</summary>
        <label class="num wide"><span>Service</span><select id="ai-kind">${order.map(k => `<option value="${k}">${esc(kinds[k].label)}${kinds[k].free ? ' (free)' : ''}</option>`).join('')}</select></label>
        <p class="muted small" id="ai-blurb"></p>
        <label class="num wide" id="ai-keyrow"><span>API key</span><input id="ai-key" type="password" autocomplete="off" placeholder="Paste the key"></label>
        <label class="num wide" id="ai-urlrow"><span>Address</span><input id="ai-url" autocomplete="off"></label>
        <label class="num wide"><span>Model</span><span id="ai-modelbox" style="display:contents"></span></label>
        <div class="row"><button class="btn" id="ai-save" type="button">Test and save</button><button class="btn ghost" id="ai-load" type="button">Load models</button><span class="small" id="ai-msg"></span></div>
      </details>
      <a class="btn ghost" href="/#tab=ai">All AI settings in the security app</a>`;
    const kindSel = $('#ai-kind');
    // The Model box takes any name; once the service's own list is loaded it becomes a pick list.
    let turn = 0;       // a newer load, service or save makes an older load's answer out of date
    const blank = () => (kinds[kindSel.value] || {}).auto ? 'Picked for you' : 'Choose a model';
    const modelBox = models => {
      const was = $('#ai-model') ? $('#ai-model').value.trim() : '';
      $('#ai-modelbox').innerHTML = models
        ? `<select id="ai-model"><option value="">${blank()}</option>${models.map(m => `<option>${esc(m)}</option>`).join('')}</select>`
        : `<input id="ai-model" autocomplete="off" placeholder="${(kinds[kindSel.value] || {}).auto ? 'Blank: picked for you' : 'Model name'}">`;
      if (models && models.includes(was)) $('#ai-model').value = was;
    };
    const typed = () => {
      const k = kindSel.value;
      const body = { kind: k, name: kinds[k].label.replace(/ \(.*\)$/, ''), model: $('#ai-model').value.trim() };
      if (kinds[k].needs_key) body.api_key = $('#ai-key').value.trim();
      else body.base_url = $('#ai-url').value.trim();
      return body;
    };
    const loadModels = async () => {
      const mine = ++turn, msg = $('#ai-msg'), body = typed();
      if (kinds[body.kind].needs_key && !body.api_key) { msg.textContent = 'Paste the API key first.'; return; }
      msg.textContent = 'Loading models…';
      try {
        const r = await post('/api/ai/sources/models', body);
        if (mine !== turn) return;
        if (r.models.length) modelBox(r.models);
        msg.textContent = r.models.length ? `${r.models.length} models found. Pick one above${kinds[body.kind].auto ? ', or leave it as it is' : ''}.` : 'No models found.';
      } catch (e) { if (mine === turn) msg.textContent = e.message; }
    };
    $('#ai-load').addEventListener('click', loadModels);
    $('#ai-key').addEventListener('change', () => { if ($('#ai-key').value.trim()) loadModels(); });
    const showKind = () => {
      const k = kinds[kindSel.value] || {};
      turn++;
      modelBox();
      $('#ai-msg').textContent = '';
      $('#ai-key').value = '';
      $('#ai-blurb').innerHTML = esc(k.blurb || '') + (k.key_url ? ` <a href="${esc(k.key_url)}" target="_blank" rel="noopener">Get a key</a>` : '') + (k.limits ? `<br>${esc(k.limits)}` : '');
      $('#ai-keyrow').style.display = k.needs_key ? '' : 'none';
      $('#ai-urlrow').style.display = k.needs_key ? 'none' : '';
      $('#ai-url').value = k.base_url || '';
    };
    kindSel.value = kinds.gemini ? 'gemini' : order[0];
    kindSel.addEventListener('change', showKind);
    showKind();
    $('#ai-use').addEventListener('change', async ev => {
      try { await put('/api/fridgeapp/settings', { ai_source: ev.target.value }); S.settings.ai_source = ev.target.value; forgetAsk(); toast('Saved'); }
      catch (e) { toast(e.message); }
    });
    $('#ai-save').addEventListener('click', async () => {
      const msg = $('#ai-msg'), body = typed();
      turn++;
      if (kinds[body.kind].needs_key && !body.api_key) { msg.textContent = 'Paste the API key first.'; return; }
      msg.textContent = 'Testing…';
      try {
        await post('/api/ai/sources/test', body);
        const saved = await post('/api/ai/sources', body);
        await put('/api/fridgeapp/settings', { ai_source: saved.id });
        S.settings.ai_source = saved.id;
        forgetAsk();
        toast(`${S.bartender} is now thinking with ${saved.name}`);
        aiCard();
      } catch (e) { msg.textContent = e.message; }
    });
  }

  // ---- start -----------------------------------------------------------------------------

  // Redraw the charts when the window gets wider or narrower, but not when a phone's keyboard opens
  // (only the height changes) or while someone is typing or choosing.
  let lastW = window.innerWidth;
  window.addEventListener('resize', () => {
    clearTimeout(render.h);
    render.h = setTimeout(() => {
      if (Math.abs(window.innerWidth - lastW) < 40) return;
      lastW = window.innerWidth;
      const a = document.activeElement;
      if (a && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName)) return;
      if (['bar', 'stats', 'history'].includes(tab)) render();
    }, 250);
  });
  const start = (location.hash || '').replace('#', '');
  if (start && $('#tab-' + start)) tab = start;
  $$('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  $$('.tab').forEach(s => s.classList.toggle('on', s.id === 'tab-' + tab));
  // Inside the phone app: dark status and navigation bars to match.
  try { if (window.HomeCamera && window.HomeCamera.setBars) window.HomeCamera.setBars(false); } catch (e) { /* older app */ }
  load().then(schedule);
  if (!PUB && 'serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
    try { navigator.serviceWorker.register('/fridge/sw.js', { scope: '/fridge/' }).catch(() => {}); } catch (e) { /* not offered */ }
  }
})();
