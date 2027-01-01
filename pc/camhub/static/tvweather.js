// The Weather TV app: the garden's own weather station on the TV. Loaded by tvapp.js, which it
// shares the remote, linking and player with. Everything comes from /api/weather/full (publicweather.py),
// the same as the Weather tab and the weather website: a statistic added to the website belongs here too. Kept to what a 2018 TV's browser understands, like tvapp.js.
window.ASDTV.part = function (K) {
  'use strict';
  const {APP, ICON, SCREENS, actions, $, esc, two, t1, get, url, put, attrs, every, arrive, graph, DAY, MONTH} = K;
  const view = K.view;
  let W = null;

  Object.assign(ICON, {
    now: '<circle cx="12" cy="12" r="4.5"/><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M5 5l1.8 1.8M17.2 17.2L19 19M5 19l1.8-1.8M17.2 6.8L19 5"/>',
    next: '<path d="M7 18a4.5 4.5 0 0 1 0-9 6 6 0 0 1 11.5 1.5A3.8 3.8 0 0 1 18 18z"/>',
    noise: '<path d="M4 9.5v5h3.5L12 19V5L7.5 9.5zM15.5 9a4.5 4.5 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11"/>',
    log: '<path d="M14 14.5V5a2 2 0 0 0-4 0v9.5a4 4 0 1 0 4 0zM12 9v8"/>',
    light: '<path d="M7 14h10a4 4 0 0 0 0-8 5.5 5.5 0 0 0-10.6 1.4A3.4 3.4 0 0 0 7 14zM8 17l-1 3M12 17l-1 3M16 17l-1 3"/>',
    stats: '<path d="M4 20V10M10 20V4M16 20v-7M21 20H3"/>',
    sky: '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    garden: '<path d="M12 21v-9M12 12c0-4-3-6-7-6 0 4 3 6 7 6zM12 15c0-3 2.5-5 6.5-5 0 3.5-2.5 5-6.5 5z"/>',
    badges: '<circle cx="12" cy="9" r="6"/><path d="M8.5 14L7 22l5-3 5 3-1.5-8"/>',
  });
  APP.name = 'Weather';
  APP.logo = '/static/tv-weather.svg';
  APP.tabs = [['now', 'Now'], ['next', 'Coming up'], ['noise', 'Noise'], ['log', 'Temperature'], ['light', 'Sun and rain'], ['stats', 'All statistics'], ['sky', 'Sky films'], ['garden', 'Garden'], ['badges', 'Badges']];
  APP.foot = () => W && W.temperature.now.temperature != null ? 'Garden ' + t1(W.temperature.now.temperature) + '°C' : '';
  APP.tick = () => {};

  const load = () => get('weather/full').then(w => {
    W = w;
    // The whole app takes on the look of the sky outside.
    const words = w.daylight.now.words, c = K.root().classList;
    const look = {Sunny: 'sunny', Raining: 'wet', Snowing: 'snowy', 'Snow on the ground': 'snowy', Cloudy: 'grey'}[words] || 'dark';
    ['sunny', 'wet', 'snowy', 'grey', 'dark'].forEach(x => c.toggle(x, x === look));
    K.clock();
    return w;
  });
  // Draws a page from the latest weather, now and every two minutes.
  function screen(name, draw) {
    SCREENS[name] = () => {
      view().innerHTML = '<div class="fp"></div>';
      const el = view().firstElementChild;
      if (W) { draw(el, W); arrive(); }
      every(120000, () => load().then(w => { if (K.tab() === name && document.contains(el)) { draw(el, w); arrive(); } }));
    };
  }

  const sun = '<circle cx="50" cy="50" r="20" fill="#ffd23f"/><g class="rays" stroke="#ffd23f" stroke-width="6" stroke-linecap="round"><path d="M50 10v9M50 81v9M10 50h9M81 50h9M22 22l6 6M72 72l6 6M22 78l6-6M72 28l6-6"/></g>';
  const cloud = (y, c) => `<path transform="translate(0 ${y})" d="M28 70a17 17 0 0 1 0-34 23 23 0 0 1 44 5 15 15 0 0 1-1 29z" fill="${c}"/>`;
  const PICTURE = {
    Sunny: sun, Cloudy: cloud(-3, '#c9d5e6'),
    Raining: cloud(-14, '#9db2cd') + '<g class="drops" stroke="#7fd3ff" stroke-width="5" stroke-linecap="round"><path d="M34 66l-4 14M52 66l-4 14M70 66l-4 14"/></g>',
    Snowing: cloud(-14, '#dce8f6') + '<g class="drops" fill="#fff"><circle cx="32" cy="70" r="4"/><circle cx="50" cy="78" r="4"/><circle cx="68" cy="70" r="4"/></g>',
    Dark: '<path d="M64 18a34 34 0 1 0 20 46A28 28 0 0 1 64 18z" fill="#f4e7b0"/>',
  };
  PICTURE['Snow on the ground'] = PICTURE.Snowing;
  const picture = w => `<svg class="wx" viewBox="0 0 100 100">${PICTURE[w] || PICTURE.Cloudy}</svg>`;

  const day = iso => { const d = new Date(iso + 'T12:00:00'); return DAY[d.getDay()].slice(0, 3) + ' ' + d.getDate() + ' ' + MONTH[d.getMonth()].slice(0, 3); };
  const mins = m => m == null ? '–' : Math.floor(Math.round(m) / 60) + 'h ' + two(Math.round(m) % 60) + 'm';
  // Forecast times come in UTC, some without saying so.
  const when = t => Date.parse(/Z$|[+-]\d\d:?\d\d$/.test(t) ? t : t + 'Z') / 1000;
  const EMOJI = {record: '🏆', warm: '🌡️', cold: '🥶', 'trend-up': '📈', 'trend-down': '📉', calendar: '📅', frost: '❄️', sun: '☀️', rain: '🌧️', dry: '🌵', noise: '👂', moon: '🌙'};
  const num = (v, text) => `<div><b>${v}</b><span class="muted small">${text}</span></div>`;

  const db = v => v == null ? '–' : Math.round(v) + ' dB';
  const deg = v => v == null ? '–' : t1(v) + '°';
  const pct = v => v == null ? '–' : Math.round(v) + '%';
  const signed = v => v == null ? '–' : (v > 0 ? '+' : v < 0 ? '−' : '') + t1(Math.abs(v)) + '°';
  const mean = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null;
  const has = v => v != null;
  const noon = iso => Date.parse(iso + 'T12:00:00') / 1000;
  const hour = h => two(h % 24) + ':00';
  const dayMonth = iso => { const d = new Date(iso + 'T12:00:00'); return d.getDate() + ' ' + MONTH[d.getMonth()].slice(0, 3); };
  const monthName = m => MONTH[+m.slice(5, 7) - 1];
  const plural = (n, word) => n + ' ' + word + (n === 1 ? '' : 's');
  const key = (colour, text) => `<span class="key"><i style="background:${colour}"></i>${esc(text)}</span>`;
  const keys = list => list.map(k => key(k[0], k[1])).join('');
  const none = text => `<div class="empty">${text}</div>`;
  const C = {temp: '#ffd23f', high: '#ff9f45', low: '#7fd3ff', hum: '#5eead4', sun: '#ffd23f', rain: '#5aa9ff', snow: '#e6f1ff', light: '#ffe08a', noise: '#c4a1ff', quiet: '#8fa3c4', extra: '#7ce0b0'};
  // From cold blue to hot red.
  const HEAT = [[-5, '#5b7cff'], [0, '#4dabf7'], [5, '#3bc9db'], [10, '#51cf66'], [15, '#c0eb75'], [20, '#ffd43b'], [25, '#ff922b'], [99, '#f03e3e']];
  const heat = t => HEAT.filter(h => t < h[0] + 2.5)[0][1];

  // ---------- charts ----------
  // Widths are in rem. A page is 95 wide inside the view, and 56 high under its chips.
  const WIDE = 95, HALF = 46.7;
  const rem = () => parseFloat(getComputedStyle(document.documentElement).fontSize);
  const panel = (title, legend, body, extra) => `<div class="card chart" ${extra || ''}><div class="row" style="justify-content:space-between;margin-bottom:.8rem"><b>${title}</b><div>${legend || ''}</div></div>${body}</div>`;
  const line = (w, g) => graph({clientWidth: w * rem()}, g);
  // Marks along the bottom of a time graph: every few hours, days or months, whichever suits.
  function marksFor(from, to) {
    const out = [], len = (to - from) / 86400, d = new Date(from * 1000);
    d.setMinutes(0, 0, 0);
    const step = len <= 1 ? 3 : 6;
    if (len <= 4) for (d.setHours(d.getHours() + step - d.getHours() % step); d / 1000 < to - 3600 * len; d.setHours(d.getHours() + step)) out.push([d / 1000, d.getHours() ? two(d.getHours()) + ':00' : DAY[d.getDay()].slice(0, 3)]);
    else if (len <= 100) for (d.setHours(0), d.setDate(d.getDate() + 1); d / 1000 < to - 86400 * len / 30; d.setDate(d.getDate() + Math.ceil(len / 8))) out.push([d / 1000, d.getDate() + ' ' + MONTH[d.getMonth()].slice(0, 3)]);
    else for (d.setHours(0), d.setDate(1), d.setMonth(d.getMonth() + 1); d / 1000 < to - 5 * 86400; d.setMonth(d.getMonth() + 1)) out.push([d / 1000, MONTH[d.getMonth()].slice(0, 3)]);
    return out;
  }
  // The last 48 hours of one reading.
  const two48 = (w, height, points, colour, unit) => {
    const to = Date.now() / 1000, from = to - 2 * 86400;
    return line(w, {from, to, height, unit, marks: marksFor(from, to), lines: [{points: points.filter(p => p[0] >= from), colour, width: 4, gap: 3 * 3600}]});
  };
  // Bars. g: {w, height, items: [{label, text, parts: [[from, to, colour]], dot}], lo, hi, fmt}. Labels thin out if they'd touch.
  function bars(g) {
    const m = rem(), W = Math.round((g.w - 3.7) * m), H = Math.round(g.height * m), L = 5 * m, B = 2.4 * m, T = 1.9 * m, n = g.items.length;
    const ends = [];
    g.items.forEach(i => i.parts.forEach(p => ends.push(p[0], p[1])));
    if (!ends.length) return none('Nothing logged yet.');
    let lo = has(g.lo) ? g.lo : Math.min.apply(null, ends), hi = has(g.hi) ? g.hi : Math.max.apply(null, ends);
    const gap = g.step || [.5, 1, 2, 5, 10, 20, 50, 100, 200].filter(x => (hi - lo) / x <= 6)[0] || 500;
    lo = Math.floor(lo / gap) * gap; hi = Math.ceil(hi / gap) * gap; if (hi === lo) hi += gap;
    const bw = (W - L) / n, y = v => T + (H - B - T) * (hi - v) / (hi - lo), fmt = g.fmt || (v => v);
    const skip = Math.ceil(n * (g.labels || 5.5) * m / (W - L)), wid = Math.max(1.5, bw * .74);
    let s = '';
    for (let v = lo; v <= hi + 1e-6; v += gap) s += `<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="#fff" stroke-opacity="${v === 0 && lo < 0 ? .45 : .12}"/><text x="${L - 10}" y="${y(v) + .45 * m}" text-anchor="end">${esc(fmt(v))}</text>`;
    g.items.forEach((it, i) => {
      const x = L + (i + .5) * bw;
      let high = lo;
      it.parts.forEach(p => {
        const base = Math.max(lo, p[0]);
        high = Math.max(high, p[1]);
        s += `<rect x="${(x - wid / 2).toFixed(1)}" width="${wid.toFixed(1)}" y="${y(p[1]).toFixed(1)}" height="${Math.max(p[1] > base ? 2 : 0, y(base) - y(p[1])).toFixed(1)}" rx="${Math.min(5, wid / 3).toFixed(1)}" fill="${p[2]}"/>`;
      });
      if (has(it.dot) && bw > 7) s += `<circle cx="${x.toFixed(1)}" cy="${y(it.dot).toFixed(1)}" r="${Math.min(5, bw / 4).toFixed(1)}" fill="#0b1020" stroke="#fff" stroke-opacity=".6"/>`;
      if (it.text && skip === 1) s += `<text x="${x.toFixed(1)}" y="${(y(high) - .4 * m).toFixed(1)}" text-anchor="middle" style="fill:#fff">${esc(it.text)}</text>`;
      if (it.label && i % skip === 0) s += `<text x="${x.toFixed(1)}" y="${H - .3 * m}" text-anchor="middle">${esc(it.label)}</text>`;
    });
    return `<svg style="height:${g.height}rem" viewBox="0 0 ${W} ${H}">${s}</svg>`;
  }
  // Squares coloured by value. rows: [{label, cells: [colour or null]}], marks: [[column, text]].
  function squares(w, height, rows, marks) {
    const m = rem(), W = Math.round((w - 3.7) * m), H = Math.round(height * m), L = 6 * m, B = 2.2 * m;
    const n = Math.max.apply(null, rows.map(r => r.cells.length)), cw = (W - L) / n, ch = (H - B) / rows.length, skip = Math.ceil(1.7 * m / ch);
    let s = '';
    rows.forEach((r, i) => {
      if (r.label && i % skip === 0) s += `<text x="${L - 10}" y="${(i * ch + ch / 2 + .45 * m).toFixed(1)}" text-anchor="end">${esc(r.label)}</text>`;
      r.cells.forEach((c, j) => { if (c !== undefined) s += `<rect x="${(L + j * cw).toFixed(1)}" y="${(i * ch).toFixed(1)}" width="${(cw - 2).toFixed(1)}" height="${(ch - 2).toFixed(1)}" rx="3" fill="${c || 'rgba(255,255,255,.08)'}"/>`; });
    });
    marks.forEach(k => { s += `<text x="${(L + (k[0] + (k[2] ? 0 : .5)) * cw).toFixed(1)}" y="${H - .3 * m}" text-anchor="${k[2] || 'middle'}">${esc(k[1])}</text>`; });
    return `<svg style="height:${height}rem" viewBox="0 0 ${W} ${H}">${s}</svg>`;
  }

  // A tab with several pages, picked with the chips along the top. list: [[key, label, draw(w) -> html, shown?(w)]].
  const at = {};
  function pages(name, list) {
    screen(name, (el, w) => {
      const all = list.filter(p => !p[3] || p[3](w)), p = all.filter(x => x[0] === at[name])[0] || all[0];
      if (!$('.ps', el)) el.innerHTML = '<div class="chips ps"></div><div class="pg"></div>';
      put($('.ps', el), all.map(x => `<div class="f chip ${x === p ? 'on' : ''}" ${attrs('page', name + ':' + x[0])}>${x[1]}</div>`).join(''));
      put($('.pg', el), p[2](w));
    });
  }
  actions.page = v => { v = v.split(':'); at[v[0]] = v[1]; K.redraw(); };
  const scroller = html => `<div class="scroll" style="top:8.4rem">${html}</div>`;
  const tile = (name, value, text) => `<div class="f tile" ${attrs('none', name)}><span class="muted small">${esc(name)}</span><b>${esc(value)}</b><span class="muted small">${esc(text || '')}</span></div>`;

  screen('now', (el, w) => {
    const T = w.temperature, n = T.now, D = w.daylight, S = D.sun_today || {}, P = w.pub;
    const coming = w.forecast.filter(h => when(h.time) > Date.now() / 1000 - 1800).slice(0, 8);
    put(el, w.warnings.map(x => `<div class="warn ${esc(String(x.level).toLowerCase())}">${esc(x.title)}</div>`).join('')
      + `<div class="bar3"><div class="card hero">${picture(D.now.words)}<div><div class="big">${t1(n.temperature)}<small>°C</small></div>
          <div class="word">${esc(D.now.words)}</div><div class="muted">${T.today ? 'Low ' + t1(T.today.low) + '°, high ' + t1(T.today.high) + '° today' : n.temperature == null ? 'No garden thermometer yet' : ''}</div></div></div>
        <div class="card"><h3>Sun</h3>${S.sunrise ? `<div class="sunline"><b>${esc(S.sunrise)}</b><i></i><b>${esc(S.sunset)}</b></div><div class="muted">${mins(S.length)} from sunrise to sunset</div>` : '<div class="muted">Add your postcode in Settings to see sunrise and sunset.</div>'}
          <div class="nums" style="margin-top:1.2rem">${num(pct(n.humidity), 'humidity')}${w.noise && w.noise.now ? num(db(w.noise.now.db), 'noise: ' + esc((w.noise.now.word || 'not listening').toLowerCase())) : ''}</div><div class="nums" style="margin-top:.8rem">${D.today ? num(mins(D.today.sun), 'sunshine today') + num(mins(D.today.snow || D.today.rain), (D.today.snow ? 'snow' : 'rain') + ' today') : ''}</div></div></div>`
      + (coming.length ? `<div class="card hours">${coming.map(h => `<div><span class="muted">${K.hm(when(h.time))}</span><b>${h.temp == null ? '–' : Math.round(h.temp) + '°'}</b><span class="small muted">${h.wind == null ? '' : Math.round(h.wind) + ' mph'}</span></div>`).join('')}</div>` : '')
      + `<div class="bar3" style="margin-top:1.6rem"><div class="card" style="flex:1.7"><h3>What stands out</h3>${w.insights.slice(0, w.warnings.length ? 3 : 5).map(i => `<div class="line"><i>${EMOJI[i.icon] || '•'}</i>${esc(i.text)}</div>`).join('') || '<div class="muted">Nothing unusual yet. This fills up as the log grows.</div>'}</div>
        ${P && P.score ? `<div class="card"><h3>Beer garden</h3><div class="big" style="font-size:4.6rem">${P.score.value}<small>/10</small></div><div class="word">${esc(P.where.place)}</div><div class="muted">${esc(P.where.why)}</div></div>` : ''}</div>`);
  });

  // ---------- coming up ----------
  const forecastPage = w => {
    const f = w.forecast.map(h => ({t: when(h.time), h})).filter(x => has(x.h.temp));
    if (f.length < 2) return none('No forecast yet. Add your postcode in Settings, under Your area, on the PC or phone.');
    const from = f[0].t, to = f[f.length - 1].t, marks = marksFor(from, to), of = k => f.map(x => [x.t, x.h[k]]);
    const gust = Math.max.apply(null, f.map(x => x.h.gust || 0));
    return panel('Temperature', '', line(WIDE, {from, to, height: 21, marks, lines: [{points: of('temp'), colour: C.temp, width: 4, gap: 4 * 3600}]}))
      + panel('Wind', keys([[C.low, 'Wind mph'], [C.quiet, 'Gusts mph']]), line(WIDE, {from, to, height: 18, unit: ' ', marks, lines: [{points: of('gust'), colour: C.quiet, width: 2.5, gap: 4 * 3600}, {points: of('wind'), colour: C.low, width: 4, gap: 4 * 3600}]})
        + (gust ? `<div class="muted">Strongest gust ${Math.round(gust)} mph.</div>` : ''), 'style="margin-top:1.4rem"');
  };
  const why = list => (list || []).slice(0, 6).map(x => `<div class="line"><i>${x.sign === '+' ? '👍' : x.sign === '−' ? '👎' : '•'}</i>${esc(x.text)}</div>`).join('');
  const gardenPage = w => {
    const P = w.pub, b = P.beer, hours = (P.hours || []).filter(h => has(h.score)).slice(0, 13);
    const best = hours.reduce((a, h) => !a || h.score > a.score ? h : a, null);
    const row = (name, list) => `<div style="margin-bottom:.9rem"><h3 style="margin:0">${name}</h3>${esc((list || []).join(', '))}</div>`;
    return `<div class="bar3"><div class="card"><h3>Beer garden</h3><div class="big">${P.score.value}<small>/10</small></div><div class="word">${esc(P.score.word)}</div>${why(P.why)}</div>
      <div class="card" style="flex:1.3"><div class="word" style="margin-top:0">${esc(P.where.place)}</div><div class="muted" style="margin-bottom:1rem">${esc(P.where.why)}</div>${row('Drink', P.drinks)}${row('Eat', P.food)}${row('Wear', P.wear)}</div>
      ${b ? `<div class="card"><h3>${esc(b.name)}</h3><div class="big" style="font-size:4.6rem">${t1(b.temp)}<small>°C</small></div><div class="word">Perfect for ${esc(b.style)}</div><div class="muted">${esc(b.text)}</div>${P.tip ? `<div style="margin-top:.8rem">${esc(P.tip)}</div>` : ''}${has(P.garage) ? `<div class="muted" style="margin-top:.8rem">Garage ${t1(P.garage)}°C</div>` : ''}</div>` : ''}</div>`
      + (hours.length ? panel('Best garden hours' + (best ? ': ' + esc(best.day + ' ' + best.hour) : ''), '', bars({w: WIDE, height: 17, lo: 0, hi: 10, step: 5, items: hours.map(h => ({label: h.hour, text: String(h.score), parts: [[0, h.score, h.score >= 7 ? '#ffc53d' : h.score >= 5 ? '#d9a23a' : '#8a6a3a']]}))})) : '');
  };
  const bbqPage = w => {
    const B = w.bbq, d = B.days.filter(x => x.day === B.best)[0] || B.days[0];
    const bits = [d.best ? 'best around ' + d.best : '', has(d.feels) ? 'feels like ' + Math.round(d.feels) + '°C' : '', d.sunset ? 'sunset ' + d.sunset : '', d.words || ''].filter(Boolean).join(', ');
    return `<div class="days10">${B.days.map(x => `<div class="card ${x.day === B.best ? 'best' : ''}"><b>${day(x.day).split(' ').slice(0, 2).join(' ')}</b>
      <div class="sc">${esc(x.score)}</div><div>${esc(x.word)}</div><div class="muted small">${x.temp == null ? '' : Math.round(x.temp) + '°C'}${x.rain == null ? '' : ', rain ' + x.rain + '%'}</div></div>`).join('')}</div>
      <div class="card" style="margin-top:1.6rem"><h3>The best evening</h3><div class="word" style="margin-top:0">${day(d.day)}: ${esc(d.word)}, ${esc(d.score)} out of 10</div><div class="muted">${esc(bits.charAt(0).toUpperCase() + bits.slice(1))}</div><div style="margin-top:.8rem">${why(d.why)}</div></div>
      ${B.source ? `<div class="muted small" style="margin-top:1rem">From ${esc(B.source)}.</div>` : ''}`;
  };
  const comparePage = w => {
    const M = w.more.compare, n = M.now || {}, S = M.score, st = (M.station && M.station.name) || 'Weather station';
    const box = (name, o, text) => o ? `<div class="card"><h3>${esc(name)}</h3><div class="big" style="font-size:4rem">${has(o.temp) ? t1(o.temp) : '–'}<small>°C</small></div><div class="muted">${esc(text.filter(Boolean).join(', '))}</div></div>` : '';
    const diff = n.garden && n.forecast && has(n.garden.temp) && has(n.forecast.temp) ? n.garden.temp - n.forecast.temp : null;
    const L = [[M.garden, C.extra, 'Garden'], [(M.forecast_past || []).concat(M.forecast_ahead || []), C.low, 'Forecast'], [M.station_series, C.high, st]].filter(x => x[0] && x[0].length > 1);
    const ts = [].concat.apply([], L.map(x => x[0].map(p => p[0]))), from = Math.min.apply(null, ts), to = Math.max.apply(null, ts);
    return `<div class="bar3">${box('Your garden', n.garden, n.garden ? [has(n.garden.hum) ? pct(n.garden.hum) + ' humidity' : ''] : [])}${box('The Met Office said', n.forecast, n.forecast ? [n.forecast.words, has(n.forecast.rain) ? pct(n.forecast.rain) + ' chance of rain' : ''] : [])}
      ${box(st, n.station, n.station ? [n.station.words, has(n.station.wind) ? 'wind ' + Math.round(n.station.wind) + ' mph' : '', has(n.station.mslp) ? Math.round(n.station.mslp) + ' hPa' : ''] : [])}
      ${diff == null ? '' : `<div class="card"><h3>Difference</h3><div class="big" style="font-size:4rem">${signed(diff)}</div><div class="muted">The garden is ${Math.abs(diff) < .5 ? 'right on the forecast' : diff > 0 ? 'warmer than forecast' : 'colder than forecast'}</div></div>`}</div>`
      + (L.length ? panel('Temperature', keys(L.map(x => [x[1], x[2]])), line(WIDE, {from, to, height: 20, marks: marksFor(from, to), lines: L.map(x => ({points: x[0], colour: x[1], width: 3.5, gap: 4 * 3600}))})) : '')
      + (S ? `<div class="card" style="margin-top:1.4rem;display:flex;align-items:center"><div class="big" style="font-size:4.6rem;margin-right:2.4rem">${S.right_pct}%</div><div><b>How often the forecast was right, over ${plural(S.days, 'day')}</b>${S.words.slice(0, 3).map(x => `<div class="muted">${esc(x)}</div>`).join('')}
        <div class="muted">The high was out by ${S.high_error}° on average${has(S.low_error) ? `, the low by ${S.low_error}°` : ''}.</div></div></div>` : '');
  };
  const compareDays = w => {
    const D = w.more.compare.days.slice().reverse(), st = D.some(r => has(r.st_high));
    return table(['Day', 'Forecast high', 'Garden high', 'Forecast low', 'Garden low', 'Rain chance', 'Rain seen'].concat(st ? ['Station high', 'Station low'] : []),
      D.map(r => [r.day, day(r.day), deg(r.fc_high), deg(r.high), deg(r.fc_low), deg(r.low), pct(r.fc_rain), mins(r.rain)].concat(st ? [deg(r.st_high), deg(r.st_low)] : [])));
  };
  // Rows to scroll through: each is [key, cell, cell, ...].
  const table = (head, rows) => `<div class="tr hd" style="margin:0 -3.4rem 0 -2.6rem">${head.map(h => `<span>${h}</span>`).join('')}</div><div class="scroll" style="top:11rem"><div class="tbl">${rows.map(r => `<div class="f tr" ${attrs('none', r[0])}>${r.slice(1).map(c => `<span>${esc(c)}</span>`).join('')}</div>`).join('')}</div></div>`;
  const cmp = w => (w.more && w.more.compare) || {};
  pages('next', [['hours', 'Forecast', forecastPage], ['pub', 'Beer garden', gardenPage, w => w.pub && w.pub.score], ['bbq', 'Barbecue evenings', bbqPage, w => w.bbq && w.bbq.days.length],
    ['met', 'Garden v Met Office', comparePage, w => cmp(w).has_forecast || (cmp(w).garden || []).length], ['metdays', 'Was it right?', compareDays, w => (cmp(w).days || []).length]]);

  // ---------- noise, in decibels ----------
  const silent = 'No noise readings yet. Switch on garden noise in the Weather tab on the PC or phone.';
  const noiseNow = w => {
    const N = w.noise;
    if (!N) return none(silent);
    const n = N.now || {}, t = N.today || [], d0 = new Date();
    d0.setHours(0, 0, 0, 0);
    const from = d0 / 1000, to = Math.max(from + 3600, Date.now() / 1000), today = w.days.filter(d => d.day === w.today)[0] || {};
    const peak = t.reduce((a, r) => has(r[2]) && (!a || r[2] > a[2]) ? r : a, null);
    const rung = (N.scale || []).filter(s => has(n.db) && n.db < s[0])[0];
    return `<div class="bar3"><div class="card"><h3>Garden noise now</h3><div class="big">${has(n.db) ? Math.round(n.db) : '–'}<small> dB</small></div><div class="word">${esc(n.word || 'Not listening')}</div><div class="muted">${n.like ? 'Like ' + esc(n.like) : ''}</div>
        <div class="meter"><i style="width:${has(n.db) ? Math.max(2, Math.min(100, (n.db - 20) / 70 * 100)) : 0}%;background:${C.noise}"></i></div>
        <div class="nums" style="margin-top:1.4rem">${num(db(today.noise), 'today, on average')}${num(peak ? db(peak[2]) : '–', peak ? 'loudest, at ' + two(Math.floor(peak[0] / 60)) + ':' + two(peak[0] % 60) : 'loudest today')}</div></div>
      <div class="card" style="flex:1.3"><h3>What the decibels mean</h3>${(N.scale || []).map((s, i, a) => `<div class="rung ${s === rung ? 'on' : ''}"><b>${i === 0 ? 'Under ' + s[0] : i === a.length - 1 ? 'Over ' + a[i - 1][0] : a[i - 1][0] + ' to ' + s[0]} dB</b><div>${esc(s[1])}<span class="muted small">, like ${esc(s[2])}</span></div></div>`).join('')}</div></div>`
      + panel('Today', keys([[C.noise, 'Average'], [C.quiet, 'Loudest']]), t.length > 3 ? line(WIDE, {from, to, height: 17, unit: ' dB', marks: marksFor(from, to), lines: [{points: t.map(r => [from + r[0] * 60, r[2]]), colour: C.quiet, width: 1.5, gap: 1800}, {points: t.map(r => [from + r[0] * 60, r[1]]), colour: C.noise, width: 4, gap: 1800}]}) : '<div class="muted">Today\'s graph starts after a few minutes of listening.</div>');
  };
  const noiseDays = w => {
    const S = (w.noise && w.noise.stats) || {}, D = w.days.filter(d => has(d.noise_day) || has(d.noise));
    if (D.length < 2) return none('Needs a couple of days of listening.');
    const from = noon(D[0].day), to = noon(D[D.length - 1].day), of = k => D.map(d => [noon(d.day), d[k]]);
    return `<div class="card nums" style="margin-bottom:1.4rem">${num(db(S.avg), 'usual')}${num(db(S.day_avg), 'daytime')}${num(db(S.night_avg), 'at night')}${S.loudest ? num(db(S.loudest.db), 'loudest, ' + day(S.loudest.day) + (S.loudest.at ? ' ' + esc(S.loudest.at) : '')) : ''}${S.quietest ? num(db(S.quietest.db), 'quietest, ' + day(S.quietest.day)) : ''}${S.busiest_day ? num(db(S.busiest_day.db), 'noisiest day, ' + day(S.busiest_day.day)) : ''}${has(S.loud_minutes) ? num(S.loud_minutes, 'loud minutes' + (w.noise.loud ? `, over ${Math.round(w.noise.loud)} dB` : '')) : ''}</div>`
      + panel('Each day', keys([[C.noise, 'Daytime'], [C.low, 'Night'], [C.quiet, 'Background']]), line(WIDE, {from, to, height: 34, unit: ' dB', marks: marksFor(from, to), lines: [{points: of('quiet'), colour: C.quiet, width: 2, gap: 3 * 86400}, {points: of('noise_night'), colour: C.low, width: 3.5, gap: 3 * 86400}, {points: of('noise_day'), colour: C.noise, width: 4, gap: 3 * 86400}]}));
  };
  const noiseHours = w => {
    const S = (w.noise && w.noise.stats) || {}, H = S.hours || [], got = H.filter(has);
    const week = [[], [], [], [], [], [], []];
    w.days.forEach(d => { if (has(d.noise_day)) week[(new Date(d.day + 'T12:00:00').getDay() + 6) % 7].push(d.noise_day); });
    const avg = week.map(mean), days = avg.filter(has);
    const chart = (items, vals, height) => bars({w: WIDE, height, lo: Math.min.apply(null, vals) - 5, fmt: v => v + ' dB', items});
    if (got.length < 6) return none('Needs a day of listening.');
    return panel('The usual noise at each hour', has(S.loudest_hour) && has(S.quietest_hour) ? `<span class="muted">Loudest around ${hour(S.loudest_hour)}, quietest around ${hour(S.quietest_hour)}</span>` : '',
      chart(H.map((v, h) => ({label: two(h), text: has(v) ? String(Math.round(v)) : '', parts: has(v) ? [[0, v, C.noise]] : []})), got, 22))
      + (days.length > 2 ? panel('Through the week, in the daytime', '', chart(avg.map((v, i) => ({label: DAY[(i + 1) % 7], text: has(v) ? db(v) : '', parts: has(v) ? [[0, v, C.noise]] : []})), days, 19), 'style="margin-top:1.4rem"') : '');
  };
  pages('noise', [['now', 'Now and today', noiseNow], ['days', 'Day by day', noiseDays, w => w.noise], ['hours', 'By hour and weekday', noiseHours, w => w.noise]]);

  // ---------- temperature ----------
  const recordNums = w => {
    const R = w.temperature.records;
    return `<div class="card nums" style="margin-top:1.4rem">${R ? num(deg(R.highest.value), 'hottest, ' + day(R.highest.day)) + num(deg(R.lowest.value), 'coldest, ' + day(R.lowest.day))
      + num(R.frost_days, R.frost_days === 1 ? 'frosty day' : 'frosty days') + num(R.days, 'days in the log') : '<div class="muted">Records start once the garden thermometer has logged a day.</div>'}</div>`;
  };
  const twoDays = w => {
    const T = w.temperature.h48 || [];
    return panel('Garden temperature', '', two48(WIDE, 23, T.map(p => [p[0], p[1]]), C.temp)) + panel('Humidity', '', two48(WIDE, 16, T.map(p => [p[0], p[2]]), C.hum, '%'), 'style="margin-top:1.4rem"');
  };
  const daily = n => w => {
    const D = w.days.slice(-n).filter(d => has(d.low) && has(d.high));
    if (D.length < 2) return none('The temperature log needs a couple of days first.');
    return panel('Each day, from its low to its high', '<span class="muted">The dot is the average</span>', bars({w: WIDE, height: 38, fmt: v => v + '°', items: D.map(d => ({label: n > 7 ? dayMonth(d.day) : day(d.day), parts: [[d.low, d.high, heat((d.low + d.high) / 2)]], dot: d.avg}))})) + recordNums(w);
  };
  const byHour = w => {
    const by = {}, H = w.temperature.hourly || [];
    H.forEach(p => { const d = new Date(p[0] * 1000), k = d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate()); by[k] = by[k] || []; (by[k][d.getHours()] = by[k][d.getHours()] || []).push(p[1]); });
    const ks = Object.keys(by).sort(), marks = [];
    for (let h = 0; h < 24; h += 3) marks.push([h, hour(h)]);
    return panel('Every hour of the last month', keys(HEAT.map((x, i) => [x[1], i === HEAT.length - 1 ? '30°' : x[0] + '°'])), squares(WIDE, 48, ks.map(k => { const c = []; for (let h = 0; h < 24; h++) c.push(by[k][h] ? heat(mean(by[k][h])) : null); return {label: dayMonth(k), cells: c}; }), marks));
  };
  const typical = w => {
    const hrs = [];
    for (let h = 0; h < 24; h++) hrs.push([]);
    (w.temperature.hourly || []).forEach(p => { if (has(p[1])) hrs[new Date(p[0] * 1000).getHours()].push(p[1]); });
    const avg = hrs.map(mean), got = avg.filter(has), warm = avg.indexOf(Math.max.apply(null, got)), cold = avg.indexOf(Math.min.apply(null, got));
    return panel('A typical day, over the last month', '<span class="muted">Bars: coldest to warmest at that hour. Dots: the average</span>', bars({w: WIDE, height: 38, labels: 3, fmt: v => v + '°', items: hrs.map((a, h) => ({label: two(h), parts: a.length ? [[Math.min.apply(null, a), Math.max.apply(null, a), heat(avg[h])]] : [], dot: avg[h]}))}))
      + `<div class="card nums" style="margin-top:1.4rem">${num(hour(warm), 'usually warmest, ' + deg(avg[warm]))}${num(hour(cold), 'usually coldest, ' + deg(avg[cold]))}</div>`;
  };
  const howOften = w => {
    const D = w.days.filter(d => has(d.avg)), b = {};
    if (D.length < 5) return none('Needs a few more days.');
    D.forEach(d => { const k = Math.floor(d.avg); b[k] = (b[k] || 0) + 1; });
    const ks = Object.keys(b).map(Number), items = [], lo = Math.min.apply(null, ks), hi = Math.max.apply(null, ks);
    for (let k = lo; k <= hi; k++) items.push({label: k + '°', text: b[k] ? String(b[k]) : '', parts: b[k] ? [[0, b[k], heat(k + .5)]] : []});
    // Warm and damp: each day's humidity against its temperature.
    const damp = D.filter(d => has(d.hum)), sum = {};
    damp.forEach(d => { const k = Math.floor(d.avg / 2) * 2; (sum[k] = sum[k] || []).push(d.hum); });
    const dk = Object.keys(sum).map(Number).sort((x, y) => x - y);
    return panel('How many days had each average temperature', `<span class="muted">${plural(D.length, 'day')}</span>`, bars({w: WIDE, height: 22, lo: 0, labels: 3, items}))
      + (damp.length > 4 ? panel('Warm and damp: the usual humidity at each temperature', '', bars({w: WIDE, height: 18, lo: Math.min(40, Math.floor(Math.min.apply(null, dk.map(k => mean(sum[k]))) / 10) * 10), hi: 100, fmt: v => v + '%', items: dk.map(k => ({label: k + ' to ' + (k + 2) + '°', text: pct(mean(sum[k])), parts: [[0, mean(sum[k]), C.hum]]}))}), 'style="margin-top:1.4rem"') : '');
  };
  const months = w => {
    const M = (w.temperature.months || []).slice(-24);
    if (!M.length) return none('The first month is still being logged.');
    return panel('Each month, from its lowest to its highest', '<span class="muted">The dot is the average</span>', bars({w: WIDE, height: 30, fmt: v => v + '°', labels: 3.5, items: M.map(m => ({label: monthName(m.month).slice(0, 3), text: M.length <= 14 ? t1(m.low) + ' to ' + t1(m.high) : '', parts: [[m.low, m.high, heat(m.avg)]], dot: m.avg}))}))
      + panel('Frosty nights', '', bars({w: WIDE, height: 11, lo: 0, labels: 3.5, items: M.map(m => ({label: monthName(m.month).slice(0, 3), text: String(m.frost_days), parts: [[0, m.frost_days, C.snow]]}))}), 'style="margin-top:1.4rem"');
  };
  pages('log', [['2d', 'Two days', twoDays], ['7d', 'Week', daily(7)], ['30d', 'Month', daily(30)], ['90d', '3 months', daily(90)], ['year', 'Year', daily(365)], ['hours', 'Hour by hour', byHour, w => (w.temperature.hourly || []).length > 48],
    ['typical', 'Typical day', typical, w => (w.temperature.hourly || []).length > 48], ['often', 'How often', howOften], ['months', 'Months', months]]);

  // ---------- sun and rain ----------
  const toHours = t => t ? +t.slice(0, 2) + +t.slice(3, 5) / 60 : null;
  const lightPage = w => {
    const D = w.daylight, T = D.today, S = D.stats || {}, days = w.days.slice(-90).filter(d => d.sunrise && d.sunset);
    const RUN = {L: C.light, l: C.light, D: '#31416b', d: '#31416b', '?': 'rgba(255,255,255,.1)'}, WET = {s: C.high, r: C.rain, w: C.snow};
    const strip = (runs, col, h) => `<div style="position:relative;height:${h}rem;margin:.5rem 0;border-radius:.6rem;overflow:hidden;background:rgba(255,255,255,.07)">${(runs || []).map(r => `<i style="position:absolute;top:0;bottom:0;left:${(r[0] / 14.4).toFixed(2)}%;width:${((r[1] - r[0]) / 14.4).toFixed(2)}%;background:${col[r[2]]}"></i>`).join('')}</div>`;
    const light = T ? (T.light || 0) + (T.est_light || 0) : null, dark = T ? (T.dark || 0) + (T.est_dark || 0) : null;
    return (T && T.runs ? panel('Today, midnight to midnight', keys([[C.light, 'Light'], ['#31416b', 'Dark'], [C.high, 'Sunshine'], [C.rain, 'Rain'], [C.snow, 'Snow']]), strip(T.runs, RUN, 2.4) + strip(T.wruns, WET, 1.6)
        + '<div class="row muted small" style="justify-content:space-between"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>') : '')
      + `<div class="card nums" style="margin:1.4rem 0">${T ? num(mins(light), 'light so far today') + num(mins(dark), 'dark so far today') : ''}${S.average_light ? num(mins(S.average_light), 'light on a usual day') : ''}${S.longest ? num(mins(S.longest.light), 'most, ' + day(S.longest.day)) : ''}${S.shortest ? num(mins(S.shortest.light), 'least, ' + day(S.shortest.day)) : ''}</div>`
      + (days.length ? panel('Sunrise to sunset', '<span class="muted">The dot is when the camera saw it get light</span>', bars({w: WIDE, height: 25, lo: 0, hi: 24, step: 6, fmt: hour, items: days.map(d => ({label: dayMonth(d.day), parts: [[toHours(d.sunrise), toHours(d.sunset), C.light]], dot: toHours(d.light_from)}))})) : '<div class="card muted">Add your postcode in Settings to see sunrise and sunset.</div>');
  };
  const skyDays = w => {
    const D = w.days.slice(-90).filter(d => has(d.sun)), S = w.daylight.stats || {};
    if (!D.length) return none('The camera hasn\'t logged any days yet.');
    return panel('What the camera saw each day, in hours', keys([[C.sun, 'Sunshine'], [C.rain, 'Rain'], [C.snow, 'Snow']]), bars({w: WIDE, height: 37, lo: 0, fmt: v => v + 'h', items: D.map(d => { let b = 0; return {label: dayMonth(d.day), parts: [['sun', C.sun], ['rain', C.rain], ['snow', C.snow]].map(k => { const v = (d[k[0]] || 0) / 60; b += v; return [b - v, b, k[1]]; }).filter(p => p[1] > p[0])}; })}))
      + (has(S.sunny_days) ? `<div class="card nums" style="margin-top:1.4rem">${num(mins(S.sun), 'sunshine in the log')}${num(mins(S.rain), 'rain in the log')}${num(S.sunny_days, S.sunny_days === 1 ? 'sunny day' : 'sunny days')}${num(S.rain_days, S.rain_days === 1 ? 'wet day' : 'wet days')}${num(S.snow_days, S.snow_days === 1 ? 'snowy day' : 'snowy days')}</div>` : '');
  };
  const rainPage = w => {
    const R = w.more.rain, n = R.now, H = R.hours || [], M = R.months || [], spell = s => plural(s.days, 'day');
    return `<div class="card nums" style="margin-bottom:1.4rem">${n ? num(spell(n), (n.kind === 'dry' ? 'dry' : 'wet') + ' spell, since ' + day(n.from)) : ''}${R.this_month ? num(mins(R.this_month.rain), `this month, ${R.this_month.wet_days} wet of ${plural(R.this_month.days, 'day')}`) : ''}${R.longest_dry ? num(spell(R.longest_dry), 'longest dry spell, to ' + day(R.longest_dry.to)) : ''}${R.longest_wet ? num(spell(R.longest_wet), 'longest wet spell, to ' + day(R.longest_wet.to)) : ''}${R.wettest ? num(mins(R.wettest.rain), 'wettest day, ' + day(R.wettest.day)) : ''}${R.last_rain ? num(dayMonth(R.last_rain), 'last rain') : ''}</div>`
      + panel('Rain each day', keys([[C.rain, 'Rain'], [C.snow, 'Snow']]) + '<span class="muted">Time seen falling, not millimetres</span>', bars({w: WIDE, height: 16, lo: 0, fmt: v => v + 'h', items: R.days.map(d => { const a = (d.rain || 0) / 60, b = (d.snow || 0) / 60; return {label: dayMonth(d.day), parts: [[0, a, C.rain], [a, a + b, C.snow]].filter(p => p[1] > p[0])}; })}))
      + `<div class="row" style="margin-top:1.4rem"><div style="width:${HALF}rem;margin-right:1.6rem">${panel('When it rains, minutes by hour', '', bars({w: HALF, height: 13, lo: 0, labels: 3, items: H.map((v, h) => ({label: two(h), parts: v ? [[0, v, C.rain]] : []}))}))}</div>
        <div style="width:${HALF}rem">${panel('Rain each month', '', bars({w: HALF, height: 13, lo: 0, labels: 4, fmt: v => v + 'h', items: M.map(m => ({label: monthName(m.month).slice(0, 3), parts: m.rain ? [[0, m.rain / 60, C.rain]] : []}))}))}</div></div>`;
  };
  const totals = w => {
    const m = {};
    w.days.forEach(d => { const k = d.day.slice(0, 7), r = m[k] = m[k] || {sun: 0, rain: 0, light: 0, frost: 0, n: 0}; r.sun += d.sun || 0; r.rain += (d.rain || 0) + (d.snow || 0); if (has(d.light)) { r.light += d.light; r.n++; } if (has(d.low) && d.low < 0) r.frost++; });
    const ks = Object.keys(m).sort().slice(-12);
    const one = (title, of, colour, h) => `<div style="width:${HALF}rem;margin:0 1.5rem 1.4rem 0">${panel(title, '', bars({w: HALF, height: 20, lo: 0, labels: 3.6, fmt: v => v + (h ? 'h' : ''), items: ks.map(k => ({label: monthName(k).slice(0, 3), text: String(Math.round(of(m[k]))), parts: of(m[k]) ? [[0, of(m[k]), colour]] : []}))}))}</div>`;
    return ks.length ? `<div style="display:flex;flex-wrap:wrap;margin-right:-1.6rem">${one('Sunshine, hours', r => r.sun / 60, C.sun, 1)}${one('Rain and snow, hours', r => r.rain / 60, C.rain, 1)}${one('Daylight a day, hours', r => r.n ? r.light / r.n / 60 : 0, C.light, 1)}${one('Frosty nights', r => r.frost, C.snow)}</div>` : none('The first month is still being logged.');
  };
  pages('light', [['day', 'Daylight', lightPage], ['sky', 'Sunshine, rain and snow', skyDays], ['rain', 'Rain gauge', rainPage, w => w.more && w.more.rain && (w.more.rain.days || []).length], ['months', 'Month totals', totals]]);

  // ---------- all statistics ----------
  const unit = (x, v) => has(v) ? t1(v) + x.unit : '–';
  const readings = w => {
    const T = w.temperature, n = T.now, d = T.today || {}, D = w.daylight, t = D.today, S = D.sun_today || {}, N = w.noise && w.noise.now, out = [];
    const st = D.stats || {}, sofar = new Date().getHours() * 60 + new Date().getMinutes();
    out.push(['Garden temperature', has(n.temperature) ? t1(n.temperature) + '°C' : '–', n.t ? 'measured at ' + K.hm(n.t) : T.sensor || '']);
    if (has(d.high)) out.push(['Today\'s high', deg(d.high), d.high_at ? 'at ' + d.high_at : ''], ['Today\'s low', deg(d.low), d.low_at ? 'at ' + d.low_at : ''], ['Today\'s average', deg(d.avg), has(d.hum) ? 'average humidity ' + pct(d.hum) : '']);
    if (has(n.humidity)) out.push(['Humidity', pct(n.humidity), n.humidity >= 90 ? 'very damp' : n.humidity >= 75 ? 'damp' : n.humidity >= 50 ? 'comfortable' : 'dry']);
    if (N) out.push(['Noise now', db(N.db), N.like || N.word || 'not listening']);
    if (t) {
      out.push(['Light so far today', mins((t.light || 0) + (t.est_light || 0)), 'of ' + mins(sofar) + ' since midnight'], ['Sunshine today', mins(t.sun), 'bright with hard shadows'], ['Rain today', mins(t.rain), has(st.rain_days) ? plural(st.rain_days, 'wet day') + ' lately' : 'seen falling']);
      if (t.snow || t.lying) out.push(['Snow today', mins(t.snow), t.lying ? 'on the ground for ' + mins(t.lying) : 'seen falling']);
    }
    if (S.sunrise) out.push(['Sunrise', S.sunrise, t && t.light_from ? 'camera saw light at ' + t.light_from : ''], ['Sunset', S.sunset, t && t.dark_from ? 'camera saw dark at ' + t.dark_from : ''], ['Day length', mins(S.length), 'sunrise to sunset']);
    w.sensors.forEach(s => out.push([s.name, deg(s.temperature), [has(s.low) ? 'low ' + deg(s.low) + ', high ' + deg(s.high) : '', has(s.humidity) ? pct(s.humidity) : ''].filter(Boolean).join(', ')]));
    w.extras.forEach(x => out.push([x.name, unit(x, x.now), x.today ? 'low ' + unit(x, x.today.low) + ', high ' + unit(x, x.today.high) : x.t ? 'at ' + K.hm(x.t) : 'not read yet']));
    return scroller(`<div class="tiles">${out.map(x => tile(x[0], x[1], x[2])).join('')}</div>`);
  };
  const records = w => {
    const R = w.temperature.records, D = w.daylight.stats || {}, N = (w.noise && w.noise.stats) || {}, T = w.temperature.trend || {}, out = [];
    const at2 = r => day(r.day) + (r.at ? ', ' + r.at : '');
    if (R) {
      out.push(['Highest', deg(R.highest.value), at2(R.highest)], ['Lowest', deg(R.lowest.value), at2(R.lowest)]);
      if (R.warmest_day) out.push(['Warmest day', deg(R.warmest_day.value), 'average, ' + day(R.warmest_day.day)], ['Coldest day', deg(R.coldest_day.value), 'average, ' + day(R.coldest_day.day)]);
      out.push(['Frosty nights', String(R.frost_days), R.since ? 'since ' + day(R.since) + ' ' + R.since.slice(0, 4) : 'in ' + plural(R.days, 'day')]);
      if (R.longest_frost) out.push(['Longest frost', plural(R.longest_frost.days, 'night'), R.longest_frost.ending ? 'ending ' + day(R.longest_frost.ending) : 'none yet']);
    }
    if (D.longest) out.push(['Most daylight', mins(D.longest.light), day(D.longest.day)], ['Least daylight', mins(D.shortest.light), day(D.shortest.day)]);
    if (N.loudest) out.push(['Loudest moment', db(N.loudest.db), at2(N.loudest)]);
    if (N.quietest) out.push(['Quietest', db(N.quietest.db), day(N.quietest.day)]);
    w.extras.forEach(x => { if (x.highest) out.push([x.name + ' highest', unit(x, x.highest.high), day(x.highest.day)]); if (x.lowest) out.push([x.name + ' lowest', unit(x, x.lowest.low), day(x.lowest.day)]); });
    if (has(T.week_change)) out.push(['This week against last', signed(T.week_change), deg(T.week) + ' against ' + deg(T.last_week)]);
    if (has(T.month_change)) out.push(['30 days against the 30 before', signed(T.month_change), deg(T.month) + ' against ' + deg(T.last_month)]);
    if (has(T.vs_year_ago)) out.push(['Against a year ago', signed(T.vs_year_ago), 'a year ago: ' + deg(T.year_ago)]);
    if (has(T.per_week)) out.push(['Heading', signed(T.per_week), 'a week, over the last month']);
    return out.length ? scroller(`<div class="tiles">${out.map(x => tile(x[0], x[1], x[2])).join('')}</div>`) : none('Records start once a day has been logged.');
  };
  const everyDay = w => table(['Day', 'Low', 'High', 'Average', 'Humidity', 'Daylight', 'Sun', 'Rain', 'Noise'],
    w.days.slice(-92).reverse().map(d => [d.day, day(d.day), deg(d.low), deg(d.high), deg(d.avg), pct(d.hum), mins(d.light), mins(d.sun), mins(d.rain), db(d.noise)]));
  // The year at a glance: a square a day, a row for each of the website's five.
  const shade = (hex, f) => { f = Math.max(.08, Math.min(1, f || 0)); return 'rgba(' + [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)).join(',') + ',' + f.toFixed(2) + ')'; };
  const GLANCE = [['Temperature', d => d.avg, heat], ['Sunshine', d => d.sun, v => shade(C.sun, v / 480)], ['Rain', d => has(d.rain) ? d.rain + (d.snow || 0) : null, v => shade(C.rain, v / 240)],
    ['Daylight', d => d.light, v => shade(C.light, (v - 400) / 700)], ['Noise', d => d.noise, v => shade(C.noise, (v - 25) / 40)]];
  const glance = w => {
    const by = {}, end = new Date(w.today + 'T12:00:00'), from = new Date(end);
    w.days.forEach(d => { by[d.day] = d; });
    from.setDate(from.getDate() - 364); from.setDate(from.getDate() - (from.getDay() + 6) % 7);
    return GLANCE.filter(g => g[0] !== 'Noise' || w.noise).map(g => {
      const rows = ['M', '', 'W', '', 'F', '', 'S'].map(l => ({label: l, cells: []})), marks = [];
      for (let d = new Date(from), i = 0; d <= end; d.setDate(d.getDate() + 1), i++) {
        const x = by[d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate())], v = x ? g[1](x) : null;
        rows[i % 7].cells.push(has(v) ? g[2](v) : null);
        if (i % 7 === 0 && d.getDate() <= 7) marks.push([i / 7, MONTH[d.getMonth()].slice(0, 3), 'start']);
      }
      return `<div class="f" style="margin-bottom:1.2rem" ${attrs('none', g[0])}>${panel(g[0], '', squares(WIDE, 15, rows, marks))}</div>`;
    });
  };
  const others = w => scroller(w.extras.map(x => {
    const D = (x.days || []).slice(-90);
    return `<div class="f" style="margin-bottom:1.2rem" ${attrs('none', x.name)}>${panel(esc(x.name) + ', last two days', `<span class="muted">Now ${esc(unit(x, x.now))}</span>`, two48(WIDE, 17, x.h48 || [], C.extra, esc(x.unit.replace('°C', '°'))))}</div>`
      + (D.length > 1 ? `<div class="f" style="margin-bottom:1.2rem" ${attrs('none', x.name + ' days')}>${panel(esc(x.name) + ', each day from low to high', '', bars({w: WIDE, height: 17, fmt: v => v + x.unit.replace('°C', '°'), items: D.map(d => ({label: dayMonth(d.day), parts: [[d.low, d.high, C.extra]], dot: d.avg}))}))}</div>` : '');
  }).join(''));
  pages('stats', [['now', 'Right now', readings], ['records', 'Records and trends', records], ['days', 'Every day', everyDay, w => w.days.length], ['year', 'The year at a glance', w => scroller(glance(w).join('')), w => w.days.length],
    ['extras', 'Other sensors', others, w => w.extras.some(x => (x.h48 || []).length > 2 || (x.days || []).length > 1)]]);

  screen('sky', (el, w) => {
    if (!$('.clips', el)) el.innerHTML = '<h2>Each day\'s sky, dawn to dusk in under a minute</h2><div class="scroll" style="top:7.500rem"><div class="clips"></div></div>';
    put($('.clips', el), w.skies.map(s => `<div class="f clip" ${attrs('sky', s.date)}><div class="pic wide">${s.picture ? `<img alt="" src="${esc(url('skylapse/' + s.date + '/picture.jpg'))}" onerror="this.style.visibility='hidden'">` : ''}<span class="len">${K.secs(s.seconds)}</span></div>
      <div class="txt"><b>${K.dayName(s.date)}</b><div>${esc(s.text || '')}</div></div>${s.colours && s.colours.length > 1 ? `<div style="height:.7rem;background:linear-gradient(to right,${s.colours.map(esc).join(',')})"></div>` : ''}</div>`).join('')
      || '<div class="empty" style="width:100%">No sky films yet. Switch on the sky time-lapse in the Weather tab on the PC or phone.</div>');
  });
  actions.sky = date => {
    const items = W.skies.map(s => ({video: 'skylapse/' + s.date + '/video', title: K.dayName(s.date), text: s.text || '', start: s.date}));
    K.play(items, W.skies.map(s => s.date).indexOf(date));
  };

  const jobs = w => {
    const J = (w.more || {}).jobs || [], P = w.pint, STATE = {do: 'Do it', wait: 'Wait', go: 'Good day for it', no: 'Not today'};
    const pour = P ? [P.serve ? ['Serve', P.serve] : 0, P.glass ? ['Glass', P.glass] : 0, P.food ? ['Goes with', P.food] : 0, P.others && P.others.length ? ['Or try', P.others.join(', ')] : 0].filter(Boolean) : [];
    return `<div class="bar3"><div class="card" style="flex:1.4"><h3>Garden jobs</h3>${J.slice(0, 8).map(j => `<div class="job ${esc(j.state)}"><span>${STATE[j.state] || ''}</span><div><b>${esc(j.title)}</b><div class="muted small">${esc(j.text)}</div></div></div>`).join('') || '<div class="muted">Nothing needs doing. Put your feet up.</div>'}</div>
      ${P ? `<div class="card"><h3>Pint of the day</h3><div class="word" style="margin-top:0">${esc(P.empty ? 'Time for a shop' : P.name)}</div><div class="gold">${esc(P.style_name)}${P.abv ? ', ' + esc(P.abv) + '%' : ''}</div><div style="margin:.6rem 0 1rem">${esc(P.why)}</div>${pour.map(x => `<div style="margin-bottom:.6rem"><h3 style="margin:0">${x[0]}</h3>${esc(x[1])}</div>`).join('')}
        ${P.stock && P.stock.length ? `<h3 style="margin-top:1rem">In the fridge</h3>${P.stock.slice(0, 6).map(b => `<div>${esc(b.count)} × ${esc(b.name)}</div>`).join('')}` : ''}</div>` : ''}</div>`;
  };
  const back = w => {
    const O = w.more.onthisday, R = O.record || {};
    return (O.years || []).concat(O.looking_back || []).slice(0, 7).map(x => {
      const bits = [has(x.high) ? 'low ' + deg(x.low) + ', high ' + deg(x.high) : '', has(x.sun) ? mins(x.sun) + ' of sun' : '', x.rain ? mins(x.rain) + ' of rain' : '', x.snow ? mins(x.snow) + ' of snow' : '',
        has(x.vs_today) && Math.abs(x.vs_today) >= .5 ? `today is ${t1(Math.abs(x.vs_today))}° ${x.vs_today > 0 ? 'warmer' : 'colder'}` : ''].filter(Boolean).join(', ');
      return `<div class="card hero" style="margin-bottom:1rem;padding:1rem 1.8rem"><div class="big" style="font-size:3.8rem;width:10rem">${has(x.high) ? Math.round(x.high) + '°' : '–'}</div><div><b>${esc(x.label)}${x.day ? ', ' + day(x.day) + ' ' + x.day.slice(0, 4) : ''}</b><div class="muted">${esc([x.words, bits.charAt(0).toUpperCase() + bits.slice(1)].filter(Boolean).join('. '))}</div></div></div>`;
    }).join('') + (R.warmest ? `<div class="muted">Warmest on this date: ${deg(R.warmest.high)} in ${R.warmest.day.slice(0, 4)}.${R.coldest ? ` Coldest: ${deg(R.coldest.low)} in ${R.coldest.day.slice(0, 4)}.` : ''}</div>` : '')
      + (!(O.years || []).length && O.first_anniversary ? `<div class="muted">"A year ago today" starts on ${dayMonth(O.first_anniversary)} ${O.first_anniversary.slice(0, 4)}.</div>` : '');
  };
  const review = w => {
    const V = w.review;
    return `<div class="card" style="font-size:1.9rem;line-height:1.45"><h3>${V.day ? day(V.day) + ', written' : 'Written'} overnight from the station's log</h3><div class="word" style="font-size:2.8rem;margin-top:0">${esc(V.headline)}</div><div>${esc(V.summary)}</div>
      ${V.points && V.points.length ? `<ul class="pts">${V.points.slice(0, 7).map(p => `<li>${esc(p)}</li>`).join('')}</ul>` : ''}${V.outlook ? `<div style="margin-top:1rem"><b>Next:</b> ${esc(V.outlook)}</div>` : ''}</div>`;
  };
  pages('garden', [['jobs', 'Jobs and a pint', jobs], ['back', 'On this day', back, w => w.more && w.more.onthisday && (w.more.onthisday.years || []).concat(w.more.onthisday.looking_back || []).length], ['review', 'Yesterday\'s review', review, w => w.review && w.review.summary]]);

  screen('badges', (el, w) => {
    const B = w.badges || {earned: [], next: []};
    if (!$('.scroll', el)) el.innerHTML = '<h2></h2><div class="scroll" style="top:7.500rem"><div class="beers"></div></div>';
    put($('h2', el), B.earned.length ? `${B.count} weather badge${B.count === 1 ? '' : 's'} earned` : 'Weather badges');
    const card = (b, got) => `<div class="f beer ${got ? '' : 'todo'}" ${attrs('none', b.id)}><div class="n">${esc(b.icon)}</div><div><b>${esc(b.title)}</b><span class="muted small">${esc(b.text)}${got && b.day && b.text.indexOf(b.day.slice(0, 4)) < 0 ? ' (' + dayMonth(b.day) + ' ' + b.day.slice(0, 4) + ')' : ''}</span></div></div>`;
    put($('.beers', el), B.next.map(b => card(b, false)).concat(B.earned.map(b => card(b, true))).join('') || '<div class="empty" style="width:100%">Badges arrive with the weather: the first frost, the first 25°C day, and so on.</div>');
  });
  actions.none = () => {};
};
