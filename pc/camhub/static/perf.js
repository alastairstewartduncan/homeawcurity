'use strict';
// The Server tab: how hard the PC and the recorder are working, live and over time (perf.py).
// Wide screens have a Server tab; on phones it opens from Stats > System health ("Server performance").
// Uses $, api, esc and toast from app.js. Charts are plain SVG.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const st = {range: '24h'};
  let wrap = null, now = null, hist = null, timer = null, procs = null, built = false;

  const visible = () => { const s = $('#tab-perf'); return s && !s.classList.contains('hidden') && !document.hidden; };
  const n0 = (v) => v == null ? '–' : Math.round(v).toLocaleString();
  const n1 = (v) => v == null ? '–' : (Math.round(v * 10) / 10).toLocaleString();
  const pct = (v) => v == null ? '–' : `${Math.round(v)}%`;
  const mbps = (v) => v == null ? '–' : v >= 10 ? `${Math.round(v)} Mbit/s` : `${n1(v)} Mbit/s`;
  const ms = (v) => v == null ? '–' : v >= 1000 ? `${n1(v / 1000)} s` : `${Math.round(v)} ms`;
  const mb = (v) => v == null ? '–' : v >= 1024 ? `${n1(v / 1024)} GB` : `${Math.round(v)} MB`;
  const deg = (v) => v == null ? '–' : `${Math.round(v)}°C`;
  const when = (t) => new Date(t * 1000).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  function since(t) {
    if (!t) return '–';
    const s = Date.now() / 1000 - t;
    if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min`;
    if (s < 86400 * 2) return `${Math.round(s / 3600)} hours`;
    return `${Math.round(s / 86400)} days`;
  }
  const level = (v, warn, bad) => v == null ? '' : v >= bad ? 'bad' : v >= warn ? 'warn' : '';

  // ---------- tooltip ----------
  const tip = h('<div class="st-tip pf-tip" role="status" hidden></div>');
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
    wrap = $('#perf'); if (!wrap) return;
    if (!built) wrap.innerHTML = '<div class="card wide muted">Reading the PC…</div>';
    try {
      [now, hist] = await Promise.all([api('/api/perf'), api(`/api/perf/history?range=${st.range}`)]);
    } catch (e) { wrap.innerHTML = `<div class="card wide">${esc(e.message)}</div>`; built = false; return; }
    render();
    clearInterval(timer);
    timer = setInterval(refresh, (now.tick_seconds || 5) * 1000);
  }
  window.loadPerf = load;

  // Every 5 seconds while the tab is open: the status, tiles and cameras (the history stays).
  async function refresh() {
    if (!visible()) { clearInterval(timer); timer = null; return; }
    try { now = await api('/api/perf'); } catch (e) { return; }
    const s = q('.pf-status', wrap), t = q('.pf-tiles', wrap), c = q('.pf-cams', wrap);
    if (s) s.replaceWith(statusCard());
    if (t) t.replaceWith(tilesCard());
    if (c) c.replaceWith(camsCard());
  }
  document.addEventListener('visibilitychange', () => { if (visible() && !timer) load(); });

  function render() {
    wrap.innerHTML = '';
    wrap.append(statusCard(), tilesCard(), camsCard(), historyCard(), procsCard(), pagesCard());
    built = true;
  }

  let resizeTimer = null;
  addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (built && visible()) render(); }, 200);
  });

  // ---------- how it's doing ----------
  function statusCard() {
    const n = now.now || {};
    const card = h(`<div class="card wide pf-status ${now.level}">
      <div class="pf-verdict"><i class="pf-dot" aria-hidden="true"></i>
        <div><h2>${esc(now.headline)}</h2>
        <p class="muted">${now.reasons.length ? '' : 'The PC has plenty of room for the cameras.'}</p></div></div>
      ${now.reasons.length ? `<ul class="pf-reasons">${now.reasons.map(r => `<li>${esc(r)}</li>`).join('')}</ul>` : ''}
      <div class="pf-facts muted">
        <span>PC on for <b>${since(now.pc_up_since)}</b></span>
        <span>Recorder running for <b>${since(now.app_up_since)}</b></span>
        ${n.mem_total ? `<span><b>${n1(n.mem_total)} GB</b> memory</span>` : ''}
        ${now.cpus ? `<span><b>${now.cpus}</b> processor threads</span>` : ''}
        ${now.version ? `<span>Version <b>${esc(now.version)}</b></span>` : ''}
      </div></div>`);
    return card;
  }

  // ---------- live numbers, each with the last 15 minutes ----------
  function tilesCard() {
    const n = now.now || {};
    const live = now.live || [];
    const tiles = [
      {k: 'cpu', label: 'Processor', v: pct(n.cpu), sub: 'Whole PC', lv: level(n.cpu, 70, 90), max: 100},
      {k: 'mem', label: 'Memory', v: pct(n.mem), sub: n.mem_total ? `of ${n1(n.mem_total)} GB` : 'In use', lv: level(n.mem, 85, 95), max: 100},
      {k: 'temp', label: 'Temperature', v: deg(n.temp), sub: n.temp == null ? 'This PC doesn\'t report it' : 'Hottest sensor', lv: level(n.temp, 75, 85)},
      {k: 'app_cpu', label: 'Recorder', v: pct(n.app_cpu), sub: `${mb(n.app_mem)} memory`, lv: level(n.app_cpu, 60, 85), max: 100},
      {k: 'video_in', label: 'Video in', v: mbps(n.video_in), sub: n.rec_out ? `${mbps(n.rec_out)} to disk now` : 'From the cameras'},
      {k: 'detect_ms', label: 'Person detection', v: ms(n.detect_ms), sub: n.detects ? `${n0(n.detects)} pictures a minute` : 'Idle (runs on movement)', lv: level(n.detect_ms, 400, 1000)},
      {k: 'resp_ms', label: 'Viewer answers', v: ms(n.resp_ms), sub: n.reqs ? `${n0(n.reqs)} requests a minute` : 'No one using it now', lv: level(n.resp_ms, 800, 1500)},
      {k: 'disk_free', label: 'Disk free', v: n.disk_free == null ? '–' : `${n1(n.disk_free)} GB`, sub: 'Recordings drive', lv: n.disk_free == null ? '' : n.disk_free < 2 ? 'bad' : n.disk_free < 5 ? 'warn' : ''},
    ];
    const card = h('<div class="card wide st-tiles pf-tiles" aria-live="off"></div>');
    for (const t of tiles) {
      const el = h(`<div class="st-tile pf-tile ${t.lv || ''}"><span class="muted">${t.label}</span><b>${t.v}</b>
        <span class="muted pf-sub">${esc(t.sub)}</span><div class="pf-spark"></div></div>`);
      q('.pf-spark', el).innerHTML = spark(live, t.k, t.max);
      card.appendChild(el);
    }
    return card;
  }

  function spark(points, key, fixedMax) {
    const pts = points.filter(p => p[key] != null);
    if (pts.length < 2) return '';
    const W = 120, H = 26;
    const t0 = pts[0].t, t1 = pts[pts.length - 1].t || t0 + 1;
    const vals = pts.map(p => p[key]);
    const hi = fixedMax || Math.max(...vals) * 1.15 || 1, lo = fixedMax ? 0 : Math.min(0, Math.min(...vals));
    const x = (t) => (W * (t - t0) / Math.max(1, t1 - t0)).toFixed(1);
    const y = (v) => (H - 2 - (H - 4) * (v - lo) / Math.max(0.001, hi - lo)).toFixed(1);
    const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t)},${y(p[key])}`).join('');
    return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${fixedMax ? `<path class="area" d="${d}L${W},${H}L0,${H}Z"/>` : ''}<path class="ln" d="${d}"/></svg>`;
  }

  // ---------- cameras ----------
  function camsCard() {
    const cams = (now.now && now.now.cameras) || [];
    const card = h(`<div class="card wide pf-cams"><h2>Cameras</h2>
      ${cams.length ? `<table class="pf-table"><thead><tr><th>Camera</th><th>Status</th><th class="num">Pictures a second</th><th class="num">Video in</th></tr></thead>
      <tbody>${cams.map(c => `<tr><td>${esc(c.name)}</td>
        <td><span class="pf-pill ${c.online ? (c.recording ? 'rec' : 'ok') : 'bad'}">${c.online ? (c.recording ? 'Recording' : 'Watching') : 'Offline'}</span></td>
        <td class="num">${c.fps == null ? '–' : n1(c.fps)}</td><td class="num">${mbps(c.mbps)}</td></tr>`).join('')}</tbody></table>`
        : '<p class="muted">No camera is set up yet.</p>'}
      <p class="muted pf-note">Pictures a second is the small picture used to spot movement; video in counts the full recording stream.</p></div>`);
    return card;
  }

  // ---------- history ----------
  const CHARTS = [
    {title: 'Processor', fmt: pct, fixed: [0, 100], series: [{k: 'cpu', label: 'Whole PC', c: 's1'}, {k: 'app_cpu', label: 'Recorder', c: 's2'}], peak: 'cpu_max'},
    {title: 'Memory', fmt: pct, fixed: [0, 100], series: [{k: 'mem', label: 'Whole PC', c: 's1'}], peak: 'mem_max'},
    {title: 'Recorder memory', fmt: mb, series: [{k: 'app_mem', label: 'Recorder', c: 's2'}]},
    {title: 'Temperature', fmt: deg, series: [{k: 'temp', label: 'Hottest sensor', c: 's2'}], peak: 'temp_max', hideEmpty: true},
    {title: 'Video in and to disk', fmt: mbps, series: [{k: 'video_in', label: 'From cameras', c: 's1'}, {k: 'rec_out', label: 'Into recordings', c: 's3'}]},
    {title: 'Person detection time', fmt: ms, series: [{k: 'detect_ms', label: 'Per picture', c: 's3'}], hideEmpty: true},
    {title: 'Viewer answer time', fmt: ms, series: [{k: 'resp_ms', label: 'Average', c: 's1'}], hideEmpty: true},
    {title: 'Disk free', fmt: (v) => v == null ? '–' : `${n1(v)} GB`, series: [{k: 'disk_free', label: 'Recordings drive', c: 's3'}]},
  ];

  function historyCard() {
    const card = h(`<div class="card wide pf-history"><div class="st-head"><h2>History</h2>
      <div class="seg pf-range" role="group" aria-label="Period">
        <button data-r="1h">1 hour</button><button data-r="24h">24 hours</button><button data-r="7d">7 days</button>
        <button data-r="30d">30 days</button><button data-r="1y">Year</button></div></div>
      <div class="pf-sum"></div><div class="pf-charts"></div></div>`);
    qa('.pf-range button', card).forEach(b => {
      b.classList.toggle('active', b.dataset.r === st.range);
      b.addEventListener('click', async () => {
        st.range = b.dataset.r;
        try { hist = await api(`/api/perf/history?range=${st.range}`); } catch (e) { toast(e.message); return; }
        card.replaceWith(historyCard());
      });
    });
    const s = hist.summary || {};
    const sum = [['cpu', 'Processor', pct], ['mem', 'Memory', pct], ['temp', 'Temperature', deg], ['video_in', 'Video in', mbps]]
      .filter(([k]) => s[k]);
    q('.pf-sum', card).innerHTML = sum.length ? sum.map(([k, label, f]) =>
      `<div class="pf-chip"><span class="muted">${label}</span> average <b>${f(s[k].avg)}</b>, peak <b>${f(s[k].max)}</b>${s[k].max_at ? `<span class="muted"> (${esc(when(s[k].max_at))})</span>` : ''}</div>`).join('')
      : '<p class="muted">No readings for this period yet. They\'re taken every 5 seconds and saved every minute.</p>';
    const box = q('.pf-charts', card);
    if (!hist.points.length) return card;
    for (const c of CHARTS) {
      const has = hist.points.some(p => c.series.some(sr => p[sr.k] != null));
      if (!has && c.hideEmpty) continue;
      const el = h(`<div class="pf-chart"><div class="pf-chart-head"><h3>${c.title}</h3>
        <div class="pf-legend">${c.series.length > 1 ? c.series.map(sr => `<span><i class="${sr.c}"></i>${sr.label}</span>`).join('') : ''}</div></div></div>`);
      el.appendChild(lineChart(hist.points, c));
      box.appendChild(el);
    }
    return card;
  }

  function lineChart(points, c) {
    const box = h('<div class="st-chart pf-line"></div>');
    requestAnimationFrame(() => {
      const W = Math.max(260, box.clientWidth || 600), H = 130, padL = 58, padB = 20, padT = 8;
      const start = hist.start, end = hist.end, span = end - start;
      const vals = [];
      points.forEach(p => c.series.forEach(sr => { if (p[sr.k] != null) vals.push(p[sr.k]); }));
      if (!vals.length) { box.innerHTML = '<p class="muted">No readings yet.</p>'; return; }
      let lo = c.fixed ? c.fixed[0] : 0, hi = c.fixed ? c.fixed[1] : Math.max(...vals) * 1.15;
      if (!c.fixed && c.series[0].k === 'disk_free') { lo = Math.max(0, Math.floor(Math.min(...vals) * 0.8 / 10) * 10); hi = Math.ceil(Math.max(...vals) * 1.1 / 10) * 10; }
      if (!c.fixed && c.series[0].k === 'temp') { lo = Math.floor(Math.min(...vals) - 5); hi = Math.ceil(Math.max(...vals) + 5); }
      if (hi - lo <= 0) hi = lo + 1;
      const x = (t) => padL + (W - padL - 4) * (t - start) / span;
      const y = (v) => padT + (H - padT - padB) * (1 - (v - lo) / (hi - lo));
      let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(c.title)}">`;
      [lo, (lo + hi) / 2, hi].forEach(v => { svg += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${esc(c.fmt(v))}</text>`; });
      // Time labels: hours for up to a day, days for a week or month, months for the year.
      const step = span <= 3600 ? 900 : span <= 86400 ? 21600 : span <= 7 * 86400 ? 86400 : span <= 31 * 86400 ? 7 * 86400 : 30 * 86400;
      const tz = new Date().getTimezoneOffset() * 60;
      for (let t = Math.ceil((start - tz) / step) * step + tz; t <= end; t += step) {
        const d = new Date(t * 1000);
        const label = span <= 86400 ? d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})
          : span <= 31 * 86400 ? d.toLocaleDateString([], {weekday: span <= 7 * 86400 ? 'short' : undefined, day: 'numeric', month: span <= 7 * 86400 ? undefined : 'short'})
            : d.toLocaleDateString([], {month: 'short'});
        if (x(t) > padL + 10) svg += `<text class="axis" x="${x(t)}" y="${H - 5}" text-anchor="middle">${esc(label)}</text>`;
      }
      const gap = hist.bucket * 3;
      // A faint band up to the peak, where the period had one (busy moments inside an average).
      if (c.peak && hist.bucket > 60) {
        let d = '', prev = null;
        for (const p of points.filter(p => p[c.peak] != null)) {
          d += `${prev && p.t - prev.t <= gap ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(Math.min(hi, p[c.peak])).toFixed(1)}`;
          prev = p;
        }
        svg += `<path class="pf-peak" d="${d}"/>`;
      }
      for (const sr of c.series) {
        let d = '', prev = null;
        for (const p of points) {
          if (p[sr.k] == null) continue;
          d += `${prev && p.t - prev.t <= gap ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p[sr.k]).toFixed(1)}`;
          prev = p;
        }
        svg += `<path class="pf-ln ${sr.c}" d="${d}"/>`;
      }
      svg += `<line class="cross" y1="${padT}" y2="${H - padB}" x1="-10" x2="-10"/><rect class="hit" x="${padL}" y="0" width="${W - padL}" height="${H}"/></svg>`;
      box.innerHTML = svg;
      const hit = q('.hit', box), cross = q('.cross', box);
      const move = (e) => {
        const pt = e.touches ? e.touches[0] : e;
        const r = q('svg', box).getBoundingClientRect();
        const t = start + (pt.clientX - r.left - padL) / (W - padL - 4) * span;
        const p = points.reduce((a, b) => Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a);
        cross.setAttribute('x1', x(p.t)); cross.setAttribute('x2', x(p.t));
        const rows = c.series.map(sr => `${c.series.length > 1 ? `<i class="pf-key ${sr.c}"></i>${sr.label}: ` : ''}${esc(c.fmt(p[sr.k]))}`);
        if (c.peak && p[c.peak] != null && hist.bucket > 60) rows.push(`<span class="muted">Peak ${esc(c.fmt(p[c.peak]))}</span>`);
        showTip(e, `<b>${esc(when(p.t))}</b><br>${rows.join('<br>')}`);
      };
      hit.addEventListener('mousemove', move);
      hit.addEventListener('touchmove', move, {passive: true});
      hit.addEventListener('touchstart', move, {passive: true});
      hit.addEventListener('mouseleave', () => { hideTip(); cross.setAttribute('x1', -10); cross.setAttribute('x2', -10); });
    });
    return box;
  }

  // ---------- what's using the PC ----------
  function procsCard() {
    const card = h(`<div class="card wide pf-procs"><div class="st-head"><h2>What's using the PC?</h2>
      <button class="pf-procs-go">${procs ? 'Check again' : 'Check now'}</button></div>
      <p class="muted">The programs using the most processor and memory right now. Ones marked
        <span class="pf-pill ok">Home Camera</span> are part of this app (the recorder, its video tools and the local AI).</p>
      <div class="pf-procs-out"></div></div>`);
    const out = q('.pf-procs-out', card);
    const list = (rows, key, fmt, cap) => {
      const top = Math.max(cap || 0, ...rows.map(r => r[key])) || 1;
      return `<ol class="pf-plist">${rows.map(r => `<li><span class="pf-pname">${esc(r.name)}${r.count > 1 ? ` <span class="muted">×${r.count}</span>` : ''}${r.ours ? ' <span class="pf-pill ok">Home Camera</span>' : ''}</span>
        <span class="pf-pbar"><i style="width:${Math.max(1, 100 * r[key] / top).toFixed(1)}%"></i></span><b>${fmt(r[key])}</b></li>`).join('')}</ol>`;
    };
    const show = () => {
      if (!procs) return;
      if (procs.error) { out.innerHTML = `<p class="warn-text">${esc(procs.error)}</p>`; return; }
      out.innerHTML = `<div class="pf-pcols"><div><h3>Processor</h3>${list(procs.cpu, 'cpu', (v) => `${n1(v)}%`, 10)}</div>
        <div><h3>Memory</h3>${list(procs.memory, 'mem_mb', mb)}</div></div>
        <p class="muted pf-note">Checked ${esc(new Date(procs.time * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'}))}. Processor is a share of the whole PC over one second.</p>`;
    };
    show();
    q('.pf-procs-go', card).addEventListener('click', async (e) => {
      e.target.disabled = true; e.target.textContent = 'Checking…';
      try { procs = await api('/api/perf/processes'); } catch (err) { procs = {error: err.message}; }
      e.target.disabled = false; e.target.textContent = 'Check again';
      show();
    });
    return card;
  }

  // ---------- slowest pages (for working out what's slow) ----------
  function pagesCard() {
    const rows = now.slow_pages || [];
    const card = h(`<details class="card wide pf-pages"><summary><h2>Slowest viewer pages</h2></summary>
      ${rows.length ? `<table class="pf-table"><thead><tr><th>Page</th><th class="num">Average</th><th class="num">Asked</th></tr></thead>
      <tbody>${rows.map(r => `<tr><td><code>${esc(r.page)}</code></td><td class="num">${ms(r.ms)}</td><td class="num">${n0(r.count)}</td></tr>`).join('')}</tbody></table>`
        : '<p class="muted">Nothing asked of the viewer in the last hour.</p>'}
      <p class="muted pf-note">The last hour. Live video and sound aren't counted, as they stay open.</p></details>`);
    return card;
  }

  // #perf opens this tab (from the Stats tab on phones).
  const fromHash = () => {
    if (!/^#perf\b/.test(location.hash)) return;
    showTab('perf'); history.replaceState(null, '', location.pathname);
  };
  addEventListener('hashchange', fromHash);
  setTimeout(fromHash, 0);
})();
