'use strict';
// The public weather website. Reads /api/weather.json once a minute and draws everything as plain SVG
// (no outside libraries, fonts or trackers). Every chart has a hover/touch tooltip.
(function () {
  const $ = (s, el) => (el || document).querySelector(s);
  const app = $('#app');
  const st = {range: 30, heat: 'temp', data: null, sky: ''};
  const NS = 'http://www.w3.org/2000/svg';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const fmt1 = (v) => v == null ? '–' : (Math.round(v * 10) / 10).toFixed(1);
  const fT = (v) => v == null ? '–' : `${fmt1(v)}°C`;
  const hm = (m) => { if (m == null) return '–'; m = Math.round(m); return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`; };
  const toMin = (s) => { if (!s) return null; const [a, b] = s.split(':').map(Number); return a * 60 + b; };
  const hhmm = (m) => `${String(Math.floor(m / 60) % 24).padStart(2, '0')}:${String(Math.round(m) % 60).padStart(2, '0')}`;
  const day = (iso, o) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', o || {weekday: 'short', day: 'numeric', month: 'short'});
  const timeOf = (ms) => new Date(ms).toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const signed = (v, u) => v == null ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(1)}${u || '°'}`;

  // Temperature colours: cold blue, through teal and yellow, to hot red.
  const TSTOPS = [[-10, [76, 110, 245]], [-2, [77, 171, 247]], [4, [102, 217, 232]], [10, [99, 230, 190]],
                  [15, [192, 235, 117]], [20, [255, 212, 59]], [25, [255, 146, 43]], [32, [240, 62, 62]]];
  function tColor(t) {
    if (t == null) return '#888';
    if (t <= TSTOPS[0][0]) return `rgb(${TSTOPS[0][1]})`;
    for (let i = 1; i < TSTOPS.length; i++) {
      const [b, cb] = TSTOPS[i], [a, ca] = TSTOPS[i - 1];
      if (t <= b) { const f = (t - a) / (b - a); return `rgb(${ca.map((c, j) => Math.round(c + (cb[j] - c) * f)).join(',')})`; }
    }
    return `rgb(${TSTOPS[TSTOPS.length - 1][1]})`;
  }
  window.asdTColor = tColor;
  // A gradient running up the y axis of a chart, so every temperature mark wears its own colour.
  function tGradient(id, y, lo, hi) {
    const stops = [];
    for (let i = 0; i <= 12; i++) { const t = lo + (hi - lo) * i / 12; stops.push(`<stop offset="${i / 12}" stop-color="${tColor(t)}"/>`); }
    return `<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="${y(lo)}" y2="${y(hi)}">${stops.join('')}</linearGradient>`;
  }

  // ---------- tooltip ----------
  const tip = el('<div class="tip" hidden></div>');
  document.body.appendChild(tip);
  function showTip(ev, html) {
    tip.innerHTML = html; tip.hidden = false;
    const p = ev.touches ? ev.touches[0] : ev;
    const r = tip.getBoundingClientRect();
    let x = p.clientX + 14, y = p.clientY + 14;
    if (x + r.width > innerWidth - 8) x = p.clientX - r.width - 14;
    if (y + r.height > innerHeight - 8) y = p.clientY - r.height - 14;
    tip.style.left = Math.max(6, x) + 'px'; tip.style.top = Math.max(6, y) + 'px';
  }
  const hideTip = () => { tip.hidden = true; };
  addEventListener('scroll', hideTip, {passive: true});
  // Marks with data-tip show it on hover or touch.
  function wireTips(root) {
    root.querySelectorAll('[data-tip]').forEach(m => {
      const on = (e) => showTip(e, m.getAttribute('data-tip'));
      m.addEventListener('mousemove', on); m.addEventListener('touchstart', on, {passive: true});
      m.addEventListener('mouseleave', hideTip);
    });
  }

  // ---------- scales ----------
  const lin = (d0, d1, r0, r1) => { const k = (r1 - r0) / ((d1 - d0) || 1); const f = (v) => r0 + (v - d0) * k; f.inv = (p) => d0 + (p - r0) / k; return f; };
  function nice(lo, hi, n) {
    const span = (hi - lo) || 1, raw = span / (n || 5), mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
    const a = Math.floor(lo / step) * step, b = Math.ceil(hi / step) * step, ticks = [];
    for (let v = a; v <= b + step / 2; v += step) ticks.push(Math.round(v * 100) / 100);
    return {lo: a, hi: b, ticks};
  }
  const width = (node) => Math.max(280, Math.floor(node.clientWidth || 600));

  // ---------- icons ----------
  const ICON = {
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/>',
    rain: '<path d="M7 14h10a4 4 0 0 0 0-8 5.5 5.5 0 0 0-10.6 1.4A3.4 3.4 0 0 0 7 14z"/><path d="M8 17l-1 3M12 17l-1 3M16 17l-1 3"/>',
    dry: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/><path d="M4 4l16 16"/>',
    frost: '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5 12 6l2.5-1.5M9.5 19.5 12 18l2.5 1.5"/>',
    warm: '<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0z"/><path d="M12 9v7"/>',
    cold: '<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0z"/><circle cx="12" cy="17.5" r="1.4"/>',
    record: '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4zM17 6h3a3 3 0 0 1-3 4M7 6H4a3 3 0 0 0 3 4"/>',
    'trend-up': '<path d="M3 17l6-6 4 4 8-8M15 7h6v6"/>',
    'trend-down': '<path d="M3 7l6 6 4-4 8 8M15 17h6v-6"/>',
    calendar: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    noise: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
    drop: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
    moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    fridge: '<rect x="6" y="2.5" width="12" height="19" rx="2"/><path d="M6 9.5h12M9 5.5v2M9 12.5v3"/>',
    warn: '<path d="M12 3 2 20h20L12 3z"/><path d="M12 10v4M12 17h.01"/>',
    wind: '<path d="M3 8h11a3 3 0 1 0-3-3M3 12h16a3 3 0 1 1-3 3M3 16h7"/>',
  };
  const icon = (k, color) => `<svg viewBox="0 0 24 24" fill="none" stroke="${color || 'currentColor'}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[k] || ICON.sun}</svg>`;

  // ---------- the hero: an animated sky ----------
  function scene(d) {
    const sky = d.daylight.now || {}, words = sky.words || '';
    const night = sky.light === false || words === 'Dark';
    const rain = words === 'Raining', snow = words === 'Snowing' || words === 'Snow on the ground', sunny = words === 'Sunny';
    const grey = rain || snow || words === 'Cloudy';
    const top = night ? '#050a1f' : rain ? '#44526e' : snow ? '#8796b4' : sunny ? '#1d6fe0' : '#4a78b8';
    const bot = night ? '#1a2552' : rain ? '#7b8aa5' : snow ? '#d6e0f0' : sunny ? '#8cc8ff' : '#a9c3e4';
    let s = `<svg class="sky" viewBox="0 0 600 340" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs><linearGradient id="skyg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${top}"/><stop offset="1" stop-color="${bot}"/></linearGradient>
      <radialGradient id="sung"><stop offset="0" stop-color="#fff6c8"/><stop offset=".35" stop-color="#ffd24d"/><stop offset="1" stop-color="#ffb000" stop-opacity="0"/></radialGradient></defs>
      <rect width="600" height="340" fill="url(#skyg)"/>`;
    if (night) {
      let seed = 7; const rnd = () => (seed = (seed * 9301 + 49297) % 233280) / 233280;
      for (let i = 0; i < 70; i++) s += `<circle class="star" cx="${(rnd() * 600).toFixed(0)}" cy="${(rnd() * 220).toFixed(0)}" r="${(rnd() * 1.3 + .3).toFixed(1)}" fill="#fff" style="animation-delay:${(rnd() * 4).toFixed(1)}s"/>`;
      s += '<g class="moon"><circle cx="470" cy="80" r="34" fill="#f4f1de"/><circle cx="486" cy="70" r="32" fill="#0d1636"/></g>';
    } else if (!grey) {
      s += '<g class="sunbody"><circle cx="470" cy="85" r="120" fill="url(#sung)"/><circle cx="470" cy="85" r="36" fill="#fff3b0"/></g>';
    }
    const clouds = grey ? 5 : sunny ? 1 : night ? 0 : 3;
    const ctop = night ? '#3a4672' : rain ? '#8592ab' : snow ? '#ffffff' : '#ffffff', cbot = night ? '#1f2a50' : rain ? '#56627c' : snow ? '#cdd8ea' : grey ? '#c3cfe2' : '#dfe9f7';
    s += `<defs><linearGradient id="cldg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${ctop}"/><stop offset="1" stop-color="${cbot}"/></linearGradient>
      <filter id="cldb" x="-20%" y="-20%" width="140%" height="160%"><feGaussianBlur stdDeviation="6"/></filter>
      <linearGradient id="haze" x1="0" x2="0" y1="0" y2="1"><stop offset=".55" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="${night ? '#6d7fd1' : '#fff'}" stop-opacity="${night ? .18 : .35}"/></linearGradient>
      <linearGradient id="hillf" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${night ? '#1a2550' : grey ? '#5d7a72' : '#4f8a6a'}"/><stop offset="1" stop-color="${night ? '#0f1838' : '#2f5a44'}"/></linearGradient>
      <linearGradient id="hilln" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${night ? '#0d1533' : grey ? '#2c4a35' : '#2d6a3e'}"/><stop offset="1" stop-color="${night ? '#060b1f' : '#132a1b'}"/></linearGradient></defs>`;
    if (grey && !night) s += '<circle cx="470" cy="70" r="150" fill="url(#sung)" opacity=".28"/>';
    const cloud = (x, y, k, o, cls) => `<g class="cloud ${cls}" transform="translate(${x} ${y}) scale(${k})" opacity="${o}"><path d="M20 68h120a30 30 0 0 0 0-60 42 42 0 0 0-80 10 26 26 0 0 0-40 50z" fill="#0b1530" opacity=".18" filter="url(#cldb)"/><path d="M20 60h120a30 30 0 0 0 0-60 42 42 0 0 0-80 10 26 26 0 0 0-40 50z" fill="url(#cldg)"/><path d="M38 22a42 42 0 0 1 72-4" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="3" stroke-linecap="round"/></g>`;
    for (let i = 0; i < clouds; i++) s += cloud(250 + i * 70 - (i % 2) * 40, 18 + (i % 3) * 38, 0.5 + (i % 3) * 0.14, grey ? 0.9 : 0.7, `c${i % 3}`);
    if (rain) for (let i = 0; i < 60; i++) s += `<line class="drop" x1="${(i * 37) % 600}" y1="${120 + (i * 53) % 120}" x2="${(i * 37) % 600 - 6}" y2="${136 + (i * 53) % 120}" stroke="#cfe3ff" stroke-width="1.6" style="animation-delay:${(i % 10) / 10}s"/>`;
    if (snow) for (let i = 0; i < 70; i++) s += `<circle class="flake" cx="${(i * 41) % 600}" cy="${(i * 29) % 300}" r="${1.5 + (i % 3)}" fill="#fff" style="animation-delay:${(i % 12) / 3}s"/>`;
    s += `<rect width="600" height="340" fill="url(#haze)"/>
      <path d="M0 282 Q90 250 190 272 T390 262 T600 258 V340 H0z" fill="url(#hillf)" opacity=".75"/>
      <path d="M0 304 Q150 274 300 298 T600 288 V340 H0z" fill="url(#hilln)"/>
      <defs><linearGradient id="scrim" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#020617" stop-opacity="${night ? .1 : .42}"/><stop offset=".6" stop-color="#020617" stop-opacity="0"/></linearGradient></defs>
      <rect width="600" height="340" fill="url(#scrim)"/></svg>`;
    return s;
  }

  function sunArc(d) {
    const S = d.daylight.sun_today;
    if (!S || !S.sunrise || !S.sunset) return '';
    const rise = toMin(S.sunrise), set = toMin(S.sunset);
    const now = new Date(), m = now.getHours() * 60 + now.getMinutes();
    const W = 320, H = 130, cx = W / 2, cy = 112, r = 96;
    const f = Math.max(0, Math.min(1, (m - rise) / (set - rise)));
    const a = Math.PI * (1 - f), sx = cx + r * Math.cos(a), sy = cy - r * Math.sin(a);
    const up = m >= rise && m <= set;
    const left = up ? `${hm(set - m)} of daylight left` : m < rise ? `Sunrise in ${hm(rise - m)}` : `Sunrise tomorrow about ${S.sunrise}`;
    return `<div class="sunarc"><svg viewBox="0 0 ${W} ${H + 14}" role="img" aria-label="Sun: rises ${S.sunrise}, sets ${S.sunset}">
      <path d="M${cx - r} ${cy} A${r} ${r} 0 0 1 ${cx + r} ${cy}" fill="none" stroke="${css('--grid')}" stroke-width="2" stroke-dasharray="4 5"/>
      ${up ? `<path d="M${cx - r} ${cy} A${r} ${r} 0 0 1 ${sx.toFixed(1)} ${sy.toFixed(1)}" fill="none" stroke="${css('--sun')}" stroke-width="3" stroke-linecap="round"/>` : ''}
      <line x1="10" x2="${W - 10}" y1="${cy}" y2="${cy}" stroke="${css('--line')}"/>
      ${up ? `<circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="11" fill="${css('--sun')}" opacity=".25"/><circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="6.5" fill="${css('--sun')}"/>` : ''}
      <text class="lbl" x="${cx - r}" y="${cy + 16}" text-anchor="middle">↑ ${S.sunrise}</text>
      <text class="lbl" x="${cx + r}" y="${cy + 16}" text-anchor="middle">↓ ${S.sunset}</text>
      <text x="${cx}" y="${cy - 30}" text-anchor="middle" fill="${css('--text')}" font-size="20" font-weight="600">${hm(S.length)}</text>
      <text class="lbl" x="${cx}" y="${cy - 12}" text-anchor="middle">${esc(left)}</text></svg></div>`;
  }

  function hero(d) {
    const T = d.temperature, N = T.now || {}, td = T.today || {}, sky = d.daylight.now || {};
    const t = N.temperature;
    const wordsTxt = {Sunny: 'Sunny', Cloudy: 'Cloudy', Raining: 'Raining', Snowing: 'Snowing', 'Snow on the ground': 'Snow on the ground', Dark: 'Clear night'}[sky.words] || (sky.light === false ? 'Night' : 'Outside now');
    const today = d.daylight.today || {};
    const light = today.light != null ? (today.light || 0) + (today.est_light || 0) : null;
    const nz = d.noise && d.noise.now;
    return `<section class="hero card">
      <div class="scene">${scene(d)}
        <div class="over">
          <div class="words">${esc(wordsTxt)}<small>${N.t ? `Measured ${timeOf(N.t * 1000)}` : ''}</small></div>
          <div class="bigtemp">${t == null ? '–' : fmt1(t)}<sup>°C</sup></div>
          <div class="hilo">${td.high != null ? `<span>High <b>${fT(td.high)}</b>${td.high_at ? ` at ${td.high_at}` : ''}</span><span>Low <b>${fT(td.low)}</b>${td.low_at ? ` at ${td.low_at}` : ''}</span>` : ''}
            ${N.humidity != null ? `<span>Humidity <b>${Math.round(N.humidity)}%</b></span>` : ''}</div>
        </div>
      </div>
      <div class="side">
        ${sunArc(d)}
        <div class="mini">
          <div><span>Daylight today</span><b>${hm(light)}</b></div>
          <div><span>Sunshine</span><b>${hm(today.sun || 0)}</b></div>
          <div><span>${today.snow ? 'Snow' : 'Rain'}</span><b>${hm(today.snow || today.rain || 0)}</b></div>
          ${nz ? `<div><span>Noise now</span><b>${nz.db == null ? '–' : Math.round(nz.db) + ' dB'}</b></div>` : ''}
          ${N.humidity != null ? `<div><span>Humidity</span><b>${Math.round(N.humidity)}%</b></div>` : ''}
          ${T.trend && T.trend.week_change != null ? `<div><span>vs last week</span><b>${signed(T.trend.week_change)}</b></div>` : ''}
        </div>
      </div></section>`;
  }

  // ---------- small gauges ----------
  function ring(frac, color, label) {
    const r = 25, c = 2 * Math.PI * r, f = Math.max(0, Math.min(1, frac || 0));
    return `<svg class="g" viewBox="0 0 62 62" aria-hidden="true"><circle cx="31" cy="31" r="${r}" fill="none" stroke="${css('--grid')}" stroke-width="7"/>
      <circle cx="31" cy="31" r="${r}" fill="none" stroke="${color}" stroke-width="7" stroke-linecap="round" stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 31 31)"/>
      ${label ? `<text x="31" y="35" text-anchor="middle" font-size="11" fill="${css('--text2')}">${label}</text>` : ''}</svg>`;
  }
  function spark(vals, color) {
    const v = vals.filter(x => x != null);
    if (v.length < 2) return '';
    const lo = Math.min(...v), hi = Math.max(...v), x = lin(0, vals.length - 1, 2, 90), y = lin(lo, hi === lo ? lo + 1 : hi, 36, 4);
    const pts = vals.map((p, i) => p == null ? null : `${x(i).toFixed(1)},${y(p).toFixed(1)}`).filter(Boolean).join(' ');
    return `<svg class="g" viewBox="0 0 92 40" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
  }
  function tiles(d) {
    const out = [];
    const T = d.temperature, td = T.today || {}, N = T.now || {};
    if (N.humidity != null) out.push(`<div class="tile"><div class="k">${icon('drop', css('--hum'))}Humidity</div><div class="v">${Math.round(N.humidity)}%</div>
      <div class="s">${N.humidity >= 90 ? 'Very damp' : N.humidity >= 75 ? 'Damp' : N.humidity >= 50 ? 'Comfortable' : 'Dry'}</div>${ring(N.humidity / 100, css('--hum'))}</div>`);
    const today = d.daylight.today;
    if (today) {
      const light = (today.light || 0) + (today.est_light || 0), now = new Date(), sofar = now.getHours() * 60 + now.getMinutes();
      out.push(`<div class="tile"><div class="k">${icon('sun', css('--light'))}Light so far today</div><div class="v">${hm(light)}</div>
        <div class="s">of ${hm(sofar)} since midnight</div>${ring(light / Math.max(1, sofar), css('--light'))}</div>`);
      const sunAvail = d.daylight.sun_today && d.daylight.sun_today.length;
      out.push(`<div class="tile"><div class="k">${icon('sun', css('--sun'))}Sunshine today</div><div class="v">${hm(today.sun || 0)}</div>
        <div class="s">bright with hard shadows</div>${ring((today.sun || 0) / Math.max(1, sunAvail || 600), css('--sun'))}</div>`);
      out.push(`<div class="tile"><div class="k">${icon('rain', css('--rain'))}${today.snow ? 'Snow' : 'Rain'} today</div><div class="v">${hm(today.snow || today.rain || 0)}</div>
        <div class="s">${(d.daylight.stats || {}).rain_days != null ? `${d.daylight.stats.rain_days} wet days lately` : 'seen falling'}</div>${ring(((today.rain || 0) + (today.snow || 0)) / 240, css('--rain'))}</div>`);
    }
    const nz = d.noise && d.noise.now;
    if (nz) {
      const frac = nz.db == null ? 0 : (nz.db - 20) / 70;
      out.push(`<div class="tile"><div class="k">${icon('noise', css('--noise'))}Noise now</div><div class="v">${nz.db == null ? '–' : Math.round(nz.db) + ' dB'}</div>
        <div class="s">${esc(nz.like || nz.word || '')}</div>${ring(frac, css('--noise'))}</div>`);
    }
    if (td.high != null) {
      const h48 = (T.h48 || []).map(p => p[1]);
      out.push(`<div class="tile wide-spark"><div class="k">${icon('warm', tColor(N.temperature))}Last 48 hours</div><div class="v">${fT(N.temperature)}</div>
        <div class="s">${T.sensor ? esc(T.sensor) + ' sensor' : 'Garden'}</div>${spark(h48, tColor(N.temperature))}</div>`);
    }
    for (const s of d.sensors || []) {
      out.push(`<div class="tile"><div class="k">${icon('warm', tColor(s.temperature))}${esc(s.name)}</div><div class="v">${fT(s.temperature)}</div>
        <div class="s">${s.low != null ? `Low ${fT(s.low)} · High ${fT(s.high)}` : ''}${s.humidity != null ? ` · ${Math.round(s.humidity)}%` : ''}</div></div>`);
    }
    for (const x of d.extras || []) {
      const isT = /°|c$/i.test(x.unit || '');
      const col = isT ? tColor(x.now) : css('--extra');
      out.push(`<div class="tile wide-spark"><div class="k">${icon(/fridge|beer|freez|cellar/i.test(x.name) ? 'fridge' : 'warm', col)}${esc(x.name)}</div>
        <div class="v">${x.now == null ? '–' : fmt1(x.now) + esc(x.unit)}</div>
        <div class="s">${x.today ? `Low ${fmt1(x.today.low)} · High ${fmt1(x.today.high)}` : x.t ? `at ${timeOf(x.t * 1000)}` : 'Not read yet'}</div>${spark((x.h48 || []).map(p => p[1]), col)}</div>`);
    }
    return `<div class="tiles">${out.join('')}</div>`;
  }

  function notes(d) {
    if (!d.insights || !d.insights.length) return '';
    const col = {warm: '--bad', cold: '--rain', frost: '--snow', sun: '--sun', rain: '--rain', dry: '--warn', noise: '--noise', record: '--warn',
                 'trend-up': '--bad', 'trend-down': '--rain', calendar: '--accent'};
    return `<section class="card span12"><header><h2>Worth knowing</h2><p>Worked out from the log just now</p></header>
      <ul class="notes">${d.insights.map(n => `<li>${icon(n.icon, css(col[n.icon] || '--accent'))}<span>${esc(n.text)}</span></li>`).join('')}</ul></section>`;
  }

  // Last night's review, written each night from the log (by the AI when the station has one).
  function reviewCard(d) {
    const R = d.review; if (!R || !R.summary) return '';
    return `<section class="card span12 review"><header><h2>${icon('calendar', css('--accent'))} Yesterday's weather</h2><p>${esc(day(R.day, {weekday: 'long', day: 'numeric', month: 'long'}))} · written overnight from the station's log</p></header>
      ${R.headline ? `<h3 class="rv-head">${esc(R.headline)}</h3>` : ''}
      <p class="rv-sum">${esc(R.summary)}</p>
      ${R.points && R.points.length ? `<ul class="rv-pts">${R.points.map(p => `<li>${esc(p)}</li>`).join('')}</ul>` : ''}
      ${R.outlook ? `<p class="rv-out"><b>Next:</b> ${esc(R.outlook)}</p>` : ''}</section>`;
  }

  // The sky time-lapse: the day's sky from first light to last, when the station shares it.
  function skyLapse(d) {
    const S = d.skies || []; if (!S.length) return '';
    if (!S.some(x => x.date === st.sky)) st.sky = S[0].date;
    const cur = S.find(x => x.date === st.sky);
    const grad = (c) => c && c.length ? `<div class="sky-cols" style="background:linear-gradient(90deg,${c.map(esc).join(',')})"></div>` : '';
    return `<section class="card span12 skylapse"><header><h2>${icon('sun', css('--sun'))} The day's sky</h2><p>A time-lapse from first light to last, made each evening</p></header>
      <video id="sky-video" controls playsinline muted loop preload="metadata" ${cur.picture ? `poster="/sky/${esc(cur.date)}.jpg"` : ''} src="/sky/${esc(cur.date)}.mp4"></video>
      <p class="sky-txt"><b>${esc(day(cur.date, {weekday: 'long', day: 'numeric', month: 'long'}))}</b> · ${esc(cur.text || '')}</p>
      ${grad(cur.colours)}
      ${S.length > 1 ? `<div class="sky-days" id="sky-days">${S.map(x => `<button data-v="${esc(x.date)}" class="${x.date === st.sky ? 'on' : ''}">
        ${x.picture ? `<img src="/sky/${esc(x.date)}.jpg" alt="" loading="lazy">` : ''}<span>${esc(day(x.date))}</span>${grad(x.colours)}</button>`).join('')}</div>` : ''}
    </section>`;
  }

  function warnings(d) {
    if (!d.warnings || !d.warnings.length) return '';
    return `<div class="warnings">${d.warnings.map(w => `<div class="warn ${/red|amber/i.test(w.level) ? 'red' : ''}">${icon('warn')}<span>${esc(w.title)}</span></div>`).join('')}</div>`;
  }

  // ---------- line chart with a crosshair ----------
  function lineChart(host, pts, o) {
    // pts: [[ms, value]]; o: {unit, temp, color, height, zero, label(ms)}
    const W = width(host), H = o.height || 230, L = 38, R = 10, Tm = 10, B = 26;
    const v = pts.filter(p => p[1] != null);
    if (v.length < 2) { host.innerHTML = '<p class="empty">Not enough readings yet.</p>'; return; }
    let lo = Math.min(...v.map(p => p[1])), hi = Math.max(...v.map(p => p[1]));
    if (o.zero && lo > 0 && lo < 3) lo = 0;
    const ny = nice(lo - (hi - lo) * .08, hi + (hi - lo) * .08, 4);
    if (o.unit === '%') { ny.lo = Math.max(0, ny.lo); ny.hi = Math.min(100, ny.hi); ny.ticks = ny.ticks.filter(t => t >= ny.lo && t <= ny.hi); }
    const x = lin(v[0][0], v[v.length - 1][0], L, W - R), y = lin(ny.lo, ny.hi, H - B, Tm);
    const id = 'g' + Math.random().toString(36).slice(2, 8);
    const line = v.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('');
    const area = `${line}L${x(v[v.length - 1][0]).toFixed(1)} ${H - B}L${x(v[0][0]).toFixed(1)} ${H - B}Z`;
    const stroke = o.temp ? `url(#${id}s)` : o.color;
    // x ticks: every 6 hours (or days for long spans)
    const span = v[v.length - 1][0] - v[0][0], xt = [];
    const stepH = span > 4 * 86400e3 ? 24 : span > 30 * 3600e3 ? 6 : 3;
    const first = new Date(v[0][0]); first.setMinutes(0, 0, 0); first.setHours(Math.ceil(first.getHours() / stepH) * stepH);
    for (let t = first.getTime(); t <= v[v.length - 1][0]; t += stepH * 3600e3) xt.push(t);
    const xl = (t) => { const dt = new Date(t); return dt.getHours() === 0 ? dt.toLocaleDateString('en-GB', {weekday: 'short'}) : timeOf(t); };
    host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.aria || 'Chart')}">
      <defs>${o.temp ? tGradient(id + 's', y, ny.lo, ny.hi) : ''}
        <linearGradient id="${id}f" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${o.temp ? tColor(hi) : o.color}" stop-opacity=".35"/><stop offset="1" stop-color="${o.temp ? tColor(lo) : o.color}" stop-opacity="0"/></linearGradient></defs>
      <g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}${o.unit === '°C' ? '°' : ''}</text>`).join('')}
        ${xt.map(t => `<text x="${x(t)}" y="${H - 6}" text-anchor="middle">${xl(t)}</text>`).join('')}</g>
      ${o.zero && ny.lo < 0 && ny.hi > 0 ? `<line class="zero" x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}"/><text class="lbl" x="${W - R}" y="${y(0) - 4}" text-anchor="end">Frost</text>` : ''}
      <path d="${area}" fill="url(#${id}f)"/>
      <path d="${line}" fill="none" stroke="${stroke}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
      <line class="xh" y1="${Tm}" y2="${H - B}" visibility="hidden"/>
      <circle class="xd" r="5" fill="${css('--card-solid')}" stroke-width="2.5" visibility="hidden"/>
      <rect class="hit" x="${L}" y="0" width="${W - L - R}" height="${H}"/></svg>`;
    const svg = host.firstElementChild, xh = $('.xh', svg), xd = $('.xd', svg);
    const move = (ev) => {
      const p = ev.touches ? ev.touches[0] : ev, r = svg.getBoundingClientRect();
      const mx = (p.clientX - r.left) * W / r.width, t = x.inv(mx);
      let best = v[0]; for (const q of v) if (Math.abs(q[0] - t) < Math.abs(best[0] - t)) best = q;
      const px = x(best[0]), py = y(best[1]);
      xh.setAttribute('x1', px); xh.setAttribute('x2', px); xh.setAttribute('visibility', 'visible');
      xd.setAttribute('cx', px); xd.setAttribute('cy', py); xd.setAttribute('stroke', o.temp ? tColor(best[1]) : o.color); xd.setAttribute('visibility', 'visible');
      showTip(ev, `<div class="t">${(o.label || ((ms) => new Date(ms).toLocaleString('en-GB', {weekday: 'short', hour: '2-digit', minute: '2-digit'})))(best[0])}</div><b>${fmt1(best[1])}${esc(o.unit)}</b>${o.extra ? o.extra(best) : ''}`);
    };
    const leave = () => { xh.setAttribute('visibility', 'hidden'); xd.setAttribute('visibility', 'hidden'); hideTip(); };
    const hit = $('.hit', svg);
    hit.addEventListener('mousemove', move); hit.addEventListener('touchmove', move, {passive: true}); hit.addEventListener('touchstart', move, {passive: true});
    hit.addEventListener('mouseleave', leave); hit.addEventListener('touchend', () => setTimeout(leave, 1500));
  }

  // ---------- today's 24-hour ring ----------
  function dayRing(host, d) {
    const T = d.daylight.today;
    if (!T || !T.runs) { host.innerHTML = '<p class="empty">The camera hasn\'t logged today yet.</p>'; return; }
    const S = 300, c = S / 2, r1 = 128, r2 = 104, r3 = 84;
    const arc = (a0, a1, r, w, color, tipTxt) => {
      if (a1 - a0 < 0.5) return '';
      const p = (m) => { const a = (m / 1440) * 2 * Math.PI - Math.PI / 2; return [c + r * Math.cos(a), c + r * Math.sin(a)]; };
      const [x0, y0] = p(a0), [x1, y1] = p(a1), big = (a1 - a0) > 720 ? 1 : 0;
      return `<path d="M${x0.toFixed(1)} ${y0.toFixed(1)} A${r} ${r} 0 ${big} 1 ${x1.toFixed(1)} ${y1.toFixed(1)}" fill="none" stroke="${color}" stroke-width="${w}" data-tip="${esc(tipTxt)}"/>`;
    };
    const RUNC = {L: [css('--light'), 'Light'], l: [css('--light'), 'Light (from sun times)'], D: [css('--dark'), 'Dark'], d: [css('--dark'), 'Dark (from sun times)'], '?': [css('--grid'), 'Not seen']};
    const WC = {s: [css('--sun'), 'Sunshine'], r: [css('--rain'), 'Rain'], w: [css('--snow'), 'Snow']};
    let s = `<svg viewBox="-6 -8 ${S + 12} ${S + 16}" role="img" aria-label="Today, hour by hour: light, dark, sunshine and rain">`;
    s += `<circle cx="${c}" cy="${c}" r="${r1}" fill="none" stroke="${css('--grid')}" stroke-width="18"/>`;
    for (const [a, b, k] of T.runs) s += arc(a, b, r1, 18, RUNC[k][0], `<div class="t">${hhmm(a)}–${hhmm(b)}</div><b>${RUNC[k][1]}</b> · ${hm(b - a)}`);
    s += `<circle cx="${c}" cy="${c}" r="${r2}" fill="none" stroke="${css('--grid')}" stroke-width="10"/>`;
    for (const [a, b, k] of T.wruns || []) s += arc(a, b, r2, 10, WC[k][0], `<div class="t">${hhmm(a)}–${hhmm(b)}</div><b>${WC[k][1]}</b> · ${hm(b - a)}`);
    // noise as a radial bar ring, if there is any
    const nz = d.noise && d.noise.today;
    if (nz && nz.length) {
      for (const [m, avg] of nz) {
        if (avg == null) continue;
        const a = (m / 1440) * 2 * Math.PI - Math.PI / 2, len = Math.max(1, (avg - 20) / 60 * 26);
        s += `<line x1="${(c + (r3 - len) * Math.cos(a)).toFixed(1)}" y1="${(c + (r3 - len) * Math.sin(a)).toFixed(1)}" x2="${(c + r3 * Math.cos(a)).toFixed(1)}" y2="${(c + r3 * Math.sin(a)).toFixed(1)}" stroke="${css('--noise')}" stroke-width="1.6" stroke-linecap="round" opacity=".85"/>`;
      }
    }
    for (let h = 0; h < 24; h += 3) {
      const a = h / 24 * 2 * Math.PI - Math.PI / 2;
      s += `<text class="lbl" x="${(c + 146 * Math.cos(a)).toFixed(1)}" y="${(c + 146 * Math.sin(a) + 4).toFixed(1)}" text-anchor="middle">${String(h).padStart(2, '0')}</text>`;
    }
    const now = new Date(), m = now.getHours() * 60 + now.getMinutes(), an = m / 1440 * 2 * Math.PI - Math.PI / 2;
    s += `<line x1="${(c + 90 * Math.cos(an)).toFixed(1)}" y1="${(c + 90 * Math.sin(an)).toFixed(1)}" x2="${(c + 138 * Math.cos(an)).toFixed(1)}" y2="${(c + 138 * Math.sin(an)).toFixed(1)}" stroke="${css('--text')}" stroke-width="2" stroke-linecap="round" opacity=".7"/>`;
    s += `<circle cx="${(c + 138 * Math.cos(an)).toFixed(1)}" cy="${(c + 138 * Math.sin(an)).toFixed(1)}" r="4" fill="${css('--text')}"/>`;
    const light = (T.light || 0) + (T.est_light || 0), dark = (T.dark || 0) + (T.est_dark || 0);
    s += `<text x="${c}" y="${c - 16}" text-anchor="middle" font-size="12" fill="${css('--text2')}">Today</text>
      <text x="${c}" y="${c + 8}" text-anchor="middle" font-size="19" font-weight="600" fill="${css('--text')}">${hm(light)}</text>
      <text x="${c}" y="${c + 26}" text-anchor="middle" font-size="12" fill="${css('--text2')}">light · ${hm(dark)} dark</text></svg>`;
    host.innerHTML = s + `<div class="legend"><span><i style="background:${css('--light')}"></i>Light</span><span><i style="background:${css('--dark')}"></i>Dark</span>
      <span><i style="background:${css('--sun')}"></i>Sunshine</span><span><i style="background:${css('--rain')}"></i>Rain</span><span><i style="background:${css('--snow')}"></i>Snow</span>
      ${nz && nz.length ? `<span><i style="background:${css('--noise')}"></i>Noise</span>` : ''}</div>`;
    wireTips(host);
  }

  // ---------- day-by-day charts ----------
  const inRange = (d) => { const cut = new Date(); cut.setDate(cut.getDate() - st.range + 1); const iso = cut.toISOString().slice(0, 10); return d.days.filter(x => x.day >= iso); };
  function dayAxis(days, L, W, R) {
    const n = days.length, bw = (W - L - R) / Math.max(1, n);
    const every = Math.max(1, Math.ceil(n / Math.floor((W - L - R) / 56)));
    const fmtD = st.range > 120 ? {month: 'short'} : {day: 'numeric', month: 'short'};
    let lastM = '';
    const ticks = days.map((d, i) => {
      if (st.range > 120) { const m = d.day.slice(0, 7); if (m === lastM) return ''; lastM = m; return `<text x="${L + i * bw}" y="${0}" text-anchor="start">${day(d.day, fmtD)}</text>`; }
      return i % every ? '' : `<text x="${L + (i + .5) * bw}" y="${0}" text-anchor="middle">${day(d.day, fmtD)}</text>`;
    }).join('');
    return {bw, ticks};
  }

  function rangeChart(host, d) {
    const days = inRange(d).filter(x => x.low != null);
    if (days.length < 2) { host.innerHTML = '<p class="empty">The temperature log needs a couple of days first.</p>'; return; }
    const W = width(host), H = 260, L = 38, R = 8, Tm = 10, B = 24;
    const ny = nice(Math.min(...days.map(x => x.low)) - 1, Math.max(...days.map(x => x.high)) + 1, 5);
    const y = lin(ny.lo, ny.hi, H - B, Tm), {bw, ticks} = dayAxis(days, L, W, R), id = 'tr' + Math.random().toString(36).slice(2, 7);
    const gap = bw > 6 ? 2 : bw > 3 ? 1 : 0, bwid = Math.max(1, bw - gap);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Daily low to high temperature"><defs>${tGradient(id, y, ny.lo, ny.hi)}</defs>
      <g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}°</text>`).join('')}<g transform="translate(0 ${H - 6})">${ticks}</g></g>
      ${ny.lo < 0 && ny.hi > 0 ? `<line class="zero" x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}"/>` : ''}`;
    days.forEach((x, i) => {
      const x0 = L + i * bw + gap / 2, top = y(x.high), bot = y(x.low);
      const tipTxt = `<div class="t">${day(x.day)}</div>High <b>${fT(x.high)}</b>${x.high_at ? ` at ${x.high_at}` : ''}<br>Low <b>${fT(x.low)}</b>${x.low_at ? ` at ${x.low_at}` : ''}<br>Average <b>${fT(x.avg)}</b>${x.hum != null ? `<br>Humidity ${Math.round(x.hum)}%` : ''}`;
      s += `<rect x="${x0.toFixed(1)}" y="${top.toFixed(1)}" width="${bwid.toFixed(1)}" height="${Math.max(2, bot - top).toFixed(1)}" rx="${Math.min(4, bwid / 2).toFixed(1)}" fill="url(#${id})" data-tip="${esc(tipTxt)}"/>`;
      if (bwid >= 5) s += `<circle cx="${(x0 + bwid / 2).toFixed(1)}" cy="${y(x.avg).toFixed(1)}" r="${Math.min(3, bwid / 3).toFixed(1)}" fill="${css('--card-solid')}" pointer-events="none"/>`;
    });
    host.innerHTML = s + '</svg><div class="legend"><span>Each bar runs from the night\'s low to the day\'s high, coloured by temperature; the dot is the day\'s average.</span></div>';
    wireTips(host);
  }

  function skyChart(host, d) {
    const days = inRange(d).filter(x => x.sun != null);
    if (!days.length) { host.innerHTML = '<p class="empty">The camera hasn\'t logged any days yet.</p>'; return; }
    const W = width(host), H = 200, L = 38, R = 8, Tm = 8, B = 24;
    const max = Math.max(60, ...days.map(x => (x.sun || 0) + (x.rain || 0) + (x.snow || 0)));
    const ny = nice(0, max / 60, 4), y = lin(ny.lo, ny.hi, H - B, Tm), {bw, ticks} = dayAxis(days, L, W, R);
    const gap = bw > 6 ? 2 : bw > 3 ? 1 : 0, bwid = Math.max(1, bw - gap);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Sunshine, rain and snow each day"><g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}h</text>`).join('')}<g transform="translate(0 ${H - 6})">${ticks}</g></g>`;
    days.forEach((x, i) => {
      const x0 = L + i * bw + gap / 2;
      let base = 0;
      const tipTxt = `<div class="t">${day(x.day)}</div>Sunshine <b>${hm(x.sun)}</b><br>Rain <b>${hm(x.rain)}</b>${x.snow ? `<br>Snow <b>${hm(x.snow)}</b>` : ''}${x.lying ? `<br>Snow lying ${hm(x.lying)}` : ''}`;
      for (const [k, col] of [['sun', '--sun'], ['rain', '--rain'], ['snow', '--snow']]) {
        const v = (x[k] || 0) / 60; if (v <= 0) continue;
        const top = y(base + v), bot = y(base);
        s += `<rect x="${x0.toFixed(1)}" y="${(top + (base ? 1 : 0)).toFixed(1)}" width="${bwid.toFixed(1)}" height="${Math.max(1, bot - top - (base ? 1 : 0)).toFixed(1)}" rx="${Math.min(3, bwid / 2).toFixed(1)}" fill="${css(col)}" data-tip="${esc(tipTxt)}"/>`;
        base += v;
      }
      if (!base) s += `<rect x="${x0.toFixed(1)}" y="${Tm}" width="${bwid.toFixed(1)}" height="${H - B - Tm}" fill="transparent" data-tip="${esc(tipTxt)}"/>`;
    });
    const stt = d.daylight.stats || {};
    host.innerHTML = s + `</svg><div class="legend"><span><i style="background:${css('--sun')}"></i>Sunshine</span><span><i style="background:${css('--rain')}"></i>Rain</span><span><i style="background:${css('--snow')}"></i>Snow</span>
      ${stt.sunny_days != null ? `<span>${stt.sunny_days} sunny days · ${stt.rain_days} wet days${stt.snow_days ? ` · ${stt.snow_days} snowy` : ''} (last ${d.daylight.days || ''} logged)</span>` : ''}</div>`;
    wireTips(host);
  }

  function daylightChart(host, d) {
    const days = inRange(d).filter(x => x.sunrise || x.light_from);
    if (!days.length) { host.innerHTML = '<p class="empty">Set the home postcode to see sunrise and sunset.</p>'; return; }
    const W = width(host), H = 240, L = 42, R = 8, Tm = 8, B = 24;
    const y = lin(0, 1440, Tm, H - B), {bw, ticks} = dayAxis(days, L, W, R);
    const gap = bw > 6 ? 2 : bw > 3 ? 1 : 0, bwid = Math.max(1, bw - gap);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Daylight: sunrise to sunset each day">
      <rect x="${L}" y="${Tm}" width="${W - L - R}" height="${H - B - Tm}" fill="${css('--dark')}" opacity=".45" rx="6"/>
      <g class="grid">${[0, 360, 720, 1080, 1440].map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${[0, 360, 720, 1080, 1440].map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${hhmm(t)}</text>`).join('')}<g transform="translate(0 ${H - 6})">${ticks}</g></g>`;
    days.forEach((x, i) => {
      const x0 = L + i * bw + gap / 2, a = toMin(x.sunrise), b = toMin(x.sunset);
      const tipTxt = `<div class="t">${day(x.day)}</div>${a != null ? `Sunrise <b>${x.sunrise}</b> · sunset <b>${x.sunset}</b><br>Day length <b>${hm(b - a)}</b><br>` : ''}Light seen <b>${hm(x.light)}</b>${x.light_from ? `<br>Camera saw light from ${x.light_from}${x.dark_from ? ` to ${x.dark_from}` : ''}` : ''}`;
      if (a != null && b != null) s += `<rect x="${x0.toFixed(1)}" y="${y(a).toFixed(1)}" width="${bwid.toFixed(1)}" height="${(y(b) - y(a)).toFixed(1)}" rx="${Math.min(4, bwid / 2).toFixed(1)}" fill="${css('--light')}" opacity=".9" data-tip="${esc(tipTxt)}"/>`;
      else s += `<rect x="${x0.toFixed(1)}" y="${Tm}" width="${bwid.toFixed(1)}" height="${H - B - Tm}" fill="transparent" data-tip="${esc(tipTxt)}"/>`;
      if (bwid >= 4) {
        for (const k of ['light_from', 'dark_from']) { const m = toMin(x[k]); if (m != null) s += `<circle cx="${(x0 + bwid / 2).toFixed(1)}" cy="${y(m).toFixed(1)}" r="${Math.min(3.5, bwid / 2.5).toFixed(1)}" fill="${css('--card-solid')}" stroke="${css('--text')}" stroke-width="1.4" pointer-events="none"/>`; }
      }
    });
    host.innerHTML = s + `</svg><div class="legend"><span><i style="background:${css('--light')}"></i>Sunrise to sunset</span><span><i style="background:${css('--card-solid')};border:1.5px solid ${css('--text')}"></i>When the camera saw it get light and dark</span></div>`;
    wireTips(host);
  }

  function noiseChart(host, d) {
    const days = inRange(d).filter(x => x.noise != null);
    const N = d.noise;
    const W = width(host);
    let s = '';
    if (N && N.today && N.today.length > 3) {
      const mid = new Date(); mid.setHours(0, 0, 0, 0);
      host.innerHTML = '<div class="nz-today"></div><div class="nz-days"></div>';
      lineChart($('.nz-today', host), N.today.map(r => [mid.getTime() + r[0] * 60e3, r[1]]), {unit: ' dB', color: css('--noise'), height: 170, aria: 'Noise today',
        label: (ms) => timeOf(ms), extra: (p) => { const r = N.today.find(q => mid.getTime() + q[0] * 60e3 === p[0]); return r && r[2] != null ? `<br>Loudest ${Math.round(r[2])} dB` : ''; }});
    } else host.innerHTML = '<div class="nz-days"></div>';
    const dh = $('.nz-days', host);
    if (days.length < 2) { if (!N || !N.today || N.today.length <= 3) host.innerHTML = '<p class="empty">No noise readings yet.</p>'; return; }
    const H = 170, L = 38, R = 8, Tm = 8, B = 24;
    const vals = days.flatMap(x => [x.noise_day, x.noise_night, x.quiet]).filter(v => v != null);
    const ny = nice(Math.min(...vals) - 3, Math.max(...vals) + 3, 4), y = lin(ny.lo, ny.hi, H - B, Tm), {bw, ticks} = dayAxis(days, L, W, R);
    const series = [['noise_day', '--noise', 'Daytime'], ['noise_night', '--accent', 'Night'], ['quiet', '--text3', 'Background']];
    s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Noise each day"><g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}</text>`).join('')}<g transform="translate(0 ${H - 6})">${ticks}</g></g>`;
    for (const [k, col] of series) {
      const p = days.map((x, i) => x[k] == null ? null : `${(L + (i + .5) * bw).toFixed(1)},${y(x[k]).toFixed(1)}`).filter(Boolean).join(' ');
      s += `<polyline points="${p}" fill="none" stroke="${css(col)}" stroke-width="2" stroke-linejoin="round" ${k === 'quiet' ? 'stroke-dasharray="4 4"' : ''}/>`;
    }
    days.forEach((x, i) => {
      s += `<rect x="${(L + i * bw).toFixed(1)}" y="${Tm}" width="${bw.toFixed(1)}" height="${H - B - Tm}" fill="transparent" data-tip="${esc(`<div class="t">${day(x.day)}</div>Daytime <b>${Math.round(x.noise_day || 0)} dB</b><br>Night <b>${x.noise_night == null ? '–' : Math.round(x.noise_night) + ' dB'}</b><br>Background ${x.quiet == null ? '–' : Math.round(x.quiet) + ' dB'}${x.noise_peak != null ? `<br>Loudest ${Math.round(x.noise_peak)} dB` : ''}`)}"/>`;
    });
    dh.innerHTML = s + `</svg><div class="legend">${series.map(([, c, n]) => `<span><i style="background:${css(c)}"></i>${n}</span>`).join('')}</div>`;
    wireTips(dh);
  }

  // ---------- the calendar ----------
  const HEAT = {
    temp: ['Temperature', (x) => x.avg, (v) => tColor(v), (v) => fT(v)],
    sun: ['Sunshine', (x) => x.sun, (v) => mix('--sun', v / 480), (v) => hm(v)],
    rain: ['Rain', (x) => x == null ? null : (x.rain || 0) + (x.snow || 0), (v) => mix('--rain', v / 240), (v) => hm(v)],
    light: ['Daylight', (x) => x.light, (v) => mix('--light', (v - 400) / 700), (v) => hm(v)],
    noise: ['Noise', (x) => x.noise, (v) => mix('--noise', (v - 25) / 40), (v) => Math.round(v) + ' dB'],
  };
  function mix(varName, f) {
    f = Math.max(0.08, Math.min(1, f || 0));
    return `color-mix(in srgb, ${css(varName)} ${Math.round(f * 100)}%, transparent)`;
  }
  function calendar(host, d) {
    const [name, get, col, show] = HEAT[st.heat];
    const by = Object.fromEntries(d.days.map(x => [x.day, x]));
    const end = new Date(d.today + 'T12:00:00'), start = new Date(end); start.setDate(start.getDate() - 364);
    start.setDate(start.getDate() - ((start.getDay() + 6) % 7)); // back to Monday
    const W = width(host), weeks = Math.ceil(((end - start) / 864e5 + 1) / 7);
    const L = 26, cell = Math.max(6, Math.min(16, Math.floor((W - L) / weeks) - 2)), g = 2, H = 7 * (cell + g) + 22;
    let s = `<svg viewBox="0 0 ${L + weeks * (cell + g)} ${H}" role="img" aria-label="${name} every day for a year">`;
    ['M', '', 'W', '', 'F', '', 'S'].forEach((t, i) => { if (t) s += `<text class="lbl" x="0" y="${18 + i * (cell + g) + cell / 2 + 3}">${t}</text>`; });
    let lastM = -1;
    for (let dt = new Date(start), i = 0; dt <= end; dt.setDate(dt.getDate() + 1), i++) {
      const w = Math.floor(i / 7), dow = i % 7, iso = dt.toISOString().slice(0, 10).replace(/T.*/, '');
      const isoL = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
      if (dow === 0 && dt.getMonth() !== lastM && dt.getDate() <= 7) { lastM = dt.getMonth(); s += `<text class="lbl" x="${L + w * (cell + g)}" y="10">${dt.toLocaleDateString('en-GB', {month: 'short'})}</text>`; }
      const x = by[isoL], v = x ? get(x) : null;
      s += `<rect x="${L + w * (cell + g)}" y="${16 + dow * (cell + g)}" width="${cell}" height="${cell}" rx="${Math.min(3, cell / 4)}" fill="${v == null ? css('--grid') : col(v)}" ${v == null ? '' : `data-tip="${esc(`<div class="t">${day(isoL)}</div><b>${show(v)}</b>`)}"`}/>`;
      void iso;
    }
    host.innerHTML = s + '</svg>';
    wireTips(host);
  }

  function monthsChart(host, d) {
    const M = (d.temperature.months || []).slice(-24);
    if (M.length < 1) { host.innerHTML = '<p class="empty">The first month is still being logged.</p>'; return; }
    const W = width(host), H = 220, L = 38, R = 8, Tm = 18, B = 24;
    const ny = nice(Math.min(...M.map(m => m.low)) - 1, Math.max(...M.map(m => m.high)) + 1, 5), y = lin(ny.lo, ny.hi, H - B, Tm);
    const bw = (W - L - R) / M.length, wid = Math.min(34, bw * 0.55), id = 'mo' + Math.random().toString(36).slice(2, 7);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Each month's temperatures"><defs>${tGradient(id, y, ny.lo, ny.hi)}</defs>
      <g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}°</text>`).join('')}</g>`;
    M.forEach((m, i) => {
      const cx = L + (i + .5) * bw, lab = new Date(m.month + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'short'});
      const tipTxt = `<div class="t">${new Date(m.month + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'long', year: 'numeric'})}</div>Highest <b>${fT(m.high)}</b><br>Average <b>${fT(m.avg)}</b><br>Lowest <b>${fT(m.low)}</b><br>${m.frost_days} frosty nights · ${m.days} days logged`;
      s += `<rect x="${(cx - wid / 2).toFixed(1)}" y="${y(m.high).toFixed(1)}" width="${wid.toFixed(1)}" height="${(y(m.low) - y(m.high)).toFixed(1)}" rx="4" fill="url(#${id})" data-tip="${esc(tipTxt)}"/>
        <line x1="${(cx - wid / 2 - 3).toFixed(1)}" x2="${(cx + wid / 2 + 3).toFixed(1)}" y1="${y(m.avg).toFixed(1)}" y2="${y(m.avg).toFixed(1)}" stroke="${css('--text')}" stroke-width="2" pointer-events="none"/>
        <text class="lbl" x="${cx.toFixed(1)}" y="${H - 6}" text-anchor="middle">${lab}</text>
        ${m.frost_days ? `<text class="lbl" x="${cx.toFixed(1)}" y="${(y(m.high) - 5).toFixed(1)}" text-anchor="middle">❄${m.frost_days}</text>` : ''}`;
    });
    host.innerHTML = s + '</svg><div class="legend"><span>Bar: the month\'s lowest to highest · line: average · ❄ frosty nights</span></div>';
    wireTips(host);
  }

  function records(d) {
    const R = d.temperature.records;
    if (!R) return '';
    const it = [
      ['Highest', fT(R.highest.value), `${day(R.highest.day)}${R.highest.at ? ', ' + R.highest.at : ''}`, tColor(R.highest.value)],
      ['Lowest', fT(R.lowest.value), `${day(R.lowest.day)}${R.lowest.at ? ', ' + R.lowest.at : ''}`, tColor(R.lowest.value)],
      ['Warmest day', fT(R.warmest_day.value), day(R.warmest_day.day), tColor(R.warmest_day.value)],
      ['Coldest day', fT(R.coldest_day.value), day(R.coldest_day.day), tColor(R.coldest_day.value)],
      ['Frosty nights', String(R.frost_days), `since ${day(R.since, {day: 'numeric', month: 'short', year: 'numeric'})}`, css('--snow')],
      ['Longest frost', `${R.longest_frost.days} night${R.longest_frost.days === 1 ? '' : 's'}`, R.longest_frost.ending ? `ending ${day(R.longest_frost.ending)}` : 'none yet', css('--rain')],
    ];
    const D = d.daylight.stats || {};
    if (D.longest) it.push(['Most daylight', hm(D.longest.light), day(D.longest.day), css('--light')]);
    if (D.shortest) it.push(['Least daylight', hm(D.shortest.light), day(D.shortest.day), css('--dark')]);
    const Ns = d.noise && d.noise.stats;
    if (Ns && Ns.loudest) it.push(['Loudest moment', `${Math.round(Ns.loudest.db)} dB`, `${day(Ns.loudest.day)}${Ns.loudest.at ? ', ' + Ns.loudest.at : ''}`, css('--noise')]);
    if (Ns && Ns.quietest) it.push(['Quietest', `${Math.round(Ns.quietest.db)} dB`, day(Ns.quietest.day), css('--noise')]);
    for (const x of d.extras || []) {
      if (x.highest) it.push([`${x.name} highest`, fmt1(x.highest.high) + x.unit, day(x.highest.day), css('--extra')]);
      if (x.lowest) it.push([`${x.name} lowest`, fmt1(x.lowest.low) + x.unit, day(x.lowest.day), css('--extra')]);
    }
    return `<section class="card span7"><header><h2>Records</h2><p>Since the log began, ${R.days} days ago</p></header>
      <div class="recs">${it.map(([k, v, s, c]) => `<div class="rec" style="--c:${c}"><span>${esc(k)}</span><b>${esc(v)}</b><small>${esc(s)}</small></div>`).join('')}</div></section>`;
  }

  function trends(d) {
    const T = d.temperature.trend;
    if (!T) return '';
    const a = (v) => v == null ? '<span class="flat">–</span>' : `<span class="${v > 0.2 ? 'up' : v < -0.2 ? 'down' : 'flat'}">${icon(v > 0.2 ? 'trend-up' : v < -0.2 ? 'trend-down' : 'trend-up')}${signed(v)}</span>`;
    const row = (k, v, sub) => `<div><span class="muted small">${k}</span><div class="arrow">${a(v)}</div><span class="muted small">${sub}</span></div>`;
    return `<section class="card span5"><header><h2>Trends</h2><p>Average temperatures</p></header><div class="trend">
      ${row('This week vs last', T.week_change, `${fT(T.week)} vs ${fT(T.last_week)}`)}
      ${row('30 days vs the 30 before', T.month_change, `${fT(T.month)} vs ${fT(T.last_month)}`)}
      ${row('vs a year ago', T.vs_year_ago, T.year_ago != null ? `a year ago: ${fT(T.year_ago)}` : 'needs a year of log')}
      ${row('Heading', T.per_week, 'per week, over the last month')}</div></section>`;
  }

  function forecast(d) {
    if (!d.forecast || !d.forecast.length) return '';
    const hrs = d.forecast.filter((h, i) => i % 2 === 0).slice(0, 16);
    return `<section class="card span12"><header><h2>Next day</h2><p>Forecast from the Met Office for this spot</p></header>
      <div class="fc">${hrs.map(h => `<div><span class="muted">${timeOf(Date.parse(h.time))}</span><b style="color:${tColor(h.temp)}">${h.temp == null ? '–' : Math.round(h.temp) + '°'}</b>
        <span class="muted">${icon('wind')}</span><br><span class="small">${h.wind == null ? '' : Math.round(h.wind)}${h.gust ? `–${Math.round(h.gust)}` : ''} mph</span></div>`).join('')}</div></section>`;
  }

  function table(d) {
    const rows = d.days.slice(-st.range).reverse();
    return `<details class="tbl"><summary>Show the numbers as a table</summary><div style="overflow-x:auto"><table class="data"><thead><tr><th>Day</th><th>Low</th><th>High</th><th>Avg</th><th>Humidity</th><th>Daylight</th><th>Sun</th><th>Rain</th><th>Noise</th></tr></thead><tbody>
      ${rows.map(x => `<tr><td>${day(x.day)}</td><td>${fT(x.low)}</td><td>${fT(x.high)}</td><td>${fT(x.avg)}</td><td>${x.hum == null ? '–' : Math.round(x.hum) + '%'}</td><td>${hm(x.light)}</td><td>${hm(x.sun)}</td><td>${hm(x.rain)}</td><td>${x.noise == null ? '–' : Math.round(x.noise) + ' dB'}</td></tr>`).join('')}
      </tbody></table></div></details>`;
  }

  // ---------- more charts ----------
  // Hour by hour, every day of the last month: one cell per hour, coloured by temperature.
  function hourHeat(host, d) {
    const pts = d.temperature.hourly || [];
    if (pts.length < 48) { host.innerHTML = '<p class="empty">Needs a couple of days of readings.</p>'; return; }
    const by = {};
    for (const [t, v] of pts) {
      const dt = new Date(t * 1000), k = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
      ((by[k] = by[k] || Array.from({length: 24}, () => []))[dt.getHours()]).push(v);
    }
    const days = Object.keys(by).sort();
    const W = width(host), L = 54, Tm = 4, B = 22, cw = (W - L - 6) / 24, ch = Math.max(9, Math.min(16, cw * .7)), H = Tm + days.length * ch + B;
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Temperature hour by hour for the last month">`;
    days.forEach((k, r) => {
      if (r % Math.max(1, Math.round(16 / ch)) === 0 || r === days.length - 1) s += `<text class="lbl" x="${L - 6}" y="${Tm + r * ch + ch / 2 + 3.5}" text-anchor="end">${day(k, {day: 'numeric', month: 'short'})}</text>`;
      by[k].forEach((vs, h) => {
        if (!vs.length) return;
        const v = vs.reduce((a, b) => a + b, 0) / vs.length;
        s += `<rect x="${(L + h * cw).toFixed(1)}" y="${(Tm + r * ch).toFixed(1)}" width="${(cw - 1).toFixed(1)}" height="${(ch - 1).toFixed(1)}" rx="2" fill="${tColor(v)}" data-tip="${esc(`<div class="t">${day(k)}, ${String(h).padStart(2, '0')}:00</div><b>${fT(v)}</b>`)}"/>`;
      });
    });
    for (let h = 0; h < 24; h += 3) s += `<text class="lbl" x="${(L + (h + .5) * cw).toFixed(1)}" y="${H - 6}" text-anchor="middle">${String(h).padStart(2, '0')}</text>`;
    host.innerHTML = s + '</svg>' + tLegend();
    wireTips(host);
  }
  function tLegend() {
    const stops = [-5, 0, 5, 10, 15, 20, 25, 30];
    return `<div class="legend tscale">${stops.map(t => `<span><i style="background:${tColor(t)}"></i>${t}°</span>`).join('')}</div>`;
  }

  // The typical day: average for each hour across the month, with the coldest and warmest it has been at that hour.
  function typicalDay(host, d) {
    const pts = d.temperature.hourly || [];
    if (pts.length < 48) { host.innerHTML = '<p class="empty">Needs a couple of days of readings.</p>'; return; }
    const hrs = Array.from({length: 24}, () => []);
    for (const [t, v] of pts) hrs[new Date(t * 1000).getHours()].push(v);
    const avg = hrs.map(a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null), lo = hrs.map(a => a.length ? Math.min(...a) : null), hi = hrs.map(a => a.length ? Math.max(...a) : null);
    const W = width(host), H = 220, L = 38, R = 10, Tm = 10, B = 24;
    const ny = nice(Math.min(...lo.filter(v => v != null)) - .5, Math.max(...hi.filter(v => v != null)) + .5, 5);
    const x = lin(0, 23, L, W - R), y = lin(ny.lo, ny.hi, H - B, Tm), id = 'td' + Math.random().toString(36).slice(2, 7);
    const band = hi.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join('') + lo.map((v, i) => `L${x(23 - i).toFixed(1)} ${y(lo[23 - i]).toFixed(1)}`).join('') + 'Z';
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="A typical day's temperature, hour by hour"><defs>${tGradient(id, y, ny.lo, ny.hi)}</defs>
      <g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}°</text>`).join('')}${[0, 3, 6, 9, 12, 15, 18, 21].map(h => `<text x="${x(h)}" y="${H - 6}" text-anchor="middle">${String(h).padStart(2, '0')}:00</text>`).join('')}</g>
      <path d="${band}" fill="url(#${id})" opacity=".28"/>
      <path d="${avg.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join('')}" fill="none" stroke="url(#${id})" stroke-width="3" stroke-linecap="round"/>`;
    const warm = avg.indexOf(Math.max(...avg)), cold = avg.indexOf(Math.min(...avg));
    for (const [i, t] of [[warm, 'Warmest'], [cold, 'Coldest']]) s += `<circle cx="${x(i)}" cy="${y(avg[i])}" r="5" fill="${css('--card-solid')}" stroke="${tColor(avg[i])}" stroke-width="2.5"/><text class="lbl" x="${x(i)}" y="${y(avg[i]) - 10}" text-anchor="middle">${t} ${String(i).padStart(2, '0')}:00</text>`;
    avg.forEach((v, i) => { s += `<rect x="${(x(i) - (W - L - R) / 48).toFixed(1)}" y="${Tm}" width="${((W - L - R) / 24).toFixed(1)}" height="${H - B - Tm}" fill="transparent" data-tip="${esc(`<div class="t">${String(i).padStart(2, '0')}:00</div>Average <b>${fT(v)}</b><br>Range ${fT(lo[i])} to ${fT(hi[i])}`)}"/>`; });
    host.innerHTML = s + '</svg><div class="legend"><span>Line: the average at each hour over the last month · shading: the coldest to the warmest it has been at that hour</span></div>';
    wireTips(host);
  }

  // How often each temperature comes up: daily averages in 1° buckets.
  function histogram(host, d) {
    const days = inRange(d).filter(x => x.avg != null);
    if (days.length < 5) { host.innerHTML = '<p class="empty">Needs a few more days.</p>'; return; }
    const b = {};
    for (const x of days) { const k = Math.floor(x.avg); b[k] = (b[k] || 0) + 1; }
    const ks = Object.keys(b).map(Number), lo = Math.min(...ks), hi = Math.max(...ks), n = hi - lo + 1;
    const W = width(host), H = 200, L = 30, R = 8, Tm = 14, B = 24, bw = (W - L - R) / n, top = Math.max(...Object.values(b));
    const y = lin(0, top, H - B, Tm);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="How many days had each average temperature">`;
    for (let k = lo; k <= hi; k++) {
      const c = b[k] || 0, x0 = L + (k - lo) * bw + 1;
      if (c) s += `<rect x="${x0.toFixed(1)}" y="${y(c).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${(H - B - y(c)).toFixed(1)}" rx="4" fill="${tColor(k + .5)}" data-tip="${esc(`<div class="t">${k}° to ${k + 1}°</div><b>${c} day${c === 1 ? '' : 's'}</b>`)}"/>`;
      if (c && bw > 16) s += `<text class="lbl" x="${(x0 + bw / 2 - 1).toFixed(1)}" y="${(y(c) - 4).toFixed(1)}" text-anchor="middle">${c}</text>`;
      if ((k - lo) % Math.max(1, Math.ceil(n / 12)) === 0) s += `<text class="lbl" x="${(x0 + bw / 2 - 1).toFixed(1)}" y="${H - 6}" text-anchor="middle">${k}°</text>`;
    }
    host.innerHTML = s + `<line x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}" stroke="${css('--grid')}"/></svg><div class="legend"><span>Days by their average temperature, in 1° steps</span></div>`;
    wireTips(host);
  }

  // Each day as a dot: average temperature across, humidity up.
  function scatter(host, d) {
    const days = inRange(d).filter(x => x.avg != null && x.hum != null);
    if (days.length < 5) { host.innerHTML = '<p class="empty">Needs a few more days.</p>'; return; }
    const W = width(host), H = 220, L = 38, R = 10, Tm = 10, B = 28;
    const nx = nice(Math.min(...days.map(x => x.avg)) - .5, Math.max(...days.map(x => x.avg)) + .5, 6);
    const ny = nice(Math.max(0, Math.min(...days.map(x => x.hum)) - 3), Math.min(100, Math.max(...days.map(x => x.hum)) + 3), 4);
    const x = lin(nx.lo, nx.hi, L, W - R), y = lin(ny.lo, ny.hi, H - B, Tm);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Each day's average temperature against its humidity">
      <g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}%</text>`).join('')}${nx.ticks.map(t => `<text x="${x(t)}" y="${H - 8}" text-anchor="middle">${t}°</text>`).join('')}</g>`;
    for (const q of days) s += `<circle cx="${x(q.avg).toFixed(1)}" cy="${y(q.hum).toFixed(1)}" r="5" fill="${tColor(q.avg)}" stroke="${css('--card-solid')}" stroke-width="2" data-tip="${esc(`<div class="t">${day(q.day)}</div>Average <b>${fT(q.avg)}</b><br>Humidity <b>${Math.round(q.hum)}%</b>`)}"/>`;
    host.innerHTML = s + '</svg><div class="legend"><span>Across: average temperature · up: average humidity · one dot a day</span></div>';
    wireTips(host);
  }

  // Month totals as small multiples: sunshine, rain, daylight and frosty nights, each on its own scale.
  function monthTotals(host, d) {
    const m = {};
    for (const x of d.days) {
      const k = x.day.slice(0, 7), r = m[k] = m[k] || {sun: 0, rain: 0, light: 0, frost: 0, n: 0};
      r.sun += x.sun || 0; r.rain += (x.rain || 0) + (x.snow || 0); r.light += x.light || 0; r.n += x.light != null ? 1 : 0;
      if (x.low != null && x.low < 0) r.frost++;
    }
    const ks = Object.keys(m).sort().slice(-12);
    if (!ks.length) { host.innerHTML = '<p class="empty">The first month is still being logged.</p>'; return; }
    const parts = [['Sunshine', 'sun', '--sun', v => hm(v), v => v / 60], ['Rain and snow', 'rain', '--rain', v => hm(v), v => v / 60],
                   ['Daylight a day', 'light', '--light', (v, r) => hm(v / Math.max(1, r.n)), (v, r) => v / Math.max(1, r.n) / 60], ['Frosty nights', 'frost', '--snow', v => String(v), v => v]];
    host.innerHTML = `<div class="multi">${parts.map(() => '<div></div>').join('')}</div>`;
    const cells = host.querySelectorAll('.multi > div');
    parts.forEach(([name, k, col, show, val], i) => {
      const box = cells[i], W = width(box), H = 130, Tm = 18, B = 20, bw = W / ks.length;
      const vals = ks.map(q => val(m[q][k], m[q])), top = Math.max(1, ...vals), y = lin(0, top, H - B, Tm);
      let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${name} each month"><text x="0" y="12" font-size="12.5" font-weight="600" fill="${css('--text')}">${name}</text>`;
      ks.forEach((q, j) => {
        const v = vals[j], x0 = j * bw + 1.5;
        s += `<rect x="${x0.toFixed(1)}" y="${y(v).toFixed(1)}" width="${Math.max(1, bw - 3).toFixed(1)}" height="${Math.max(0, H - B - y(v)).toFixed(1)}" rx="3" fill="${css(col)}" data-tip="${esc(`<div class="t">${new Date(q + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'long', year: 'numeric'})}</div><b>${show(m[q][k], m[q])}</b>`)}"/>`;
        if (j % Math.max(1, Math.ceil(ks.length / 6)) === 0) s += `<text class="lbl" x="${(x0 + bw / 2).toFixed(1)}" y="${H - 5}" text-anchor="middle">${new Date(q + '-15T12:00:00').toLocaleDateString('en-GB', {month: 'short'})}</text>`;
      });
      box.innerHTML = s + '</svg>';
    });
    wireTips(host);
  }

  // The noise clock: the usual loudness at each hour, as bars round a 24-hour dial.
  function noiseClock(host, d) {
    const hrs = d.noise && d.noise.stats && d.noise.stats.hours;
    if (!hrs || hrs.filter(v => v != null).length < 6) { host.innerHTML = '<p class="empty">Needs a day of listening.</p>'; return; }
    const S = 280, c = S / 2, r0 = 46, r1 = 118, vals = hrs.filter(v => v != null), lo = Math.min(...vals) - 3, hi = Math.max(...vals);
    let s = `<svg viewBox="0 0 ${S} ${S}" role="img" aria-label="Usual noise at each hour of the day">`;
    for (const rr of [r0, (r0 + r1) / 2, r1]) s += `<circle cx="${c}" cy="${c}" r="${rr}" fill="none" stroke="${css('--grid')}"/>`;
    hrs.forEach((v, h) => {
      if (v == null) return;
      const a0 = (h / 24) * 2 * Math.PI - Math.PI / 2 + .03, a1 = ((h + 1) / 24) * 2 * Math.PI - Math.PI / 2 - .03, r = r0 + (r1 - r0) * (v - lo) / ((hi - lo) || 1);
      const p = (a, rad) => `${(c + rad * Math.cos(a)).toFixed(1)} ${(c + rad * Math.sin(a)).toFixed(1)}`;
      s += `<path d="M${p(a0, r0)} L${p(a0, r)} A${r} ${r} 0 0 1 ${p(a1, r)} L${p(a1, r0)} A${r0} ${r0} 0 0 0 ${p(a0, r0)}Z" fill="${css('--noise')}" opacity="${(.35 + .65 * (v - lo) / ((hi - lo) || 1)).toFixed(2)}" data-tip="${esc(`<div class="t">${String(h).padStart(2, '0')}:00–${String((h + 1) % 24).padStart(2, '0')}:00</div><b>${Math.round(v)} dB</b> usually`)}"/>`;
    });
    for (let h = 0; h < 24; h += 6) { const a = h / 24 * 2 * Math.PI - Math.PI / 2; s += `<text class="lbl" x="${(c + 132 * Math.cos(a)).toFixed(1)}" y="${(c + 132 * Math.sin(a) + 4).toFixed(1)}" text-anchor="middle">${String(h).padStart(2, '0')}</text>`; }
    const st2 = d.noise.stats;
    s += `<text x="${c}" y="${c - 4}" text-anchor="middle" font-size="18" font-weight="600" fill="${css('--text')}">${st2.avg == null ? '–' : Math.round(st2.avg) + ' dB'}</text><text x="${c}" y="${c + 14}" text-anchor="middle" font-size="11" fill="${css('--text2')}">on average</text></svg>`;
    host.innerHTML = s;
    wireTips(host);
  }

  // Noise by day of the week.
  function noiseWeek(host, d) {
    const w = Array.from({length: 7}, () => []);
    for (const x of d.days) if (x.noise_day != null) w[(new Date(x.day + 'T12:00:00').getDay() + 6) % 7].push(x.noise_day);
    const avg = w.map(a => a.length ? a.reduce((p, q) => p + q, 0) / a.length : null);
    if (avg.filter(v => v != null).length < 3) { host.innerHTML = '<p class="empty">Needs a week of listening.</p>'; return; }
    const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], W = width(host), H = 200, Tm = 16, B = 22, bw = W / 7;
    const vals = avg.filter(v => v != null), lo = Math.min(...vals) - 4, hi = Math.max(...vals) + 1, y = lin(lo, hi, H - B, Tm);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Daytime noise by day of the week">`;
    avg.forEach((v, i) => {
      if (v == null) return;
      s += `<rect x="${(i * bw + 6).toFixed(1)}" y="${y(v).toFixed(1)}" width="${(bw - 12).toFixed(1)}" height="${(H - B - y(v)).toFixed(1)}" rx="6" fill="${css('--noise')}" data-tip="${esc(`<div class="t">${names[i]}s</div><b>${Math.round(v)} dB</b> in the daytime, on average (${w[i].length} days)`)}"/>
        <text class="lbl" x="${(i * bw + bw / 2).toFixed(1)}" y="${(y(v) - 4).toFixed(1)}" text-anchor="middle">${Math.round(v)}</text><text class="lbl" x="${(i * bw + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle">${names[i]}</text>`;
    });
    host.innerHTML = s + '</svg>';
    wireTips(host);
  }

  // Forecast: temperature, then wind and gusts on their own chart.
  function forecastCharts(host, d) {
    const f = (d.forecast || []).filter(h => h.temp != null);
    if (f.length < 3) { host.innerHTML = ''; return; }
    host.innerHTML = '<div class="fc-t"></div><div class="fc-w"></div>';
    lineChart($('.fc-t', host), f.map(h => [Date.parse(h.time), h.temp]), {unit: '°C', temp: true, zero: true, height: 170, aria: 'Forecast temperature', label: (ms) => new Date(ms).toLocaleString('en-GB', {weekday: 'short', hour: '2-digit', minute: '2-digit'})});
    const box = $('.fc-w', host), W = width(box), H = 130, L = 38, R = 10, Tm = 8, B = 22, bw = (W - L - R) / f.length;
    const top = Math.max(10, ...f.map(h => h.gust || h.wind || 0)), ny = nice(0, top, 3), y = lin(0, ny.hi, H - B, Tm);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Forecast wind and gusts"><g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}</text>`).join('')}</g>`;
    f.forEach((h, i) => {
      const x0 = L + i * bw + 1, tip = esc(`<div class="t">${new Date(Date.parse(h.time)).toLocaleString('en-GB', {weekday: 'short', hour: '2-digit', minute: '2-digit'})}</div>Wind <b>${Math.round(h.wind || 0)} mph</b>${h.gust ? `<br>Gusts <b>${Math.round(h.gust)} mph</b>` : ''}`);
      if (h.gust) s += `<rect x="${x0.toFixed(1)}" y="${y(h.gust).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${(H - B - y(h.gust)).toFixed(1)}" rx="3" fill="${css('--accent')}" opacity=".3" data-tip="${tip}"/>`;
      s += `<rect x="${x0.toFixed(1)}" y="${y(h.wind || 0).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${(H - B - y(h.wind || 0)).toFixed(1)}" rx="3" fill="${css('--accent')}" data-tip="${tip}"/>`;
      if (i % Math.max(1, Math.ceil(f.length / 8)) === 0) s += `<text class="lbl" x="${(x0 + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle">${timeOf(Date.parse(h.time))}</text>`;
    });
    box.innerHTML = s + `</svg><div class="legend"><span><i style="background:${css('--accent')}"></i>Wind, mph</span><span><i style="background:${css('--accent')};opacity:.3"></i>Gusts</span></div>`;
    wireTips(host);
  }

  // An extra reading's history: low to high each day.
  function extraDays(host, x) {
    const days = (x.days || []).slice(-st.range);
    if (days.length < 2) { lineChart(host, (x.h48 || []).map(p => [p[0] * 1000, p[1]]), {unit: x.unit, color: css('--extra'), height: 180, aria: x.name}); return; }
    const W = width(host), H = 200, L = 38, R = 8, Tm = 10, B = 24;
    const ny = nice(Math.min(...days.map(q => q.low)) - .5, Math.max(...days.map(q => q.high)) + .5, 4), y = lin(ny.lo, ny.hi, H - B, Tm);
    const {bw, ticks} = dayAxis(days, L, W, R), wid = Math.max(1, bw - (bw > 6 ? 2 : 0));
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(x.name)} each day"><g class="grid">${ny.ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>`).join('')}</g>
      <g class="axis">${ny.ticks.map(t => `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${t}</text>`).join('')}<g transform="translate(0 ${H - 6})">${ticks}</g></g>`;
    days.forEach((q, i) => {
      s += `<rect x="${(L + i * bw + 1).toFixed(1)}" y="${y(q.high).toFixed(1)}" width="${wid.toFixed(1)}" height="${Math.max(2, y(q.low) - y(q.high)).toFixed(1)}" rx="${Math.min(4, wid / 2).toFixed(1)}" fill="${css('--extra')}" data-tip="${esc(`<div class="t">${day(q.day)}</div>High <b>${fmt1(q.high)}${esc(x.unit)}</b><br>Low <b>${fmt1(q.low)}${esc(x.unit)}</b><br>Average ${fmt1(q.avg)}${esc(x.unit)}`)}"/>`;
    });
    host.innerHTML = s + '</svg>';
    wireTips(host);
  }

  // ---------- the beer garden forecast ----------
  function pint(score) {
    const f = Math.max(0, Math.min(1, (score || 0) / 10));
    const top = 18, bot = 168, y = bot - (bot - top - 14) * f;
    const glass = 'M30 14 L130 14 L118 168 Q117 176 108 176 L52 176 Q43 176 42 168 Z';
    let bubbles = '';
    for (let i = 0; i < 14; i++) bubbles += `<circle class="bub" cx="${48 + (i * 37) % 64}" cy="${170 - (i * 13) % 40}" r="${1.2 + (i % 3) * .6}" fill="#fff6d6" opacity=".7" style="animation-delay:${(i * .37).toFixed(2)}s;animation-duration:${(2.2 + (i % 4) * .5).toFixed(1)}s"/>`;
    return `<svg class="pint" viewBox="0 0 160 186" role="img" aria-label="Beer garden score ${score} out of 10">
      <defs><clipPath id="pc"><path d="${glass}"/></clipPath>
        <linearGradient id="beer" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#ffcf4a"/><stop offset="1" stop-color="#c97a0a"/></linearGradient></defs>
      <g clip-path="url(#pc)">
        <rect x="0" y="0" width="160" height="186" fill="rgba(255,255,255,.06)"/>
        ${f > 0 ? `<rect x="0" y="${y.toFixed(1)}" width="160" height="${(186 - y).toFixed(1)}" fill="url(#beer)"/>
        <path class="foam" d="M20 ${(y + 2).toFixed(1)} q10 -14 22 -4 q10 -12 22 -2 q12 -12 24 -2 q10 -12 22 -2 q12 -10 30 0 V${(y + 10).toFixed(1)} H20Z" fill="#fffaf0"/>
        <g clip-path="url(#pc)">${bubbles}</g>` : ''}
      </g>
      <path d="${glass}" fill="none" stroke="rgba(255,255,255,.55)" stroke-width="3"/>
      <path d="M40 30 L50 160" stroke="rgba(255,255,255,.25)" stroke-width="5" stroke-linecap="round"/>
    </svg>`;
  }
  const chip = (e, t) => `<span class="chip"><span aria-hidden="true">${e}</span>${esc(t)}</span>`;
  const DRINK_E = (t) => /pimm|spritz|gin|rosé|wine/i.test(t) ? '🍹' : /hot|mulled|toddy|chocolate/i.test(t) ? '☕' : /water/i.test(t) ? '💧' : /whisky|nightcap/i.test(t) ? '🥃' : /cider/i.test(t) ? '🍏' : '🍺';
  const FOOD_E = (t) => /barbecue|burger|sausage|hot dog/i.test(t) ? '🍔' : /pizza/i.test(t) ? '🍕' : /ice cream/i.test(t) ? '🍦' : /straw/i.test(t) ? '🍓' : /salad/i.test(t) ? '🥗' : /fish/i.test(t) ? '🐟' : /curry|chilli|stew|soup/i.test(t) ? '🍲' : /marshmallow|fire/i.test(t) ? '🔥' : /pie/i.test(t) ? '🥧' : /nacho|crisps/i.test(t) ? '🥨' : '🧀';
  const WEAR_E = (t) => /shorts|t-shirt/i.test(t) ? '👕' : /sandal/i.test(t) ? '🩴' : /sun cream/i.test(t) ? '🧴' : /sunglasses/i.test(t) ? '🕶️' : /waterproof|wellies/i.test(t) ? '☔' : /hat|glove|scarf/i.test(t) ? '🧣' : /windproof/i.test(t) ? '🌬️' : '🧥';

  function fridgeGauge(b) {
    const W = 300, H = 74, L = 8, R = 8, lo = -2, hi = 20, x = lin(lo, hi, L, W - R);
    const cols = ['#7fb7ff', '#4dabf7', '#63e6be', '#ffd43b', '#ff922b', '#e8590c', '#e03131'];
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(b.name)}: ${b.temp}°C, good for ${esc(b.style)}">`;
    b.scale.forEach(([a, z, n], i) => {
      s += `<rect x="${x(a).toFixed(1)}" y="26" width="${(x(z) - x(a) - 2).toFixed(1)}" height="16" rx="5" fill="${cols[i]}" opacity="${b.style === n ? 1 : .45}" data-tip="${esc(`<b>${n}</b><br>${a < 0 ? 'below ' + z : z >= 20 ? 'above ' + a : a + '–' + z}°C`)}"/>`;
    });
    for (const t of [0, 4, 8, 12, 16]) s += `<text class="lbl" x="${x(t)}" y="58" text-anchor="middle">${t}°</text>`;
    const px = x(Math.max(lo, Math.min(hi, b.temp)));
    s += `<path d="M${px - 7} 8 h14 l-7 12z" fill="${css('--text')}"/></svg>`;
    return s;
  }

  function pubCard(d) {
    const P = d.pub;
    if (!P || !P.score) return '';
    const b = P.beer;
    const hours = (P.hours || []).filter(h => h.score != null).slice(0, 13);
    const best = hours.length ? hours.reduce((a, h) => h.score > a.score ? h : a, hours[0]) : null;
    return `<section class="card span12 pub"><header><h2>🍻 Beer garden forecast</h2><p>Worked out from the garden right now</p></header>
      <div class="pub-grid">
        <div class="pub-score">${pint(P.score.value)}
          <div><div class="pub-num">${P.score.value}<small>/10</small></div><div class="pub-word">${esc(P.score.word)}</div>
          <div class="why">${(P.why || []).map(w => `<span class="w ${w.sign === '+' ? 'pos' : w.sign === '−' ? 'neg' : ''}">${esc(w.sign)} ${esc(w.text)}</span>`).join('')}</div></div></div>
        <div class="pub-advice">
          <div class="where"><span class="big" aria-hidden="true">📍</span><div><b>${esc(P.where.place)}</b><span class="muted">${esc(P.where.why)}</span></div></div>
          <h3>Drink</h3><div class="chips">${P.drinks.map(t => chip(DRINK_E(t), t)).join('')}</div>
          <h3>Eat</h3><div class="chips">${P.food.map(t => chip(FOOD_E(t), t)).join('')}</div>
          <h3>Wear</h3><div class="chips">${P.wear.map(t => chip(WEAR_E(t), t)).join('')}</div>
        </div>
        ${b ? `<div class="pub-fridge"><h3>🧊 ${esc(b.name)}: ${fmt1(b.temp)}°C</h3>${fridgeGauge(b)}
          <div class="style"><b>Perfect for: ${esc(b.style)}</b><span class="muted">${esc(b.text)}</span></div>
          ${P.tip ? `<div class="tipline">💡 ${esc(P.tip)}</div>` : ''}
          ${P.garage != null ? `<div class="muted small">Garage: ${fmt1(P.garage)}°C</div>` : ''}</div>` : ''}
      </div>
      ${hours.length ? `<h3 class="hrs-h">Best garden hours${best ? `: ${esc(best.day)} ${esc(best.hour)}` : ''}</h3><div class="hrs">${hours.map(h => `<div data-tip="${esc(`<div class="t">${h.day} ${h.hour}</div><b>${h.score}/10</b> · ${fT(h.temp)}`)}"><i style="height:${Math.max(6, h.score * 10)}%;background:${h.score >= 7 ? '#ffc53d' : h.score >= 5 ? '#d9a23a' : '#8a6a3a'}"></i><span>${h.hour.slice(0, 2)}</span></div>`).join('')}</div>` : ''}
    </section>`;
  }

  // ---------- page ----------
  function render() {
    const d = st.data; if (!d) return;
    document.title = d.site.title;
    $('#title').textContent = d.site.title;
    $('#place').textContent = d.site.place || '';
    $('#about').textContent = d.site.about || '';
    const T = d.temperature, has = d.has || {};
    const extraCharts = (d.extras || []).filter(x => x.h48 && x.h48.length > 2);
    const oldSky = $('#sky-video'), skyWas = oldSky ? {src: oldSky.getAttribute('src'), t: oldSky.currentTime, playing: !oldSky.paused} : null;
    app.innerHTML = `${warnings(d)}${hero(d)}<section class="card span12 core" id="core"></section>${tiles(d)}${reviewCard(d)}${skyLapse(d)}${pubCard(d)}${notes(d)}
      ${has.temperature ? `<section class="card span8"><header><h2>Last 48 hours</h2><p>Temperature${T.sensor ? ' · ' + esc(T.sensor) : ''}, every half hour</p></header><div class="chart" id="c-48"></div></section>` : ''}
      <section class="card span4"><header><h2>Today, round the clock</h2><p>Hover for times</p></header><div class="chart" id="c-ring"></div></section>
      ${T.h48 && T.h48.some(p => p[2] != null) ? `<section class="card span12"><header><h2>Humidity</h2><p>Last 48 hours</p></header><div class="chart" id="c-hum"></div></section>` : ''}
      ${extraCharts.map((x, i) => `<section class="card span${extraCharts.length === 1 ? 12 : 6}"><header><h2>${esc(x.name)}</h2><p>Last 48 hours${x.now != null ? ` · now ${fmt1(x.now)}${esc(x.unit)}` : ''}</p></header><div class="chart" id="c-ex${i}"></div></section>`).join('')}
      ${forecast(d)}
      ${has.forecast ? `<section class="card span12"><header><h2>Forecast charts</h2><p>Temperature, then wind and gusts</p></header><div class="chart" id="c-fc"></div></section>` : ''}
      ${T.hourly && T.hourly.length > 48 ? `<section class="card span7"><header><h2>Hour by hour</h2><p>Every hour of the last month, coloured by temperature</p></header><div class="chart" id="c-hh"></div></section>
      <section class="card span5"><header><h2>A typical day</h2><p>Last month, hour by hour</p></header><div class="chart" id="c-typ"></div></section>` : ''}
      <div class="rangebar"><h2>History</h2><div class="seg" id="range">${[[7, 'Week'], [30, 'Month'], [90, '3 months'], [365, 'Year']].map(([v, l]) => `<button data-v="${v}" class="${v === st.range ? 'on' : ''}">${l}</button>`).join('')}</div></div>
      ${has.temperature ? `<section class="card span12"><header><h2>Temperature, day by day</h2><p>Low to high</p></header><div class="chart" id="c-range"></div>${table(d)}</section>` : ''}
      ${has.daylight ? `<section class="card span6"><header><h2>Daylight</h2><p>Sunrise to sunset, and what the camera saw</p></header><div class="chart" id="c-day"></div></section>
      <section class="card span6"><header><h2>Sunshine, rain and snow</h2><p>Hours seen by the camera each day</p></header><div class="chart" id="c-sky"></div></section>` : ''}
      ${has.temperature ? `<section class="card span6"><header><h2>How warm, how often</h2><p>Days by average temperature</p></header><div class="chart" id="c-hist"></div></section>
      <section class="card span6"><header><h2>Warm and damp</h2><p>Temperature against humidity</p></header><div class="chart" id="c-sc"></div></section>` : ''}
      ${(d.extras || []).map((x, i) => `<section class="card span12"><header><h2>${esc(x.name)}, day by day</h2><p>Low to high</p></header><div class="chart" id="c-exd${i}"></div></section>`).join('')}
      ${records(d)}${trends(d)}
      ${has.daylight ? `<section class="card span12"><header><h2>Month totals</h2><p>Last 12 months</p></header><div class="chart" id="c-mt"></div></section>` : ''}
      <section class="card span12"><header><h2>The year at a glance</h2><div class="seg" id="heat">${Object.entries(HEAT).filter(([k]) => k !== 'noise' || has.noise).map(([k, v]) => `<button data-v="${k}" class="${k === st.heat ? 'on' : ''}">${v[0]}</button>`).join('')}</div></header><div class="chart" id="c-cal"></div></section>
      ${has.temperature ? `<section class="card span12"><header><h2>Month by month</h2><p>Last two years</p></header><div class="chart" id="c-mon"></div></section>` : ''}
      ${has.noise ? `<section class="card span8"><header><h2>Garden noise</h2><p>Today in 5-minute steps, then day by day</p></header><div class="chart" id="c-noise"></div></section>
      <section class="card span4"><header><h2>The noise clock</h2><p>Usual loudness at each hour</p></header><div class="chart" id="c-nclock"></div></section>
      <section class="card span12"><header><h2>Noise through the week</h2><p>Daytime average by day of the week</p></header><div class="chart" id="c-nweek"></div></section>` : ''}`;
    if ($('#c-48')) lineChart($('#c-48'), T.h48.map(p => [p[0] * 1000, p[1]]), {unit: '°C', temp: true, zero: true, aria: 'Temperature over the last 48 hours',
      extra: (p) => { const r = T.h48.find(q => q[0] * 1000 === p[0]); return r && r[2] != null ? `<br>Humidity ${Math.round(r[2])}%` : ''; }});
    if ($('#c-hum')) lineChart($('#c-hum'), T.h48.map(p => [p[0] * 1000, p[2]]), {unit: '%', color: css('--hum'), height: 150, aria: 'Humidity over the last 48 hours'});
    extraCharts.forEach((x, i) => lineChart($('#c-ex' + i), x.h48.map(p => [p[0] * 1000, p[1]]), {unit: x.unit, color: css('--extra'), height: 180, aria: x.name + ' over the last 48 hours'}));
    dayRing($('#c-ring'), d);
    if ($('#c-range')) rangeChart($('#c-range'), d);
    if ($('#c-day')) daylightChart($('#c-day'), d);
    if ($('#c-sky')) skyChart($('#c-sky'), d);
    calendar($('#c-cal'), d);
    if ($('#c-mon')) monthsChart($('#c-mon'), d);
    if ($('#c-noise')) noiseChart($('#c-noise'), d);
    if ($('#c-nclock')) noiseClock($('#c-nclock'), d);
    if ($('#c-nweek')) noiseWeek($('#c-nweek'), d);
    if ($('#c-fc')) forecastCharts($('#c-fc'), d);
    if ($('#c-hh')) hourHeat($('#c-hh'), d);
    if ($('#c-typ')) typicalDay($('#c-typ'), d);
    if ($('#c-hist')) histogram($('#c-hist'), d);
    if ($('#c-sc')) scatter($('#c-sc'), d);
    if ($('#c-mt')) monthTotals($('#c-mt'), d);
    (d.extras || []).forEach((x, i) => { const el2 = $('#c-exd' + i); if (el2) extraDays(el2, x); });
    $('#range').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; st.range = +b.dataset.v; render(); });
    $('#heat').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; st.heat = b.dataset.v; render(); });
    const sv = $('#sky-video');
    if (sv && skyWas && skyWas.src === sv.getAttribute('src')) { sv.currentTime = skyWas.t; if (skyWas.playing) sv.play().catch(() => {}); }
    if ($('#sky-days')) $('#sky-days').addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return; st.sky = b.dataset.v; render();
      const v = $('#sky-video'); if (v) v.play().catch(() => {});
    });
    if (window.asdMore) { try { window.asdMore.apply(d, app); } catch (e) { console.error(e); } }
    wireTips(app);
    if (window.asdFx) window.asdFx.after(d);
  }

  let lastOk = 0;
  async function load() {
    try {
      const r = await fetch('/api/weather.json', {cache: 'no-store'});
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'The weather station is not answering.');
      st.data = await r.json();
      lastOk = Date.now();
      const y = scrollY; render(); scrollTo(0, y);
    } catch (e) {
      console.error(e);
      if (!st.data) app.innerHTML = `<section class="card span12"><p class="empty">${esc(e.message || 'The weather station is not answering just now.')}</p></section>`;
    }
    tick();
  }
  function tick() {
    const u = $('#updated'), dot = $('.dot');
    if (!st.data) return;
    const age = Math.round((Date.now() - lastOk) / 60000);
    u.textContent = age < 1 ? `Live · updated ${timeOf(lastOk)}` : `Updated ${age} min ago`;
    dot.classList.toggle('stale', age >= 3);
  }
  load();
  setInterval(load, 60000);
  setInterval(tick, 15000);
  let rt = null;
  addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(render, 200); });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', render);
})();

