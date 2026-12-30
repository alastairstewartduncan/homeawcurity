// Your area (area.py): local crime from police.uk, Met Office warnings and wind, sunrise and sunset,
// and Environment Agency flood warnings. Settings > Your area holds the postcode; the Stats tab
// shows what's going on. Uses api, esc and toast from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const when = (iso) => {
    if (!iso) return '';
    const d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleString('en-GB', {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false});
  };
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;
  const LEVEL = {yellow: 'Yellow', amber: 'Amber', red: 'Red'};

  function problems(a) {
    const names = {crime: 'police.uk', warnings: 'Met Office warnings', forecast: 'Met Office forecast', floods: 'Environment Agency'};
    const e = Object.entries(a.errors || {});
    return e.length ? `<p class="warn-box small">${e.map(([k, v]) => `<b>${esc(names[k] || k)}:</b> ${esc(v)}`).join('<br>')}</p>` : '';
  }

  // ---------- Settings > Your area ----------
  window.areaSettingsCard = async function () {
    let a = await api('/api/area');
    const card = h(`<div class="card wide ar-settings"><h2>Your area</h2>
      <p>Local crime, weather warnings, wind and frost, sunrise and sunset, and flood warnings for where you live, from
        free official public data: police.uk, the Met Office and the Environment Agency. Your postcode is looked up once
        to find where it is; after that only that spot on the map (to about 100 m) is used, and nothing about your
        cameras or recordings is ever sent.</p>
      <div class="field"><label for="ar-pc">Postcode</label>
        <span><input id="ar-pc" class="ar-pc" placeholder="e.g. SW1A 1AA" maxlength="9" autocapitalize="characters" value="${esc(a.postcode || '')}">
        <button class="primary ar-save">Save</button></span>
        <div class="hint ar-where">${a.located ? `${esc(a.place || '')}${a.region ? ', ' + esc(a.region) : ''}` : 'Not set yet. Nothing is looked up until it is.'}</div></div>

      <h3>Local crime</h3>
      <label class="check"><input type="checkbox" class="ar-crime" ${a.crime ? 'checked' : ''}> Show crime within a mile, month by month (Stats tab)</label>
      <label class="check"><input type="checkbox" class="ar-crime-alert" ${a.crime_alert ? 'checked' : ''}> Heads-up on the phones when burglaries or vehicle crime clearly go up</label>
      <p class="hint">The police publish each month about 6 to 8 weeks after it ends, so this is never about today.</p>

      <h3>Weather</h3>
      <label class="check"><input type="checkbox" class="ar-weather" ${a.weather ? 'checked' : ''}> Met Office warnings, wind and frost</label>
      <div class="field"><label for="ar-region">Met Office region</label>
        <select id="ar-region" class="ar-region"><option value="">Choose…</option>${a.regions.map(r =>
          `<option value="${esc(r.code)}">${esc(r.name)}</option>`).join('')}</select>
        <div class="hint">Picked from your postcode. Change it if it's wrong.</div></div>
      <div class="field"><label for="ar-level">Tell the phones about</label>
        <select id="ar-level" class="ar-level">
          <option value="yellow">Yellow, amber and red warnings</option>
          <option value="amber">Amber and red warnings</option>
          <option value="red">Red warnings only</option>
          <option value="off">No warnings (still shown on the Stats tab)</option></select></div>
      <div class="field"><label for="ar-wind">Windy when gusts reach (mph)</label>
        <input type="number" id="ar-wind" class="ar-wind" min="15" max="80" step="1" value="${esc(a.wind_mph)}">
        <div class="hint">Motion recordings that start in wind this strong are marked "windy: could be plants or bins moving".
          Without a Met Office key below, a Met Office wind warning counts as windy.</div></div>
      <label class="check"><input type="checkbox" class="ar-hold" ${a.hold_windy ? 'checked' : ''}> Don't alert for movement (not people) while it's windy. It's still recorded.</label>
      <label class="check"><input type="checkbox" class="ar-frost" ${a.frost_forecast ? 'checked' : ''}> "Frost likely tonight" heads-up in the late afternoon, below
        <input type="number" class="ar-frost-below" min="-10" max="5" step="0.5" value="${esc(a.frost_below)}" style="width:5em"> °C (needs the key below)</label>
      <p class="hint">While "Scrape the windscreen" is on (Weather tab), this comes with it as one evening warning, never as a second one.</p>
      <details class="ar-key" ${a.saved.metoffice_key ? 'open' : ''}><summary><b>Met Office forecast key (optional, free)</b></summary>
        <ol class="small">
          <li>Go to <a href="${esc(a.links.datahub)}" target="_blank" rel="noopener">datahub.metoffice.gov.uk</a> and register (free).</li>
          <li>Subscribe to <b>Site Specific Forecast</b> on the free plan (360 calls a day; this uses 24).</li>
          <li>Copy the API key and paste it here.</li>
        </ol>
        <div class="field"><label for="ar-key">API key</label>
          <input type="password" id="ar-key" class="ar-keyin" autocomplete="off" placeholder="Paste the key" value="${a.saved.metoffice_key ? 'saved' : ''}"></div>
        <p class="hint">Gives the hourly wind gusts and the lowest temperature tonight for your spot.</p>
      </details>

      <h3>Floods</h3>
      <label class="check"><input type="checkbox" class="ar-floods" ${a.floods ? 'checked' : ''}> Environment Agency flood warnings within
        <input type="number" class="ar-km" min="1" max="20" step="1" value="${esc(a.flood_km)}" style="width:4em"> km</label>
      <label class="check"><input type="checkbox" class="ar-flood-alerts" ${a.flood_alerts ? 'checked' : ''}> Tell the phones about flood alerts (be prepared) too, not only flood warnings</label>
      <p class="hint">England only. Flood warnings in Scotland come from SEPA, and in Wales from Natural Resources Wales.</p>
      ${problems(a)}
    </div>`);
    q('.ar-region', card).value = a.warn_region || '';
    q('.ar-level', card).value = a.warn_level || 'yellow';
    q('.ar-save', card).addEventListener('click', async (ev) => {
      const b = ev.target; b.disabled = true;
      try {
        const pc = q('.ar-pc', card).value.trim();
        const body = {postcode: pc, crime: q('.ar-crime', card).checked, crime_alert: q('.ar-crime-alert', card).checked,
          weather: q('.ar-weather', card).checked, warn_level: q('.ar-level', card).value,
          wind_mph: Number(q('.ar-wind', card).value), hold_windy: q('.ar-hold', card).checked,
          frost_forecast: q('.ar-frost', card).checked, frost_below: Number(q('.ar-frost-below', card).value),
          metoffice_key: q('.ar-keyin', card).value.trim(),
          floods: q('.ar-floods', card).checked, flood_km: Number(q('.ar-km', card).value),
          flood_alerts: q('.ar-flood-alerts', card).checked};
        // A new postcode picks its own region; otherwise keep what's chosen.
        if (pc.replace(/\s/g, '').toUpperCase() === String(a.postcode || '').replace(/\s/g, '')) body.warn_region = q('.ar-region', card).value;
        a = await api('/api/area', {method: 'PUT', body: JSON.stringify(body)});
        q('.ar-pc', card).value = a.postcode || '';
        q('.ar-region', card).value = a.warn_region || '';
        q('.ar-where', card).textContent = a.located ? `${a.place || ''}${a.region ? ', ' + a.region : ''}` : 'Not set yet. Nothing is looked up until it is.';
        toast(a.located ? 'Saved. Looking up your area now.' : 'Saved');
      } catch (e) { toast(e.message); }
      b.disabled = false;
    });
    return card;
  };

  // ---------- Stats tab: Your area ----------
  function sunLine(a) {
    const t = a.sun && a.sun.today, tm = a.sun && a.sun.tomorrow;
    if (!t || !t.sunrise) return '';
    return `<div class="ar-sun"><span>Sunrise <b>${esc(t.sunrise)}</b></span><span>Sunset <b>${esc(t.sunset)}</b></span>
      <span>Dark from <b>${esc(t.dusk)}</b> to <b>${esc(tm && tm.dawn ? tm.dawn : t.dawn)}</b></span></div>`;
  }

  function weatherHtml(a) {
    const w = a.warnings || [];
    const now = a.now, wind = a.wind || {};
    let out = '';
    if (now) out += `<p class="small">Now: ${now.temp != null ? esc(Math.round(now.temp)) + '°C, ' : ''}wind ${esc(Math.round(now.wind || 0))} mph,
      gusts ${esc(Math.round(now.gust || 0))} mph${wind.windy ? ' <span class="ar-tag warn">Windy: motion alerts marked</span>' : ''}</p>`;
    else if (wind.windy) out += `<p class="small"><span class="ar-tag warn">Windy (${esc(wind.why)}): motion alerts marked</span></p>`;
    if (a.frost) out += `<p class="small">Tonight's low: <b>${esc(Math.round(a.frost.low))}°C</b> around ${esc(a.frost.at)}${a.frost.low < a.frost_below ? ' <span class="ar-tag cold">Frost likely</span>' : ''}</p>`;
    out += w.length ? `<ul class="ar-list">${w.map(x => `<li class="ar-warn ${esc(x.level || 'yellow')}">
        <b>${esc(LEVEL[x.level] || '')} warning: ${esc(x.what || 'weather')}</b>
        ${x.from ? `<span class="muted small">${esc(when(x.from))} to ${esc(when(x.to))}</span>` : ''}
        <a href="${esc(x.link)}" target="_blank" rel="noopener" class="small">Details</a></li>`).join('')}</ul>`
      : (a.weather && a.warn_region ? '<p class="small muted">No Met Office warnings for your region.</p>' : '');
    return out;
  }

  function floodHtml(a) {
    if (!a.england) return '<p class="small muted">Flood warnings here only cover England.</p>';
    const f = a.flood_list || [];
    if (!f.length) return `<p class="small muted">No flood warnings within ${esc(a.flood_km)} km.</p>`;
    return `<ul class="ar-list">${f.map(x => `<li class="ar-flood l${x.level}"><b>${esc(x.severity)}</b> ${esc(x.where)}
      ${x.message ? `<details><summary class="small">What it says</summary><p class="small">${esc(x.message)}</p></details>` : ''}</li>`).join('')}</ul>
      <a href="${esc(a.links.floods)}" target="_blank" rel="noopener" class="small">Check for flooding on GOV.UK</a>`;
  }

  function crimeHtml(a) {
    const c = a.crime_data;
    if (!c) return '<p class="small muted">Getting the crime figures from police.uk…</p>';
    const max = Math.max(1, ...c.trend.map(t => t.total));
    const bars = c.trend.map(t => `<div class="ar-bar" title="${esc(new Date(t.month + '-15').toLocaleDateString('en-GB', {month: 'long', year: 'numeric'}))}: ${t.total} crimes, ${t.burglary} burglaries, ${t['vehicle-crime']} vehicle crimes">
        <span style="height:${Math.round(100 * t.total / max)}%"></span><i style="height:${Math.round(100 * (t.burglary + t['vehicle-crime']) / max)}%"></i>
        <small>${esc(new Date(t.month + '-15').toLocaleDateString('en-GB', {month: 'short'}))}</small></div>`).join('');
    const rows = c.categories.slice(0, 8).map(x => {
      const up = x.usual != null && x.count >= x.usual * 1.5 && x.count - x.usual >= 2;
      const down = x.usual != null && x.count <= x.usual * 0.6 && x.usual - x.count >= 2;
      return `<tr class="${x.watched ? 'watched' : ''}"><td>${esc(x.name)}</td><td><b>${x.count}</b></td>
        <td class="muted small">${x.usual != null ? `usually ${esc(x.usual)}` : ''}${up ? ' <span class="ar-tag warn">up</span>' : down ? ' <span class="ar-tag ok">down</span>' : ''}</td></tr>`;
    }).join('');
    const near = c.near.length ? `<p class="small"><b>Within ${c.near_m} m of home:</b> ${c.near.map(n =>
      `${esc(n.category === 'burglary' ? 'burglary' : 'vehicle crime')} ${esc(n.street.replace(/^On or near /i, 'near ').toLowerCase())} (${n.metres} m)`).join('; ')}</p>`
      : `<p class="small muted">No burglaries or vehicle crime within ${c.near_m} m of home.</p>`;
    return `<p class="small">${esc(c.month_name)}: <b>${plural(c.total, 'crime')}</b> within ${esc(c.radius)}.</p>
      <div class="ar-bars" aria-label="Crimes each month; the darker part is burglary and vehicle crime">${bars}</div>
      <table class="ar-table">${rows}</table>${near}
      <p class="small muted">Locations are approximate (the police move them to the nearest street point for privacy).
        <a href="${esc(a.links.police)}" target="_blank" rel="noopener">police.uk</a></p>`;
  }

  window.areaStatsCard = function (a) {
    if (!a) return null;
    if (!a.located) {
      return h(`<div class="card wide ar-card"><h2>Your area</h2>
        <p class="muted">Add your postcode in Settings &gt; Your area to see local crime, weather warnings, sunrise and sunset,
          and flood warnings here.</p></div>`);
    }
    const card = h(`<div class="card wide ar-card">
      <div class="ar-head"><div><h2>Your area</h2><p class="muted small">${esc(a.postcode)}${a.place ? ' · ' + esc(a.place) : ''}</p></div>
        <button class="ar-refresh" title="Check again now">Check now</button></div>
      ${sunLine(a)}
      <div class="ar-grid">
        ${a.weather ? `<section><h3>Weather</h3>${weatherHtml(a)}</section>` : ''}
        ${a.floods ? `<section><h3>Floods</h3>${floodHtml(a)}</section>` : ''}
        ${a.crime ? `<section class="ar-crime-sec"><h3>Crime</h3>${crimeHtml(a)}</section>` : ''}
      </div>
      ${problems(a)}</div>`);
    q('.ar-refresh', card).addEventListener('click', async (ev) => {
      ev.target.disabled = true; ev.target.textContent = 'Checking…';
      try { const n = await api('/api/area/refresh', {method: 'POST'}); card.replaceWith(window.areaStatsCard(n)); }
      catch (e) { toast(e.message); ev.target.disabled = false; ev.target.textContent = 'Check now'; }
    });
    return card;
  };
})();
