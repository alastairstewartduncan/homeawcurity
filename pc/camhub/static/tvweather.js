// The Weather TV app: the garden's own weather station on the TV. Loaded by tvapp.js, which it
// shares the remote, linking and player with. Everything comes from /api/weather/full (publicweather.py),
// the same as the Weather tab. Kept to what a 2018 TV's browser understands, like tvapp.js.
window.ASDTV.part = function (K) {
  'use strict';
  const {APP, ICON, SCREENS, actions, $, esc, two, t1, get, url, put, attrs, every, arrive, graph, DAY, MONTH} = K;
  const view = K.view;
  let W = null;

  Object.assign(ICON, {
    now: '<circle cx="12" cy="12" r="4.5"/><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M5 5l1.8 1.8M17.2 17.2L19 19M5 19l1.8-1.8M17.2 6.8L19 5"/>',
    next: '<path d="M7 18a4.5 4.5 0 0 1 0-9 6 6 0 0 1 11.5 1.5A3.8 3.8 0 0 1 18 18z"/>',
    log: '<path d="M3 3v18h18M7 15l4-5 3 3 5-7"/>',
    sky: '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    garden: '<path d="M12 21v-9M12 12c0-4-3-6-7-6 0 4 3 6 7 6zM12 15c0-3 2.5-5 6.5-5 0 3.5-2.5 5-6.5 5z"/>',
    badges: '<circle cx="12" cy="9" r="6"/><path d="M8.5 14L7 22l5-3 5 3-1.5-8"/>',
  });
  APP.name = 'Weather';
  APP.logo = '/static/tv-weather.svg';
  APP.tabs = [['now', 'Now'], ['next', 'Coming up'], ['log', 'History'], ['sky', 'Sky films'], ['garden', 'Garden'], ['badges', 'Badges']];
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

  screen('now', (el, w) => {
    const T = w.temperature, n = T.now, D = w.daylight, S = D.sun_today || {}, P = w.pub;
    const coming = w.forecast.filter(h => when(h.time) > Date.now() / 1000 - 1800).slice(0, 8);
    put(el, w.warnings.map(x => `<div class="warn ${esc(String(x.level).toLowerCase())}">${esc(x.title)}</div>`).join('')
      + `<div class="bar3"><div class="card hero">${picture(D.now.words)}<div><div class="big">${t1(n.temperature)}<small>°C</small></div>
          <div class="word">${esc(D.now.words)}</div><div class="muted">${T.today ? 'Low ' + t1(T.today.low) + '°, high ' + t1(T.today.high) + '° today' : n.temperature == null ? 'No garden thermometer yet' : ''}</div></div></div>
        <div class="card"><h3>Sun</h3>${S.sunrise ? `<div class="sunline"><b>${esc(S.sunrise)}</b><i></i><b>${esc(S.sunset)}</b></div><div class="muted">${mins(S.length)} from sunrise to sunset</div>` : '<div class="muted">Add your postcode in Settings to see sunrise and sunset.</div>'}
          <div class="nums" style="margin-top:1.2rem">${num(n.humidity == null ? '–' : Math.round(n.humidity) + '%', 'humidity')}${D.today ? num(mins(D.today.sun), 'sunshine seen today') + num(mins(D.today.rain), 'rain seen today') : ''}</div></div></div>`
      + (coming.length ? `<div class="card hours">${coming.map(h => `<div><span class="muted">${K.hm(when(h.time))}</span><b>${h.temp == null ? '–' : Math.round(h.temp) + '°'}</b><span class="small muted">${h.wind == null ? '' : Math.round(h.wind) + ' mph'}</span></div>`).join('')}</div>` : '')
      + `<div class="bar3" style="margin-top:1.6rem"><div class="card" style="flex:1.7"><h3>What stands out</h3>${w.insights.slice(0, 5).map(i => `<div class="line"><i>${EMOJI[i.icon] || '•'}</i>${esc(i.text)}</div>`).join('') || '<div class="muted">Nothing unusual yet. This fills up as the log grows.</div>'}</div>
        ${P && P.score ? `<div class="card"><h3>Beer garden</h3><div class="big" style="font-size:4.6rem">${P.score.value}<small>/10</small></div><div class="word">${esc(P.where.place)}</div><div class="muted">${esc(P.where.why)}</div></div>` : ''}</div>`);
  });

  screen('next', (el, w) => {
    const f = w.forecast.map(h => ({t: when(h.time), h})), B = w.bbq;
    if (!f.length && !B) { put(el, '<div class="empty">No forecast yet. Add your postcode in Settings, under Your area, on the PC or phone.</div>'); return; }
    if (!$('.bbq', el)) el.innerHTML = '<div class="card chart"></div><div class="bbq"></div>';
    const box = $('.chart', el);
    if (f.length > 1) {
      const from = f[0].t, to = f[f.length - 1].t, marks = [];
      f.forEach(x => { const d = new Date(x.t * 1000); if (d.getHours() % 6 === 0 && to - x.t > 3600) marks.push([x.t, d.getHours() ? two(d.getHours()) + ':00' : DAY[d.getDay()].slice(0, 3), x.t === from ? 'start' : 'middle']); });
      const line = k => f.map(x => [x.t, x.h[k]]);
      const gust = Math.max.apply(null, f.map(x => x.h.gust || 0));
      put(box, `<div class="row" style="justify-content:space-between;margin-bottom:1rem"><b>The next day and a half</b><div><span class="key"><i style="background:#ffd23f"></i>Temperature °C</span><span class="key"><i style="background:#7fd3ff"></i>Wind mph</span></div></div>`
        + graph(box, {from, to, height: 27, unit: ' ', marks, lines: [{points: line('wind'), colour: '#7fd3ff', width: 2.5, gap: 4 * 3600}, {points: line('temp'), colour: '#ffd23f', width: 4, gap: 4 * 3600}]})
        + (gust ? `<div class="muted">Strongest gust ${Math.round(gust)} mph.</div>` : ''));
    } else put(box, '<div class="muted">No hourly forecast just now.</div>');
    put($('.bbq', el), B && B.days.length ? `<h2 style="margin-top:2rem">Barbecue evenings</h2><div class="days10">${B.days.map(d => `<div class="card ${d.day === B.best ? 'best' : ''}"><b>${day(d.day).split(' ').slice(0, 2).join(' ')}</b>
      <div class="sc">${esc(d.score)}</div><div>${esc(d.word)}</div><div class="muted small">${d.temp == null ? '' : Math.round(d.temp) + '°C'}${d.rain == null ? '' : ', rain ' + d.rain + '%'}</div></div>`).join('')}</div>
      ${B.source ? `<div class="muted small">From ${esc(B.source)}.</div>` : ''}` : '');
  });

  let span = '2d';
  const SPANS = {'2d': 'Two days', '30d': 'A month', year: 'A year'};
  screen('log', (el, w) => {
    const T = w.temperature, R = T.records;
    if (!$('.ps', el)) el.innerHTML = '<div class="chips ps"></div><div class="card chart"></div><div class="card nums" style="margin-top:1.6rem"></div>';
    put($('.ps', el), Object.keys(SPANS).map(k => `<div class="f chip ${k === span ? 'on' : ''}" ${attrs('span', k)}>${SPANS[k]}</div>`).join(''));
    const now = Date.now() / 1000, len = {'2d': 2, '30d': 30, year: 365}[span] * 86400, from = now - len, marks = [], lines = [];
    if (span === 'year') {
      const pts = k => w.days.map(d => [Date.parse(d.day + 'T12:00:00') / 1000, d[k]]).filter(p => p[0] >= from);
      lines.push({points: pts('low'), colour: '#7fd3ff', width: 3, gap: 4 * 86400}, {points: pts('high'), colour: '#ff9f45', width: 3, gap: 4 * 86400});
    } else lines.push({points: (span === '2d' ? T.h48 : T.hourly).map(p => [p[0], p[1]]).filter(p => p[0] >= from), colour: '#ffd23f', width: 4, gap: 3 * 3600});
    const d = new Date(from * 1000);
    d.setMinutes(0, 0, 0);
    if (span === '2d') for (d.setHours(d.getHours() + 6 - d.getHours() % 6); d / 1000 < now - 3600; d.setHours(d.getHours() + 6)) marks.push([d / 1000, d.getHours() ? two(d.getHours()) + ':00' : DAY[d.getDay()].slice(0, 3)]);
    else if (span === '30d') for (d.setHours(0), d.setDate(d.getDate() + 2); d / 1000 < now - 86400; d.setDate(d.getDate() + 5)) marks.push([d / 1000, d.getDate() + ' ' + MONTH[d.getMonth()].slice(0, 3)]);
    else for (d.setHours(0), d.setDate(1), d.setMonth(d.getMonth() + 1); d / 1000 < now; d.setMonth(d.getMonth() + 1)) marks.push([d / 1000, MONTH[d.getMonth()].slice(0, 3)]);
    const box = $('.chart', el);
    put(box, `<div class="row" style="justify-content:space-between;margin-bottom:1rem"><b>Garden temperature</b><div>${span === 'year' ? '<span class="key"><i style="background:#ff9f45"></i>High</span><span class="key"><i style="background:#7fd3ff"></i>Low</span>' : ''}</div></div>`
      + graph(box, {from, to: now, height: 36, marks, lines}));
    put($('.nums', el), R ? num(t1(R.highest.value) + '°', 'hottest, ' + day(R.highest.day)) + num(t1(R.lowest.value) + '°', 'coldest, ' + day(R.lowest.day))
      + num(R.frost_days, R.frost_days === 1 ? 'frosty day' : 'frosty days') + num(R.days, 'days in the log') : '<div class="muted">Records start once the garden thermometer has logged a day.</div>');
  });
  actions.span = s => { span = s; K.redraw(); };

  screen('sky', (el, w) => {
    if (!$('.clips', el)) el.innerHTML = '<h2>Each day\'s sky, dawn to dusk in under a minute</h2><div class="scroll" style="top:7.500rem"><div class="clips"></div></div>';
    put($('.clips', el), w.skies.map(s => `<div class="f clip" ${attrs('sky', s.date)}><div class="pic wide">${s.picture ? `<img alt="" src="${esc(url('skylapse/' + s.date + '/picture.jpg'))}" onerror="this.style.visibility='hidden'">` : ''}<span class="len">${K.secs(s.seconds)}</span></div>
      <div class="txt"><b>${K.dayName(s.date)}</b><div>${esc(s.text || '')}</div></div></div>`).join('')
      || '<div class="empty" style="width:100%">No sky films yet. Switch on the sky time-lapse in the Weather tab on the PC or phone.</div>');
  });
  actions.sky = date => {
    const items = W.skies.map(s => ({video: 'skylapse/' + s.date + '/video', title: K.dayName(s.date), text: s.text || '', start: s.date}));
    K.play(items, W.skies.map(s => s.date).indexOf(date));
  };

  screen('garden', (el, w) => {
    const M = w.more || {}, J = M.jobs || [], R = M.rain, O = M.onthisday, V = w.review;
    const back = O ? O.years.concat(O.looking_back).slice(0, 3) : [];
    const STATE = {do: 'Do it', wait: 'Wait', go: 'Good day for it', no: 'Not today'};
    put(el, `<div class="bar3"><div class="card" style="flex:1.4"><h3>Garden jobs</h3>${J.slice(0, 6).map(j => `<div class="job ${esc(j.state)}"><span>${STATE[j.state] || ''}</span><div><b>${esc(j.title)}</b><div class="muted small">${esc(j.text)}</div></div></div>`).join('') || '<div class="muted">Nothing needs doing. Put your feet up.</div>'}</div>
      <div style="flex:1;background:none;border:0;padding:0" class="card"><div class="card"><h3>Rain</h3>${R && R.words && R.words.length ? R.words.slice(0, 3).map(x => `<div>${esc(x)}</div>`).join('') : '<div class="muted">No rain log yet.</div>'}</div>
        ${back.length ? `<div class="card" style="margin-top:1.6rem"><h3>Looking back</h3>${back.map(x => `<div class="line"><b>${esc(x.label)}</b>&nbsp; ${x.high == null ? '' : t1(x.low) + '° to ' + t1(x.high) + '°'} ${esc(x.words)}</div>`).join('')}</div>` : ''}
        ${V ? `<div class="card" style="margin-top:1.6rem"><h3>Last night's review</h3><b>${esc(V.headline)}</b><div class="muted">${esc(V.summary)}</div></div>` : ''}</div></div>`);
  });

  screen('badges', (el, w) => {
    const B = w.badges || {earned: [], next: []};
    if (!$('.scroll', el)) el.innerHTML = '<h2></h2><div class="scroll" style="top:7.500rem"><div class="beers"></div></div>';
    put($('h2', el), B.earned.length ? `${B.count} weather badge${B.count === 1 ? '' : 's'} earned` : 'Weather badges');
    const card = (b, got) => `<div class="f beer ${got ? '' : 'todo'}" ${attrs('none', b.id)}><div class="n">${esc(b.icon)}</div><div><b>${esc(b.title)}</b><span class="muted small">${esc(b.text)}</span></div></div>`;
    put($('.beers', el), B.next.map(b => card(b, false)).concat(B.earned.map(b => card(b, true))).join('') || '<div class="empty" style="width:100%">Badges arrive with the weather: the first frost, the first 25°C day, and so on.</div>');
  });
  actions.none = () => {};
};
