'use strict';
// More on the weather website (wxinsights.py): garden jobs, on this day, the garden against the Met Office
// forecast and the nearest weather station, and the camera's rain gauge. site.js calls
// window.asdMore.apply(d, app) after each render, before tooltips are wired, so marks with data-tip work.
(function () {
  const NS = 'more';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const fT = (v) => v == null ? '–' : `${(Math.round(v * 10) / 10).toFixed(1)}°C`;
  const hm = (m) => { if (m == null) return '–'; m = Math.round(m); return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`; };
  const day = (iso, o) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', o || {weekday: 'short', day: 'numeric', month: 'short'});
  const mon = (m) => new Date(m + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'short'});
  const timeOf = (s) => new Date(s * 1000).toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
  const signed = (v) => v == null ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(1)}°`;
  const W = (node) => Math.max(280, Math.floor((node && node.clientWidth) || 600));
  const tc = (t) => window.asdTColor ? window.asdTColor(t) : '#60a5fa';
  const STATE = {do: ['Do it', '--bad'], wait: ['Wait', '--warn'], go: ['Good to go', '--good'], no: ['Not needed', '--text3']};
  const JOBICON = {
    frost: '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5 12 6l2.5-1.5M9.5 19.5 12 18l2.5 1.5"/>',
    grit: '<path d="M4 20h16M6 16l2-6h8l2 6M9 10l1-4h4l1 4"/>',
    wind: '<path d="M3 8h11a3 3 0 1 0-3-3M3 12h16a3 3 0 1 1-3 3M3 16h7"/>',
    snow: '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9"/>',
    heat: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/>',
    water: '<path d="M5 13h9l3-3h3M14 13v5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-5M8 9V6"/><path d="M19 15v.01M21 17v.01M19 19v.01"/>',
    mow: '<path d="M3 17h12l3-8h3M5 17a2 2 0 1 0 4 0M11 17a2 2 0 1 0 4 0M3 13h11"/>',
    washing: '<path d="M2 6h20M6 6v9l2 2 2-2V6M14 6v7l2 2 2-2V6"/>',
    plant: '<path d="M12 21v-9M12 12c0-4 3-7 7-7 0 4-3 7-7 7zM12 15c0-3-2-5-6-5 0 3 2 5 6 5z"/>',
  };
  const ico = (k, c) => `<svg viewBox="0 0 24 24" fill="none" stroke="${c || 'currentColor'}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${JOBICON[k] || JOBICON.plant}</svg>`;
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

  // Styles live here so site.css stays as it is.
  const style = document.createElement('style');
  style.textContent = `
  .jobs { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
  .jobs li { display: grid; grid-template-columns: 38px 1fr auto; gap: 12px; align-items: start; padding: 12px 14px; border-radius: 16px;
    background: rgba(127, 150, 210, .08); border: 1px solid var(--line); }
  .jobs li svg { width: 38px; height: 38px; padding: 8px; border-radius: 12px; background: rgba(127, 150, 210, .15); }
  .jobs b { display: block; font-size: 15px; } .jobs p { margin: 2px 0 0; color: var(--text2); font-size: 13.5px; }
  .jobs .pill { font-size: 11.5px; font-weight: 650; padding: 3px 9px; border-radius: 999px; white-space: nowrap; border: 1px solid currentColor; }
  .jobs li.no { opacity: .72; }
  .otd { display: grid; gap: 10px; }
  .otd-row { display: grid; grid-template-columns: auto 1fr; gap: 14px; align-items: center; padding: 12px 14px; border-radius: 16px;
    background: rgba(127, 150, 210, .08); border: 1px solid var(--line); }
  .otd-big { font-size: 30px; font-weight: 700; font-variant-numeric: tabular-nums; line-height: 1; }
  .otd-row h3 { font-size: 14px; } .otd-row p { margin: 2px 0 0; color: var(--text2); font-size: 13px; }
  .cmp-now { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 12px; }
  .cmp-now > div { padding: 12px 14px; border-radius: 16px; background: rgba(127, 150, 210, .08); border: 1px solid var(--line); }
  .cmp-now b { display: block; font-size: 24px; font-variant-numeric: tabular-nums; }
  .cmp-now span { color: var(--text2); font-size: 12.5px; }
  .keyl { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12.5px; color: var(--text2); margin: 6px 0 0; }
  .keyl i { display: inline-block; width: 18px; height: 3px; border-radius: 2px; vertical-align: middle; margin-right: 6px; }
  .keyl i.dash { background: repeating-linear-gradient(90deg, currentColor 0 5px, transparent 5px 9px); height: 2px; }
  .score { display: flex; gap: 18px; align-items: center; flex-wrap: wrap; margin-top: 12px; }
  .score ul { margin: 0; padding-left: 18px; color: var(--text2); font-size: 13.5px; }
  .gauge-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 12px; }
  .gauge-facts > div { padding: 12px 14px; border-radius: 16px; background: rgba(127, 150, 210, .08); border: 1px solid var(--line); }
  .gauge-facts b { display: block; font-size: 22px; } .gauge-facts span { color: var(--text2); font-size: 12.5px; }
  .gauge-row { display: grid; grid-template-columns: 2fr 1fr; gap: 16px; }
  @media (max-width: 800px) { .gauge-row { grid-template-columns: 1fr; } }
  .sub-h { font-size: 13px; color: var(--text2); margin: 12px 0 4px; font-weight: 500; }`;
  document.head.appendChild(style);

  // ---------- garden jobs ----------
  function jobsCard(J) {
    if (!J || !J.length) return '';
    return `<section class="card span7" id="garden-jobs"><header><h2>Garden jobs</h2><p>From the garden sensor, the camera's rain log and the Met Office forecast</p></header>
      <ul class="jobs">${J.map(j => { const [lbl, col] = STATE[j.state] || STATE.no; const c = css(col);
        return `<li class="${esc(j.state)}">${ico(j.id, c)}<div><b>${esc(j.title)}</b><p>${esc(j.text)}</p></div><span class="pill" style="color:${c}">${lbl}</span></li>`; }).join('')}</ul></section>`;
  }

  // ---------- on this day ----------
  function otdRow(r, todayHigh) {
    const t = r.high != null ? r.high : r.avg;
    const bits = [];
    if (r.low != null && r.high != null) bits.push(`Low ${fT(r.low)}, high ${fT(r.high)}`);
    if (r.sun != null) bits.push(`${hm(r.sun)} sun`);
    if (r.rain) bits.push(`${hm(r.rain)} rain`);
    if (r.snow) bits.push(`${hm(r.snow)} snow`);
    const vs = r.vs_today != null && Math.abs(r.vs_today) >= .5 ? ` Today is ${Math.abs(r.vs_today).toFixed(1)}° ${r.vs_today > 0 ? 'warmer' : 'colder'}.` : '';
    return `<div class="otd-row"><div class="otd-big" style="color:${tc(t)}">${t == null ? '–' : Math.round(t) + '°'}</div>
      <div><h3>${esc(r.label)} · ${esc(day(r.day, {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'}))}</h3>
      <p>${esc(r.words || '')}${r.words ? '. ' : ''}${esc(bits.join(' · '))}.${esc(vs)}</p></div></div>`;
  }
  function otdCard(O) {
    if (!O) return '';
    const rows = (O.years || []).concat(O.looking_back || []);
    let body = rows.map(r => otdRow(r)).join('');
    if (O.record && O.record.warmest) body += `<p class="muted small">Warmest on this date: ${fT(O.record.warmest.high)} in ${O.record.warmest.day.slice(0, 4)}${O.record.coldest ? `. Coldest: ${fT(O.record.coldest.low)} in ${O.record.coldest.day.slice(0, 4)}` : ''}.</p>`;
    if (!(O.years || []).length && O.first_anniversary) body += `<p class="muted small">The log began on ${esc(day(O.first, {day: 'numeric', month: 'long', year: 'numeric'}))}; "a year ago today" starts on ${esc(day(O.first_anniversary, {day: 'numeric', month: 'long', year: 'numeric'}))}.</p>`;
    if (!body) return '';
    return `<section class="card span5" id="otd"><header><h2>On this day</h2><p>${esc(day(O.today, {day: 'numeric', month: 'long'}))} in years gone by</p></header><div class="otd">${body}</div></section>`;
  }

  // ---------- the garden against the Met Office ----------
  function cmpChart(host, C) {
    const series = [
      {k: 'garden', pts: C.garden || [], color: css('--good') || '#0aac23', w: 2.6, label: 'Garden'},
      {k: 'past', pts: C.forecast_past || [], color: css('--accent'), w: 2, dash: '6 5', label: 'Forecast'},
      {k: 'ahead', pts: C.forecast_ahead || [], color: css('--accent'), w: 2, dash: '2 4', label: 'Forecast ahead'},
      {k: 'station', pts: C.station_series || [], color: css('--warn'), w: 2, label: C.station && C.station.name ? C.station.name : 'Weather station'},
    ].filter(s => s.pts.length > 1);
    if (!series.length) { host.innerHTML = '<p class="empty">Readings will show here once the forecast and the garden sensor have a few hours logged.</p>'; return; }
    const all = series.flatMap(s => s.pts), ts = all.map(p => p[0]), vs = all.map(p => p[1]);
    const t0 = Math.min(...ts), t1 = Math.max(...ts);
    let lo = Math.floor(Math.min(...vs) - 1), hi = Math.ceil(Math.max(...vs) + 1);
    const w = W(host), H = 240, L = 34, R = 10, T = 10, B = 24;
    const x = (t) => L + (t - t0) / ((t1 - t0) || 1) * (w - L - R), y = (v) => H - B - (v - lo) / ((hi - lo) || 1) * (H - B - T);
    const step = Math.max(1, Math.ceil((hi - lo) / 5));
    let g = '';
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) g += `<line x1="${L}" x2="${w - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end" class="lbl">${v}°</text>`;
    let xt = '';
    const first = new Date(t0 * 1000); first.setMinutes(0, 0, 0); first.setHours(Math.ceil(first.getHours() / 12) * 12);
    for (let t = first.getTime() / 1000; t <= t1; t += 12 * 3600) {
      const dt = new Date(t * 1000);
      xt += `<text x="${x(t)}" y="${H - 6}" text-anchor="middle" class="lbl">${dt.getHours() === 0 ? dt.toLocaleDateString('en-GB', {weekday: 'short'}) : '12:00'}</text>`;
    }
    const now = Date.now() / 1000;
    const nowLine = now > t0 && now < t1 ? `<line x1="${x(now)}" x2="${x(now)}" y1="${T}" y2="${H - B}" stroke="${css('--text3')}" stroke-dasharray="3 4"/><text x="${x(now) + 4}" y="${T + 10}" class="lbl">now</text>` : '';
    const paths = series.map(s => `<path d="${s.pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('')}" fill="none" stroke="${s.color}" stroke-width="${s.w}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} stroke-linejoin="round" stroke-linecap="round"/>`).join('');
    // Hover bands every hour, each with all the readings near it.
    const near = (pts, t) => { let b = null; for (const p of pts) if (Math.abs(p[0] - t) <= 1800 && (!b || Math.abs(p[0] - t) < Math.abs(b[0] - t))) b = p; return b; };
    let hits = '';
    const bw = Math.max(2, (w - L - R) / ((t1 - t0) / 3600 || 1));
    for (let t = Math.ceil(t0 / 3600) * 3600; t <= t1; t += 3600) {
      const rows = series.map(s => { const p = near(s.pts, t); return p ? `${s.label}: <b>${fT(p[1])}</b>` : ''; }).filter(Boolean);
      if (!rows.length) continue;
      hits += `<rect class="hit" x="${(x(t) - bw / 2).toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${H - B - T}" data-tip="${esc(`<div class='t'>${new Date(t * 1000).toLocaleString('en-GB', {weekday: 'short', hour: '2-digit', minute: '2-digit'})}</div>${rows.join('<br>')}`)}"/>`;
    }
    host.innerHTML = `<svg viewBox="0 0 ${w} ${H}" role="img" aria-label="Garden temperature against the Met Office forecast and the nearest weather station"><g class="grid">${g}</g>${xt}${nowLine}${paths}${hits}</svg>
      <div class="keyl">${series.map(s => `<span><i class="${s.dash ? 'dash' : ''}" style="background-color:${s.dash ? 'transparent' : s.color};color:${s.color}"></i>${esc(s.label)}</span>`).join('')}</div>`;
  }
  function cmpCard(C) {
    if (!C || (!C.has_forecast && !(C.garden || []).length)) return '';
    const N = C.now || {}, tiles = [];
    if (N.garden) tiles.push(`<div><span>Your garden</span><b style="color:${tc(N.garden.temp)}">${fT(N.garden.temp)}</b><span>${N.garden.hum == null ? '' : Math.round(N.garden.hum) + '% humidity'}</span></div>`);
    if (N.forecast) tiles.push(`<div><span>Met Office said</span><b style="color:${tc(N.forecast.temp)}">${fT(N.forecast.temp)}</b><span>${esc(N.forecast.words || '')}${N.forecast.rain != null ? ` · ${Math.round(N.forecast.rain)}% rain` : ''}</span></div>`);
    if (N.station) tiles.push(`<div><span>${esc((C.station && C.station.name) || 'Weather station')}</span><b style="color:${tc(N.station.temp)}">${fT(N.station.temp)}</b><span>${esc(N.station.words || '')}${N.station.wind != null ? ` · wind ${Math.round(N.station.wind)} mph` : ''}${N.station.mslp != null ? ` · ${Math.round(N.station.mslp)} hPa` : ''} · ${timeOf(N.station.t)}</span></div>`);
    if (N.garden && N.forecast && N.garden.temp != null && N.forecast.temp != null) {
      const dlt = N.garden.temp - N.forecast.temp;
      tiles.push(`<div><span>Difference</span><b>${signed(dlt)}</b><span>Garden is ${Math.abs(dlt) < .5 ? 'right on the forecast' : dlt > 0 ? 'warmer than forecast' : 'colder than forecast'}</span></div>`);
    }
    const S = C.score;
    const days = (C.days || []).slice().reverse();
    const ring = S ? (() => { const r = 34, c = 2 * Math.PI * r, f = S.right_pct / 100;
      return `<svg viewBox="0 0 90 90" width="96" height="96" aria-label="${S.right_pct}% right"><circle cx="45" cy="45" r="${r}" fill="none" stroke="${css('--grid')}" stroke-width="9"/>
        <circle cx="45" cy="45" r="${r}" fill="none" stroke="${css('--good')}" stroke-width="9" stroke-linecap="round" stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 45 45)"/>
        <text x="45" y="50" text-anchor="middle" font-size="19" font-weight="700" fill="currentColor">${S.right_pct}%</text></svg>`; })() : '';
    return `<section class="card span12" id="cmp"><header><h2>Garden against the Met Office</h2><p>The forecast for this spot${C.station && C.station.name ? ` and the nearest official station (${esc(C.station.name)})` : ''}, next to what the garden really did</p></header>
      ${tiles.length ? `<div class="cmp-now">${tiles.join('')}</div>` : ''}
      <div class="chart" id="c-cmp"></div>
      ${S ? `<div class="score">${ring}<div><b>How often the forecast was right</b><ul>${S.words.map(w => `<li>${esc(w)}</li>`).join('')}</ul>
        <p class="muted small">Over the last ${S.days} day${S.days === 1 ? '' : 's'}: the high was out by ${S.high_error}° on average${S.low_error != null ? `, the low by ${S.low_error}°` : ''}. "Right" means within 2°.</p></div></div>` : `<p class="muted small">How often the forecast is right builds up from tomorrow: each evening's forecast is checked against the next day in the garden.</p>`}
      ${days.length ? `<details class="tbl"><summary>Day by day</summary><div style="overflow-x:auto"><table class="data"><thead><tr><th>Day</th><th>Forecast high</th><th>Garden high</th><th>Forecast low</th><th>Garden low</th><th>Rain chance</th><th>Rain seen</th>${days.some(r => r.st_high != null) ? '<th>Station high</th><th>Station low</th>' : ''}</tr></thead><tbody>
        ${days.map(r => `<tr><td>${day(r.day)}</td><td>${fT(r.fc_high)}</td><td>${fT(r.high)}</td><td>${fT(r.fc_low)}</td><td>${fT(r.low)}</td><td>${r.fc_rain == null ? '–' : Math.round(r.fc_rain) + '%'}</td><td>${hm(r.rain)}</td>${days.some(q => q.st_high != null) ? `<td>${fT(r.st_high)}</td><td>${fT(r.st_low)}</td>` : ''}</tr>`).join('')}
      </tbody></table></div></details>` : ''}</section>`;
  }

  // ---------- rain gauge ----------
  function bars(host, items, o) {
    // items: [{label, v, v2?, tip}] ; o: {color, color2, height, unit}
    if (!items.length) { host.innerHTML = '<p class="empty">No rain logged yet.</p>'; return; }
    const w = W(host), H = o.height || 170, L = 34, R = 6, T = 8, B = 22;
    const max = Math.max(10, ...items.map(i => (i.v || 0) + (i.v2 || 0)));
    const bw = (w - L - R) / items.length, y = (v) => (H - B) - v / max * (H - B - T);
    const ticks = [0, max / 2, max].map(v => `<line x1="${L}" x2="${w - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 5}" y="${y(v) + 4}" text-anchor="end" class="lbl">${o.fmt ? o.fmt(v) : Math.round(v)}</text>`).join('');
    const every = Math.ceil(items.length / Math.max(4, Math.floor((w - L) / 46)));
    const rects = items.map((it, i) => {
      const x0 = L + i * bw + bw * .12, bwi = Math.max(1, bw * .76), h1 = (H - B) - y(it.v || 0), h2 = (H - B) - y(it.v2 || 0);
      return `<g data-tip="${esc(it.tip)}"><rect class="hit" x="${L + i * bw}" y="${T}" width="${bw}" height="${H - B - T}"/>
        <rect x="${x0.toFixed(1)}" y="${(H - B - h1).toFixed(1)}" width="${bwi.toFixed(1)}" height="${Math.max(0, h1).toFixed(1)}" rx="${Math.min(3, bwi / 3)}" fill="${o.color}"/>
        ${it.v2 ? `<rect x="${x0.toFixed(1)}" y="${(H - B - h1 - h2).toFixed(1)}" width="${bwi.toFixed(1)}" height="${h2.toFixed(1)}" rx="${Math.min(3, bwi / 3)}" fill="${o.color2}"/>` : ''}
        ${i % every === 0 ? `<text x="${(L + i * bw + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle" class="lbl">${esc(it.label)}</text>` : ''}</g>`;
    }).join('');
    host.innerHTML = `<svg viewBox="0 0 ${w} ${H}" role="img" aria-label="${esc(o.aria || 'Rain')}"><g class="grid">${ticks}</g>${rects}</svg>`;
  }
  function rainCard(R) {
    if (!R || !(R.days || []).length) return '';
    const now = R.now, f = [];
    if (now) f.push(`<div><span>${now.kind === 'dry' ? 'Dry spell' : 'Wet spell'}</span><b style="color:${css(now.kind === 'dry' ? '--warn' : '--rain')}">${now.days} day${now.days === 1 ? '' : 's'}</b><span>since ${esc(day(now.from))}</span></div>`);
    if (R.this_month) f.push(`<div><span>This month</span><b style="color:${css('--rain')}">${hm(R.this_month.rain)}</b><span>${R.this_month.wet_days} wet day${R.this_month.wet_days === 1 ? '' : 's'} of ${R.this_month.days}</span></div>`);
    if (R.longest_dry) f.push(`<div><span>Longest dry spell</span><b>${R.longest_dry.days} days</b><span>${esc(day(R.longest_dry.from))} to ${esc(day(R.longest_dry.to))}</span></div>`);
    if (R.wettest) f.push(`<div><span>Wettest day</span><b style="color:${css('--rain')}">${hm(R.wettest.rain)}</b><span>${esc(day(R.wettest.day))}</span></div>`);
    if (R.last_rain && !(now && now.kind === 'wet')) f.push(`<div><span>Last rain</span><b>${esc(day(R.last_rain, {day: 'numeric', month: 'short'}))}</b><span>10+ minutes seen falling</span></div>`);
    return `<section class="card span12" id="rain-gauge"><header><h2>Rain gauge</h2><p>Minutes of rain the camera saw falling: it can't weigh rain, so this is time, not millimetres</p></header>
      <div class="gauge-facts">${f.join('')}</div>
      <div class="gauge-row"><div><p class="sub-h">Each day, last ${R.days.length} days</p><div class="chart" id="c-rg-days"></div></div>
      <div><p class="sub-h">When it rains (last 90 days)</p><div class="chart" id="c-rg-hours"></div></div></div>
      ${(R.months || []).length > 1 ? `<p class="sub-h">Month totals</p><div class="chart" id="c-rg-months"></div>` : ''}</section>`;
  }
  function rainCharts(R) {
    const h = document.getElementById('c-rg-days');
    if (h) bars(h, R.days.map(d => ({label: day(d.day, {day: 'numeric'}), v: d.rain, v2: d.snow,
      tip: `<div class='t'>${day(d.day)}</div>Rain <b>${hm(d.rain)}</b>${d.snow ? `<br>Snow <b>${hm(d.snow)}</b>` : ''}`})),
      {color: css('--rain'), color2: css('--snow'), fmt: (v) => hm(v), aria: 'Minutes of rain each day'});
    const hh = document.getElementById('c-rg-hours');
    if (hh) {
      const H = R.hours || [];
      if (!H.some(v => v)) hh.innerHTML = '<p class="empty">No rain seen in the last 90 days.</p>';
      else bars(hh, H.map((v, i) => ({label: String(i).padStart(2, '0'), v, tip: `<div class='t'>${String(i).padStart(2, '0')}:00 to ${String((i + 1) % 24).padStart(2, '0')}:00</div><b>${hm(v)}</b> of rain`})),
        {color: css('--rain'), fmt: (v) => hm(v), aria: 'Rain by hour of the day'});
    }
    const hmn = document.getElementById('c-rg-months');
    if (hmn) bars(hmn, R.months.map(m => ({label: mon(m.month), v: m.rain, v2: m.snow,
      tip: `<div class='t'>${new Date(m.month + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'long', year: 'numeric'})}</div>Rain <b>${hm(m.rain)}</b> on ${m.wet_days} day${m.wet_days === 1 ? '' : 's'}${m.snow ? `<br>Snow <b>${hm(m.snow)}</b>` : ''}`})),
      {color: css('--rain'), color2: css('--snow'), height: 150, fmt: (v) => Math.round(v / 60) + 'h', aria: 'Rain each month'});
  }

  function apply(d, app) {
    const M = d.more; if (!M) return;
    // Jobs and on this day go just after "Worth knowing" (or after the tiles).
    const notes = app.querySelector('.notes');
    const anchor1 = notes ? notes.closest('section') : app.querySelector('.tiles') || app.querySelector('.hero');
    const top = jobsCard(M.jobs) + otdCard(M.onthisday);
    if (top && anchor1) anchor1.insertAdjacentHTML('afterend', top);
    // If only one of the two is shown it takes the whole row.
    const pair = [app.querySelector('#garden-jobs'), app.querySelector('#otd')].filter(Boolean);
    if (pair.length === 1) pair[0].className = pair[0].className.replace(/span\d+/, 'span12');
    // The comparison and the rain gauge go after the forecast, before the history.
    const fc = app.querySelector('#c-fc');
    const anchor2 = fc ? fc.closest('section') : null;
    const mid = cmpCard(M.compare) + rainCard(M.rain);
    if (mid) {
      if (anchor2) anchor2.insertAdjacentHTML('afterend', mid);
      else { const rb = app.querySelector('.rangebar'); if (rb) rb.insertAdjacentHTML('beforebegin', mid); else app.insertAdjacentHTML('beforeend', mid); }
    }
    const c = document.getElementById('c-cmp'); if (c) cmpChart(c, M.compare);
    if (M.rain) rainCharts(M.rain);
  }

  window.asdMore = {apply, NS};
})();
