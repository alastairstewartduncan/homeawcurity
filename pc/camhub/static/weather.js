'use strict';
// The Weather tab: the camera as a weather detector (daylight and darkness, sunshine, rain, snow)
// and the garden temperature log over the long run, with trends and records.
// On phones it opens from Who's been (Who's been | Stats | Weather), like Stats.
// Uses $, api, esc, toast from app.js, and window.gardenCardsInto from stats.js. Charts are plain SVG.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const st = {days: 30, device: '', view: localStorage.getItem('asd-wx-view') === 'readings' ? 'readings' : 'station'};
  let wx = null, wrap = null;

  const hm = (min) => { if (min == null) return '–'; const m = Math.round(min); return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`; };
  const hrs = (min) => (min / 60).toFixed(1).replace(/\.0$/, '') + 'h';
  const fmtT = (v) => v == null ? '–' : `${Number(v).toFixed(1)}°C`;
  const signed = (v, unit) => v == null ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(1)}${unit}`;
  const dayLabel = (d, opts) => new Date(d + 'T12:00:00').toLocaleDateString([], opts || {weekday: 'short', day: 'numeric', month: 'short'});
  const monthLabel = (m) => new Date(m + '-15T12:00:00').toLocaleDateString([], {month: 'short', year: 'numeric'});
  const hhmm = (min) => `${String(Math.floor(min / 60) % 24).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;
  const fmtDb = (v) => v == null ? '–' : `${Math.round(v)} dB`;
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
    // Station: the weather website itself (every chart, the Station core, beer garden, badges, barbecue
    // outlook, review, on this day...), inside the app. Readings: the app's own cards and the settings.
    if (st.view === 'station') { wrap.append(toolbar(), stationCard()); sizeStation(); return; }
    const garden = h('<div class="wx-garden"></div>');
    const fun = h('<div class="wx-fun"></div>');
    // Garden jobs, the Met Office comparison, rain gauge and on this day (wxmore.js) fill these two.
    const more = h('<div class="wx-more"></div>'), moreSet = h('<div class="wx-more-set"></div>');
    wrap.append(toolbar(), nowCard(), reviewCard(), more, todayCard(), daylightCard(), skyCard(), lapseCard(), noiseCard(), tempCard(), fun, garden, ...(window.fridgeCards ? window.fridgeCards() : []), settingsCard(), moreSet, extrasCard(), siteCard());
    startNoiseMeter();
    if (window.wxMoreInto) window.wxMoreInto(more, moreSet);
    if (window.gardenCardsInto) window.gardenCardsInto(garden);
    if (window.weatherFunInto) window.weatherFunInto(fun);
  }

  let resizeTimer = null;
  addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (!wx || !wrap || $('#tab-weather').classList.contains('hidden')) return;
      if (st.view === 'station') sizeStation(); else render();
    }, 200);
  });

  // ---------- station (the weather website, framed) ----------
  // The frame is kept between visits to the tab, so the page doesn't start again each time, and
  // emptied when the tab has been out of sight for a while, so its moving graphics stop using the PC/phone.
  let station = null, stationOff = null;
  function stationCard() {
    if (!station) {
      station = h(`<div class="card wide wx-station"><iframe title="Weather station" allow="fullscreen"></iframe></div>`);
      const fr = q('iframe', station);
      new IntersectionObserver((es) => {
        const seen = es.some(e => e.isIntersecting);
        clearTimeout(stationOff);
        if (seen) { if (!fr.getAttribute('src') || fr.getAttribute('src') === 'about:blank') fr.src = '/station/'; }
        else stationOff = setTimeout(() => { fr.src = 'about:blank'; }, 30000);
      }).observe(station);
    }
    return station;
  }
  function sizeStation() {
    if (!station) return;
    const main = document.querySelector('main');
    const scrolls = main && /auto|scroll/.test(getComputedStyle(main).overflowY) && main.scrollHeight >= main.clientHeight;
    const hdr = document.querySelector('body > header');
    const room = scrolls ? main.clientHeight - 24 : innerHeight - (hdr ? hdr.offsetHeight : 0) - 40;
    q('iframe', station).style.height = Math.max(440, room) + 'px';
  }

  // ---------- period ----------
  function toolbar() {
    const T = wx.temperature || {};
    const bar = h(`<div class="card wide st-bar ${st.view === 'station' ? 'wx-bar-station' : ''}">
      <div><h2>Weather</h2><p class="muted">${st.view === 'station' ? 'Your weather station, as the website shows it, with everything in it.' : 'As your camera and garden sensor see it. Kept on this PC.'}</p></div>
      <div class="st-controls">
        <div class="seg wx-view" role="group" aria-label="View">
          <button data-v="station">Station</button><button data-v="readings">Readings<span class="wx-v-long"> and settings</span></button>
        </div>
        ${st.view === 'station' ? '<a class="link wx-open" href="/station/" target="_blank" rel="noopener">Open full screen</a>' : ''}
        ${st.view === 'station' ? '' : `<div class="seg wx-range" role="group" aria-label="Period">
          ${[[7, 'Week'], [30, 'Month'], [90, '3 months'], [365, 'Year']].map(([d, l]) => `<button data-d="${d}">${l}</button>`).join('')}
        </div>`}
        ${st.view !== 'station' && T.sensors && T.sensors.length > 1 ? `<select class="wx-dev" aria-label="Sensor">${T.sensors.map(s =>
          `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select>` : ''}
      </div></div>`);
    qa('.wx-view button', bar).forEach(b => {
      b.classList.toggle('active', b.dataset.v === st.view);
      b.addEventListener('click', () => {
        if (st.view === b.dataset.v) return;
        st.view = b.dataset.v; localStorage.setItem('asd-wx-view', st.view); render();
      });
    });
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
    const Nn = (wx.noise || {}).now;
    if (Nn && Nn.enabled) items.push(['Garden noise', fmtDb(Nn.db), Nn.word || (Nn.problem ? 'Can\'t hear the camera' : 'Listening…'), 'wx-noise-tile']);
    return h(`<div class="card wide st-tiles wx-now">
      <div class="st-tile wx-sky"><span class="muted">Outside now</span>
        <b><svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[words] || ICONS.Cloudy}</svg>${esc(words)}</b>
        <span class="muted small">${N.light == null ? 'Waiting for the camera' : (N.light ? 'Light' : 'Dark') + sinceTxt}</span></div>
      ${items.map(([k, v, sub, cls]) => `<div class="st-tile ${cls || ''}"><span class="muted">${k}</span><b>${esc(v)}</b><span class="muted small">${esc(sub)}</span></div>`).join('')}
    </div>`);
  }

  // ---------- the nightly AI review, and Ask about the weather (weatherai.py) ----------
  const rv = {day: '', chat: [], data: null};
  function reviewCard() {
    const card = h(`<div class="card wide wx-review"><div class="wx-rv-top"><div><h2>Weather review</h2>
        <p class="muted wx-rv-sub">Written each night from the log: the day, the week, the month, last year and the season.</p></div>
        <div class="wx-rv-nav"><button class="icon-btn wx-rv-prev" aria-label="Earlier review">‹</button>
          <select class="wx-rv-day" aria-label="Review of"></select>
          <button class="icon-btn wx-rv-next" aria-label="Later review">›</button></div></div>
      <div class="wx-rv-body"><p class="muted">Loading…</p></div>
      <h3>Ask about the weather</h3>
      <div class="wx-ask-log"></div>
      <form class="wx-ask"><input type="text" maxlength="300" placeholder="Ask about the weather log…" aria-label="Ask about the weather">
        <button class="primary">Ask</button></form>
      <div class="as-suggest wx-ask-sug"></div>
      <details class="wx-rv-set"><summary>Review settings</summary>
        <div class="st-row">
          <label class="check"><input type="checkbox" class="wx-rv-on"> Write a review each night at <input type="time" class="wx-rv-time"></label>
          <label class="check"><input type="checkbox" class="wx-rv-web"> Show it on the weather website</label>
        </div>
        <div class="st-row"><label class="check">Written by <select class="wx-rv-src"><option value="">the default AI source</option></select></label>
          <button class="wx-rv-now">Write yesterday's again now</button></div>
        <p class="hint">The app works out every number itself and the AI only puts them into words. With no AI source, the app writes a plainer review.
          Questions need an AI source (the local AI model on this PC works, but can take a minute or two). Reviews aren't sent to your phone;
          the latest one is shown here and, if ticked, on the weather website (the review only, not your questions).</p>
      </details></div>`);
    const body = q('.wx-rv-body', card), sel = q('.wx-rv-day', card);
    const show = (d) => {
      rv.data = d;
      const R = d.review, S = d.settings || {};
      sel.innerHTML = (d.days || []).map(x => `<option value="${esc(x)}">${esc(dayLabel(x, {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'}))}</option>`).join('');
      if (R) sel.value = R.day;
      sel.hidden = !(d.days || []).length;
      const i = (d.days || []).indexOf(R && R.day);
      q('.wx-rv-prev', card).disabled = !R || i < 0 || i >= d.days.length - 1;
      q('.wx-rv-next', card).disabled = !R || i <= 0;
      if (!R) {
        body.innerHTML = `<p class="muted">${d.writing ? 'Writing the first review now…' : S.enabled ? `The first review is written tonight at ${esc(S.time)}, once a day of readings is logged.` : 'Nightly reviews are off (Review settings below).'}</p>`;
      } else {
        const by = R.by && R.by.model ? `Written by ${esc(R.by.model)}${R.by.seconds ? ` in ${R.by.seconds}s` : ''}` : 'Written by the app (no AI)';
        body.innerHTML = `<p class="wx-rv-when muted">${esc(dayLabel(R.day, {weekday: 'long', day: 'numeric', month: 'long'}))}</p>
          ${R.headline ? `<h3 class="wx-rv-head">${esc(R.headline)}</h3>` : ''}
          <p class="wx-rv-sum">${esc(R.summary)}</p>
          ${R.points && R.points.length ? `<ul class="wx-rv-pts">${R.points.map(p => `<li>${esc(p)}</li>`).join('')}</ul>` : ''}
          ${R.outlook ? `<p class="wx-rv-out"><b>Next:</b> ${esc(R.outlook)}</p>` : ''}
          <p class="hint">${by}${R.note ? ' · ' + esc(R.note) : ''}</p>`;
      }
      q('.wx-rv-on', card).checked = !!S.enabled; q('.wx-rv-time', card).value = S.time || '00:30';
      q('.wx-rv-web', card).checked = !!S.website;
      const src = q('.wx-rv-src', card);
      src.innerHTML = '<option value="">the default AI source</option>' + (d.sources || []).map(x => `<option value="${esc(x.id)}">${esc(x.name)}${x.model ? ' (' + esc(x.model) + ')' : ''}</option>`).join('');
      src.value = S.source || '';
      q('.wx-ask-sug', card).innerHTML = (d.suggestions || []).map(x => `<button type="button" class="chip">${esc(x)}</button>`).join('');
    };
    const get = async (day) => {
      rv.day = day || '';
      try { show(await api('/api/weather/review' + (day ? '?day=' + encodeURIComponent(day) : ''))); }
      catch (e) { body.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    };
    sel.addEventListener('change', () => get(sel.value));
    q('.wx-rv-prev', card).addEventListener('click', () => { const d = rv.data.days, i = d.indexOf(sel.value); if (i < d.length - 1) get(d[i + 1]); });
    q('.wx-rv-next', card).addEventListener('click', () => { const d = rv.data.days, i = d.indexOf(sel.value); if (i > 0) get(d[i - 1]); });
    const saveSet = async () => {
      try {
        await api('/api/weather/review/settings', {method: 'PUT', body: JSON.stringify({enabled: q('.wx-rv-on', card).checked,
          time: q('.wx-rv-time', card).value || '00:30', website: q('.wx-rv-web', card).checked, source: q('.wx-rv-src', card).value})});
        toast('Saved');
      } catch (e) { toast(e.message); }
    };
    qa('.wx-rv-on, .wx-rv-time, .wx-rv-web, .wx-rv-src', card).forEach(x => x.addEventListener('change', saveSet));
    q('.wx-rv-now', card).addEventListener('click', async (e) => {
      const b = e.currentTarget; b.disabled = true; b.textContent = 'Writing… (the AI can take a few minutes)';
      try {
        await api('/api/weather/review/write', {method: 'POST', body: '{}'});
        for (let i = 0; i < 400; i++) {
          await new Promise(r => setTimeout(r, 3000));
          const d = await api('/api/weather/review');
          if (!d.writing) { if (b.isConnected) show(d); toast('Review written'); break; }
        }
      } catch (er) { toast(er.message); }
      b.disabled = false; b.textContent = "Write yesterday's again now";
    });
    // Questions: each one is a job, polled until the model has answered.
    const logEl = q('.wx-ask-log', card), form = q('.wx-ask', card), input = q('input', form);
    const paint = () => {
      logEl.innerHTML = rv.chat.map(c => `<div class="wx-qa"><p class="wx-q">${esc(c.q)}</p>
        <p class="wx-a ${c.a == null ? 'muted' : ''}">${c.a == null ? `Thinking… ${c.waited ? c.waited + 's' : ''}` : esc(c.a)}</p>
        ${c.by ? `<p class="hint">${esc(c.by)}</p>` : ''}</div>`).join('');
    };
    const ask = async (text) => {
      text = (text || '').trim(); if (!text) return;
      const item = {q: text, a: null};
      const history = rv.chat.filter(c => c.a && !c.error).slice(-3).map(c => ({q: c.q, a: c.a}));
      rv.chat.push(item); rv.chat = rv.chat.slice(-6); paint(); input.value = '';
      try {
        const {id} = await api('/api/weather/ask', {method: 'POST', body: JSON.stringify({q: text, history})});
        for (;;) {
          await new Promise(r => setTimeout(r, 1500));
          const j = await api('/api/weather/ask/' + id);
          item.waited = j.waited;
          if (j.done) {
            if (j.error) { item.a = j.error; item.error = true; } else { item.a = j.answer; item.by = j.by && j.by.model ? `Answered by ${j.by.model} in ${j.seconds}s` : ''; }
            break;
          }
          rv.paint();
        }
      } catch (e) { item.a = e.message; item.error = true; }
      rv.paint();
    };
    rv.paint = paint;
    form.addEventListener('submit', (e) => { e.preventDefault(); ask(input.value); });
    q('.wx-ask-sug', card).addEventListener('click', (e) => { const b = e.target.closest('.chip'); if (b) ask(b.textContent); });
    paint();
    get(rv.day);
    return card;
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

  // ---------- sky time-lapse (skylapse.py): the weather camera's daylight as a video each evening ----------
  const lapse = {data: null, date: ''};
  const colourStrip = (cols) => cols && cols.length ? `<div class="wx-lapse-cols" aria-hidden="true" style="background:linear-gradient(90deg,${cols.join(',')})"></div>` : '';
  const lapseDay = (date) => {
    const t = new Date(), iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    if (date === iso(t)) return 'Today';
    t.setDate(t.getDate() - 1); if (date === iso(t)) return 'Yesterday';
    return dayLabel(date);
  };
  function lapseCard() {
    const card = h(`<div class="card wide wx-lapse"><h2>Sky time-lapse</h2>
      <p class="muted wx-lapse-sub">The day's sky from first light to last, as a short video made each evening, with the temperature and what the camera saw.</p>
      <div class="wx-lapse-main"></div><div class="wx-lapse-days"></div><div class="wx-lapse-today hint"></div>
      <details class="wx-lapse-set"><summary class="muted">Time-lapse settings</summary>
        <div class="st-row">
          <label class="check"><input type="checkbox" class="sl-on"> Make a sky time-lapse each day</label>
          <label class="check">A picture every <select class="sl-every">${[[60, '1 minute'], [90, '90 seconds'], [120, '2 minutes'], [180, '3 minutes'], [300, '5 minutes']].map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
          <label class="check">Video about <select class="sl-secs">${[10, 15, 20, 30, 45, 60].map(v => `<option value="${v}">${v} seconds</option>`).join('')}</select></label>
          <label class="check">Keep for <select class="sl-keep">${[[14, '2 weeks'], [30, 'a month'], [60, '2 months'], [180, '6 months'], [365, 'a year']].map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
        </div>
        <div class="st-row"><label class="check" style="flex:1">Show the top <input type="range" class="sl-top" min="20" max="100" step="5" style="flex:1"> <b class="sl-topv"></b> of the picture</label></div>
        <p class="hint">Use this to show only the sky and leave the garden out (it applies from the next video). Pictures are held in memory during the day
          and the video is written once, about half an hour after dark, so the disk isn't written to all day.</p>
        <div class="st-row">
          <label class="check"><input type="checkbox" class="sl-web"> Show these videos on the weather website</label>
          <label class="check">Last <select class="sl-wdays">${[1, 3, 7, 14, 30].map(v => `<option value="${v}">${v} day${v > 1 ? 's' : ''}</option>`).join('')}</select></label>
        </div>
        <p class="hint">Off unless you tick it. When on, anyone with the website's address can watch them, so set the slider above to keep only the sky if the camera sees your garden or a neighbour's.</p>
      </details></div>`);
    const main = q('.wx-lapse-main', card), list = q('.wx-lapse-days', card), today = q('.wx-lapse-today', card);
    const f = {on: q('.sl-on', card), every: q('.sl-every', card), secs: q('.sl-secs', card), keep: q('.sl-keep', card),
      top: q('.sl-top', card), topv: q('.sl-topv', card), web: q('.sl-web', card), wdays: q('.sl-wdays', card)};

    function play(info) {
      lapse.date = info.date;
      main.innerHTML = '';
      const v = h(`<div class="wx-lapse-player"><video controls playsinline muted loop preload="metadata"></video>
        <div class="wx-lapse-info"><b></b><span class="muted"></span><a class="sl-dl" download>Download</a></div>${colourStrip(info.colours)}</div>`);
      const vid = q('video', v), m = encodeURIComponent(info.made || '');
      if (info.picture) vid.poster = `/api/skylapse/${info.date}/picture.jpg?m=${m}`;
      vid.src = `/api/skylapse/${info.date}/video?m=${m}`;
      q('b', v).textContent = lapseDay(info.date) + (info.partial ? ' so far' : '');
      q('.muted', v).textContent = info.text || '';
      q('.sl-dl', v).href = `/api/skylapse/${info.date}/video?download=1`;
      main.append(v);
      qa('.wx-lapse-day', list).forEach(b => b.classList.toggle('active', b.dataset.d === info.date));
    }

    function show(d) {
      lapse.data = d;
      const s = d.settings || {}, items = (d.items || []).filter(i => i.video);
      f.on.checked = s.enabled; f.every.value = s.every; f.secs.value = s.seconds; f.keep.value = s.keep_days;
      f.top.value = s.keep_top; f.topv.textContent = s.keep_top >= 100 ? 'all' : s.keep_top + '%'; f.web.checked = s.website; f.wdays.value = s.website_days;
      list.innerHTML = '';
      for (const it of items.slice(0, 30)) {
        const b = h(`<button class="wx-lapse-day" data-d="${esc(it.date)}"><span class="wx-lapse-thumb"></span><b>${esc(lapseDay(it.date))}${it.partial ? ' so far' : ''}</b>
          <span class="muted small">${esc(it.from)}–${esc(it.to)}${it.high != null ? ` · ${fmtT(it.high)}` : ''}</span>${colourStrip(it.colours)}</button>`);
        if (it.picture) q('.wx-lapse-thumb', b).style.backgroundImage = `url('/api/skylapse/${it.date}/picture.jpg?m=${encodeURIComponent(it.made || '')}')`;
        b.addEventListener('click', () => play(it));
        list.append(b);
      }
      const T = d.today || {};
      const parts = [];
      if (d.busy) parts.push(`Making the video… ${Math.round((d.progress || 0) * 100)}%`);
      else if (!s.enabled) parts.push('Switched off.');
      else if (T.pictures) parts.push(`Today so far: ${T.pictures} pictures, ${esc(T.from)}–${esc(T.to)}, ${T.megabytes} MB in memory.`);
      else parts.push(d.window ? `Pictures are taken from ${esc(d.window[0])} to ${esc(d.window[1])}.` : 'Pictures are taken while it\'s light.');
      if (d.error) parts.push(`⚠ ${esc(d.error)}`);
      today.innerHTML = `${parts.join(' ')} ${s.enabled && T.pictures >= 2 && !d.busy ? '<button class="link sl-now">Make today\'s so far</button>' : ''}${T.colours && T.colours.length ? colourStrip(T.colours) : ''}`;
      const now = q('.sl-now', today);
      if (now) now.addEventListener('click', async () => {
        try { await api('/api/skylapse/make', {method: 'POST', body: '{}'}); toast('Making today\'s sky time-lapse so far…'); setTimeout(refresh, 2500); }
        catch (e) { toast(e.message); }
      });
      if (!items.length) main.innerHTML = '<p class="muted">The first video appears this evening, about half an hour after dark.</p>';
      else if (!lapse.date || !items.some(i => i.date === lapse.date)) play(items[0]);
      else if (!q('video', main)) play(items.find(i => i.date === lapse.date));
      else qa('.wx-lapse-day', list).forEach(b => b.classList.toggle('active', b.dataset.d === lapse.date));
      if (d.busy) setTimeout(refresh, 3000);
    }
    async function refresh() {
      if (!card.isConnected) return;
      try { show(await api('/api/skylapse')); } catch (e) { today.textContent = e.message; }
    }
    const save = async () => {
      try {
        show(await api('/api/skylapse/settings', {method: 'PUT', body: JSON.stringify({enabled: f.on.checked, every: Number(f.every.value),
          seconds: Number(f.secs.value), keep_days: Number(f.keep.value), keep_top: Number(f.top.value), website: f.web.checked, website_days: Number(f.wdays.value)})}));
        toast('Saved');
      } catch (e) { toast(e.message); }
    };
    [f.on, f.every, f.secs, f.keep, f.top, f.web, f.wdays].forEach(x => x.addEventListener('change', save));
    f.top.addEventListener('input', () => { f.topv.textContent = Number(f.top.value) >= 100 ? 'all' : f.top.value + '%'; });
    if (lapse.data) show(lapse.data);
    setTimeout(refresh, 0);      // once the card is on the page
    return card;
  }

  // ---------- garden noise: decibels from the camera's microphone ----------
  const NOISE_SCALE = [[40, 'quiet'], [55, 'moderate'], [70, 'busy'], [85, 'loud']];
  const noiseCls = (db) => db == null ? '' : db < 40 ? 'n1' : db < 55 ? 'n2' : db < 70 ? 'n3' : db < 85 ? 'n4' : 'n5';

  // dB scale for a chart: lo/hi rounded to 10s, at least 30 apart.
  function dbRange(vals, fixed) {
    vals = vals.filter(v => v != null);
    let lo = vals.length ? Math.floor(Math.min(...vals) / 10) * 10 : 20, hi = vals.length ? Math.ceil(Math.max(...vals) / 10) * 10 : 80;
    if (fixed) { lo = Math.min(lo, fixed[0]); hi = Math.max(hi, fixed[1]); }
    if (hi - lo < 30) hi = lo + 30;
    return [lo, hi];
  }

  // Today, minute by minute: average (line), background (lower line) and peaks (faint band).
  // Minutes into 5-minute steps (energy average, quietest background, loudest peak), so the line reads easily.
  function fiveMinutes(mins) {
    const out = new Map();
    for (const [m, a, bg, pk] of mins) {
      const k = Math.floor(m / 5) * 5, o = out.get(k) || {e: 0, n: 0, bg: [], pk: null};
      if (a != null) { o.e += Math.pow(10, a / 10); o.n++; }
      if (bg != null) o.bg.push(bg);
      if (pk != null) o.pk = o.pk == null ? pk : Math.max(o.pk, pk);
      out.set(k, o);
    }
    return [...out].sort((x, y) => x[0] - y[0]).map(([k, o]) => [k, o.n ? 10 * Math.log10(o.e / o.n) : null,
      o.bg.length ? o.bg.sort((x, y) => x - y)[Math.floor(o.bg.length / 2)] : null, o.pk]);
  }

  function noiseDayChart(rawMins, loud) {
    const mins = fiveMinutes(rawMins);
    const box = h('<div class="st-chart wx-noise-chart"></div>');
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 190, padL = 40, padB = 20, padT = 8;
      const [lo, hi] = dbRange(mins.flatMap(m => [m[1], m[2], m[3]]), [30, 70]);
      const x = (m) => padL + (W - padL - 4) * m / 1440;
      const y = (v) => padT + (H - padT - padB) * (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo));
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Garden noise today, minute by minute">`;
      for (let v = lo; v <= hi; v += 10) svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
      svg += `<line class="wx-loudline" x1="${padL}" x2="${W}" y1="${y(loud)}" y2="${y(loud)}"/>`;
      for (const hr of [0, 6, 12, 18, 24]) svg += `<text class="axis" x="${x(hr * 60)}" y="${H - 5}" text-anchor="${hr === 0 ? 'start' : hr === 24 ? 'end' : 'middle'}">${String(hr).padStart(2, '0')}:00</text>`;
      // Lines break where nothing was heard for more than 10 minutes.
      const path = (i) => { let d = '', prev = null; for (const m of mins) { if (m[i] == null) { prev = null; continue; }
        d += `${prev != null && m[0] - prev <= 10 ? 'L' : 'M'}${x(m[0]).toFixed(1)},${y(m[i]).toFixed(1)}`; prev = m[0]; } return d; };
      let band = '';
      for (const m of mins) if (m[3] != null && m[1] != null) band += `M${x(m[0]).toFixed(1)},${y(m[3]).toFixed(1)}V${y(m[1]).toFixed(1)}`;
      svg += `<path class="wx-npeak" d="${band}"/><path class="wx-nbg" d="${path(2)}"/><path class="wx-navg" d="${path(1)}"/>`;
      svg += `<rect class="hit wx-nhit" x="${padL}" y="0" width="${W - padL}" height="${H - padB}"/>`;
      box.innerHTML = svg + '</svg>';
      const hit = q('.wx-nhit', box);
      const at = (e) => {
        const pt = e.touches ? e.touches[0] : e, r = box.getBoundingClientRect();
        const m = (pt.clientX - r.left - padL) / (W - padL - 4) * 1440;
        let best = null; for (const row of mins) if (!best || Math.abs(row[0] - m) < Math.abs(best[0] - m)) best = row;
        if (!best || Math.abs(best[0] - m) > 10) return hideTip();
        showTip(e, `<b>${hhmm(best[0])}–${hhmm(best[0] + 5)}</b><br>Average ${fmtDb(best[1])}<br>Background ${fmtDb(best[2])}<br>Loudest ${fmtDb(best[3])}`);
      };
      hit.addEventListener('mousemove', at); hit.addEventListener('mouseleave', hideTip);
      hit.addEventListener('touchstart', at, {passive: true});
    });
    return box;
  }

  // Each day: daytime and night averages side by side, with the loudest moment as a tick.
  function noiseDaysChart(days) {
    const box = h('<div class="st-chart wx-bars"></div>');
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 180, padL = 40, padB = 20, padT = 8;
      const [lo, hi] = dbRange(days.flatMap(d => [d.day_avg, d.night_avg, d.peak, d.bg]), [20, 70]);
      const bw = (W - padL - 4) / days.length, gap = bw > 8 ? 3 : bw > 4 ? 1 : 0, half = Math.max(1, (bw - gap) / 2);
      const y = (v) => padT + (H - padT - padB) * (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo));
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Garden noise each day">`;
      for (let v = lo; v <= hi; v += 10) svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
      const every = Math.ceil(days.length / Math.max(2, Math.floor((W - padL) / 64)));
      days.forEach((d, i) => {
        const x0 = padL + i * bw + gap / 2;
        if (d.day_avg != null) svg += `<rect class="wx-nday" x="${x0}" y="${y(d.day_avg)}" width="${half}" height="${y(lo) - y(d.day_avg)}"/>`;
        if (d.night_avg != null) svg += `<rect class="wx-nnight" x="${x0 + half}" y="${y(d.night_avg)}" width="${half}" height="${y(lo) - y(d.night_avg)}"/>`;
        if (d.peak != null) svg += `<line class="wx-tick" x1="${x0}" x2="${x0 + 2 * half}" y1="${y(d.peak)}" y2="${y(d.peak)}"/>`;
        if (i % every === 0) svg += `<text class="axis" x="${x0 + half}" y="${H - 5}" text-anchor="middle">${esc(dayLabel(d.day, {day: 'numeric', month: 'short'}))}</text>`;
        svg += `<rect class="hit" data-i="${i}" x="${padL + i * bw}" y="0" width="${bw}" height="${H - padB}"/>`;
      });
      box.innerHTML = svg + '</svg>';
      qa('.hit', box).forEach(r => {
        const d = days[+r.dataset.i];
        const html = () => `<b>${esc(dayLabel(d.day))}</b><br>Daytime ${fmtDb(d.day_avg)}, night ${fmtDb(d.night_avg)}<br>Background ${fmtDb(d.bg)}<br>Loudest ${fmtDb(d.peak)}${d.peak_at ? ` at ${esc(d.peak_at)}` : ''}${d.loud ? `<br>Loud for ${hm(d.loud)}` : ''}`;
        r.addEventListener('mousemove', (e) => showTip(e, html()));
        r.addEventListener('mouseleave', hideTip);
        r.addEventListener('touchstart', (e) => showTip(e, html()), {passive: true});
      });
    });
    return box;
  }

  // The usual day: each hour's average over the period.
  function noiseHoursChart(hours) {
    const box = h('<div class="st-chart wx-bars"></div>');
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 140, padL = 40, padB = 20, padT = 8;
      const [lo, hi] = dbRange(hours, [20, 60]);
      const bw = (W - padL - 4) / 24, gap = bw > 8 ? 3 : 1;
      const y = (v) => padT + (H - padT - padB) * (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo));
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Average noise each hour of the day">`;
      for (let v = lo; v <= hi; v += 10) svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
      hours.forEach((v, i) => {
        const x = padL + i * bw;
        if (v != null) svg += `<rect class="wx-nhour ${noiseCls(v)}" x="${x + gap / 2}" y="${y(v)}" width="${bw - gap}" height="${y(lo) - y(v)}" rx="2"/>`;
        if (i % 3 === 0) svg += `<text class="axis" x="${x + bw / 2}" y="${H - 5}" text-anchor="middle">${String(i).padStart(2, '0')}</text>`;
        svg += `<rect class="hit" data-i="${i}" x="${x}" y="0" width="${bw}" height="${H - padB}"/>`;
      });
      box.innerHTML = svg + '</svg>';
      qa('.hit', box).forEach(r => {
        const i = +r.dataset.i;
        const html = () => `<b>${hhmm(i * 60)}–${hhmm(i * 60 + 60)}</b><br>Usually ${fmtDb(hours[i])}`;
        r.addEventListener('mousemove', (e) => showTip(e, html()));
        r.addEventListener('mouseleave', hideTip);
        r.addEventListener('touchstart', (e) => showTip(e, html()), {passive: true});
      });
    });
    return box;
  }

  function noiseCard() {
    const N = wx.noise;
    if (!N) return h('<div hidden></div>');
    const S = N.stats || {}, now = N.now || {}, t = N.today, days = N.days || [];
    const card = h(`<div class="card wide wx-noise"><h2>Garden noise</h2>
      <div class="st-tiles small wx-tiles">
        <div class="st-tile wx-nnow"><span class="muted">Now</span><b class="wx-nlevel"></b><span class="muted small wx-nlike"></span>
          <span class="wx-nmeter" aria-hidden="true"><i></i></span></div>
        <div class="st-tile"><span class="muted">Today on average</span><b>${fmtDb(t && t.avg)}</b><span class="muted small">${t && t.bg != null ? `Background ${fmtDb(t.bg)}` : 'So far'}</span></div>
        <div class="st-tile"><span class="muted">Loudest today</span><b>${fmtDb(t && t.peak)}</b><span class="muted small">${t && t.peak_at ? `At ${esc(t.peak_at)}` : '–'}</span></div>
        <div class="st-tile"><span class="muted">Daytime average</span><b>${fmtDb(S.day_avg)}</b><span class="muted small">07:00–23:00, this period</span></div>
        <div class="st-tile"><span class="muted">Night average</span><b>${fmtDb(S.night_avg)}</b><span class="muted small">23:00–07:00, this period</span></div>
      </div>
      <h3>Today</h3><div class="wx-ntoday"></div>
      <div class="wx-nmore"></div>
      <p class="hint">Listened to through the camera's microphone. Only how loud it is gets kept, never the sound itself.
        Camera microphones aren't made for measuring, so these are estimates in decibels (dB): about 30 is a still night,
        50 a quiet street, 70 a car going past, 85 a lawnmower. To make them closer, match them to a sound meter app below.</p>
      <details class="st-table"><summary>Show as a table</summary></details></div>`);
    paintNoiseNow(card, now);
    const tb = q('.wx-ntoday', card);
    if (!now.enabled) tb.innerHTML = '<p class="muted">Listening is turned off. Turn it on in Weather camera settings below.</p>';
    else if (!(N.today_minutes || []).length) tb.innerHTML = `<p class="muted">${now.problem ? esc(now.problem) : 'Listening… The first minute of readings will show here shortly.'}</p>`;
    else {
      tb.append(h(legend([['wx-navg', 'Average'], ['wx-nbg', 'Background'], ['wx-npeak', 'Loudest moments'], ['wx-loudline', `Loud (${N.loud_level} dB)`]])));
      tb.append(noiseDayChart(N.today_minutes, N.loud_level || 65));
      if (t && t.peaks && t.peaks.length) tb.append(h(`<p class="muted small">Loudest moments today: ${t.peaks.map(([at, v]) => `<b>${esc(at)}</b> ${fmtDb(v)}`).join(' · ')}</p>`));
    }
    const more = q('.wx-nmore', card);
    if (days.length) {
      more.append(h('<h3>Each day</h3>'));
      more.append(h(legend([['wx-nday', 'Daytime average'], ['wx-nnight', 'Night average'], ['tick', 'Loudest moment']])));
      more.append(noiseDaysChart(days));
    }
    if (S.hours && S.hours.some(v => v != null)) {
      more.append(h(`<h3>The usual day</h3>`));
      more.append(noiseHoursChart(S.hours));
      const bits = [];
      if (S.quietest_hour != null) bits.push(`Quietest around <b>${hhmm(S.quietest_hour * 60)}</b>`);
      if (S.loudest_hour != null) bits.push(`busiest around <b>${hhmm(S.loudest_hour * 60)}</b>`);
      if (S.loudest && S.loudest.db != null) bits.push(`loudest moment ${fmtDb(S.loudest.db)} on ${esc(dayLabel(S.loudest.day))}${S.loudest.at ? ` at ${esc(S.loudest.at)}` : ''}`);
      if (S.loud_minutes) bits.push(`loud (${N.loud_level} dB or more) for ${hm(S.loud_minutes)} in all`);
      more.append(h(`<p class="muted small">${bits.join(' · ')}.</p>`));
    }
    const all = [...days, ...(t ? [t] : [])].reverse();
    q('.st-table', card).appendChild(h(`<table><thead><tr><th>Day</th><th>Average</th><th>Daytime</th><th>Night</th><th>Background</th><th>Loudest</th><th>Loud for</th></tr></thead>
      <tbody>${all.map(d => `<tr><td>${esc(dayLabel(d.day))}</td><td>${fmtDb(d.avg)}</td><td>${fmtDb(d.day_avg)}</td><td>${fmtDb(d.night_avg)}</td>
        <td>${fmtDb(d.bg)}</td><td>${fmtDb(d.peak)} <span class="muted">${esc(d.peak_at || '')}</span></td><td>${d.loud ? hm(d.loud) : '–'}</td></tr>`).join('')}</tbody></table>`));
    return card;
  }

  function paintNoiseNow(root, now) {
    const lvl = q('.wx-nlevel', root), like = q('.wx-nlike', root), meter = q('.wx-nmeter i', root);
    if (lvl) {
      lvl.textContent = !now.enabled ? 'Off' : fmtDb(now.db);
      like.textContent = !now.enabled ? 'Listening turned off' : now.db != null ? `${now.word}: like ${now.like}` : (now.problem || 'Listening…');
      const pct = now.db == null ? 0 : Math.max(0, Math.min(100, (now.db - 20) / 80 * 100));
      meter.style.width = pct + '%'; meter.className = noiseCls(now.db);
    }
    const tile = $('.wx-noise-tile');
    if (tile && now.enabled) {
      q('b', tile).textContent = fmtDb(now.db);
      q('.small', tile).textContent = now.word || (now.problem ? "Can't hear the camera" : 'Listening…');
    }
  }

  // While the Weather tab is open, the "Now" level updates every 2 seconds.
  let meterTimer = null;
  function startNoiseMeter() {
    clearInterval(meterTimer);
    if (!wx.noise || !(wx.noise.now || {}).enabled) return;
    meterTimer = setInterval(async () => {
      const tab = $('#tab-weather');
      if (!tab || tab.classList.contains('hidden') || document.hidden) return;
      const card = $('.wx-noise');
      if (!card) { clearInterval(meterTimer); return; }
      try { paintNoiseNow(card, await api('/api/noise/now')); } catch (e) { /* keep the last reading */ }
    }, 2000);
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
        ${L ? `Brightness now: <b>${L.level}</b>${L.bw ? ' (night vision on)' : ''}.` : ''}</p>
      ${wx.noise ? `<h3>Garden noise</h3>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="wx-non"> Listen for garden noise</label>
        <label class="check">Adjust readings by <input type="number" class="wx-noff num" min="40" max="160" step="0.5"> dB</label>
      </div>
      <div class="st-row">
        <label class="check">My sound meter app says <input type="number" class="wx-nread num" min="20" max="130" step="1" placeholder="dB"> dB right now</label>
        <button class="wx-ncal">Match it</button>
      </div>
      <p class="hint">Listens to the same camera as above (it needs its microphone turned on). To match a phone's sound meter app,
        stand by the camera somewhere steady (no cars passing), read the app, type the number in and press Match it.
        Past readings change to match too.</p>` : ''}</div>`);
    const cam = q('.wx-cam', card), level = q('.wx-level', card);
    cam.value = s.camera || ''; level.value = s.dark_level || 35;
    const save = async () => {
      try { await api('/api/daylight/settings', {method: 'PUT', body: JSON.stringify({camera: cam.value, dark_level: Number(level.value)})}); toast('Saved'); }
      catch (e) { toast(e.message); }
    };
    cam.addEventListener('change', save); level.addEventListener('change', save);
    if (wx.noise) {
      const ns = wx.noise.settings || {}, on = q('.wx-non', card), off = q('.wx-noff', card), rd = q('.wx-nread', card);
      on.checked = ns.enabled !== false; off.value = ns.offset;
      const saveNoise = async (body) => {
        try { await api('/api/noise/settings', {method: 'PUT', body: JSON.stringify(body)}); toast('Saved'); load(); }
        catch (e) { toast(e.message); }
      };
      on.addEventListener('change', () => saveNoise({enabled: on.checked}));
      off.addEventListener('change', () => saveNoise({offset: Number(off.value)}));
      q('.wx-ncal', card).addEventListener('click', () => {
        if (!rd.value) { toast('Type in the number your sound meter shows first'); rd.focus(); return; }
        saveNoise({reading: Number(rd.value)});
      });
    }
    return card;
  }


  // ---------- extra readings (the beer fridge...) ----------
  function extrasCard() {
    const card = h(`<div class="card wide"><h2>Extra readings</h2>
      <p class="hint">Numbers from other gadgets on your home network, such as a beer fridge, greenhouse or pond thermometer. The PC reads
        each web address once a minute and keeps a log. The address can answer with a plain number or JSON; for JSON, say where the
        number is, like <code>temperature</code> or <code>StatusSNS.DS18B20.Temperature</code>.</p>
      <div class="wx-ex-list muted">Loading…</div>
      <h3>Add one</h3>
      <div class="st-row">
        <label class="check">Name <input class="wx-ex-name" placeholder="Beer fridge" maxlength="40"></label>
        <label class="check">Address <input class="wx-ex-url" placeholder="http://192.168.0.50/temp" size="30"></label>
        <label class="check">Number at <input class="wx-ex-path" placeholder="temperature (blank for a plain number)" size="22"></label>
        <label class="check">Unit <input class="wx-ex-unit num" value="°C" maxlength="8"></label>
        <label class="check">Username <input class="wx-ex-user" autocomplete="off" placeholder="if it asks" size="12"></label>
        <label class="check">Password <input type="password" class="wx-ex-pass" autocomplete="new-password" placeholder="if it asks" size="12"></label>
        <label class="check"><input type="checkbox" class="wx-ex-pub" checked> Show on the weather website</label>
      </div>
      <div class="st-row"><button class="wx-ex-test">Try it</button><button class="primary wx-ex-add">Add</button><span class="wx-ex-msg muted"></span></div></div>`);
    const val = (c) => q(c, card).value.trim();
    const body = () => ({name: val('.wx-ex-name'), url: val('.wx-ex-url'), path: val('.wx-ex-path'), unit: val('.wx-ex-unit'), user: val('.wx-ex-user'), password: q('.wx-ex-pass', card).value, public: q('.wx-ex-pub', card).checked});
    const msg = q('.wx-ex-msg', card);
    async function list() {
      let r;
      try { r = await api('/api/extras'); } catch (e) { q('.wx-ex-list', card).textContent = e.message; return; }
      const el = q('.wx-ex-list', card);
      if (!r.readings.length) {
        el.textContent = 'None yet.';
        // The beer fridge's own web page gives out its reading here, so offer it ready filled in.
        if (!val('.wx-ex-url')) { q('.wx-ex-name', card).value = 'Beer fridge'; q('.wx-ex-url', card).value = 'https://aduncan.co.uk/fridge-proxy.php'; q('.wx-ex-path', card).value = 'current.fridge'; }
        return;
      }
      el.innerHTML = r.readings.map(x => `<div class="st-row" data-id="${esc(x.id)}"><b>${esc(x.name)}</b>
        <span>${x.now == null ? '–' : esc(x.now + x.unit)}</span>
        <span class="muted small">${x.error ? 'Couldn\'t read it: ' + esc(x.error) : esc(x.url)}</span>
        <label class="check"><input type="checkbox" class="wx-ex-p" ${x.public ? 'checked' : ''}> On the website</label>
        <button class="wx-ex-del">Remove</button></div>`).join('');
      qa('[data-id]', el).forEach(row => {
        const id = row.dataset.id;
        q('.wx-ex-del', row).addEventListener('click', async () => {
          if (!confirm('Remove this reading and its log?')) return;
          try { await api('/api/extras/' + encodeURIComponent(id), {method: 'DELETE'}); list(); } catch (e) { toast(e.message); }
        });
        q('.wx-ex-p', row).addEventListener('change', async (e) => {
          try { await api('/api/extras/' + encodeURIComponent(id), {method: 'PUT', body: JSON.stringify({public: e.target.checked})}); toast('Saved'); } catch (er) { toast(er.message); }
        });
      });
    }
    q('.wx-ex-test', card).addEventListener('click', async () => {
      msg.textContent = 'Reading…';
      try { const r = await api('/api/extras/test', {method: 'POST', body: JSON.stringify(body())}); msg.textContent = `Got ${r.value}${r.unit}. It answered: ${r.answer}`; }
      catch (e) { msg.textContent = e.message; }
    });
    q('.wx-ex-add', card).addEventListener('click', async () => {
      try { await api('/api/extras', {method: 'POST', body: JSON.stringify(body())}); msg.textContent = 'Added'; q('.wx-ex-name', card).value = ''; q('.wx-ex-url', card).value = ''; q('.wx-ex-pass', card).value = ''; list(); }
      catch (e) { msg.textContent = e.message; }
    });
    list();
    return card;
  }

  // ---------- the public weather website ----------
  function siteCard() {
    const card = h(`<div class="card wide"><h2>Weather website</h2>
      <p class="hint">A public, read-only page with this weather log: charts, records and trends, for anyone with the address.
        It only shows numbers (temperature, humidity, daylight, sunshine, rain, snow, noise, sun times and the forecast), plus the sky
        time-lapse videos if you tick that above: never live pictures, recordings or settings. It runs on its own port, which can't reach anything else on this PC.</p>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="ws-on"> Publish the weather website</label>
        <label class="check">Port <input type="number" class="ws-port num" min="80" max="65535"></label>
      </div>
      <div class="st-row">
        <label class="check">Title <input class="ws-title" maxlength="60" size="26"></label>
        <label class="check">Place <input class="ws-place" maxlength="60" placeholder="e.g. a town, not your address" size="22"></label>
      </div>
      <div class="st-row"><label class="check" style="flex:1">About <input class="ws-about" maxlength="400" placeholder="A line about your weather station" style="width:100%"></label></div>
      <div class="st-row">
        <label class="check"><input type="checkbox" class="ws-noise"> Show garden noise</label>
        <label class="check"><input type="checkbox" class="ws-fc"> Show the Met Office forecast</label>
        <label class="check"><input type="checkbox" class="ws-upnp"> Open the port on the router automatically (UPnP)</label>
      </div>
      <div class="st-row"><label class="check">Web address <input class="ws-addr" placeholder="duncan.co.uk" size="24"></label></div>
      <details><summary class="muted">https with your own certificate</summary><div class="st-row">
        <label class="check">Certificate file <input class="ws-cert" placeholder="C:\\certs\\fullchain.pem" size="28"></label>
        <label class="check">Key file <input class="ws-key" placeholder="C:\\certs\\privkey.pem" size="28"></label></div></details>
      <div class="ws-status hint"></div>
      <p class="hint">Everything is kept on this PC: readings for 400 days, and each day's summary for good.
        <a href="/api/weather/history.csv" download>Download every day as a spreadsheet (CSV)</a>.</p>
      <div class="st-row"><button class="ws-open">Open the website</button><button class="primary ws-save">Save</button></div></div>`);
    const F = {on: '.ws-on', port: '.ws-port', title: '.ws-title', place: '.ws-place', about: '.ws-about', noise: '.ws-noise', fc: '.ws-fc', upnp: '.ws-upnp', addr: '.ws-addr', cert: '.ws-cert', key: '.ws-key'};
    const f = Object.fromEntries(Object.entries(F).map(([k, c]) => [k, q(c, card)]));
    function show(s) {
      f.on.checked = s.enabled; f.port.value = s.port; f.title.value = s.title || ''; f.place.value = s.place || ''; f.about.value = s.about || '';
      f.noise.checked = s.noise; f.fc.checked = s.forecast; f.upnp.checked = s.upnp; f.addr.value = s.address || ''; f.cert.value = s.https_cert || ''; f.key.value = s.https_key || '';
      const L = s.listening || {}, R = s.router || {};
      const lines = [];
      if (s.enabled) {
        lines.push(L.state === 'ok' ? `✓ ${esc(L.message)}` : `⚠ ${esc(L.message || 'Starting…')}`);
        if (s.home_url) lines.push(`At home: <a href="${esc(s.home_url)}" target="_blank" rel="noopener">${esc(s.home_url)}</a>`);
        if (s.public_url) lines.push(`From anywhere: <a href="${esc(s.public_url)}" target="_blank" rel="noopener">${esc(s.public_url)}</a>`);
        if (R.message) lines.push(esc(R.message));
        if (s.firewall && s.firewall !== 'ok') lines.push(esc(s.firewall));
        lines.push(`${s.visits_24h} visits in the last day, ${s.visits_7d} in the last week.`);
        if (s.address && !s.upnp) lines.push(`For <b>${esc(s.address)}</b>: point its DNS (an A record) at your home's internet address${R.external_ip ? ` (${esc(R.external_ip)})` : ''}, and forward port ${s.port} on the router to this PC.`);
      } else lines.push('Off. Nothing is published.');
      q('.ws-status', card).innerHTML = lines.join('<br>');
      const open = q('.ws-open', card);
      open.onclick = () => window.open(s.home_url, '_blank', 'noopener'); open.hidden = !s.enabled || !s.home_url;
    }
    q('.ws-save', card).addEventListener('click', async () => {
      try {
        show(await api('/api/public-weather', {method: 'PUT', body: JSON.stringify({enabled: f.on.checked, port: Number(f.port.value), title: f.title.value,
          place: f.place.value, about: f.about.value, noise: f.noise.checked, forecast: f.fc.checked, upnp: f.upnp.checked, address: f.addr.value,
          https_cert: f.cert.value, https_key: f.key.value})}));
        toast('Saved');
      } catch (e) { toast(e.message); }
    });
    api('/api/public-weather').then(show).catch(e => { q('.ws-status', card).textContent = e.message; });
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
