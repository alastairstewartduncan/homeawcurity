'use strict';
// More on the Weather tab (wxinsights.py): garden jobs, the garden against the Met Office forecast and the
// nearest weather station, the camera's rain gauge, on this day, and weather warnings spoken on Alexa.
// Scrape the windscreen (windscreen.py) goes first.
// weather.js calls window.wxMoreInto(top, settings) on each render with two empty holders.
// Uses api, esc, toast from app.js. Charts are plain SVG.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const fT = (v) => v == null ? '–' : `${Number(v).toFixed(1)}°C`;
  const hm = (m) => { if (m == null) return '–'; m = Math.round(m); return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`; };
  const dayL = (d, o) => new Date(d + 'T12:00:00').toLocaleDateString('en-GB', o || {weekday: 'short', day: 'numeric', month: 'short'});
  const signed = (v) => v == null ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(1)}°`;
  const STATE = {do: ['Do it', 'bad'], wait: ['Wait', 'warn'], go: ['Good to go', 'good'], no: ['Not needed', 'off']};

  const tip = document.querySelector('.st-tip') || (() => { const t = h('<div class="st-tip" role="status" hidden></div>'); document.body.appendChild(t); return t; })();
  function wireTips(root) {
    root.querySelectorAll('[data-tip]').forEach(m => {
      const on = (e) => {
        tip.innerHTML = m.getAttribute('data-tip'); tip.hidden = false;
        const p = e.touches ? e.touches[0] : e, r = tip.getBoundingClientRect();
        let x = p.clientX + 14, y = p.clientY + 14;
        if (x + r.width > innerWidth - 8) x = p.clientX - r.width - 14;
        if (y + r.height > innerHeight - 8) y = p.clientY - r.height - 14;
        tip.style.left = Math.max(8, x) + 'px'; tip.style.top = Math.max(8, y) + 'px';
      };
      m.addEventListener('mousemove', on); m.addEventListener('touchstart', on, {passive: true});
      m.addEventListener('mouseleave', () => { tip.hidden = true; });
    });
  }

  // ---------- cards ----------
  function jobsCard(J) {
    if (!J || !J.length) return null;
    return h(`<div class="card wide wm-jobs"><h2>Garden jobs</h2>
      <ul>${J.map(j => { const [l, c] = STATE[j.state] || STATE.no; return `<li class="${esc(j.state)}"><div><b>${esc(j.title)}</b><p class="muted">${esc(j.text)}</p></div><span class="wm-pill ${c}">${l}</span></li>`; }).join('')}</ul>
      <p class="hint">Worked out from the garden sensor, the rain the camera saw and the Met Office forecast (Settings › Your area, with a DataHub key, makes these much better).</p></div>`);
  }

  // Scrape the windscreen: will the car be iced over, when to go out, and the few settings.
  function screenCard(W) {
    const s = W.settings, o = W.outlook, L = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
    const full = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
    const when = o ? (o.tomorrow ? 'tomorrow' : 'this morning') : '', t = o ? Math.round(o.at_leave) + 0 : 0;
    let head, sub, tone = '';
    if (!o) {
      head = 'Nothing to go by yet';
      sub = W.forecast_key ? 'Waiting for the Met Office forecast.' : 'Add a free Met Office DataHub key in Settings › Your area. Without one it uses the barbecue outlook forecast, or the garden sensor once that has a few nights logged.';
    } else if (o.icy) {
      tone = 'icy';
      head = o.drive ? `Go out by ${o.go_out} ${when}` : `Icy ${when}, but not a day you drive`;
      sub = `About ${t}°C at ${o.leave_at} (${o.why}). Allow around ${o.minutes} minutes to clear the windscreen.${o.source === 'garden' ? '' : ` From ${o.source}.`}`;
    } else {
      head = `No scraping ${when}`;
      sub = `About ${t}°C at ${o.leave_at}, ${o.source === 'garden' ? 'going by how the garden usually cools overnight' : `going by ${o.source}`}.`;
    }
    const card = h(`<div class="card wide wm-screen"><h2>Scrape the windscreen</h2>
      <div class="wm-screen-now ${tone}"><b>${esc(head)}</b><p class="muted">${esc(sub)}</p></div>
      <label class="check"><input type="checkbox" class="ws-on"> Warn the phones the evening before</label>
      <div class="st-row"><label class="check">I leave at <input type="time" class="ws-leave" min="04:00" max="12:00"></label>
        <label class="check">Warn me at <input type="time" class="ws-warn" min="15:00" max="22:00"></label></div>
      <div class="muted small">Days you drive</div>
      <div class="wm-days" role="group" aria-label="Days you drive">${L.map((l, i) => `<button type="button" data-d="${i}" aria-label="${full[i]}">${l}</button>`).join('')}</div>
      <p class="hint">One warning for each frost: this replaces "Frost likely tonight", and the garden frost alert stays quiet for a frost you've already been told about. The minutes are a rule of thumb.</p></div>`);
    const save = async (body) => {
      try { const n = await api('/api/windscreen', {method: 'PUT', body: JSON.stringify(body)}); toast('Saved'); card.replaceWith(screenCard(n)); }
      catch (e) { toast(e.message); card.replaceWith(screenCard(W)); }
    };
    const on = q('.ws-on', card), lv = q('.ws-leave', card), wa = q('.ws-warn', card);
    on.checked = s.enabled; lv.value = s.leave_at; wa.value = s.warn_at;
    on.addEventListener('change', () => save({enabled: on.checked}));
    lv.addEventListener('change', () => { if (lv.value) save({leave_at: lv.value}); });
    wa.addEventListener('change', () => { if (wa.value) save({warn_at: wa.value}); });
    card.querySelectorAll('.wm-days button').forEach(b => {
      const d = Number(b.dataset.d), has = s.days.includes(d);
      b.classList.toggle('on', has); b.setAttribute('aria-pressed', has);
      b.addEventListener('click', () => save({days: has ? s.days.filter(x => x !== d) : s.days.concat(d)}));
    });
    return card;
  }

  function lineChart(series, height) {
    series = series.filter(s => s.pts.length > 1);
    if (!series.length) return '<p class="muted">Readings show here once the forecast and the garden sensor have a few hours logged.</p>';
    const all = series.flatMap(s => s.pts), ts = all.map(p => p[0]), vs = all.map(p => p[1]);
    const t0 = Math.min(...ts), t1 = Math.max(...ts), lo = Math.floor(Math.min(...vs) - 1), hi = Math.ceil(Math.max(...vs) + 1);
    const W = 720, H = height || 220, L = 34, R = 8, T = 8, B = 22;
    const x = (t) => L + (t - t0) / ((t1 - t0) || 1) * (W - L - R), y = (v) => H - B - (v - lo) / ((hi - lo) || 1) * (H - B - T);
    const step = Math.max(1, Math.ceil((hi - lo) / 5));
    let g = '';
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 5}" y="${y(v) + 4}" text-anchor="end">${v}°</text>`;
    const first = new Date(t0 * 1000); first.setMinutes(0, 0, 0); first.setHours(Math.ceil(first.getHours() / 12) * 12);
    for (let t = first.getTime() / 1000; t <= t1; t += 12 * 3600) {
      const d = new Date(t * 1000);
      g += `<text class="axis" x="${x(t)}" y="${H - 5}" text-anchor="middle">${d.getHours() === 0 ? d.toLocaleDateString('en-GB', {weekday: 'short'}) : '12:00'}</text>`;
    }
    const now = Date.now() / 1000;
    if (now > t0 && now < t1) g += `<line x1="${x(now)}" x2="${x(now)}" y1="${T}" y2="${H - B}" class="wm-now"/>`;
    const near = (pts, t) => { let b = null; for (const p of pts) if (Math.abs(p[0] - t) <= 1800 && (!b || Math.abs(p[0] - t) < Math.abs(b[0] - t))) b = p; return b; };
    let hits = '';
    const bw = Math.max(2, (W - L - R) / ((t1 - t0) / 3600 || 1));
    for (let t = Math.ceil(t0 / 3600) * 3600; t <= t1; t += 3600) {
      const rows = series.map(s => { const p = near(s.pts, t); return p ? `${esc(s.label)}: <b>${fT(p[1])}</b>` : ''; }).filter(Boolean);
      if (rows.length) hits += `<rect fill="transparent" x="${(x(t) - bw / 2).toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${H - B - T}" data-tip="${esc(`<b>${new Date(t * 1000).toLocaleString('en-GB', {weekday: 'short', hour: '2-digit', minute: '2-digit'})}</b><br>${rows.join('<br>')}`)}"/>`;
    }
    return `<svg class="st-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Garden temperature against the forecast">${g}
      ${series.map(s => `<path d="${s.pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('')}" class="wm-line ${s.cls}" fill="none"/>`).join('')}${hits}</svg>
      <div class="wm-key">${series.map(s => `<span><i class="${s.cls}"></i>${esc(s.label)}</span>`).join('')}</div>`;
  }

  function cmpCard(C) {
    if (!C) return null;
    const N = C.now || {}, tiles = [];
    if (N.garden) tiles.push(['Your garden', fT(N.garden.temp), N.garden.hum == null ? '' : Math.round(N.garden.hum) + '% humidity']);
    if (N.forecast) tiles.push(['Met Office said', fT(N.forecast.temp), `${N.forecast.words || ''}${N.forecast.rain != null ? ` · ${Math.round(N.forecast.rain)}% rain` : ''}`]);
    if (N.station) tiles.push([(C.station && C.station.name) || 'Weather station', fT(N.station.temp),
      `${N.station.words || ''}${N.station.wind != null ? ` · wind ${Math.round(N.station.wind)} mph` : ''}${N.station.mslp != null ? ` · ${Math.round(N.station.mslp)} hPa` : ''}`]);
    if (N.garden && N.forecast && N.garden.temp != null && N.forecast.temp != null) tiles.push(['Difference', signed(N.garden.temp - N.forecast.temp), 'Garden against the forecast']);
    const S = C.score, days = (C.days || []).slice().reverse();
    const why = [];
    if (!C.has_forecast) why.push('Add a free Met Office DataHub key in Settings › Your area to compare with the forecast.');
    if (!C.has_station) why.push('Add a Land Observations key below to see the nearest official weather station too.');
    if (C.error) why.push('Weather station: ' + C.error + '.');
    const card = h(`<div class="card wide"><h2>Garden against the Met Office</h2>
      ${tiles.length ? `<div class="st-tiles small wx-tiles">${tiles.map(([k, v, s]) => `<div class="st-tile"><span class="muted">${esc(k)}</span><b>${esc(v)}</b><span class="muted small">${esc(s)}</span></div>`).join('')}</div>` : ''}
      ${lineChart([{pts: C.garden || [], label: 'Garden', cls: 'g'}, {pts: C.forecast_past || [], label: 'Forecast', cls: 'f'},
        {pts: C.forecast_ahead || [], label: 'Forecast ahead', cls: 'fa'}, {pts: C.station_series || [], label: (C.station && C.station.name) || 'Weather station', cls: 's'}])}
      ${S ? `<h3>How often the forecast was right</h3><ul class="wm-list">${S.words.map(w => `<li>${esc(w)}</li>`).join('')}</ul>` :
        (C.has_forecast ? '<p class="hint">How often the forecast is right builds up from tomorrow: each evening\'s forecast is checked against the next day in the garden.</p>' : '')}
      ${why.length ? `<p class="hint">${why.map(esc).join(' ')}</p>` : ''}
      ${days.length ? `<details class="st-table"><summary>Day by day</summary><table><thead><tr><th>Day</th><th>Forecast high</th><th>Garden high</th><th>Forecast low</th><th>Garden low</th><th>Rain chance</th><th>Rain seen</th><th>Station</th></tr></thead><tbody>
        ${days.map(r => `<tr><td>${esc(dayL(r.day))}</td><td>${fT(r.fc_high)}</td><td>${fT(r.high)}</td><td>${fT(r.fc_low)}</td><td>${fT(r.low)}</td><td>${r.fc_rain == null ? '–' : Math.round(r.fc_rain) + '%'}</td><td>${hm(r.rain)}</td><td>${r.st_high == null ? '–' : `${fT(r.st_low)} to ${fT(r.st_high)}`}</td></tr>`).join('')}</tbody></table></details>` : ''}</div>`);
    return card;
  }

  function bars(items, o) {
    if (!items.length) return '';
    const W = 720, H = o.height || 150, L = 40, R = 6, T = 8, B = 20;
    const max = Math.max(10, ...items.map(i => (i.v || 0) + (i.v2 || 0)));
    const bw = (W - L - R) / items.length, y = (v) => (H - B) - v / max * (H - B - T);
    const every = Math.ceil(items.length / 14);
    let g = [0, max / 2, max].map(v => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 5}" y="${y(v) + 4}" text-anchor="end">${o.fmt(v)}</text>`).join('');
    g += items.map((it, i) => {
      const x0 = L + i * bw + bw * .12, w = Math.max(1, bw * .76), h1 = (H - B) - y(it.v || 0), h2 = (H - B) - y(it.v2 || 0);
      return `<g data-tip="${esc(it.tip)}"><rect fill="transparent" x="${L + i * bw}" y="${T}" width="${bw}" height="${H - B - T}"/>
        <rect class="rain" x="${x0.toFixed(1)}" y="${(H - B - h1).toFixed(1)}" width="${w.toFixed(1)}" height="${Math.max(0, h1).toFixed(1)}" rx="2"/>
        ${it.v2 ? `<rect class="snow" x="${x0.toFixed(1)}" y="${(H - B - h1 - h2).toFixed(1)}" width="${w.toFixed(1)}" height="${h2.toFixed(1)}" rx="2"/>` : ''}
        ${i % every === 0 ? `<text class="axis" x="${(L + i * bw + bw / 2).toFixed(1)}" y="${H - 5}" text-anchor="middle">${esc(it.label)}</text>` : ''}</g>`;
    }).join('');
    return `<svg class="st-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.aria)}">${g}</svg>`;
  }

  function rainCard(R) {
    if (!R || !(R.days || []).length) return null;
    const tiles = [];
    if (R.now) tiles.push([R.now.kind === 'dry' ? 'Dry spell' : 'Wet spell', `${R.now.days} day${R.now.days === 1 ? '' : 's'}`, 'since ' + dayL(R.now.from)]);
    if (R.this_month) tiles.push(['This month', hm(R.this_month.rain), `${R.this_month.wet_days} wet day${R.this_month.wet_days === 1 ? '' : 's'}`]);
    if (R.longest_dry) tiles.push(['Longest dry spell', `${R.longest_dry.days} days`, `${dayL(R.longest_dry.from)} to ${dayL(R.longest_dry.to)}`]);
    if (R.wettest) tiles.push(['Wettest day', hm(R.wettest.rain), dayL(R.wettest.day)]);
    const H = R.hours || [];
    return h(`<div class="card wide"><h2>Rain gauge</h2>
      <div class="st-tiles small wx-tiles">${tiles.map(([k, v, s]) => `<div class="st-tile"><span class="muted">${esc(k)}</span><b>${esc(v)}</b><span class="muted small">${esc(s)}</span></div>`).join('')}</div>
      <h3>Each day</h3>${bars(R.days.map(d => ({label: dayL(d.day, {day: 'numeric'}), v: d.rain, v2: d.snow, tip: `<b>${dayL(d.day)}</b><br>Rain ${hm(d.rain)}${d.snow ? `<br>Snow ${hm(d.snow)}` : ''}`})), {fmt: hm, aria: 'Rain each day'})}
      ${(R.months || []).length > 1 ? `<h3>Each month</h3>${bars(R.months.map(m => ({label: new Date(m.month + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'short'}), v: m.rain, v2: m.snow, tip: `<b>${esc(m.month)}</b><br>Rain ${hm(m.rain)} on ${m.wet_days} days${m.snow ? `<br>Snow ${hm(m.snow)}` : ''}`})), {fmt: (v) => Math.round(v / 60) + 'h', aria: 'Rain each month'})}` : ''}
      ${H.some(v => v) ? `<h3>When it rains (last 90 days)</h3>${bars(H.map((v, i) => ({label: String(i).padStart(2, '0'), v, tip: `<b>${String(i).padStart(2, '0')}:00</b><br>${hm(v)} of rain`})), {fmt: hm, height: 120, aria: 'Rain by hour'})}` : ''}
      <p class="hint">The camera can't weigh rain, so this is minutes of rain seen falling, not millimetres. A day counts as wet from 10 minutes.</p></div>`);
  }

  function otdCard(O) {
    if (!O) return null;
    const rows = (O.years || []).concat(O.looking_back || []);
    const note = !(O.years || []).length && O.first_anniversary ? `<p class="hint">The log began on ${esc(dayL(O.first, {day: 'numeric', month: 'long', year: 'numeric'}))}, so "a year ago today" starts on ${esc(dayL(O.first_anniversary, {day: 'numeric', month: 'long', year: 'numeric'}))}.</p>` : '';
    if (!rows.length && !note) return null;
    return h(`<div class="card wide"><h2>On this day</h2>
      <ul class="wx-rec">${rows.map(r => `<li><span class="muted">${esc(r.label)} · ${esc(dayL(r.day, {day: 'numeric', month: 'short', year: 'numeric'}))}</span>
        <b>${r.low != null ? `${fT(r.low)} to ${fT(r.high)}` : esc(r.words || '–')}</b>
        <span class="muted small">${esc([r.words, r.sun != null ? hm(r.sun) + ' sun' : '', r.rain ? hm(r.rain) + ' rain' : '', r.snow ? hm(r.snow) + ' snow' : ''].filter(Boolean).join(' · '))}${r.vs_today != null && Math.abs(r.vs_today) >= .5 ? ` · today ${signed(r.vs_today)}` : ''}</span></li>`).join('')}</ul>${note}</div>`);
  }

  function settingsCard(M) {
    const s = M.settings || {}, said = M.said || [];
    const card = h(`<div class="card wide"><h2>Met Office station and spoken warnings</h2>
      <div class="st-row"><label class="check"><input type="checkbox" class="wm-cmp"> Compare the garden with the Met Office</label>
        <label class="check"><input type="checkbox" class="wm-jobs-on"> Show garden jobs on the website</label></div>
      <div class="st-row"><label class="check" style="flex:1">Land Observations key <input class="wm-key" type="password" autocomplete="off" placeholder="${s.saved && s.saved.obs_key ? 'Saved (type to change)' : 'Optional'}" style="width:100%"></label></div>
      <p class="hint">The nearest official weather station's readings need a free Land Observations key from the
        <a href="${esc(s.page || 'https://datahub.metoffice.gov.uk/')}" target="_blank" rel="noopener">Met Office DataHub</a> (sign up, subscribe to the free Land Observations plan, copy its key).
        ${s.located ? '' : 'Set your postcode in Settings › Your area first.'}${M.station_checked ? ` Last read ${esc(new Date(M.station_checked).toLocaleString('en-GB', {weekday: 'short', hour: '2-digit', minute: '2-digit'}))}.` : ''}</p>
      <h3>Say weather warnings on Alexa</h3>
      <div class="st-row"><label class="check"><input type="checkbox" class="wm-voice"> Speak warnings on</label>
        <select class="wm-spk"><option value="">Pick an Echo…</option>${(s.speakers || []).map(d => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join('')}</select>
        <button class="wm-try">Try it</button></div>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="wm-w"> Met Office warnings</label>
        <label class="check"><input type="checkbox" class="wm-f"> Frost tonight, below <input type="number" class="wm-fb num" min="-10" max="10" step="0.5">°C</label>
        <label class="check"><input type="checkbox" class="wm-s"> Gales, gusts from <input type="number" class="wm-g num" min="20" max="100" step="5"> mph</label>
        <label class="check"><input type="checkbox" class="wm-sn"> Snow (and the first snow of the winter)</label></div>
      <div class="st-row"><label class="check">Quiet from <input type="time" class="wm-qf"></label><label class="check">until <input type="time" class="wm-qt"></label></div>
      <p class="hint">Each warning is said once, on the Echo picked (a Voice Monkey announce link from Settings › Smart home). In the quiet hours nothing is said; anything still true is said when they end.
        ${(s.speakers || []).length ? '' : '<b>No announce links saved yet:</b> add one in Smart home first.'}</p>
      ${M.errors && M.errors.voice ? `<p class="hint">⚠ ${esc(M.errors.voice)}</p>` : ''}
      ${said.length ? `<details><summary class="muted">Said lately</summary><ul class="wm-list">${said.map(x => `<li><span class="muted">${esc(new Date(x.at).toLocaleString('en-GB', {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}))}</span> ${esc(x.text)}</li>`).join('')}</ul></details>` : ''}</div>`);
    const F = {compare: ['.wm-cmp', 'checked'], jobs: ['.wm-jobs-on', 'checked'], voice: ['.wm-voice', 'checked'], speaker: ['.wm-spk', 'value'],
      warnings: ['.wm-w', 'checked'], frost: ['.wm-f', 'checked'], frost_below: ['.wm-fb', 'value'], storm: ['.wm-s', 'checked'], gust_mph: ['.wm-g', 'value'],
      snow: ['.wm-sn', 'checked'], quiet_from: ['.wm-qf', 'value'], quiet_to: ['.wm-qt', 'value']};
    for (const [k, [sel, prop]] of Object.entries(F)) {
      const el = q(sel, card); el[prop] = s[k] == null ? (prop === 'checked' ? false : '') : s[k];
      el.addEventListener('change', async () => {
        let v = el[prop]; if (k === 'frost_below' || k === 'gust_mph') v = Number(v);
        try { await api('/api/weather/more/settings', {method: 'PUT', body: JSON.stringify({[k]: v})}); toast('Saved'); }
        catch (e) { toast(e.message); }
      });
    }
    const key = q('.wm-key', card);
    key.addEventListener('change', async () => {
      try { await api('/api/weather/more/settings', {method: 'PUT', body: JSON.stringify({obs_key: key.value.trim()})}); key.value = ''; toast('Saved: looking for the nearest station'); setTimeout(() => window.loadWeather && window.loadWeather(), 4000); }
      catch (e) { toast(e.message); }
    });
    q('.wm-try', card).addEventListener('click', async () => {
      try { await api('/api/weather/more/say', {method: 'POST', body: JSON.stringify({})}); toast('Sent to Alexa'); }
      catch (e) { toast(e.message); }
    });
    return card;
  }

  window.wxMoreInto = async function (top, set) {
    let M;
    try { top.appendChild(screenCard(await api('/api/windscreen'))); } catch (e) { /* the rest still shows */ }
    try { M = await api('/api/weather/more'); } catch (e) { top.appendChild(h(`<div class="card wide muted">${esc(e.message)}</div>`)); return; }
    [jobsCard(M.jobs), cmpCard(M.compare), rainCard(M.rain), otdCard(M.onthisday)].forEach(c => { if (c) top.appendChild(c); });
    set.appendChild(settingsCard(M));
    wireTips(top);
  };
})();