// ---------- moving graphics: live weather particles, the ticker, reveals and draw-ins ----------
(function () {
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const cv = document.getElementById('fx');
  const ctx = cv && cv.getContext('2d');
  let W = 0, H = 0, dpr = 1, mode = 'clear', parts = [], shoot = null, last = 0, raf = 0;
  const ptr = {x: -999, y: -999, on: false}, bursts = [];
  addEventListener('pointermove', (e) => { ptr.x = e.clientX; ptr.y = e.clientY; ptr.on = true; }, {passive: true});
  document.addEventListener('pointerleave', () => { ptr.on = false; });
  addEventListener('pointerdown', (e) => {
    if (still || e.target.closest('button, a, input, select, summary')) return;
    const hue = mode === 'sun' ? [45, 30] : mode === 'rain' ? [205, 190] : mode === 'snow' ? [210, 230] : [170, 270];
    for (let i = 0; i < 34; i++) {
      const a = Math.random() * 6.283, v = 2 + Math.random() * 5;
      bursts.push({x: e.clientX, y: e.clientY, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1, h: hue[0] + Math.random() * (hue[1] - hue[0])});
    }
  }, {passive: true});
  // How far a particle is pushed away from the pointer.
  function push(p) {
    if (!ptr.on) return [0, 0];
    const dx = p.x - ptr.x, dy = p.y - ptr.y, d = Math.hypot(dx, dy);
    if (d > 140 || d < 1) return [0, 0];
    const f = (1 - d / 140) * (1 - d / 140) * 46;
    return [dx / d * f, dy / d * f];
  }

  function size() {
    if (!cv) return;
    dpr = Math.min(2, devicePixelRatio || 1);
    W = innerWidth; H = innerHeight;
    cv.width = W * dpr; cv.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    seed();
  }
  const rnd = (a, b) => a + Math.random() * (b - a);
  function seed() {
    const area = W * H / 1e6;
    parts = [];
    const n = mode === 'rain' ? 220 : mode === 'snow' ? 160 : mode === 'night' ? 180 : mode === 'sun' ? 70 : 50;
    for (let i = 0; i < Math.round(n * Math.max(.5, area)); i++) parts.push(make(true));
  }
  function make(anywhere) {
    const p = {x: rnd(0, W), y: anywhere ? rnd(0, H) : -20};
    if (mode === 'rain') Object.assign(p, {vx: -1.6, vy: rnd(11, 18), l: rnd(10, 22), a: rnd(.15, .45)});
    else if (mode === 'snow') Object.assign(p, {vx: rnd(-.4, .4), vy: rnd(.5, 1.6), r: rnd(1, 3.4), a: rnd(.4, .95), ph: rnd(0, 6.3)});
    else if (mode === 'night') Object.assign(p, {y: rnd(0, H), vx: 0, vy: 0, r: rnd(.3, 1.5), a: rnd(.2, 1), ph: rnd(0, 6.3), sp: rnd(.5, 2)});
    else if (mode === 'sun') Object.assign(p, {y: anywhere ? rnd(0, H) : H + 10, vx: rnd(-.15, .15), vy: rnd(-.5, -.15), r: rnd(1, 3), a: rnd(.15, .5), ph: rnd(0, 6.3)});
    else Object.assign(p, {y: anywhere ? rnd(0, H) : H + 10, vx: rnd(-.1, .1), vy: rnd(-.3, -.08), r: rnd(.8, 2), a: rnd(.08, .25), ph: rnd(0, 6.3)});
    return p;
  }
  function frame(t) {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(50, t - (last || t)) / 16.7; last = t;
    ctx.clearRect(0, 0, W, H);
    const light = matchMedia('(prefers-color-scheme: light)').matches;
    for (const p of parts) {
      const [ox, oy] = push(p);
      if (mode !== 'night') { p.x += ox * .08 * dt; p.y += oy * .08 * dt; }
      if (mode === 'rain') {
        p.x += p.vx * dt; p.y += p.vy * dt;
        ctx.strokeStyle = light ? `rgba(37,125,224,${p.a})` : `rgba(170,205,255,${p.a})`; ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x + p.vx * 1.4, p.y - p.l); ctx.stroke();
        if (p.y > H + 20) Object.assign(p, make(false), {x: rnd(0, W + 60)});
      } else if (mode === 'night') {
        const a = p.a * (.55 + .45 * Math.sin(t / 1000 * p.sp + p.ph));
        ctx.fillStyle = `rgba(255,255,255,${a})`; ctx.beginPath(); ctx.arc(p.x + ox, p.y + oy, p.r * (1 + Math.hypot(ox, oy) / 30), 0, 6.3); ctx.fill();
      } else {
        p.ph += .01 * dt; p.x += (p.vx + Math.sin(p.ph) * (mode === 'snow' ? .6 : .2)) * dt; p.y += p.vy * dt;
        const c = mode === 'snow' ? (light ? '120,150,200' : '255,255,255') : mode === 'sun' ? '255,210,90' : (light ? '90,120,200' : '180,200,255');
        ctx.fillStyle = `rgba(${c},${p.a})`; ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, 6.3); ctx.fill();
        if (p.y > H + 20 || p.y < -20 || p.x < -30 || p.x > W + 30) Object.assign(p, make(false));
      }
    }
    // Taps burst into sparks; the pointer leaves a soft glow.
    for (let i = bursts.length - 1; i >= 0; i--) {
      const b = bursts[i];
      b.x += b.vx * dt; b.y += b.vy * dt; b.vx *= .94; b.vy = b.vy * .94 + .06 * dt; b.life -= .022 * dt;
      if (b.life <= 0) { bursts.splice(i, 1); continue; }
      ctx.fillStyle = `hsla(${b.h},95%,70%,${b.life})`; ctx.beginPath(); ctx.arc(b.x, b.y, 2.2 * b.life + .6, 0, 6.3); ctx.fill();
    }
    if (ptr.on && matchMedia('(pointer: fine)').matches) {
      const g = ctx.createRadialGradient(ptr.x, ptr.y, 0, ptr.x, ptr.y, 160);
      g.addColorStop(0, light ? 'rgba(96,165,250,.10)' : 'rgba(120,180,255,.10)'); g.addColorStop(1, 'rgba(120,180,255,0)');
      ctx.fillStyle = g; ctx.fillRect(ptr.x - 160, ptr.y - 160, 320, 320);
    }
    if (mode === 'night') {   // now and then a shooting star
      if (!shoot && Math.random() < .003) shoot = {x: rnd(W * .2, W), y: rnd(0, H * .4), l: 0};
      if (shoot) {
        shoot.l += 14 * dt;
        const g = ctx.createLinearGradient(shoot.x, shoot.y, shoot.x - shoot.l, shoot.y + shoot.l * .45);
        g.addColorStop(0, 'rgba(255,255,255,.9)'); g.addColorStop(1, 'rgba(255,255,255,0)');
        ctx.strokeStyle = g; ctx.lineWidth = 1.6; ctx.beginPath(); ctx.moveTo(shoot.x, shoot.y); ctx.lineTo(shoot.x - shoot.l, shoot.y + shoot.l * .45); ctx.stroke();
        shoot.x -= 10 * dt; shoot.y += 4.5 * dt;
        if (shoot.l > 260) shoot = null;
      }
    }
  }
  function setMode(m) {
    if (!cv || m === mode && parts.length) return;
    mode = m; document.body.dataset.sky = m; seed();
    if (still) { cancelAnimationFrame(raf); frame(0); cancelAnimationFrame(raf); }
  }
  if (cv) {
    size(); addEventListener('resize', size);
    if (!still) raf = requestAnimationFrame(frame);
    document.addEventListener('visibilitychange', () => {
      cancelAnimationFrame(raf);
      if (!document.hidden && !still) { last = 0; raf = requestAnimationFrame(frame); }
    });
  }

  // Numbers that count up to their value the first time.
  function countUp(el, to, places, ms) {
    if (still || to == null || isNaN(to)) return;
    const t0 = performance.now(), from = Math.min(0, to);
    const step = (t) => { const f = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - f, 3); el.firstChild.nodeValue = (from + (to - from) * e).toFixed(places); if (f < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
  }

  // Cards rise in as they scroll into view; their lines draw themselves and their bars grow.
  const io = 'IntersectionObserver' in window && !still ? new IntersectionObserver((es) => {
    for (const e of es) if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); animateIn(e.target); }
  }, {rootMargin: '0px 0px -8% 0px', threshold: .06}) : null;
  function animateIn(card) {
    card.querySelectorAll('svg path[fill="none"][stroke-width="2.5"], svg path[fill="none"][stroke-width="3"], svg polyline').forEach(p => {
      try { const L = p.getTotalLength(); p.style.strokeDasharray = L; p.style.strokeDashoffset = L; p.getBoundingClientRect(); p.style.transition = 'stroke-dashoffset 1.6s cubic-bezier(.2,.7,.2,1)'; p.style.strokeDashoffset = 0; setTimeout(() => { p.style.strokeDasharray = ''; }, 1700); } catch (e) { /* not drawable */ }
    });
    card.querySelectorAll('svg rect[data-tip]').forEach((r, i) => { r.classList.add('grow'); r.style.animationDelay = Math.min(900, i * 12) + 'ms'; });
    card.querySelectorAll('.tile .g circle[stroke-dasharray], svg circle[stroke-dasharray]').forEach(c => c.classList.add('sweep'));
  }

  function ticker(d) {
    const el = document.getElementById('ticker');
    if (!el) return;
    const T = d.temperature || {}, N = T.now || {}, td = T.today || {}, S = (d.daylight || {}).sun_today || {}, items = [];
    const f1 = (v) => v == null ? '–' : (Math.round(v * 10) / 10).toFixed(1);
    if (N.temperature != null) items.push(['🌡️', `Now ${f1(N.temperature)}°C`]);
    if (td.high != null) items.push(['⬆', `High ${f1(td.high)}°C`], ['⬇', `Low ${f1(td.low)}°C`]);
    if (N.humidity != null) items.push(['💧', `Humidity ${Math.round(N.humidity)}%`]);
    if (S.sunrise) items.push(['🌅', `Sunrise ${S.sunrise}`], ['🌇', `Sunset ${S.sunset}`]);
    const sky = ((d.daylight || {}).now || {}).words; if (sky) items.push(['☁️', sky]);
    const nz = d.noise && d.noise.now; if (nz && nz.db != null) items.push(['🔊', `${Math.round(nz.db)} dB`]);
    for (const x of d.extras || []) if (x.now != null) items.push([/fridge|beer/i.test(x.name) ? '🍺' : '📟', `${x.name} ${f1(x.now)}${x.unit}`]);
    if (d.pub && d.pub.score) items.push(['🍻', `Beer garden ${d.pub.score.value}/10`]);
    const R = T.records; if (R) items.push(['🏆', `Record high ${f1(R.highest.value)}°C`], ['🥶', `Record low ${f1(R.lowest.value)}°C`]);
    for (const n of (d.insights || []).slice(0, 3)) items.push(['✨', n.text]);
    const html = items.map(([e, t]) => `<span><b aria-hidden="true">${e}</b>${t.replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]))}</span>`).join('');
    el.innerHTML = html + html;   // twice, so the loop is seamless
    el.style.animationDuration = Math.max(30, items.length * 5) + 's';
  }

  // The sky scene leans with the mouse.
  function tilt() {
    const sc = document.querySelector('.hero .scene');
    if (!sc || still || sc.dataset.tilt) return;
    sc.dataset.tilt = 1;
    sc.addEventListener('mousemove', (e) => {
      const r = sc.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - .5, y = (e.clientY - r.top) / r.height - .5;
      sc.querySelectorAll('.sunbody, .cloud, .moon').forEach((g, i) => { g.style.translate = `${(x * (10 + i * 4)).toFixed(1)}px ${(y * 8).toFixed(1)}px`; });
    });
  }

  let first = true;
  window.asdFx = {
    after(d) {
      const sky = (d.daylight || {}).now || {}, w = sky.words || '';
      if (window.asdPolish) window.asdPolish.apply(d);
      setMode(w === 'Raining' ? 'rain' : /Snow/.test(w) ? 'snow' : (sky.light === false || w === 'Dark') ? 'night' : w === 'Sunny' ? 'sun' : 'clear');
      ticker(d);
      tilt();
      if (window.asdCore) window.asdCore.build(d);
      const big = document.querySelector('.bigtemp');
      if (first && big && big.firstChild) countUp(big, parseFloat(big.firstChild.nodeValue), 1, 1400);
      const pn = document.querySelector('.pub-num');
      if (first && pn && pn.firstChild) countUp(pn, parseFloat(pn.firstChild.nodeValue), 0, 1200);
      document.querySelectorAll('#app > section, #app > .tiles > .tile, #app > .rangebar, #app > .chapter').forEach((c, i) => {
        if (!first || !io) { c.classList.add('in'); return; }
        c.style.setProperty('--d', `${Math.min(6, i) * 70}ms`);
        io.observe(c);
      });
      first = false;
    },
  };
})();


