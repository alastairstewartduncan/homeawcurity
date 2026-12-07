'use strict';
// The Weather tab: the camera as a weather detector (daylight and darkness, sunshine, rain, snow)
// and the garden temperature log over the long run, with trends and records.
// On phones it opens from Who's been (Who's been | Stats | Weather), like Stats.
// Uses $, api, esc, toast from app.js, and window.gardenCardsInto from stats.js. Charts are plain SVG.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const st = {days: 30, device: ''};
  let wx = null, wrap = null;

  const hm = (min) => { if (min == null) return '–'; const m = Math.round(min); return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`; };
  const hrs = (min) => (min / 60).toFixed(1).replace(/\.0$/, '') + 'h';
  const fmtT = (v) => v == null ? '–' : `${Number(v).toFixed(1)}°C`;
  const signed = (v, unit) => v == null ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(1)}${unit}`;
  const dayLabel = (d, opts) => new Date(d + 'T12:00:00').toLocaleDateString([], opts || {weekday: 'short', day: 'numeric', month: 'short'});
  const monthLabel = (m) => new Date(m + '-15T12:00:00').toLocaleDateString([], {month: 'short', year: 'numeric'});
  const hhmm = (min) => `${String(Math.floor(min / 60) % 24).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;
  const toMin = (s) => { if (!s) return null; const [a, b] = s.split(':').map(Number); return a * 60 + b; };

  // ---------- tooltip ----------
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
  document.addEventListener('scroll', hideTip, true);

  // ---------- loading ----------
  async function load() {
    wrap = $('#weather'); if (!wrap) return;
    if (!wrap.children.length) wrap.innerHTML = '<div class="card wide muted">Looking at the weather log…</div>';
    try { wx = await api(`/api/weather?${new URLSearchParams({days: st.days, device: st.device})}`); }
    catch (e) { wrap.innerHTML = `<div class="card wide">${esc(e.message)}</div>`; return; }
    render();
  }
  window.loadWeather = load;

  function render() {
    wrap.innerHTML = '';
    const garden = h('<div class="wx-garden"></div>');
    wrap.append(toolbar(), nowCard(), todayCard(), daylightCard(), skyCard(), tempCard(), garden, settingsCard());
    if (window.gardenCardsInto) window.gardenCardsInto(garden);
  }

  let resizeTimer = null;
  addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (wx && wrap && !$('#tab-weather').classList.contains('hidden')) render(); }, 200);
  });

  // ---------- period ----------
  function toolbar() {
    const T = wx.temperature || {};
    const bar = h(`<div class="card wide st-bar">
      <div><h2>Weather</h2><p class="muted">As your camera and garden sensor see it. Kept on this PC.</p></div>
      <div class="st-controls">
        <div class="seg wx-range" role="group" aria-label="Period">
          ${[[7, 'Week'], [30, 'Month'], [90, '3 months'], [365, 'Year']].map(([d, l]) => `<button data-d="${d}">${l}</button>`).join('')}
        </div>
        ${T.sensors && T.sensors.length > 1 ? `<select class="wx-dev" aria-label="Sensor">${T.sensors.map(s =>
          `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select>` : ''}
      </div></div>`);
    qa('.wx-range button', bar).forEach(b => {
      b.classList.toggle('active', +b.dataset.d === st.days);
      b.addEventListener('click', () => { st.days = +b.dataset.d; load(); });
    });
    const dev = q('.wx-dev', bar);
    if (dev) { dev.value = T.device || ''; dev.addEventListener('change', () => { st.device = dev.value; load(); }); }
    return bar;
  }

  // ---------- right now ----------
  const ICONS = {
    Sunny: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/>',
    Cloudy: '<path d="M7 18h10a4 4 0 0 0 0-8 5.5 5.5 0 0 0-10.6 1.4A3.4 3.4 0 0 0 7 18z"/>',
    Raining: '<path d="M7 14h10a4 4 0 0 0 0-8 5.5 5.5 0 0 0-10.6 1.4A3.4 3.4 0 0 0 7 14z"/><path d="M8 17l-1 3M12 17l-1 3M16 17l-1 3"/>',
    Snowing: '<path d="M7 14h10a4 4 0 0 0 0-8 5.5 5.5 0 0 0-10.6 1.4A3.4 3.4 0 0 0 7 14z"/><path d="M8 18h.01M12 20h.01M16 18h.01M10 21.5h.01M14 21.5h.01"/>',
    'Snow on the ground': '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5 12 6l2.5-1.5M9.5 19.5 12 18l2.5 1.5"/>',
    Dark: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    'Not seen': '<circle cx="12" cy="12" r="8.5"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5v.7M12 17h.01"/>',
  };

  function nowCard() {
    const D = wx.daylight || {}, T = wx.temperature || {}, N = D.now || {}, today = D.today || {};
    const words = N.words || 'Not seen';
    const sinceTxt = N.since ? ` since ${new Date(N.since * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})}` : '';
    const light = (today.light || 0) + (today.est_light || 0);
    const items = [];
    items.push(['Temperature', T.now && T.now.temperature != null ? fmtT(T.now.temperature) : '–',
      T.today ? `Low ${fmtT(T.today.low)}, high ${fmtT(T.today.high)}` : 'No garden sensor yet']);
    items.push(['Daylight today', hm(light), D.sun_today && D.sun_today.length != null ? `Sunrise to sunset ${hm(D.sun_today.length)}` : 'So far']);
    items.push(['Sunshine today', hm(today.sun || 0), 'Bright with hard shadows']);
    items.push(['Rain today', hm(today.rain || 0), today.snow ? `Snow ${hm(today.snow)}` : 'Seen falling']);
    return h(`<div class="card wide st-tiles wx-now">
      <div class="st-tile wx-sky"><span class="muted">Outside now</span>
        <b><svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[words] || ICONS.Cloudy}</svg>${esc(words)}</b>
        <span class="muted small">${N.light == null ? 'Waiting for the camera' : (N.light ? 'Light' : 'Dark') + sinceTxt}</span></div>
      ${items.map(([k, v, sub]) => `<div class="st-tile"><span class="muted">${k}</span><b>${esc(v)}</b><span class="muted small">${esc(sub)}</span></div>`).join('')}
    </div>`);
  }

  // ---------- today's strip: light and dark through the day ----------
  const RUN = {L: ['light', 'Light'], D: ['dark', 'Dark'], l: ['light est', 'Light (worked out from sunrise and sunset)'],
               d: ['dark est', 'Dark (worked out from sunrise and sunset)'], '?': ['none', 'Not seen']};
  const WRUN = {s: ['sun', 'Sunshine'], r: ['rain', 'Rain'], w: ['snow', 'Snow']};

  function dayStrip(s, now) {
    const box = h(`<div class="wx-strip"><div class="wx-bar"></div><div class="wx-wbar"></div><div class="wx-ticks">
      ${[0, 6, 12, 18, 24].map(x => `<span style="left:${x / 24 * 100}%">${String(x).padStart(2, '0')}:00</span>`).join('')}</div></div>`);
    const bar = q('.wx-bar', box), wbar = q('.wx-wbar', box);
    const pct = (m) => `${m / 1440 * 100}%`;
    for (const [a, b, c] of s.runs || []) {
      const [cls, label] = RUN[c] || RUN['?'];
      const el = h(`<i class="${cls}" style="left:${pct(a)};width:${pct(b - a)}"></i>`);
      el.addEventListener('mousemove', (e) => showTip(e, `<b>${hhmm(a)}–${hhmm(b)}</b><br>${esc(label)} · ${hm(b - a)}`));
      el.addEventListener('mouseleave', hideTip);
      el.addEventListener('touchstart', (e) => showTip(e, `<b>${hhmm(a)}–${hhmm(b)}</b><br>${esc(label)} · ${hm(b - a)}`), {passive: true});
      bar.appendChild(el);
    }
    for (const [a, b, c] of s.wruns || []) {
      const [cls, label] = WRUN[c];
      const el = h(`<i class="${cls}" style="left:${pct(a)};width:max(2px, ${pct(b - a)})"></i>`);
      el.addEventListener('mousemove', (e) => showTip(e, `<b>${hhmm(a)}–${hhmm(b)}</b><br>${label} · ${hm(b - a)}`));
      el.addEventListener('mouseleave', hideTip);
      el.addEventListener('touchstart', (e) => showTip(e, `<b>${hhmm(a)}–${hhmm(b)}</b><br>${label} · ${hm(b - a)}`), {passive: true});
      wbar.appendChild(el);
    }
    for (const [k, label] of [['sunrise', 'Sunrise'], ['sunset', 'Sunset']]) {
      const m = toMin(s[k]);
      if (m != null) bar.appendChild(h(`<em class="wx-mark" style="left:${pct(m)}" title="${label} ${esc(s[k])}"></em>`));
    }
    if (now != null) bar.appendChild(h(`<em class="wx-nowmark" style="left:${pct(now)}" title="Now"></em>`));
    return box;
  }

  function legend(items) {
    return `<div class="st-legend">${items.map(([cls, label]) => `<span><i class="wx-key ${cls}"></i>${esc(label)}</span>`).join('')}</div>`;
  }

  function todayCard() {
    const D = wx.daylight || {};
    const card = h(`<div class="card wide"><h2>Today</h2><div class="wx-today"></div></div>`);
    const box = q('.wx-today', card);
    if (!D.today) { box.innerHTML = '<p class="muted">The camera is looked at once a minute. The first readings will show here in a few minutes.</p>'; return card; }
    // "Now" is where the PC's log ends, so a phone in another time zone still lines up.
    const t = D.today, runs = t.runs || [];
    box.append(dayStrip(t, runs.length ? runs[runs.length - 1][1] : null));
    const bits = [];
    if (t.light_from) bits.push(`Got light at <b>${esc(t.light_from)}</b>`);
    if (t.dark_from) bits.push(`got dark at <b>${esc(t.dark_from)}</b>`);
    if (t.sunrise) bits.push(`sunrise ${esc(t.sunrise)}, sunset ${esc(t.sunset)}`);
    box.append(h(`<p class="muted small">${bits.join(' · ') || 'No change from light to dark seen yet today.'}${t.sunrise ? '' : ' Add your postcode in Settings &gt; Your area to see sunrise and sunset, and to fill in any gaps.'}</p>`));
    box.append(h(legend([['light', 'Light'], ['dark', 'Dark'], ['light est', 'Worked out'], ['none', 'Not seen'], ['sun', 'Sunshine'], ['rain', 'Rain'], ['snow', 'Snow']])));
    return card;
  }

  // ---------- bars per day (hours), stacked ----------
  // series: [{key(d) -> minutes, cls, label}]. max: fixed top in minutes (or worked out).
  function dayBars(days, series, opts = {}) {
    const box = h('<div class="st-chart wx-bars"></div>');
    if (!days.length) { box.innerHTML = '<p class="muted">Nothing logged yet.</p>'; return box; }
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = opts.height || 170, padL = 36, padB = 20, padT = 8;
      const totals = days.map(d => series.reduce((a, s) => a + s.key(d), 0));
      const max = opts.max || Math.max(60, Math.ceil(Math.max(...totals) / 60) * 60);
      const step = opts.step || (max <= 360 ? 60 : max <= 720 ? 120 : 360);
      const bw = (W - padL - 4) / days.length, gap = bw > 6 ? 2 : bw > 3 ? 1 : 0;
      const y = (m) => padT + (H - padT - padB) * (1 - m / max);
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || 'Hours per day')}">`;
      for (let m = 0; m <= max; m += step) svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(m)}" y2="${y(m)}"/><text class="axis" x="${padL - 6}" y="${y(m) + 4}" text-anchor="end">${m / 60}h</text>`;
      const every = Math.ceil(days.length / Math.max(2, Math.floor((W - padL) / 64)));
      days.forEach((d, i) => {
        const x = padL + i * bw;
        let acc = 0;
        series.forEach((s) => {
          const v = s.key(d); if (!v) return;
          const y1 = y(acc + v), y0 = y(acc);
          svg += `<rect class="${s.cls}" x="${x + gap / 2}" y="${y1}" width="${Math.max(1, bw - gap)}" height="${Math.max(0, y0 - y1 - (acc ? 0 : 0))}"/>`;
          acc += v;
        });
        if (opts.line) {
          const v = opts.line(d);
          if (v != null) svg += `<line class="wx-tick" x1="${x + gap / 2}" x2="${x + bw - gap / 2}" y1="${y(v)}" y2="${y(v)}"/>`;
        }
        if (i % every === 0) svg += `<text class="axis" x="${x + bw / 2}" y="${H - 5}" text-anchor="middle">${esc(dayLabel(d.day, days.length > 60 ? {day: 'numeric', month: 'short'} : {day: 'numeric', month: 'short'}))}</text>`;
        svg += `<rect class="hit" data-i="${i}" x="${x}" y="0" width="${bw}" height="${H - padB}"/>`;
      });
      box.innerHTML = svg + '</svg>';
      qa('.hit', box).forEach(r => {
        const d = days[+r.dataset.i];
        const html = () => `<b>${esc(dayLabel(d.day))}</b>${series.map(s => `<br>${esc(s.label)}: ${hm(s.key(d))}`).join('')}${opts.tipExtra ? opts.tipExtra(d) : ''}`;
        r.addEventListener('mousemove', (e) => showTip(e, html()));
        r.addEventListener('mouseleave', hideTip);
        r.addEventListener('touchstart', (e) => showTip(e, html()), {passive: true});
      });
    });
    return box;
  }

  // ---------- daylight log ----------
  function daylightCard() {
    const D = wx.daylight || {}, S = D.stats || {};
    const days = D.days || [];
    const card = h(`<div class="card wide"><h2>Daylight and darkness</h2>
      <div class="st-tiles small wx-tiles"></div><div class="wx-dl"></div>
      <details class="st-table"><summary>Show as a table</summary></details></div>`);
    const lit = (d) => d.light + d.est_light, dark = (d) => d.dark + d.est_dark;
    const first = days.find(d => d.unknown < 60), last = [...days].reverse().find(d => d.unknown < 60);
    const change = first && last && first !== last ? lit(last) - lit(first) : null;
    q('.wx-tiles', card).innerHTML = [
      ['Average daylight', S.average_light != null ? hm(S.average_light) : '–', 'A day, in this period'],
      ['Average darkness', S.average_light != null ? hm(1440 - S.average_light) : '–', 'A day, in this period'],
      ['Longest day', S.longest ? hm(S.longest.light) : '–', S.longest ? dayLabel(S.longest.day) : ''],
      ['Shortest day', S.shortest ? hm(S.shortest.light) : '–', S.shortest ? dayLabel(S.shortest.day) : ''],
      ['Change', change != null ? `${change >= 0 ? '+' : '−'}${hm(Math.abs(change))}` : '–', 'Daylight, first day to last'],
    ].map(([k, v, sub]) => `<div class="st-tile"><span class="muted">${k}</span><b>${esc(v)}</b><span class="muted small">${esc(sub)}</span></div>`).join('');
    const box = q('.wx-dl', card);
    if (!days.length) {
      box.innerHTML = '<p class="muted">The log starts today. Each day\'s hours of daylight and darkness show here from tomorrow.</p>';
    } else {
      box.append(h(legend([['light', 'Daylight (camera)'], ['light est', 'Daylight (worked out)'], ['dark', 'Darkness (camera)'], ['dark est', 'Darkness (worked out)'], ['none', 'Not seen'],
        ...(D.located ? [['tick', 'Sunrise to sunset']] : [])])));
      const sunLen = (d) => { const a = toMin(d.sunrise), b = toMin(d.sunset); return a != null && b != null ? b - a : null; };
      box.append(dayBars(days, [
        {key: (d) => d.light, cls: 'light', label: 'Daylight seen'},
        {key: (d) => d.est_light, cls: 'light est', label: 'Daylight worked out'},
        {key: (d) => d.unknown, cls: 'none', label: 'Not seen'},
        {key: (d) => d.est_dark, cls: 'dark est', label: 'Darkness worked out'},
        {key: (d) => d.dark, cls: 'dark', label: 'Darkness seen'},
      ], {max: 1440, step: 360, height: 190, label: 'Hours of daylight and darkness per day', line: D.located ? sunLen : null,
          tipExtra: (d) => `${d.light_from ? `<br>Light from ${esc(d.light_from)}` : ''}${d.dark_from ? `, dark from ${esc(d.dark_from)}` : ''}${d.sunrise ? `<br>Sunrise ${esc(d.sunrise)}, sunset ${esc(d.sunset)}` : ''}`}));
    }
    q('.st-table', card).appendChild(h(`<table><thead><tr><th>Day</th><th>Daylight</th><th>Darkness</th><th>Got light</th><th>Got dark</th><th>Sunrise</th><th>Sunset</th><th>Not seen</th></tr></thead>
      <tbody>${[...days].reverse().map(d => `<tr><td>${esc(dayLabel(d.day))}</td><td>${hm(lit(d))}</td><td>${hm(dark(d))}</td>
        <td>${esc(d.light_from || '–')}</td><td>${esc(d.dark_from || '–')}</td><td>${esc(d.sunrise || '–')}</td><td>${esc(d.sunset || '–')}</td>
        <td>${d.unknown ? hm(d.unknown) : '–'}</td></tr>`).join('')}</tbody></table>`));
    return card;
  }

  // ---------- sunshine, rain and snow ----------
  function skyCard() {
    const D = wx.daylight || {}, S = D.stats || {};
    const days = D.days || [];
    const card = h(`<div class="card wide"><h2>Sunshine, rain and snow</h2>
      <div class="st-tiles small wx-tiles"></div><div class="wx-sky-chart"></div>
      <p class="hint">The camera spots sunshine from hard shadows in a bright picture, rain and snow from tiny specks falling
        through the picture (lit up by its infrared at night), and snow lying from the ground turning white. The garden sensor's
        temperature tells rain from snow. These are rules of thumb: a dirty or wet lens, insects or a spider's web can fool it.</p>
      <details class="st-table"><summary>Show as a table</summary></details></div>`);
    q('.wx-tiles', card).innerHTML = [
      ['Sunshine', S.sun != null ? hrs(S.sun) : '–', `${S.sunny_days || 0} sunny days`],
      ['Rain seen', S.rain != null ? hrs(S.rain) : '–', `${S.rain_days || 0} days with rain`],
      ['Snow seen', S.snow != null ? hrs(S.snow) : '–', `${S.snow_days || 0} days with snow`],
    ].map(([k, v, sub]) => `<div class="st-tile"><span class="muted">${k}</span><b>${esc(v)}</b><span class="muted small">${esc(sub)}</span></div>`).join('');
    const box = q('.wx-sky-chart', card);
    if (days.length) {
      box.append(h(legend([['sun', 'Sunshine'], ['rain', 'Rain'], ['snow', 'Snow']])));
      box.append(dayBars(days, [
        {key: (d) => d.sun, cls: 'sun', label: 'Sunshine'},
        {key: (d) => d.rain, cls: 'rain', label: 'Rain'},
        {key: (d) => d.snow, cls: 'snow', label: 'Snow'},
      ], {label: 'Hours of sunshine, rain and snow per day', tipExtra: (d) => d.lying >= 60 ? `<br>Snow on the ground ${hm(d.lying)}` : ''}));
    } else {
      box.innerHTML = '<p class="muted">Each day\'s sunshine, rain and snow show here from tomorrow.</p>';
    }
    q('.st-table', card).appendChild(h(`<table><thead><tr><th>Day</th><th>Sunshine</th><th>Rain</th><th>Snow falling</th><th>Snow lying</th></tr></thead>
      <tbody>${[...days].reverse().map(d => `<tr><td>${esc(dayLabel(d.day))}</td><td>${d.sun ? hm(d.sun) : '–'}</td><td>${d.rain ? hm(d.rain) : '–'}</td>
        <td>${d.snow ? hm(d.snow) : '–'}</td><td>${d.lying ? hm(d.lying) : '–'}</td></tr>`).join('')}</tbody></table>`));
    return card;
  }

  // ---------- temperature: daily lows and highs, trends, records ----------
  function rangeChart(days) {
    const box = h('<div class="st-chart wx-range-chart"></div>');
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 190, padL = 40, padB = 20, padT = 8;
      const vals = days.flatMap(d => [d.low, d.high]).filter(v => v != null).concat([0]);
      let lo = Math.floor(Math.min(...vals) - 1), hi = Math.ceil(Math.max(...vals) + 1);
      if (hi - lo < 6) hi = lo + 6;
      const stepV = (hi - lo) > 24 ? 10 : (hi - lo) > 12 ? 5 : 2;
      const bw = (W - padL - 4) / days.length, gap = bw > 6 ? 2 : bw > 3 ? 1 : 0;
      const y = (v) => padT + (H - padT - padB) * (1 - (v - lo) / (hi - lo));
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Daily low and high temperature">`;
      for (let v = Math.ceil(lo / stepV) * stepV; v <= hi; v += stepV) svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}°</text>`;
      svg += `<line class="frost" x1="${padL}" x2="${W}" y1="${y(0)}" y2="${y(0)}"/>`;
      const every = Math.ceil(days.length / Math.max(2, Math.floor((W - padL) / 64)));
      let path = '';
      days.forEach((d, i) => {
        const x = padL + i * bw;
        if (d.low != null && d.high != null) {
          const r = Math.min(4, (bw - gap) / 2);
          svg += `<rect class="wx-temp" x="${x + gap / 2}" y="${y(d.high)}" width="${Math.max(1, bw - gap)}" height="${Math.max(2, y(d.low) - y(d.high))}" rx="${r}"/>`;
          path += `${path ? 'L' : 'M'}${(x + bw / 2).toFixed(1)},${y(d.avg).toFixed(1)}`;
        }
        if (i % every === 0) svg += `<text class="axis" x="${x + bw / 2}" y="${H - 5}" text-anchor="middle">${esc(dayLabel(d.day, {day: 'numeric', month: 'short'}))}</text>`;
        svg += `<rect class="hit" data-i="${i}" x="${x}" y="0" width="${bw}" height="${H - padB}"/>`;
      });
      svg += `<path class="wx-avg" d="${path}"/>`;
      box.innerHTML = svg + '</svg>';
      qa('.hit', box).forEach(r => {
        const d = days[+r.dataset.i];
        const html = () => `<b>${esc(dayLabel(d.day))}</b><br>High ${fmtT(d.high)}${d.high_at ? ` at ${esc(d.high_at)}` : ''}<br>Low ${fmtT(d.low)}${d.low_at ? ` at ${esc(d.low_at)}` : ''}<br>Average ${fmtT(d.avg)}${d.hum != null ? `<br>Humidity ${Math.round(d.hum)}%` : ''}`;
        r.addEventListener('mousemove', (e) => showTip(e, html()));
        r.addEventListener('mouseleave', hideTip);
        r.addEventListener('touchstart', (e) => showTip(e, html()), {passive: true});
      });
    });
    return box;
  }

  function trendWord(v) {
    if (v == null) return '';
    if (Math.abs(v) < 0.3) return 'about the same';
    return v > 0 ? 'warmer' : 'colder';
  }

  function tempCard() {
    const T = wx.temperature || {};
    if (!T.sensors || !T.sensors.length) {
      return h(`<div class="card wide"><h2>Temperature</h2><p class="muted">Add a Sonoff switch with a temperature sensor (such as the TH16)
        in Settings &gt; Smart home, and every reading is kept here for graphs, trends and records.</p></div>`);
    }
    const name = (T.sensors.find(s => s.id === T.device) || {}).name || 'Garden';
    const tr = T.trend || {}, R = T.records;
    const card = h(`<div class="card wide"><h2>${esc(name)}: temperature over time</h2>
      ${legend([['wx-temp', 'Low to high'], ['wx-avg', 'Average'], ['frost', 'Freezing (0°C)']])}
      <div class="wx-t"></div>
      <h3>Trend</h3><div class="st-tiles small wx-trend"></div>
      <h3>Records</h3><div class="wx-records"></div>
      <details class="st-table wx-months"><summary>Month by month</summary></details>
      <details class="st-table wx-tdays"><summary>Day by day</summary></details></div>`);
    const days = T.days || [];
    const t = q('.wx-t', card);
    if (days.length) t.append(rangeChart(days)); else t.innerHTML = '<p class="muted">No readings in this period yet.</p>';
    q('.wx-trend', card).innerHTML = [
      ['Last 7 days', fmtT(tr.week), tr.week_change != null ? `${signed(tr.week_change, '°C')} on the week before, ${trendWord(tr.week_change)}` : 'Average'],
      ['Last 30 days', fmtT(tr.month), tr.month_change != null ? `${signed(tr.month_change, '°C')} on the 30 days before` : 'Average'],
      ['Heading', tr.per_week != null ? signed(tr.per_week, '°C') : '–', tr.per_week != null ? `a week, over the last 30 days (${trendWord(tr.per_week) === 'about the same' ? 'steady' : 'getting ' + trendWord(tr.per_week)})` : 'Needs 5 days of readings'],
      ['A year ago', fmtT(tr.year_ago), tr.vs_year_ago != null ? `This week is ${signed(tr.vs_year_ago, '°C')}` : 'Same week last year'],
    ].map(([k, v, sub]) => `<div class="st-tile"><span class="muted">${k}</span><b>${esc(v)}</b><span class="muted small">${esc(sub)}</span></div>`).join('');
    q('.wx-records', card).innerHTML = R ? `<ul class="wx-rec">
      <li><span>Hottest</span><b>${fmtT(R.highest.value)}</b><span class="muted">${esc(dayLabel(R.highest.day))}${R.highest.at ? ' at ' + esc(R.highest.at) : ''}</span></li>
      <li><span>Coldest</span><b>${fmtT(R.lowest.value)}</b><span class="muted">${esc(dayLabel(R.lowest.day))}${R.lowest.at ? ' at ' + esc(R.lowest.at) : ''}</span></li>
      <li><span>Warmest day</span><b>${fmtT(R.warmest_day.value)}</b><span class="muted">average, ${esc(dayLabel(R.warmest_day.day))}</span></li>
      <li><span>Coldest day</span><b>${fmtT(R.coldest_day.value)}</b><span class="muted">average, ${esc(dayLabel(R.coldest_day.day))}</span></li>
      <li><span>Frosts</span><b>${R.frost_days}</b><span class="muted">days below 0°C${R.longest_frost.days > 1 ? `, longest run ${R.longest_frost.days} days to ${esc(dayLabel(R.longest_frost.ending))}` : ''}</span></li>
      </ul><p class="hint">Since ${esc(dayLabel(R.since, {day: 'numeric', month: 'short', year: 'numeric'}))} (${R.days} days logged).</p>` : '<p class="muted">Records start once a day is logged.</p>';
    q('.wx-months', card).appendChild(h(`<table><thead><tr><th>Month</th><th>Average</th><th>Low</th><th>High</th><th>Frosts</th><th>Days logged</th></tr></thead>
      <tbody>${[...(T.months || [])].reverse().map(m => `<tr><td>${esc(monthLabel(m.month))}</td><td>${fmtT(m.avg)}</td><td>${fmtT(m.low)}</td><td>${fmtT(m.high)}</td><td>${m.frost_days}</td><td>${m.days}</td></tr>`).join('')}</tbody></table>`));
    q('.wx-tdays', card).appendChild(h(`<table><thead><tr><th>Day</th><th>Low</th><th>High</th><th>Average</th><th>Humidity</th></tr></thead>
      <tbody>${[...days].reverse().map(d => `<tr><td>${esc(dayLabel(d.day))}</td><td>${fmtT(d.low)} <span class="muted">${esc(d.low_at || '')}</span></td>
        <td>${fmtT(d.high)} <span class="muted">${esc(d.high_at || '')}</span></td><td>${fmtT(d.avg)}</td><td>${d.hum != null ? Math.round(d.hum) + '%' : '–'}</td></tr>`).join('')}</tbody></table>`));
    return card;
  }

  // ---------- settings ----------
  function settingsCard() {
    const D = wx.daylight || {}, s = D.settings || {}, L = (D.now || {}).latest;
    const card = h(`<div class="card wide"><h2>Weather camera</h2>
      <div class="st-row">
        <label class="check">Look at <select class="wx-cam"><option value="">the first camera</option>${(D.cameras || []).map(c =>
          `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}</select></label>
        <label class="check">Call it dark below brightness <input type="number" class="wx-level num" min="5" max="120" step="5"></label>
      </div>
      <p class="hint">Pick a camera that sees plenty of sky or garden, away from porch and street lights. It's dark when the camera's
        night vision is on, or its colour picture is dimmer than this (0 is black, 255 is white).
        ${L ? `Brightness now: <b>${L.level}</b>${L.bw ? ' (night vision on)' : ''}.` : ''}</p></div>`);
    const cam = q('.wx-cam', card), level = q('.wx-level', card);
    cam.value = s.camera || ''; level.value = s.dark_level || 35;
    const save = async () => {
      try { await api('/api/daylight/settings', {method: 'PUT', body: JSON.stringify({camera: cam.value, dark_level: Number(level.value)})}); toast('Saved'); }
      catch (e) { toast(e.message); }
    };
    cam.addEventListener('change', save); level.addEventListener('change', save);
    return card;
  }

  // A link to #weather opens the tab.
  const fromHash = () => {
    if (!/^#weather\b/.test(location.hash)) return;
    showTab('weather'); history.replaceState(null, '', location.pathname);
  };
  addEventListener('hashchange', fromHash);
  setTimeout(fromHash, 0);
})();
