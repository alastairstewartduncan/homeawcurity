'use strict';
// The beer fridge and the garage on the Weather tab (beerfridge.py): temperatures now, alerts,
// graphs and records, how often the door was opened, what's in the fridge and the pint of the day.
// weather.js calls window.fridgeCards() when it draws the tab; this fills the cards in itself.
// Uses api, esc, toast from app.js. Charts are plain SVG.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const fmtT = (v) => v == null ? '–' : `${Number(v).toFixed(1)}°C`;
  const dayLabel = (d, o) => new Date(d + 'T12:00:00').toLocaleDateString([], o || {weekday: 'short', day: 'numeric', month: 'short'});
  const timeOf = (t) => new Date(t * 1000).toLocaleString([], {weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false});
  const ago = (t) => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 2 ? 'just now' : m < 90 ? `${m} min ago` : `${Math.round(m / 60)} h ago`; };
  const st = {days: 30, show: 'fridge', data: null};
  let box = null;

  window.fridgeCards = function () {
    box = h('<div class="fr-wrap"><div class="card wide muted">Looking in the beer fridge…</div></div>');
    load();
    return [box];
  };

  async function load() {
    try { st.data = await api(`/api/fridge?days=${st.days}`); }
    catch (e) { if (box) box.innerHTML = `<div class="card wide">${esc(e.message)}</div>`; return; }
    draw();
  }

  function draw() {
    if (!box) return;
    const d = st.data;
    box.innerHTML = '';
    box.append(h(`<a class="card wide fridge-app-link" href="/fridge/" style="display:flex;align-items:center;gap:14px;text-decoration:none;color:inherit">
      <img src="/static/fridge-icon.svg" alt="" width="44" height="44" style="border-radius:10px">
      <span><b>Open the Beer Fridge app</b><br><span class="muted">Drinkability, the drink matrix, door and compressor stats, history and Ask the fridge.</span></span></a>`));
    if (!d.fridge && !d.garage) { box.append(setupCard()); box.append(stockCard()); return; }
    box.append(fridgeCard(), stockCard(), settingsCard());
  }

  function stateOf(F) {
    if (!F || F.now == null) return ['Not reading', 'muted'];
    const s = F.state || {};
    if (s.door) return ['Door left open?', 'bad'];
    if (s.cold) return ['Freezing', 'bad'];
    if (s.warm) return ['Too warm', 'bad'];
    if (F.opening_now) return ['Door just opened', 'warn'];
    if (F.now > (st.data.settings.warm_above || 8)) return ['Warming up', 'warn'];
    return ['Nicely chilled', 'good'];
  }

  // ---------- temperatures, graphs, records ----------
  function fridgeCard() {
    const d = st.data, F = d.fridge, G = d.garage, O = d.openings || {};
    const [word, cls] = stateOf(F);
    const tiles = [];
    if (F) {
      tiles.push(`<div class="st-tile fr-now ${cls}"><span class="muted">${esc(F.name)}</span><b>${fmtT(F.now)}</b><span class="small">${esc(word)}${F.t ? ` · ${ago(F.t)}` : ''}</span></div>`);
      tiles.push(`<div class="st-tile"><span class="muted">Today</span><b>${F.today ? `${fmtT(F.today.low)}–${Number(F.today.high).toFixed(1)}` : '–'}</b><span class="muted small">Low to high</span></div>`);
      tiles.push(`<div class="st-tile"><span class="muted">Right temperature</span><b>${F.in_range_pct == null ? '–' : F.in_range_pct + '%'}</b><span class="muted small">of the last 24 h at 1–8°C</span></div>`);
      tiles.push(`<div class="st-tile"><span class="muted">Door opened</span><b>${O.today || 0}×</b><span class="muted small">today · ${O.week || 0} this week</span></div>`);
    }
    if (G) tiles.push(`<div class="st-tile"><span class="muted">${esc(G.name)}</span><b>${fmtT(G.now)}</b><span class="muted small">${G.today ? `Low ${fmtT(G.today.low)}, high ${fmtT(G.today.high)}` : (G.error ? 'Not reading' : 'Today')}</span></div>`);
    const card = h(`<div class="card wide fr-card"><h2>🍺 Beer fridge${G ? ' and garage' : ''}</h2>
      ${F && F.error ? `<p class="fr-err">Couldn't read the fridge: ${esc(F.error)}</p>` : ''}
      <div class="st-tiles small fr-tiles">${tiles.join('')}</div>
      ${F && F.serves ? `<p class="fr-serves">At ${fmtT(F.serves.temp)} it's best for <b>${esc(F.serves.style)}</b>. <span class="muted">${esc(F.serves.text)}</span></p>` : ''}
      <h3>Last 48 hours</h3>
      <div class="st-legend">${F ? `<span><i class="fr-key fridge"></i>${esc(F.name)}</span>` : ''}${G ? `<span><i class="fr-key garage"></i>${esc(G.name)}</span>` : ''}${F ? `<span><i class="fr-key warmline"></i>Too warm (${d.settings.warm_above}°C)</span>` : ''}</div>
      <div class="st-chart fr-48"></div>
      <div class="fr-head"><h3>Day by day</h3>
        <div class="seg fr-pick">${F ? `<button data-w="fridge">${esc(F.name)}</button>` : ''}${G ? `<button data-w="garage">${esc(G.name)}</button>` : ''}</div>
        <div class="seg fr-range">${[7, 30, 90, 365].map(n => `<button data-n="${n}">${n === 365 ? 'Year' : n + ' days'}</button>`).join('')}</div></div>
      <div class="st-chart fr-days"></div>
      <h3>Records</h3><div class="fr-records"></div>
      ${F ? `<h3>Door openings</h3><p class="muted small">Spotted from quick rises in temperature, so very short ones can be missed.</p><div class="st-chart fr-opens"></div>` : ''}
      ${(d.alerts || []).length ? `<details class="fr-alog"><summary>Fridge alerts (${d.alerts.length})</summary><ul>${d.alerts.map(a => `<li><b>${esc(a.words)}</b> ${esc(timeOf(a.t))}${a.temp != null ? ` · ${fmtT(a.temp)}` : ''}</li>`).join('')}</ul></details>` : ''}
      ${F && !G ? garageOffer() : ''}
    </div>`);
    if (!F && G) st.show = 'garage';
    if (F && !G) st.show = 'fridge';
    qa('.fr-pick button', card).forEach(b => { b.classList.toggle('active', b.dataset.w === st.show); b.addEventListener('click', () => { st.show = b.dataset.w; draw(); }); });
    qa('.fr-range button', card).forEach(b => { b.classList.toggle('active', +b.dataset.n === st.days); b.addEventListener('click', () => { st.days = +b.dataset.n; load(); }); });
    const add = q('.fr-add-garage', card);
    if (add) add.addEventListener('click', addGarage);
    requestAnimationFrame(() => {
      lineChart(q('.fr-48', card), [F && {cls: 'fridge', name: F.name, pts: F.h48}, G && {cls: 'garage', name: G.name, pts: G.h48}].filter(Boolean), F ? d.settings.warm_above : null);
      const B = st.show === 'garage' ? G : F;
      if (B) rangeChart(q('.fr-days', card), B.days || []);
      if (B) q('.fr-records', card).append(records(B));
      if (F) barChart(q('.fr-opens', card), O.by_day || []);
    });
    return card;
  }

  function garageOffer() {
    const F = st.data.fridge;
    if (!F || !/fridge-proxy\.php/.test(F.url || '')) return '';
    return `<p class="muted small">Your fridge's page also gives the garage temperature. <button class="fr-add-garage">Add the garage too</button></p>`;
  }

  async function addGarage() {
    try {
      await api('/api/extras', {method: 'POST', body: JSON.stringify({name: 'Garage', url: st.data.fridge.url, path: 'current.garage', unit: '°C', public: true})});
      toast('Garage added');
      load();
    } catch (e) { toast(e.message); }
  }

  function records(B) {
    const R = B.records || {}, rows = [];
    const at = (x, k) => x ? `${fmtT(x[k])} <span class="muted">${esc(dayLabel(x.day, {day: 'numeric', month: 'short', year: 'numeric'}))}</span>` : '–';
    rows.push(['Coldest reading', at(R.lowest, 'low')], ['Warmest reading', at(R.highest, 'high')]);
    if (R.coldest_day) rows.push(['Coldest day (average)', at(R.coldest_day, 'avg')]);
    if (R.warmest_day) rows.push(['Warmest day (average)', at(R.warmest_day, 'avg')]);
    if (B.week_avg != null) rows.push(['Average this week', `${fmtT(B.week_avg)}${B.week_change != null ? ` <span class="muted">(${B.week_change > 0 ? '+' : ''}${B.week_change.toFixed(1)}° on the week before)</span>` : ''}`]);
    const O = st.data.openings || {};
    if (B === st.data.fridge && O.longest) rows.push(['Longest the door was open', `${O.longest.minutes} min <span class="muted">${esc(dayLabel(O.longest.day))}</span>`]);
    rows.push(['Days logged', String(B.logged_days || 0)]);
    return h(`<table class="fr-rec"><tbody>${rows.map(([k, v]) => `<tr><th>${k}</th><td>${v}</td></tr>`).join('')}</tbody></table>`);
  }

  // ---------- charts ----------
  function scale(vals, pad, minSpan) {
    let lo = Math.floor(Math.min(...vals) - pad), hi = Math.ceil(Math.max(...vals) + pad);
    if (hi - lo < minSpan) hi = lo + minSpan;
    return [lo, hi];
  }

  function lineChart(el, series, warm) {
    const all = series.flatMap(s => (s.pts || []).map(p => p[1])).filter(v => v != null);
    if (!all.length) { el.innerHTML = '<p class="muted">No readings in the last 48 hours yet.</p>'; return; }
    if (warm != null) all.push(warm);
    const W = Math.max(260, el.clientWidth || 600), H = 170, L = 38, B = 20, T = 8;
    const ts = series.flatMap(s => (s.pts || []).map(p => p[0]));
    const t0 = Math.min(...ts), t1 = Math.max(...ts, t0 + 1);
    const [lo, hi] = scale(all, 1, 6);
    const x = (t) => L + (W - L - 4) * (t - t0) / (t1 - t0), y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
    const step = hi - lo > 20 ? 5 : 2;
    let s = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Temperatures over the last 48 hours">`;
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) s += `<line class="grid" x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${v}°</text>`;
    for (let t = Math.ceil(t0 / 21600) * 21600; t <= t1; t += 21600) {
      const dt = new Date(t * 1000);
      s += `<text class="axis" x="${x(t)}" y="${H - 5}" text-anchor="middle">${dt.getHours() === 0 ? dt.toLocaleDateString([], {weekday: 'short'}) : String(dt.getHours()).padStart(2, '0') + ':00'}</text>`;
    }
    if (warm != null) s += `<line class="fr-warm" x1="${L}" x2="${W}" y1="${y(warm)}" y2="${y(warm)}"/>`;
    for (const se of series) {
      let p = '', last = null;
      for (const [t, v] of se.pts || []) {
        if (v == null) continue;
        p += `${p && last && t - last < 3700 ? 'L' : 'M'}${x(t).toFixed(1)},${y(v).toFixed(1)}`;
        last = t;
      }
      s += `<path class="fr-line ${se.cls}" d="${p}"/>`;
    }
    el.innerHTML = s + '</svg>';
  }

  function rangeChart(el, days) {
    const vals = days.flatMap(d => [d.low, d.high]).filter(v => v != null);
    if (!vals.length) { el.innerHTML = '<p class="muted">Nothing logged yet: the first day appears tomorrow.</p>'; return; }
    const W = Math.max(260, el.clientWidth || 600), H = 170, L = 38, B = 20, T = 8;
    const [lo, hi] = scale(vals, 1, 6);
    const bw = (W - L - 4) / days.length, gap = bw > 6 ? 2 : bw > 3 ? 1 : 0;
    const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
    const step = hi - lo > 20 ? 5 : 2;
    let s = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Daily low and high">`;
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) s += `<line class="grid" x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${v}°</text>`;
    const every = Math.ceil(days.length / Math.max(2, Math.floor((W - L) / 64)));
    let avg = '';
    days.forEach((d, i) => {
      const x0 = L + i * bw;
      if (d.low != null && d.high != null) {
        s += `<rect class="fr-bar ${st.show}" x="${x0 + gap / 2}" y="${y(d.high)}" width="${Math.max(1, bw - gap)}" height="${Math.max(2, y(d.low) - y(d.high))}" rx="${Math.min(4, (bw - gap) / 2)}"><title>${esc(dayLabel(d.day))}: ${fmtT(d.low)} to ${fmtT(d.high)}, average ${fmtT(d.avg)}</title></rect>`;
        avg += `${avg ? 'L' : 'M'}${(x0 + bw / 2).toFixed(1)},${y(d.avg).toFixed(1)}`;
      }
      if (i % every === 0) s += `<text class="axis" x="${x0 + bw / 2}" y="${H - 5}" text-anchor="middle">${esc(dayLabel(d.day, {day: 'numeric', month: 'short'}))}</text>`;
    });
    el.innerHTML = s + `<path class="fr-avg" d="${avg}"/></svg>`;
  }

  function barChart(el, series) {
    const W = Math.max(260, el.clientWidth || 600), H = 110, L = 24, B = 18, T = 6;
    const max = Math.max(3, ...series.map(s => s[1]));
    const bw = (W - L - 4) / Math.max(1, series.length);
    const y = (v) => T + (H - T - B) * (1 - v / max);
    const every = Math.ceil(series.length / Math.max(2, Math.floor((W - L) / 64)));
    let s = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Door openings each day">`;
    s += `<line class="grid" x1="${L}" x2="${W}" y1="${y(max)}" y2="${y(max)}"/><text class="axis" x="${L - 4}" y="${y(max) + 4}" text-anchor="end">${max}</text>`;
    series.forEach(([day, n], i) => {
      const x0 = L + i * bw;
      if (n) s += `<rect class="fr-open" x="${x0 + 1}" y="${y(n)}" width="${Math.max(1, bw - 2)}" height="${y(0) - y(n)}" rx="2"><title>${esc(dayLabel(day))}: opened ${n}×</title></rect>`;
      if (i % every === 0) s += `<text class="axis" x="${x0 + bw / 2}" y="${H - 4}" text-anchor="middle">${esc(dayLabel(day, {day: 'numeric', month: 'short'}))}</text>`;
    });
    el.innerHTML = s + '</svg>';
  }

  // ---------- what's in the fridge ----------
  function stockCard() {
    const d = st.data, P = d.pint || {}, S = d.stock || [];
    const total = S.reduce((a, b) => a + b.count, 0), low = d.settings.low_stock;
    const card = h(`<div class="card wide fr-stock"><h2>What's in the fridge</h2>
      <div class="fr-pint">${P.name ? `<span class="fr-pint-k">Pint of the day</span><b>${esc(P.name)}</b> <span class="muted">${esc(P.style_name)}${P.abv ? ` · ${P.abv}%` : ''}</span>
          <div class="muted small">${esc(P.why || '')} ${esc(P.serve || '')}</div>`
        : `<span class="fr-pint-k">Pint of the day</span><b>${esc(P.text || 'Add some beer')}</b>`}</div>
      <p class="muted small">${total ? `${total} in${total <= low ? ', running low' : ''}. Tap − when you take one out.` : 'Nothing on the list. Add what you put in, then tap − when you take one out.'}
        Ask Alexa “what beer have I got?” (Settings › Smart home › Ask Alexa).</p>
      <ul class="fr-beers">${S.map(b => `<li data-id="${esc(b.id)}" class="${b.count <= low ? 'low' : ''}"><div><b>${esc(b.name)}</b><span class="muted small">${esc(b.style_name)}${b.abv ? ` · ${b.abv}%` : ''}</span></div>
        <div class="fr-count"><button class="fr-minus" aria-label="Took one out">−</button><b>${b.count}</b><button class="fr-plus" aria-label="Put one in">+</button></div>
        <button class="fr-del icon-btn" aria-label="Remove ${esc(b.name)}">✕</button></li>`).join('')}</ul>
      ${(d.out || []).length ? `<p class="muted small">Run out: ${d.out.map(b => `<button class="fr-restock" data-id="${esc(b.id)}">${esc(b.name)} +4</button>`).join(' ')}</p>` : ''}
      <h3>Add beer</h3>
      <div class="st-row fr-addrow">
        <label class="check">Beer <input class="fr-name" placeholder="Camden Hells" maxlength="50"></label>
        <label class="check">Style <select class="fr-style"><option value="">Work it out</option>${d.styles.map(s => `<option value="${s.key}">${esc(s.name)}</option>`).join('')}</select></label>
        <label class="check">ABV % <input class="fr-abv num" inputmode="decimal" size="4"></label>
        <label class="check">How many <input class="fr-n num" type="number" min="1" max="200" value="4" size="3"></label>
        <button class="primary fr-add">Add</button>
      </div>
      ${(d.drunk || []).length ? `<p class="muted small">Taken out this week: ${d.drunk.map(x => `${esc(x.name)} ×${x.count}`).join(', ')}</p>` : ''}
    </div>`);
    const change = async (id, body) => {
      try { await api('/api/fridge/stock/' + encodeURIComponent(id), {method: 'PUT', body: JSON.stringify(body)}); load(); } catch (e) { toast(e.message); }
    };
    qa('.fr-beers li', card).forEach(li => {
      const id = li.dataset.id;
      q('.fr-minus', li).addEventListener('click', () => change(id, {delta: -1}));
      q('.fr-plus', li).addEventListener('click', () => change(id, {delta: 1}));
      q('.fr-del', li).addEventListener('click', async () => {
        if (!confirm('Take this beer off the list?')) return;
        try { await api('/api/fridge/stock/' + encodeURIComponent(id), {method: 'DELETE'}); load(); } catch (e) { toast(e.message); }
      });
    });
    qa('.fr-restock', card).forEach(b => b.addEventListener('click', () => change(b.dataset.id, {delta: 4})));
    q('.fr-add', card).addEventListener('click', async () => {
      const body = {name: q('.fr-name', card).value.trim(), style: q('.fr-style', card).value, abv: q('.fr-abv', card).value.trim(), count: +q('.fr-n', card).value || 1};
      try { await api('/api/fridge/stock', {method: 'POST', body: JSON.stringify(body)}); toast('Added'); load(); } catch (e) { toast(e.message); }
    });
    return card;
  }

  // ---------- settings ----------
  function settingsCard() {
    const s = st.data.settings, R = st.data.readings || [];
    const opts = (v) => `<option value="">Find it by name</option>${R.map(r => `<option value="${esc(r.id)}" ${r.id === v ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}`;
    const card = h(`<details class="card wide fr-set"><summary><h2>Fridge alerts and settings</h2></summary>
      <p class="hint">Alerts reach the phones like other warnings. A smart home rule on “The beer fridge” can also have Alexa announce them.</p>
      <div class="st-row"><label class="check"><input type="checkbox" data-k="door_alert"> Door left open: a quick rise that hasn't come down after</label>
        <input class="num" data-k="door_minutes" type="number" min="1" max="120" size="3"> minutes (rise of <input class="num" data-k="door_jump" size="3">°C)</div>
      <div class="st-row"><label class="check"><input type="checkbox" data-k="warm_alert"> Too warm: above</label> <input class="num" data-k="warm_above" size="3">°C for
        <input class="num" data-k="warm_minutes" type="number" min="1" max="600" size="3"> minutes</div>
      <div class="st-row"><label class="check"><input type="checkbox" data-k="cold_alert"> Freezing: at or below</label> <input class="num" data-k="cold_below" size="3">°C</div>
      <div class="st-row"><label class="check"><input type="checkbox" data-k="garage_alert"> Garage near freezing: at or below</label> <input class="num" data-k="garage_below" size="3">°C</div>
      <div class="st-row"><label class="check">Running low at <input class="num" data-k="low_stock" type="number" min="0" max="48" size="3"> left</label></div>
      <div class="st-row"><label class="check">Fridge reading <select data-k="fridge">${opts(s.fridge)}</select></label>
        <label class="check">Garage reading <select data-k="garage">${opts(s.garage)}</select></label></div>
      <div class="st-row"><label class="check"><input type="checkbox" data-k="pint_on_website"> Pint of the day on the weather website</label>
        <label class="check"><input type="checkbox" data-k="stock_on_website"> List what's in the fridge on its weather page</label></div>
      <p class="muted small">The website also has a Beer Fridge page: choose what it shows in Weather › Weather website. Door openings and drinks taken out appear there a week behind, unless you change that.</p>
    </details>`);
    qa('[data-k]', card).forEach(el => {
      const k = el.dataset.k;
      if (el.type === 'checkbox') el.checked = !!s[k]; else if (el.tagName !== 'SELECT') el.value = s[k];
      el.addEventListener('change', async () => {
        const v = el.type === 'checkbox' ? el.checked : el.tagName === 'SELECT' ? el.value : el.value.trim();
        try { st.data.settings = await api('/api/fridge/settings', {method: 'PUT', body: JSON.stringify({[k]: v})}); toast('Saved'); }
        catch (e) { toast(e.message); }
      });
    });
    return card;
  }

  function setupCard() {
    return h(`<div class="card wide"><h2>🍺 Beer fridge</h2><p class="muted">Add the beer fridge under <b>Extra readings</b> below (it's filled in
      ready if you use the fridge web page) and this shows its temperature, alerts if it gets warm or the door is left open, graphs and records.
      Name a reading “Garage” to see the garage here too.</p></div>`);
  }
})();