// ---------- the station core: a globe of light you can spin, with live gauges round it ----------
(function () {
  'use strict';
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const f1 = (v) => (Math.round(v * 10) / 10).toFixed(1);
  // Points spread evenly over a sphere.
  const N = 560, P = [];
  for (let i = 0; i < N; i++) {
    const y = 1 - (i + .5) / N * 2, r = Math.sqrt(1 - y * y), a = i * 2.39996;
    P.push([Math.cos(a) * r, y, Math.sin(a) * r, Math.asin(y)]);
  }
  let rot = 0, spin = .006, tiltX = -.35, drag = null, raf = 0, seen = true, cv = null, rgb = [96, 165, 250], wet = .5, loud = .3, t0 = 0;

  function arc(r, f, color, w, label) {
    const C = 2 * Math.PI * r, L = C * .75, on = Math.max(0, Math.min(1, f)) * L;
    return `<circle cx="160" cy="160" r="${r}" fill="none" stroke="currentColor" stroke-opacity=".10" stroke-width="${w}" stroke-dasharray="${L} ${C}" transform="rotate(135 160 160)" stroke-linecap="round"/>
      <circle class="hud-arc" cx="160" cy="160" r="${r}" fill="none" stroke="${color}" stroke-width="${w}" stroke-dasharray="${on} ${C}" transform="rotate(135 160 160)" stroke-linecap="round" style="--len:${on}px;--c:${color}"><title>${esc(label)}</title></circle>`;
  }

  function build(d) {
    const host = document.getElementById('core');
    if (!host) return;
    const T = d.temperature || {}, N0 = T.now || {}, td = T.today || {}, sky = (d.daylight || {}).now || {};
    const fridge = (d.extras || []).find(x => /fridge|beer|keg/i.test(x.name) && x.now != null);
    const nz = d.noise && d.noise.now && d.noise.now.db != null ? d.noise.now.db : null;
    const t = N0.temperature, h = N0.humidity;
    const tc = window.asdTColor ? window.asdTColor(t) : '#60a5fa';
    const m = /rgb\((\d+),(\d+),(\d+)\)/.exec(tc); rgb = m ? [+m[1], +m[2], +m[3]] : [96, 165, 250];
    wet = h != null ? h / 100 : .5; loud = nz != null ? Math.max(0, Math.min(1, (nz - 25) / 60)) : .3;
    const rings = [], rows = [];
    if (t != null) { rings.push(arc(150, (t + 10) / 45, tc, 7, `Temperature ${f1(t)}°C`)); rows.push([tc, 'Temperature', `${f1(t)}°C`, td.high != null ? `${f1(td.low)}° to ${f1(td.high)}° today` : '']); }
    if (h != null) { rings.push(arc(136, h / 100, 'var(--hum)', 7, `Humidity ${Math.round(h)}%`)); rows.push(['var(--hum)', 'Humidity', `${Math.round(h)}%`, h >= 85 ? 'Very damp' : h >= 65 ? 'Damp' : h >= 40 ? 'Comfortable' : 'Dry']); }
    if (nz != null) { rings.push(arc(122, loud, 'var(--noise)', 7, `Noise ${Math.round(nz)} dB`)); rows.push(['var(--noise)', 'Garden noise', `${Math.round(nz)} dB`, nz < 35 ? 'Very quiet' : nz < 50 ? 'Quiet' : nz < 65 ? 'Busy' : 'Loud']); }
    if (fridge) { rings.push(arc(108, (fridge.now + 2) / 22, 'var(--extra)', 7, `${fridge.name} ${f1(fridge.now)}${fridge.unit}`)); rows.push(['var(--extra)', fridge.name, `${f1(fridge.now)}${fridge.unit}`, fridge.now <= 8 ? 'Ready to pour' : 'Warming up']); }
    const ticks = Array.from({length: 72}, (_, i) => { const a = i * 5 * Math.PI / 180, r1 = i % 6 ? 158 : 154; return `<line x1="${160 + Math.cos(a) * r1}" y1="${160 + Math.sin(a) * r1}" x2="${160 + Math.cos(a) * 162}" y2="${160 + Math.sin(a) * 162}"/>`; }).join('');
    host.innerHTML = `<header><h2>Station core</h2><p>Live from the garden · drag the globe to spin it</p></header>
      <div class="core-in">
        <div class="orbwrap">
          <svg class="hud" viewBox="0 0 320 320" aria-hidden="true">
            <g class="ticks">${ticks}</g>
            <g class="scan"><path d="M160 160 L160 0 A160 160 0 0 1 240 21 Z" fill="url(#scan)"/></g>
            <defs><linearGradient id="scan" x1="0" x2="1"><stop offset="0" stop-color="${tc}" stop-opacity=".0"/><stop offset="1" stop-color="${tc}" stop-opacity=".35"/></linearGradient></defs>
            ${rings.join('')}
          </svg>
          <canvas id="orb" aria-label="A spinning globe coloured by the temperature" role="img"></canvas>
          <div class="orb-read"><b>${t != null ? f1(t) + '°' : '–'}</b><span>${esc(sky.words || (sky.light === false ? 'Night' : 'Now'))}</span></div>
        </div>
        <ul class="core-list">${rows.map(([c, n, v, s], i) => `<li style="--c:${c};--i:${i}"><i></i><span class="n">${esc(n)}</span><b>${esc(v)}</b><span class="s">${esc(s)}</span></li>`).join('')}
          <li class="sys" style="--i:${rows.length}"><span class="n">Signal</span><b>${esc(d.updated ? 'Live' : 'Waiting')}</b><span class="s">Updated every minute</span></li></ul>
      </div>`;
    cv = host.querySelector('#orb');
    wire(cv);
    if (!raf) raf = requestAnimationFrame(frame);
  }

  function wire(c) {
    c.addEventListener('pointerdown', (e) => { drag = {x: e.clientX, y: e.clientY, t: performance.now()}; c.setPointerCapture(e.pointerId); spin = 0; });
    c.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y, dt = Math.max(8, performance.now() - drag.t);
      rot += dx * .01; tiltX = Math.max(-1.2, Math.min(1.2, tiltX + dy * .008)); spin = dx * .01 * 16 / dt;
      drag = {x: e.clientX, y: e.clientY, t: performance.now()};
      if (still) draw(0);
    });
    const up = () => { drag = null; };
    c.addEventListener('pointerup', up); c.addEventListener('pointercancel', up);
    if ('IntersectionObserver' in window) new IntersectionObserver((es) => { seen = es[0].isIntersecting; if (seen && !raf && !still) raf = requestAnimationFrame(frame); }).observe(c);
  }

  function draw(time) {
    if (!cv || !cv.isConnected) return;
    const dpr = Math.min(2, devicePixelRatio || 1), w = cv.clientWidth, hh = cv.clientHeight;
    if (!w) return;
    if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(hh * dpr); }
    const ctx = cv.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, hh);
    const cx = w / 2, cy = hh / 2, R = Math.min(w, hh) * .4, ts = time * .001;
    const glow = ctx.createRadialGradient(cx, cy, R * .1, cx, cy, R * 1.35);
    glow.addColorStop(0, `rgba(${rgb},.32)`); glow.addColorStop(.6, `rgba(${rgb},.08)`); glow.addColorStop(1, `rgba(${rgb},0)`);
    ctx.fillStyle = glow; ctx.fillRect(0, 0, w, hh);
    const cr = Math.cos(rot), sr = Math.sin(rot), ct = Math.cos(tiltX), st = Math.sin(tiltX), pts = [];
    for (const [x0, y0, z0, lat] of P) {
      // the surface breathes: damp air makes taller waves, noise makes faster ripples
      const k = 1 + Math.sin(lat * 7 + ts * (1.2 + loud * 3)) * .05 * (.3 + wet) + Math.sin(x0 * 5 + ts) * .02;
      let x = x0 * k, y = y0 * k, z = z0 * k;
      const x1 = x * cr - z * sr, z1 = x * sr + z * cr;
      const y2 = y * ct - z1 * st, z2 = y * st + z1 * ct;
      const s = 2.6 / (2.6 + z2);
      pts.push([cx + x1 * R * s, cy + y2 * R * s, z2]);
    }
    pts.sort((a, b) => b[2] - a[2]);
    for (const [x, y, z] of pts) {
      const near = (1 - z) / 2, a = .15 + near * .85;
      ctx.fillStyle = `rgba(${rgb.map(c => Math.round(c + (255 - c) * near * .45))},${a.toFixed(2)})`;
      ctx.beginPath(); ctx.arc(x, y, .6 + near * 1.9, 0, 6.3); ctx.fill();
    }
    // an orbiting ring and its satellite
    ctx.strokeStyle = `rgba(${rgb},.35)`; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.ellipse(cx, cy, R * 1.22, R * .3, -.35, 0, 6.3); ctx.stroke();
    const sa = ts * .9, sx = cx + Math.cos(sa) * R * 1.22 * Math.cos(-.35) - Math.sin(sa) * R * .3 * Math.sin(-.35), sy = cy + Math.cos(sa) * R * 1.22 * Math.sin(-.35) + Math.sin(sa) * R * .3 * Math.cos(-.35);
    const sg = ctx.createRadialGradient(sx, sy, 0, sx, sy, 10); sg.addColorStop(0, '#fff'); sg.addColorStop(.3, `rgba(${rgb},.9)`); sg.addColorStop(1, `rgba(${rgb},0)`);
    ctx.fillStyle = sg; ctx.beginPath(); ctx.arc(sx, sy, 10, 0, 6.3); ctx.fill();
  }

  function frame(time) {
    raf = 0;
    if (!cv || !cv.isConnected) return;
    if (!drag) { spin += (.006 - spin) * .02; rot += spin; tiltX += (-.35 - tiltX) * .01; }
    draw(time);
    if (!still && seen && !document.hidden) raf = requestAnimationFrame(frame);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !raf && !still) raf = requestAnimationFrame(frame); });

  // ---------- the page answers the pointer and the scroll ----------
  if (!still) {
    // A soft light follows the pointer across cards, and they lean towards it.
    let lit = null;
    document.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse') return;
      const c = e.target.closest && e.target.closest('#app .card:not(.hero):not(.core), #app .tile');
      if (lit && lit !== c) { lit.classList.remove('lit'); lit.style.transform = ''; lit.style.transition = ''; }
      lit = c;
      if (!c || !c.classList.contains('in')) return;
      const r = c.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
      c.classList.add('lit');
      c.style.setProperty('--mx', x + 'px'); c.style.setProperty('--my', y + 'px');
      const big = r.width > 700 ? .35 : 1;   // wide cards only lean a little
      c.style.transition = 'transform .2s ease-out';
      c.style.transform = `perspective(1000px) rotateX(${((.5 - y / r.height) * 4 * big).toFixed(2)}deg) rotateY(${((x / r.width - .5) * 5 * big).toFixed(2)}deg) translateY(-2px)`;
    }, {passive: true});
    // Scroll: a progress bar, and the background drifts slower than the page.
    const bar = document.createElement('div'); bar.className = 'scrollbar'; bar.setAttribute('aria-hidden', 'true'); document.body.appendChild(bar);
    const aur = document.querySelector('.aurora');
    let ticking = false;
    const onScroll = () => {
      ticking = false;
      const y = scrollY, max = Math.max(1, document.documentElement.scrollHeight - innerHeight);
      bar.style.transform = `scaleX(${(y / max).toFixed(4)})`;
      if (aur) aur.style.transform = `translate3d(0, ${(-y * .12).toFixed(1)}px, 0)`;
      const sc = document.querySelector('.hero .scene svg.sky');
      if (sc && y < innerHeight * 1.5) sc.style.transform = `translate3d(0, ${(y * .15).toFixed(1)}px, 0) scale(${(1 + y * .0005).toFixed(4)})`;
    };
    addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, {passive: true});
    addEventListener('resize', onScroll);
    setTimeout(onScroll, 50);
  }

  window.asdCore = {build};
})();


