'use strict';
// The Stats tab: busiest times, visitors per day, hot spots, system health and the weekly report.
// On phones it opens from the "Who's been" tab (Who's been | Stats), so the bottom bar keeps six tabs.
// Uses $, api, esc, toast, fmtBytes and showTab from app.js. Charts are drawn here as plain SVG and HTML.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const st = {days: 7, camera: '', heat: 'people', climateHours: 24, climateEnd: 0};
  let data = null, health = null, wrap = null, climate = null, area = null;

  const hourName = (hr) => `${String(hr).padStart(2, '0')}:00`;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;
  const dayLabel = (d) => new Date(d + 'T12:00:00').toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'});
  const narrow = () => matchMedia('(max-width: 760px)').matches;

  // ---------- tooltip (one for every chart) ----------
  const tip = h('<div class="st-tip" role="status" hidden></div>');
  document.body.appendChild(tip);
  function showTip(e, html) {
    tip.innerHTML = html; tip.hidden = false;
    const pt = e.touches ? e.touches[0] : e;
    const r = tip.getBoundingClientRect();
    let x = pt.clientX + 14, y = pt.clientY + 14;
    if (x + r.width > innerWidth - 8) x = pt.clientX - r.width - 14;
    if (y + r.height > innerHeight - 8) y = pt.clientY - r.height - 14;
    tip.style.left = Math.max(8, x) + 'px'; tip.style.top = Math.max(8, y) + 'px';
  }
  const hideTip = () => { tip.hidden = true; };
  function hover(el, html) {
    el.addEventListener('mousemove', (e) => showTip(e, html()));
    el.addEventListener('mouseleave', hideTip);
    el.addEventListener('touchstart', (e) => showTip(e, html()), {passive: true});
  }
  document.addEventListener('scroll', hideTip, true);

  // ---------- loading ----------
  async function load() {
    wrap = $('#stats'); if (!wrap) return;
    if (!wrap.children.length) wrap.innerHTML = '<div class="card wide muted">Working out the stats…</div>';
    try {
      [data, health, area] = await Promise.all([
        api(`/api/stats?${new URLSearchParams({days: st.days, camera: st.camera})}`),
        api('/api/stats/health'),
        api('/api/area').catch(() => null)]);
    } catch (e) { wrap.innerHTML = `<div class="card wide">${esc(e.message)}</div>`; return; }
    render();
  }
  window.loadStats = load;

  function render() {
    wrap.innerHTML = '';
    const areaCard = window.areaStatsCard ? window.areaStatsCard(area) : null;
    // Garden temperature lives in the Weather tab now (weather.js asks for it with window.gardenCardsInto).
    wrap.append(toolbar(), tiles(), ...(areaCard ? [areaCard] : []), heatCard(), visitorsCard(), ...(data.accuracy ? [accuracyCard()] : []),
      hotSpotsCard(), healthCard(), weeklyCard(), monthlyCard());
  }

  let resizeTimer = null;
  addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (data && wrap && !$('#tab-stats').classList.contains('hidden')) render(); }, 200);
  });

  // ---------- period and camera ----------
  function toolbar() {
    const cams = data.cameras.length > 1
      ? `<select class="st-cam" aria-label="Camera"><option value="">All cameras</option>${data.cameras.map(c =>
        `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}</select>` : '';
    const bar = h(`<div class="card wide st-bar">
      <div><h2>Stats</h2><p class="muted">${esc(dayLabel(data.from))} to ${esc(dayLabel(data.to))}</p></div>
      <div class="st-controls">
        <div class="seg st-days" role="group" aria-label="Period">
          <button data-d="7">7 days</button><button data-d="30">30 days</button><button data-d="90">90 days</button>
        </div>${cams}
      </div></div>`);
    qa('.st-days button', bar).forEach(b => {
      b.classList.toggle('active', +b.dataset.d === st.days);
      b.addEventListener('click', () => { st.days = +b.dataset.d; load(); });
    });
    const sel = q('.st-cam', bar);
    if (sel) { sel.value = st.camera; sel.addEventListener('change', () => { st.camera = sel.value; load(); }); }
    return bar;
  }

  // ---------- headline numbers ----------
  function tiles() {
    const t = data.totals, b = data.busiest;
    const items = [
      ['Visitors', t.people, 'People seen on camera'],
      ...(data.face_recognition ? [['Strangers', t.stranger, 'People not recognised as family']] : []),
      ['Vehicles', t.vehicle, 'Vehicles that stopped'],
      ['Parcels', t.parcel, 'Parcels left'],
      ['Recordings', t.activity, 'Times recording started'],
    ];
    const card = h(`<div class="card wide st-tiles">${items.map(([k, v, title]) =>
      `<div class="st-tile" title="${esc(title)}"><span class="muted">${k}</span><b>${v.toLocaleString()}</b></div>`).join('')}
      <div class="st-tile busiest" title="When the most ${b && b.of === 'people' ? 'people came' : 'recordings started'}">
        <span class="muted">Busiest time</span><b>${b ? `${esc(b.weekday.slice(0, 3))} ${hourName(b.hour)}` : '–'}</b></div></div>`);
    return card;
  }

  // ---------- busiest times: week by hour ----------
  function heatCard() {
    const card = h(`<div class="card wide"><div class="st-head"><h2>Busiest times</h2>
      <div class="seg st-heat-kind" role="group" aria-label="Count">
        <button data-k="people">People</button><button data-k="activity">All recordings</button></div></div>
      <div class="st-week"></div>
      <div class="st-scale muted"><span>Fewer</span>${[0, 1, 2, 3, 4].map(i => `<i class="l${i}"></i>`).join('')}<span>More</span></div></div>`);
    const draw = () => {
      qa('.st-heat-kind button', card).forEach(b => b.classList.toggle('active', b.dataset.k === st.heat));
      const grid = data.heatmap[st.heat];
      const top = Math.max(1, ...grid.flat());
      const week = q('.st-week', card);
      week.innerHTML = '<span></span>' + Array.from({length: 24}, (_, hr) =>
        `<span class="st-hr">${hr % 3 === 0 ? hourName(hr) : ''}</span>`).join('');
      grid.forEach((row, d) => {
        week.appendChild(h(`<span class="st-dow">${DAYS[d]}</span>`));
        row.forEach((n, hr) => {
          const lvl = n === 0 ? 0 : Math.min(4, 1 + Math.floor(3.999 * n / top));
          const c = h(`<i class="l${lvl}" aria-label="${DAYS[d]} ${hourName(hr)}: ${n}"></i>`);
          hover(c, () => `<b>${DAYS[d]} ${hourName(hr)}–${hourName((hr + 1) % 24)}</b><br>${plural(n, st.heat === 'people' ? 'visitor' : 'recording')}`
            + ` in the last ${data.days} days`);
          week.appendChild(c);
        });
      });
    };
    qa('.st-heat-kind button', card).forEach(b => b.addEventListener('click', () => { st.heat = b.dataset.k; draw(); }));
    draw();
    return card;
  }

  // ---------- visitors per day: stacked bars ----------
  function stackedBars(rows, series, height = 180) {
    const box = h('<div class="st-chart"></div>');
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = height, padL = 30, padB = 22, padT = 8;
      const totals = rows.map(r => series.reduce((s, x) => s + r[x.key], 0));
      const max = Math.max(1, ...totals);
      const step = niceStep(max);
      const top = Math.ceil(max / step) * step;
      const n = rows.length, slot = (W - padL) / n, bw = Math.max(2, Math.min(28, slot * 0.7));
      const y = (v) => padT + (H - padT - padB) * (1 - v / top);
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(series.map(s => s.label).join(', '))} per day">`;
      for (let v = 0; v <= top; v += step) {
        svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
      }
      const every = Math.ceil(n / Math.max(1, Math.floor((W - padL) / 56)));
      rows.forEach((r, i) => {
        const cx = padL + slot * i + slot / 2;
        let base = 0;
        series.forEach((s) => {
          const v = r[s.key]; if (!v) return;
          const y1 = y(base + v), y0 = y(base);
          svg += `<rect class="${s.cls}" x="${cx - bw / 2}" y="${y1}" width="${bw}" height="${Math.max(1, y0 - y1 - (base ? 2 : 0))}"/>`;
          base += v;
        });
        if (i % every === 0 || i === n - 1 && n <= 10) {
          const d = new Date(r.day + 'T12:00:00');
          const label = n <= 10 ? DAYS[(d.getDay() + 6) % 7] : d.toLocaleDateString([], {day: 'numeric', month: 'short'});
          svg += `<text class="axis" x="${cx}" y="${H - 6}" text-anchor="middle">${label}</text>`;
        }
        svg += `<rect class="hit" data-i="${i}" x="${padL + slot * i}" y="0" width="${slot}" height="${H - padB}"/>`;
      });
      svg += '</svg>';
      box.innerHTML = svg;
      qa('.hit', box).forEach(el => {
        const r = rows[+el.dataset.i];
        hover(el, () => `<b>${esc(dayLabel(r.day))}</b>` + series.map(s =>
          `<br><i class="sw ${s.cls}"></i>${esc(s.label)}: ${r[s.key]}`).join(''));
      });
    });
    return box;
  }
  function niceStep(max) {
    const raw = max / 4, p = Math.pow(10, Math.floor(Math.log10(raw)));
    return Math.max(1, [1, 2, 5, 10].map(m => m * p).find(s => s >= raw));
  }
  const legend = (series) => `<div class="st-legend">${series.map(s => `<span><i class="sw ${s.cls}"></i>${esc(s.label)}</span>`).join('')}</div>`;

  function visitorsCard() {
    const what = [{key: 'people', label: 'People', cls: 's1'}, {key: 'vehicle', label: 'Vehicles', cls: 's2'},
      {key: 'parcel', label: 'Parcels', cls: 's3'}];
    const who = [{key: 'family', label: 'Family', cls: 's1'}, {key: 'stranger', label: 'Strangers', cls: 's2'}];
    const card = h(`<div class="card wide"><h2>Visitors per day</h2>${legend(what)}<div class="st-a"></div>
      <h3>Family and strangers</h3><div class="st-b"></div><details class="st-table"><summary>Show as a table</summary></details></div>`);
    q('.st-a', card).appendChild(stackedBars(data.daily, what));
    if (data.face_recognition) {
      q('.st-b', card).append(h(legend(who)), stackedBars(data.daily, who, 140));
    } else {
      q('.st-b', card).innerHTML = '<p class="muted">Turn on recognising family in the Smart tab to see family and strangers here.</p>';
    }
    const rows = data.daily.slice().reverse().filter(r => r.people || r.vehicle || r.parcel || r.activity);
    q('.st-table', card).appendChild(h(`<table><thead><tr><th>Day</th><th>People</th>${data.face_recognition ? '<th>Family</th><th>Strangers</th>' : ''}
      <th>Vehicles</th><th>Parcels</th><th>Recordings</th></tr></thead><tbody>${rows.map(r => `<tr><td>${esc(dayLabel(r.day))}</td><td>${r.people}</td>
      ${data.face_recognition ? `<td>${r.family}</td><td>${r.stranger}</td>` : ''}<td>${r.vehicle}</td><td>${r.parcel}</td><td>${r.activity}</td></tr>`).join('')
      || '<tr><td colspan="7" class="muted">Nothing recorded in this period.</td></tr>'}</tbody></table>`));
    return card;
  }

  // ---------- hot spots ----------
  function hotSpotsCard() {
    const cams = st.camera ? data.cameras.filter(c => c.id === st.camera) : data.cameras;
    const card = h(`<div class="card wide"><div class="st-head"><h2>Hot spots</h2>
      <label class="check"><input type="checkbox" class="st-glow" checked> Show the glow</label></div>
      <p class="muted">Where movement happens most in each camera's picture. Brighter means more. Older movement fades over a few weeks.</p>
      <div class="st-spots"></div></div>`);
    const list = q('.st-spots', card);
    if (!cams.length) list.innerHTML = '<p class="muted">No camera is set up yet.</p>';
    for (const c of cams) {
      const id = encodeURIComponent(c.id);
      const f = h(`<figure class="st-spot"><div class="st-spot-pic">
          <img class="snap" alt="" src="/api/cameras/${id}/snapshot.jpg?t=${Date.now()}">
          <img class="glow" alt="Hot spots for ${esc(c.name)}" src="/api/stats/hotspots/${id}.png?t=${Date.now()}"></div>
        <figcaption><b>${esc(c.name)}</b><button class="ghost small st-clear" title="Start the hot spots again, for example after moving the camera">Start again</button></figcaption></figure>`);
      q('.snap', f).addEventListener('error', (e) => { e.target.replaceWith(h('<div class="snap nopic muted">No picture right now</div>')); });
      q('.st-clear', f).addEventListener('click', async () => {
        if (!confirm(`Start the hot spots for ${c.name} again?`)) return;
        try { await api(`/api/stats/hotspots/${id}`, {method: 'DELETE'}); q('.glow', f).src = `/api/stats/hotspots/${id}.png?t=${Date.now()}`; }
        catch (e) { toast(e.message); }
      });
      list.appendChild(f);
    }
    q('.st-glow', card).addEventListener('change', (e) => card.classList.toggle('no-glow', !e.target.checked));
    return card;
  }

  // ---------- system health ----------
  function ago(sec) {
    const d = Math.floor(sec / 86400), hr = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
    return d ? `${plural(d, 'day')}${hr ? ' ' + plural(hr, 'hour') : ''}` : hr ? `${plural(hr, 'hour')}${m ? ' ' + m + ' min' : ''}` : `${m} min`;
  }
  const SIGNAL = ['No signal', 'Very weak', 'Weak', 'Good', 'Very good'];

  function healthCard() {
    const d = health.disk;
    const card = h(`<div class="card wide"><h2>System health</h2><div class="st-tiles st-disk"></div><div class="st-cams"></div>
      <button class="pf-open-perf">Server performance: processor, memory, temperature ›</button></div>`);
    q('.pf-open-perf', card).addEventListener('click', () => showTab('perf'));
    const room = d.levels_off ? `<b>Plenty</b><span class="muted">Keeps ${plural(d.retention_days, 'day')}, oldest deleted first</span>`
      : d.days_left != null ? `<b>${d.days_left > 999 ? '999+' : d.days_left} days</b><span class="muted">At the usual rate</span>`
        : '<b>–</b><span class="muted">Needs a day of recordings</span>';
    const used = d.total ? Math.round(100 * (1 - d.free / d.total)) : null;
    q('.st-disk', card).innerHTML = `
      <div class="st-tile"><span class="muted">Disk space left</span><b>${d.free != null ? fmtBytes(d.free) : '–'}</b>
        ${used != null ? `<span class="st-meter" role="meter" aria-valuenow="${used}" aria-valuemin="0" aria-valuemax="100" aria-label="Disk used"><i style="width:${used}%" class="${used > 90 ? 'bad' : used > 75 ? 'warn' : ''}"></i></span>
        <span class="muted">${used}% of ${fmtBytes(d.total)} used</span>` : ''}</div>
      <div class="st-tile"><span class="muted">Recorded a day</span><b>${d.per_day != null ? fmtBytes(d.per_day) : '–'}</b><span class="muted">Average, last week</span></div>
      <div class="st-tile"><span class="muted">Room for recordings</span>${room}</div>
      <div class="st-tile"><span class="muted">Recordings kept</span><b>${fmtBytes(d.recordings || 0)}</b><span class="muted">${d.oldest_day ? 'Since ' + esc(dayLabel(d.oldest_day)) : 'None yet'}</span></div>`;
    const list = q('.st-cams', card);
    const now = Date.now() / 1000;
    if (!health.cameras.length) list.innerHTML = '<p class="muted">No camera is set up yet.</p>';
    for (const c of health.cameras) {
      const sig = c.signal != null ? SIGNAL[Math.round(c.signal)] : null;
      const el = h(`<div class="st-cam"><h3><span class="dot ${c.online ? 'ok' : 'bad'}" aria-hidden="true"></span>${esc(c.name)}
          <span class="muted">${c.online ? (c.online_since ? 'online for ' + ago(now - c.online_since) : 'online') : 'offline'}</span></h3>
        <div class="st-tiles small">
          <div class="st-tile"><span class="muted">Online, last 24 hours</span><b>${c.uptime_24h != null ? c.uptime_24h + '%' : '–'}</b></div>
          <div class="st-tile"><span class="muted">Online, last 7 days</span><b>${c.uptime_7d != null ? c.uptime_7d + '%' : '–'}</b></div>
          <div class="st-tile"><span class="muted">Wi-Fi signal</span><b>${sig || '–'}</b>${sig ? '' : '<span class="muted">The camera doesn\'t report it</span>'}</div>
          <div class="st-tile"><span class="muted">Response time</span><b>${c.rtt_24h != null ? Math.round(c.rtt_24h) + ' ms' : '–'}</b><span class="muted">Typical, last 24 hours</span></div>
        </div>
        <div class="st-label muted">Online, hour by hour (last 7 days)</div><div class="st-strip"></div>
        <div class="st-strip-key muted"><span><i class="sw ok"></i>Online</span><span><i class="sw warn"></i>Dropped out</span><span><i class="sw bad"></i>Offline</span><span><i class="sw none"></i>No data (PC off)</span></div>
        <div class="st-label muted">${c.signal_supported ? 'Wi-Fi signal' : 'Response time on your network (lower is better)'}, last 7 days</div>
        <div class="st-line"></div></div>`);
      strip(q('.st-strip', el), c.timeline);
      q('.st-line', el).appendChild(c.signal_supported
        ? lineChart(c.timeline, 'signal', (v) => SIGNAL[Math.round(v)] || '', 4)
        : lineChart(c.timeline, 'rtt', (v) => Math.round(v) + ' ms'));
      list.appendChild(el);
    }
    if (!health.cameras.some(c => c.timeline.length)) {
      list.appendChild(h(`<p class="muted">Health is checked every ${health.sample_minutes} minutes, so the charts fill in over the next hour or so.</p>`));
    }
    return card;
  }

  function strip(box, timeline) {
    const byHour = new Map(timeline.map(t => [t.t, t]));
    const end = Math.floor(Date.now() / 3600000) * 3600, start = end - 167 * 3600;
    for (let t = start; t <= end; t += 3600) {
      const s = byHour.get(t);
      const cls = !s ? 'none' : s.online >= 0.99 ? 'ok' : s.online > 0 ? 'warn' : 'bad';
      const c = h(`<i class="${cls}"></i>`);
      const when = new Date(t * 1000);
      hover(c, () => `<b>${when.toLocaleString([], {weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})}</b><br>` +
        (!s ? 'No data (the PC was off or just started)' : `Online ${Math.round(s.online * 100)}% of the hour` +
          (s.fps != null ? `<br>${s.fps.toFixed(1)} pictures a second` : '')));
      box.appendChild(c);
    }
  }

  function lineChart(timeline, key, fmt, fixedMax) {
    const box = h('<div class="st-chart"></div>');
    const pts = timeline.filter(t => t[key] != null);
    if (pts.length < 2) { box.innerHTML = '<p class="muted">Not enough checks yet.</p>'; return box; }
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 120, padL = 44, padB = 20, padT = 8;
      const end = Math.floor(Date.now() / 3600000) * 3600, start = end - 167 * 3600;
      const max = fixedMax || Math.max(10, ...pts.map(p => p[key])) * 1.15;
      const x = (t) => padL + (W - padL - 4) * (t - start) / (end - start);
      const y = (v) => padT + (H - padT - padB) * (1 - v / max);
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img">`;
      const ticks = fixedMax ? [0, 2, 4] : [0, max / 2, max].map(v => Math.round(v));
      ticks.forEach(v => { svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${fixedMax ? esc(fmt(v).split(' ')[0]) : v}</text>`; });
      for (let t = start + 3600 * 24 - (start % 86400 + new Date().getTimezoneOffset() * 60 + 86400) % 86400; t <= end; t += 86400) {
        svg += `<text class="axis" x="${x(t)}" y="${H - 5}" text-anchor="middle">${DAYS[(new Date(t * 1000).getDay() + 6) % 7]}</text>`;
      }
      // Break the line where there are gaps of more than two hours.
      let d = '', prev = null;
      for (const p of pts) {
        d += `${prev && p.t - prev.t <= 7200 ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p[key]).toFixed(1)}`;
        prev = p;
      }
      svg += `<path class="line" d="${d}"/><line class="cross" y1="${padT}" y2="${H - padB}" x1="-10" x2="-10"/><circle class="dotm" r="4" cx="-10" cy="-10"/>`;
      svg += `<rect class="hit" x="${padL}" y="0" width="${W - padL}" height="${H}"/></svg>`;
      box.innerHTML = svg;
      const hit = q('.hit', box), cross = q('.cross', box), dot = q('.dotm', box);
      const move = (e) => {
        const pt = e.touches ? e.touches[0] : e;
        const r = box.querySelector('svg').getBoundingClientRect();
        const t = start + (pt.clientX - r.left - padL) / (W - padL - 4) * (end - start);
        const p = pts.reduce((a, b) => Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a);
        cross.setAttribute('x1', x(p.t)); cross.setAttribute('x2', x(p.t));
        dot.setAttribute('cx', x(p.t)); dot.setAttribute('cy', y(p[key]));
        showTip(e, `<b>${new Date(p.t * 1000).toLocaleString([], {weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})}</b><br>${esc(fmt(p[key]))}`);
      };
      hit.addEventListener('mousemove', move);
      hit.addEventListener('touchmove', move, {passive: true});
      hit.addEventListener('touchstart', move, {passive: true});
      hit.addEventListener('mouseleave', () => { hideTip(); cross.setAttribute('x1', -10); cross.setAttribute('x2', -10); dot.setAttribute('cx', -10); });
    });
    return box;
  }

  // ---------- garden temperature and humidity (Sonoff sensors), shown in the Weather tab ----------
  // Day, week, month or year, with ‹ › to step back through earlier ones. st.climateEnd is the end
  // of the period shown (0 = now). A year draws one point a day with the day's low-to-high band.
  const RANGES = [[24, 'Day'], [168, 'Week'], [720, 'Month'], [8760, 'Year']];
  const RANGE_WORD = {24: 'day', 168: 'week', 720: 'month', 8760: 'year'};
  let gardenBox = null;
  const renderGarden = () => { if (gardenBox) gardenBox.replaceChildren(...gardenCards()); };
  const loadClimate = async () => {
    const qs = new URLSearchParams({hours: st.climateHours});
    if (st.climateEnd) qs.set('end', st.climateEnd);
    climate = await api(`/api/climate?${qs}`);
  };
  window.gardenCardsInto = async (box) => {
    gardenBox = box;
    try { await loadClimate(); } catch (e) { climate = null; }
    renderGarden();
  };
  function gardenCards() {
    if (!climate || !climate.sensors.length) return [];
    return climate.sensors.map(gardenCard);
  }

  // "12 Dec", "6–12 Dec", "13 Nov – 12 Dec", "Dec 2025 – Dec 2026": what the graph covers.
  function periodLabel(rng = climate) {
    const end = new Date(rng.end * 1000), start = new Date((rng.end - rng.hours * 3600 + 1) * 1000);
    const dm = {day: 'numeric', month: 'short'}, my = {month: 'short', year: 'numeric'};
    const thisYear = end.getFullYear() === new Date().getFullYear();
    if (rng.hours <= 24) {
      const t = (d) => d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
      return rng.live ? 'Last 24 hours' : `${start.toLocaleDateString([], {weekday: 'short', ...dm})} ${t(start)} – ${end.toLocaleDateString([], {weekday: 'short', ...dm})} ${t(end)}`;
    }
    if (rng.hours > 24 * 32) return rng.live ? 'Last 12 months' : `${start.toLocaleDateString([], my)} – ${end.toLocaleDateString([], my)}`;
    const o = thisYear ? dm : {...dm, year: 'numeric'};
    return `${start.toLocaleDateString([], dm)} – ${end.toLocaleDateString([], o)}`;
  }

  function gardenCard(sen) {
    const cs = climate.settings, L = sen.latest || {};
    const fmtT = (v) => `${Number(v).toFixed(1)}°C`;
    const span = climate.hours * 3600;
    const canBack = sen.first != null && climate.end - span > sen.first;
    const card = h(`<div class="card wide st-garden"><div class="st-bar">
        <div><h2>${esc(sen.name)}: temperature</h2>
          <p class="muted">${L.temperature != null ? `Now <b class="${sen.frosty ? 'warn-text' : ''}">${fmtT(L.temperature)}</b>` : 'Waiting for a reading'}
          ${L.humidity != null ? ` · ${Math.round(L.humidity)}% humidity` : ''}
          ${sen.min != null ? ` · low ${fmtT(sen.min)}, high ${fmtT(sen.max)} ${climate.live ? `in the last ${RANGE_WORD[climate.hours] || 'while'}` : 'then'}` : ''}
          ${sen.frosty ? ' · <span class="warn-text">Frost</span>' : ''}</p></div>
        <div class="cl-ctl">
          <div class="seg cl-range" role="group" aria-label="Period">${RANGES.map(([hh, l]) => `<button data-h="${hh}">${l}</button>`).join('')}</div>
          <div class="cl-nav"><button class="cl-back" aria-label="Earlier" ${canBack ? '' : 'disabled'}>‹</button>
            <span class="cl-when">${esc(periodLabel())}</span>
            <button class="cl-fwd" aria-label="Later" ${climate.live ? 'disabled' : ''}>›</button>
            ${climate.live ? '' : '<button class="cl-now link">Now</button>'}</div>
        </div>
      </div>
      <div class="cl-temp"></div><h3>Humidity</h3><div class="cl-hum"></div>
      <h3>Frost alert</h3>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="cl-on"> Tell my phone when it drops below</label>
        <label class="check"><input type="number" class="cl-below num" step="0.5" min="-30" max="20"> °C</label>
        <label class="check">and switch on <select class="cl-sw"><option value="">nothing</option>${climate.switches.map(x =>
          `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')}</select></label>
      </div>
      <p class="hint">It switches back off when it's 1°C warmer again. Smart home rules can also use "Frost in the garden".</p>
    </div>`);
    const go = async (hours, end) => {
      st.climateHours = hours; st.climateEnd = end > 0 && end < Date.now() / 1000 - 60 ? Math.round(end) : 0;
      try { await loadClimate(); renderGarden(); } catch (e) { toast(e.message); }
    };
    qa('.cl-range button', card).forEach(b => {
      b.classList.toggle('active', +b.dataset.h === climate.hours);
      b.addEventListener('click', () => go(+b.dataset.h, st.climateEnd));
    });
    q('.cl-back', card).addEventListener('click', () => go(climate.hours, climate.end - span));
    q('.cl-fwd', card).addEventListener('click', () => go(climate.hours, climate.end + span));
    const nowBtn = q('.cl-now', card);
    if (nowBtn) nowBtn.addEventListener('click', () => go(climate.hours, 0));
    q('.cl-temp', card).appendChild(timeChart(sen.points, 'temperature', fmtT, cs.frost_alert ? cs.frost_below : null, null, sen.daily));
    q('.cl-hum', card).appendChild(timeChart(sen.points, 'humidity', (v) => `${Math.round(v)}%`, null, [0, 100], sen.daily));
    const on = q('.cl-on', card), below = q('.cl-below', card), sw = q('.cl-sw', card);
    on.checked = cs.frost_alert; below.value = cs.frost_below; sw.value = cs.frost_switch || '';
    const save = async () => {
      try {
        climate.settings = await api('/api/climate/settings', {method: 'PUT', body: JSON.stringify({
          frost_alert: on.checked, frost_below: Number(below.value), frost_switch: sw.value})});
        toast('Saved'); renderGarden();
      } catch (e) { toast(e.message); }
    };
    on.addEventListener('change', save); below.addEventListener('change', save); sw.addEventListener('change', save);
    return card;
  }

  // A line over the period shown, with an optional dashed line (the frost temperature).
  // For a year (daily points) a shaded band shows each day's low to high behind the average.
  function timeChart(points, key, fmt, refLine, fixed, daily, rng = climate) {
    const box = h('<div class="st-chart"></div>');
    const pts = points.filter(p => p[key] != null);
    if (pts.length < 2) {
      box.innerHTML = `<p class="muted">${rng.live ? 'Not enough readings yet. It reads the sensor every 5 minutes.' : 'No readings for this time.'}</p>`;
      return box;
    }
    const hours = rng.hours;
    const band = daily && key === 'temperature';
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 140, padL = 44, padB = 20, padT = 8;
      const end = rng.end, start = end - hours * 3600;
      const vals = pts.map(p => p[key]).concat(refLine != null ? [refLine] : []);
      if (band) pts.forEach(p => { if (p.lo != null) vals.push(p.lo); if (p.hi != null) vals.push(p.hi); });
      let lo = fixed ? fixed[0] : Math.floor(Math.min(...vals) - 1), hi = fixed ? fixed[1] : Math.ceil(Math.max(...vals) + 1);
      if (hi - lo < 4) { lo -= 2; hi += 2; }
      const x = (t) => padL + (W - padL - 4) * (t - start) / (end - start);
      const y = (v) => padT + (H - padT - padB) * (1 - (v - lo) / (hi - lo));
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(key)}">`;
      [lo, (lo + hi) / 2, hi].forEach(v => { svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${esc(fmt(v).replace('.0°', '°'))}</text>`; });
      if (refLine != null && refLine > lo && refLine < hi) {
        svg += `<line class="frost" x1="${padL}" x2="${W}" y1="${y(refLine)}" y2="${y(refLine)}"/>`;
      }
      const label = (t, text) => { const xx = x(t); if (xx > padL + 8 && xx < W - 10) svg += `<text class="axis" x="${xx}" y="${H - 5}" text-anchor="middle">${esc(text)}</text>`; };
      const midnight = (t) => { const d = new Date(t * 1000); d.setHours(0, 0, 0, 0); return d; };
      if (hours <= 24) {
        const first = Math.ceil(start / 21600) * 21600;
        for (let t = first; t <= end; t += 21600) label(t, new Date(t * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}));
      } else if (hours <= 24 * 8) {
        for (let d = midnight(start); d.getTime() / 1000 <= end; d.setDate(d.getDate() + 1)) {
          label(d.getTime() / 1000 + 43200, DAYS[(d.getDay() + 6) % 7]);
        }
      } else if (hours <= 24 * 32) {
        // A label every 5 days ("5 Dec").
        for (let d = midnight(start); d.getTime() / 1000 <= end; d.setDate(d.getDate() + 1)) {
          if (d.getDate() % 5 === 0 && d.getDate() < 31) label(d.getTime() / 1000 + 43200, d.toLocaleDateString([], {day: 'numeric', month: 'short'}));
        }
      } else {
        // A year: each month's name in the middle of it, and the year on January.
        const d = midnight(start); d.setDate(1);
        for (; d.getTime() / 1000 <= end; d.setMonth(d.getMonth() + 1)) {
          if (W < 560 && d.getMonth() % 3) continue;     // narrow phone screens: every third month
          const mid = new Date(d); mid.setDate(15);
          label(mid.getTime() / 1000, d.getMonth() === 0 ? String(d.getFullYear()) : d.toLocaleDateString([], {month: 'short'}));
        }
      }
      const gap = hours <= 24 ? 1200 : daily ? 86400 * 2.5 : 7200;
      if (band) {
        // One shaded polygon per unbroken run of days.
        let run = [];
        const flush = () => {
          if (run.length > 1) {
            const top = run.map(p => `${x(p.t).toFixed(1)},${y(p.hi).toFixed(1)}`), bot = run.slice().reverse().map(p => `${x(p.t).toFixed(1)},${y(p.lo).toFixed(1)}`);
            svg += `<polygon class="band" points="${top.concat(bot).join(' ')}"/>`;
          }
          run = [];
        };
        for (const p of pts) {
          if (p.lo == null || p.hi == null) { flush(); continue; }
          if (run.length && p.t - run[run.length - 1].t > gap) flush();
          run.push(p);
        }
        flush();
      }
      let d = '', prev = null;
      for (const p of pts) {
        d += `${prev && p.t - prev.t <= gap ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p[key]).toFixed(1)}`;
        prev = p;
      }
      svg += `<path class="line ${key === 'humidity' ? 'hum' : ''}" d="${d}"/><line class="cross" y1="${padT}" y2="${H - padB}" x1="-10" x2="-10"/><circle class="dotm" r="4" cx="-10" cy="-10"/>`;
      svg += `<rect class="hit" x="${padL}" y="0" width="${W - padL}" height="${H}"/></svg>`;
      box.innerHTML = svg;
      const hit = q('.hit', box), cross = q('.cross', box), dot = q('.dotm', box);
      const when = (p) => daily
        ? new Date(p.t * 1000).toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'})
        : new Date(p.t * 1000).toLocaleString([], hours <= 24 * 8 ? {weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}
          : {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
      const move = (e) => {
        const pt = e.touches ? e.touches[0] : e;
        const r = box.querySelector('svg').getBoundingClientRect();
        const t = start + (pt.clientX - r.left - padL) / (W - padL - 4) * (end - start);
        const p = pts.reduce((a, b) => Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a);
        cross.setAttribute('x1', x(p.t)); cross.setAttribute('x2', x(p.t));
        dot.setAttribute('cx', x(p.t)); dot.setAttribute('cy', y(p[key]));
        const extra = band && p.lo != null ? `<br><span class="muted">Low ${esc(fmt(p.lo))}, high ${esc(fmt(p.hi))}</span>` : '';
        showTip(e, `<b>${esc(when(p))}</b><br>${daily ? 'Average ' : ''}${esc(fmt(p[key]))}${extra}`);
      };
      hit.addEventListener('mousemove', move);
      hit.addEventListener('touchmove', move, {passive: true});
      hit.addEventListener('touchstart', move, {passive: true});
      hit.addEventListener('mouseleave', () => { hideTip(); cross.setAttribute('x1', -10); cross.setAttribute('x2', -10); dot.setAttribute('cx', -10); });
    });
    return box;
  }

  // The Sensors tab draws its rooms with the same graphs (doors.js).
  window.climateCharts = {timeChart, periodLabel, RANGES, RANGE_WORD};

  // ---------- how often it gets people right (tuning.py) ----------
  function accuracyCard() {
    const a = data.accuracy, t = a.this, b = a.before;
    const pct = (v) => v === null || v === undefined ? '–' : `${v}%`;
    const diff = (t.score !== null && b.score !== null) ? t.score - b.score : null;
    const part = (label, x, what) => `<div class="st-tile" title="${esc(what)}"><span class="muted">${label}</span><b>${pct(x.percent)}</b>
      <span class="muted small">${x.right + x.wrong ? `${x.right} of ${x.right + x.wrong}` : 'nothing checked'}</span></div>`;
    const card = h(`<div class="card wide acc-card"><h2>Accuracy this week</h2>
      <p class="muted">How often it got it right, from your answers to "Was it right?" and "Is this ...?" (Smart tab) and your
        thumbs up and down on alerts. The more you check, the better it gets.</p>
      <div class="acc-head"><b class="acc-score">${pct(t.score)}</b>
        <span class="muted">${t.checked ? `${t.checked} checked` : 'Nothing checked yet this week'}${diff !== null
          ? ` · ${diff === 0 ? 'same as' : `${diff > 0 ? '▲' : '▼'} ${Math.abs(diff)} points on`} last week (${pct(b.score)})` : ''}</span></div>
      <div class="st-tiles acc-parts">${part('Knowing who', t.people, 'Family recognised right, and strangers not taken for family')}
        ${part('Real people', t.detection, 'People that really were people (not shadows, hedges or covers)')}
        ${part('Useful alerts', t.alerts, 'Alerts you marked useful')}</div>
      <div class="acc-days">${a.days.map(d => `<div class="acc-day" title="${esc(dayLabel(d.day))}: ${d.checked ? `${d.score}% of ${d.checked}` : 'nothing checked'}">
        <i style="height:${d.score === null ? 0 : Math.max(4, d.score)}%"></i><span class="muted small">${esc(new Date(d.day + 'T12:00:00').toLocaleDateString('en-GB', {weekday: 'short'}).slice(0, 2))}</span></div>`).join('')}</div>
      ${a.waiting ? `<p><button class="acc-check">Check ${a.waiting} recent ${a.waiting === 1 ? 'person' : 'people'}</button></p>` : ''}</div>`);
    const btn = q('.acc-check', card);
    if (btn) btn.addEventListener('click', async () => {
      if (typeof showTab === 'function') showTab('smart');
      if (window.loadSmart) await window.loadSmart();
      const c = document.querySelector('.review-card'); if (c) c.scrollIntoView({behavior: 'smooth'});
    });
    return card;
  }

  // ---------- weekly report ----------
  function weeklyCard() {
    const s = data.settings;
    const card = h(`<div class="card wide"><h2>Weekly report</h2>
      <p class="muted">Every Monday morning your phone gets a short summary of the week before, for example
        "42 visitors, 3 strangers. Busiest: Saturday 2pm."</p>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="wr-on"> Send the weekly report</label>
        <label class="check">on Monday at <input type="time" class="wr-time" value="${esc(s.weekly_time)}"></label>
      </div>
      <div class="st-row"><button class="wr-preview">Show last week's report</button><button class="wr-send">Send it to my phone now</button></div>
      <div class="wr-out"></div>
      ${data.reports.length ? `<h3>Sent</h3><ul class="wr-list">${data.reports.map(r =>
        `<li><span class="muted">Week of ${esc(dayLabel(r.week))}</span><b>${esc(r.title)}</b><span>${esc(r.text)}</span></li>`).join('')}</ul>` : ''}
    </div>`);
    const on = q('.wr-on', card), time = q('.wr-time', card);
    on.checked = !!s.weekly_report;
    const save = async () => {
      try { data.settings = await api('/api/stats/settings', {method: 'PUT', body: JSON.stringify({weekly_report: on.checked, weekly_time: time.value})}); toast('Saved'); }
      catch (e) { toast(e.message); }
    };
    on.addEventListener('change', save); time.addEventListener('change', save);
    const show = (r) => {
      q('.wr-out', card).innerHTML = `<div class="wr-preview-box"><span class="muted">Week of ${esc(dayLabel(r.week))}</span><b>${esc(r.title)}</b><span>${esc(r.text)}</span></div>`;
    };
    q('.wr-preview', card).addEventListener('click', async () => { try { show(await api('/api/stats/weekly')); } catch (e) { toast(e.message); } });
    q('.wr-send', card).addEventListener('click', async (e) => {
      e.target.disabled = true;
      try { show(await api('/api/stats/weekly/send', {method: 'POST'})); toast('Sent to your phones'); }
      catch (err) { toast(err.message); }
      e.target.disabled = false;
    });
    return card;
  }

  // ---------- monthly report (PDF) ----------
  const pdfUrl = (month) => `/api/stats/monthly/${encodeURIComponent(month)}.pdf`;
  // A plain link to the PDF: the PC sends it as a download (the phone app saves it to Downloads).
  function download(month) {
    const a = document.createElement('a'); a.href = pdfUrl(month); a.rel = 'noopener';
    document.body.appendChild(a); a.click(); a.remove();
  }
  function monthlyCard() {
    const s = data.settings;
    const card = h(`<div class="card wide"><h2>Monthly report</h2>
      <p class="muted">A PDF of the month: visitors, unknown visitors with their pictures, vehicles and number plates,
        parcels, alerts, how the cameras did, the garden temperature and hot spots. Made on this PC on the 1st of
        each month, and your phone is told when it's ready.</p>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="mr-on"> Make it on the 1st of each month</label>
        <label class="check">at <input type="time" class="mr-time" value="${esc(s.monthly_time || '08:00')}"></label>
      </div>
      <div class="st-row"><select class="mr-month" aria-label="Month"></select>
        <button class="mr-get">Download PDF</button><button class="mr-send ghost">Send to my phone now</button></div>
      <div class="mr-made"></div>
    </div>`);
    const on = q('.mr-on', card), time = q('.mr-time', card), pick = q('.mr-month', card);
    on.checked = s.monthly_report !== false;
    const save = async () => {
      try { data.settings = await api('/api/stats/settings', {method: 'PUT', body: JSON.stringify({monthly_report: on.checked, monthly_time: time.value})}); toast('Saved'); }
      catch (e) { toast(e.message); }
    };
    on.addEventListener('change', save); time.addEventListener('change', save);
    q('.mr-get', card).addEventListener('click', () => { if (pick.value) { download(pick.value); toast('Making the report…'); } });
    q('.mr-send', card).addEventListener('click', async (e) => {
      if (!pick.value) return;
      e.target.disabled = true;
      try { await api(`/api/stats/monthly/${encodeURIComponent(pick.value)}/send`, {method: 'POST'}); toast('Sent to your phones'); }
      catch (err) { toast(err.message); }
      e.target.disabled = false;
    });
    api('/api/stats/monthly').then((m) => {
      // Last month first: it's the one most often wanted.
      const months = m.months.slice(1).concat(m.months.slice(0, 1));
      pick.innerHTML = months.map(x => `<option value="${esc(x.month)}">${esc(x.name)}${x.partial ? ' (so far)' : ''}</option>`).join('');
      const made = m.made.filter(r => r.ready);
      q('.mr-made', card).innerHTML = made.length ? `<h3>Made</h3><ul class="wr-list">${made.map(r =>
        `<li><span class="muted">${esc(new Date(r.month + '-15T12:00:00').toLocaleDateString([], {month: 'long', year: 'numeric'}))}</span>
          <b>${esc(r.title)}</b><span>${esc(r.text)}</span>
          <a class="mr-dl" href="${pdfUrl(r.month)}">Download PDF</a></li>`).join('')}</ul>` : '';
    }).catch((e) => { q('.mr-made', card).textContent = e.message; });
    return card;
  }

  // ---------- Who's been | Stats | Weather switch (phones) ----------
  function addSwitch(section, active) {
    if (!section) return;
    const s = h(`<div class="seg st-switch" role="group" aria-label="Show"><button data-t="seen">Who's been</button><button data-t="stats">Stats</button><button data-t="weather">Weather</button></div>`);
    qa('button', s).forEach(b => {
      b.classList.toggle('active', b.dataset.t === active);
      b.addEventListener('click', () => { if (b.dataset.t !== active) showTab(b.dataset.t); });
    });
    section.prepend(s);
  }
  addSwitch($('#tab-seen'), 'seen');
  addSwitch($('#tab-stats'), 'stats');
  addSwitch($('#tab-weather'), 'weather');

  // A tap on the weekly report notification opens #stats; the monthly one's Download button
  // opens #report=2026-11, which opens Stats and downloads that month's PDF.
  const fromHash = () => {
    const m = location.hash.match(/^#report=(\d{4}-\d{2})$/);
    if (!/^#stats\b/.test(location.hash) && !m) return;
    showTab('stats'); history.replaceState(null, '', location.pathname);
    if (m) download(m[1]);
  };
  addEventListener('hashchange', fromHash);
  setTimeout(fromHash, 0);
})();