// ---------- chapters, a floating dock to jump between them, and finishing touches ----------
(function () {
  'use strict';
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const app = document.getElementById('app');
  const cardOf = (sel) => { const el = app.querySelector(sel); return el ? el.closest('#app > section, #app > .rangebar') : null; };
  const cardByTitle = (t) => [...app.querySelectorAll('#app > section > header h2')].find(h => h.textContent.trim() === t);
  const CH = [
    // [dock label, id, how to find it, chapter title (none = no heading), line under it]
    ['Now', 'now', () => app.querySelector('.hero'), null],
    ['Core', 'core', () => app.querySelector('#core'), null],
    ['Beer', 'beer', () => app.querySelector('.pub'), null],
    ['BBQ', 'bbq', () => app.querySelector('#bbq'), null],
    ['Badges', 'badges', () => app.querySelector('#badges'), null],
    ['Garden', 'garden', () => app.querySelector('#garden-jobs') || app.querySelector('#otd'), 'In the garden', 'Jobs for today, and this date in years gone by'],
    ['48 h', 'recent', () => cardOf('#c-48') || cardOf('#c-ring'), 'The last two days', 'Every half hour from the garden sensor'],
    ['Ahead', 'ahead', () => { const h = cardByTitle('Next day'); return h ? h.closest('section') : cardOf('#c-fc'); }, 'Looking ahead', 'What the Met Office expects next'],
    ['Rain', 'rain', () => app.querySelector('#rain-gauge'), null],
    ['Patterns', 'patterns', () => cardOf('#c-hh'), 'Patterns', 'How the days usually go'],
    ['History', 'history', () => app.querySelector('.rangebar'), null],
    ['Records', 'records', () => { const h = cardByTitle('Records'); return h ? h.closest('section') : null; }, 'Records and trends', 'The extremes, and which way things are heading'],
    ['Noise', 'noise', () => cardOf('#c-noise'), 'Garden noise', 'What the microphone hears'],
  ];
  let dock = null, n = 0;

  function apply(d) {
    // The hero number takes the colour of the temperature.
    const t = d.temperature && d.temperature.now ? d.temperature.now.temperature : null;
    if (window.asdTColor && t != null) document.documentElement.style.setProperty('--tc', window.asdTColor(t));
    const found = [];
    n = 0;
    for (const [label, id, find, title, line] of CH) {
      const el = find();
      if (!el) continue;
      let target = el;
      if (title) {
        n++;
        const c = document.createElement('div');
        c.className = 'chapter'; c.id = 'ch-' + id;
        c.innerHTML = `<span class="ch-n">${String(n).padStart(2, '0')}</span><div><h2>${title}</h2><p>${line}</p></div><i aria-hidden="true"></i>`;
        el.before(c); target = c;
      } else if (el.classList.contains('rangebar')) {
        n++; el.dataset.n = String(n).padStart(2, '0'); el.id = 'ch-history';
      } else if (!el.id) el.id = 'ch-' + id;
      found.push([label, target]);
    }
    buildDock(found);
  }

  function buildDock(found) {
    if (!dock) {
      dock = document.createElement('nav');
      dock.className = 'dock'; dock.setAttribute('aria-label', 'Jump to');
      document.body.appendChild(dock);
      addEventListener('scroll', () => dock.classList.toggle('show', scrollY > innerHeight * .5), {passive: true});
    }
    dock.innerHTML = found.map(([l, el]) => `<a href="#${el.id}">${l}</a>`).join('');
    dock.querySelectorAll('a').forEach(a => a.addEventListener('click', (e) => {
      const el = document.getElementById(a.getAttribute('href').slice(1)); if (!el) return;
      e.preventDefault();
      scrollTo({top: el.getBoundingClientRect().top + scrollY - 92, behavior: still ? 'auto' : 'smooth'});
    }));
    targets = found.map(([, el]) => el);
    mark();
  }

  // The dock lights up the chapter being read: the last one whose top has passed 40% of the screen.
  let targets = [], cur = -1, ticking = false;
  function mark() {
    ticking = false;
    if (!dock) return;
    let k = 0;
    targets.forEach((el, i) => { if (el.isConnected && el.getBoundingClientRect().top < innerHeight * .4) k = i; });
    if (k === cur && dock.querySelector('a.on')) return;
    cur = k;
    [...dock.children].forEach((a, i) => a.classList.toggle('on', i === k));
    const a = dock.children[k];
    if (a && dock.scrollWidth > dock.clientWidth) dock.scrollTo({left: a.offsetLeft - dock.clientWidth / 2 + a.offsetWidth / 2, behavior: still ? 'auto' : 'smooth'});
  }
  addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(mark); } }, {passive: true});

  window.asdPolish = {apply};
})();
