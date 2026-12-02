// Car tax and MOT (vehicleinfo.py): what the DVLA and DVSA hold about a number plate the camera read.
// Shows on the Who's been page for a vehicle, on recordings with a plate (Car button), and in
// Settings > Car tax and MOT, where the keys go. Uses $, $$, api, esc and toast from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (sel, el) => el.querySelector(sel);
  const fmtDate = (s) => {
    if (!s) return '';
    const d = new Date(String(s).slice(0, 10) + 'T12:00:00');
    return isNaN(d) ? String(s) : d.toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  };
  const pretty = (p) => { p = String(p || ''); return p.length === 7 ? p.slice(0, 4) + ' ' + p.slice(4) : p; };
  let settings = null;
  async function getSettings() {
    if (!settings) settings = await api('/api/vehicle-info').catch(() => null);
    return settings;
  }

  function badge(ok, text) {
    return `<span class="vi-badge ${ok === true ? 'ok' : ok === false ? 'bad' : ''}">${esc(text)}</span>`;
  }

  function taxBadge(i) {
    const t = (i.tax || '').toLowerCase();
    if (!t) return '';
    if (t === 'taxed') return badge(true, `Taxed${i.tax_due ? ' until ' + fmtDate(i.tax_due) : ''}`);
    if (t === 'untaxed') return badge(false, `Not taxed${i.tax_due ? ' (was due ' + fmtDate(i.tax_due) + ')' : ''}`);
    if (t === 'sorn') return badge(null, 'SORN: declared off the road');
    return badge(null, 'Tax: ' + i.tax);
  }

  function motBadge(i) {
    const m = (i.mot || '').toLowerCase();
    if (!m) return '';
    if (m === 'valid') return badge(true, `MOT until ${fmtDate(i.mot_expiry)}`);
    if (m === 'not valid') return badge(false, `No valid MOT${i.mot_expiry ? ' (ran out ' + fmtDate(i.mot_expiry) + ')' : ''}`);
    if (m.includes('no details') || m.includes('no results')) return badge(null, 'No MOT needed yet');
    return badge(null, 'MOT: ' + i.mot);
  }

  // Safety recalls: this vehicle's own recall status (MOT history) and the DVSA's recalls for its model.
  function recallBadge(i) {
    if (i.recall === 'yes') return badge(false, 'Safety recall not yet fixed');
    if (i.recall === 'no') return badge(true, 'No outstanding recall');
    if (i.recall === 'unknown') return badge(null, 'Recall status not shared by the maker');
    return '';
  }

  function recallsHtml(i) {
    const list = i.recalls || [];
    if (!list.length) return '';
    const years = (r) => r.from && r.to ? (r.from === r.to ? `built ${r.from}` : `built ${r.from} to ${r.to}`) : r.from ? `built from ${r.from}` : '';
    const rows = list.map(r => `<li><b>${esc(r.concern || 'Safety recall')}</b>
      <span class="muted small">${[r.date && fmtDate(r.date), years(r), r.ref].filter(Boolean).map(esc).join(' · ')}</span>
      ${r.defect ? `<div class="small">${esc(r.defect)}</div>` : ''}
      ${r.remedy ? `<div class="small muted">Fix: ${esc(r.remedy)}</div>` : ''}</li>`).join('');
    const note = i.recall === 'no' ? 'The DVSA says this vehicle has none outstanding, so these are fixed or don\'t apply to it.'
      : i.recall === 'yes' ? 'This vehicle has at least one that hasn\'t been fixed.'
      : 'These are for the make and model built around that year; the maker can say from the VIN which apply to this one.';
    return `<details class="vi-history vi-recalls" ${i.recall === 'yes' ? 'open' : ''}><summary>Recalls for this model (${list.length})</summary>
      <p class="muted small">${note}</p><ul>${rows}</ul></details>`;
  }

  function historyHtml(hist) {
    if (!hist || !hist.tests || !hist.tests.length) return '';
    const rows = hist.tests.slice(0, 8).map(t => {
      const fails = t.defects.filter(d => !['ADVISORY', 'MINOR', 'USER ENTERED'].includes(d.type));
      const adv = t.defects.filter(d => ['ADVISORY', 'MINOR'].includes(d.type));
      return `<li><b>${esc(fmtDate(t.date))}</b> ${t.result === 'PASSED' ? badge(true, 'Pass') : badge(false, 'Fail')}
        ${t.miles ? `<span class="muted">${t.miles.toLocaleString('en-GB')} miles</span>` : ''}
        ${fails.length || adv.length ? `<ul class="vi-defects">${fails.map(d => `<li class="bad">${esc(d.text)}${d.dangerous ? ' (dangerous)' : ''}</li>`).join('')}${adv.map(d => `<li>${esc(d.text)}</li>`).join('')}</ul>` : ''}</li>`;
    }).join('');
    return `<details class="vi-history"><summary>MOT history (${hist.tests.length} test${hist.tests.length === 1 ? '' : 's'})</summary><ul>${rows}</ul></details>`;
  }

  function linksHtml(i) {
    const L = i.links || {};
    return `<div class="vi-links">
      ${L.mot ? `<a href="${esc(L.mot)}" target="_blank" rel="noopener">MOT history on GOV.UK</a>` : ''}
      ${L.tax ? `<a href="${esc(L.tax)}" target="_blank" rel="noopener">Tax check on GOV.UK</a>` : ''}
      ${L.recalls ? `<a href="${esc(L.recalls)}" target="_blank" rel="noopener">Recalls on GOV.UK</a>` : ''}
      ${L.value ? `<a href="${esc(L.value)}" target="_blank" rel="noopener" class="vi-value" title="Parkers has no way for apps to ask for a valuation, so this opens their free valuation page. The plate is copied, ready to paste.">Value on Parkers</a>` : ''}
    </div>`;
  }

  // The details for one plate, as HTML.
  function infoHtml(i) {
    if (i.off) return `<p class="muted small">Car tax and MOT lookups are off. Add a free DVLA key in Settings &gt; Car tax and MOT.</p>${linksHtml(i)}`;
    if (i.error) return `<p class="muted small">Couldn't look up ${esc(pretty(i.plate))}: ${esc(i.error)}</p>${linksHtml(i)}`;
    if (!i.found) return `<p class="muted small">The DVLA has no vehicle with the plate ${esc(pretty(i.plate))}. The plate may have been misread.</p>${linksHtml(i)}`;
    const hist = i.history || {};
    const name = [i.colour || hist.colour, i.make || hist.make, hist.model].filter(Boolean).join(' ');
    const facts = [i.year && `${i.year}`, i.fuel, i.engine_cc && `${i.engine_cc} cc`,
      hist.miles && `${hist.miles.toLocaleString('en-GB')} miles at last MOT`].filter(Boolean).join(' · ');
    return `<div class="vi-name"><b>${esc(name || 'Vehicle')}</b> <span class="plate">${esc(pretty(i.plate))}</span>${i.pretend ? ' <span class="vi-badge">Pretend</span>' : ''}</div>
      ${facts ? `<div class="muted small">${esc(facts)}</div>` : ''}
      <div class="vi-badges">${taxBadge(i)}${motBadge(i)}
        ${recallBadge(i)}
        ${i.export ? badge(null, 'Marked for export') : ''}</div>
      ${recallsHtml(i)}
      ${historyHtml(hist)}
      ${linksHtml(i)}
      <div class="muted small">From the ${i.pretend ? 'pretend lookup (made up, for trying it)' : (i.sources || []).map(s => s === 'mot' ? 'DVSA' : 'DVLA').join(' and ')}${i.checked ? ', checked ' + esc(new Date(i.checked).toLocaleString('en-GB', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false})) : ''}.</div>`;
  }

  function wireLinks(el, plate) {
    el.querySelectorAll('.vi-value').forEach(a => a.addEventListener('click', () => {
      try { navigator.clipboard.writeText(pretty(plate)); toast(`${pretty(plate)} copied: paste it into Parkers`); } catch (e) { /* no clipboard */ }
    }));
  }

  // A box with the tax and MOT for this plate, filled in when the answer arrives.
  window.vehicleInfoBox = function (plate) {
    const box = h(`<div class="vi-box"><h3>Tax and MOT</h3><div class="vi-body muted small">Looking up ${esc(plate)}…</div></div>`);
    const body = q('.vi-body', box);
    api(`/api/vehicle-info/plate/${encodeURIComponent(plate)}`).then(i => {
      body.classList.remove('muted', 'small');
      body.innerHTML = infoHtml(i);
      wireLinks(body, i.plate || plate);
    }).catch(e => { body.textContent = 'Couldn\'t look it up: ' + e.message; });
    return box;
  };

  // ---- recordings: a Car button when a plate was read in it ----
  const btn = $('#car-info');
  let forClip = null, clipInfo = null;
  let clipVan = null;
  window.vehicleInfoForClip = async function (id) {
    if (!btn) return;
    btn.classList.add('hidden'); forClip = id; clipInfo = null; clipVan = null;
    const [s, van] = await Promise.all([getSettings(),
      api(`/api/companies/van?clip=${encodeURIComponent(id)}`).then(r => r.van).catch(() => null)]);
    if (forClip !== id) return;
    clipVan = van;
    if (!s && !van) return;
    try {
      const r = s ? await api(`/api/vehicle-info/clip/${encodeURIComponent(id)}`).catch(() => ({vehicles: []})) : {vehicles: []};
      if (forClip !== id || (!r.vehicles.length && !clipVan)) return;
      clipInfo = r.vehicles;
      const warn = r.vehicles.some(v => (v.warnings || []).length) || (clipVan && ((clipVan.company && clipVan.company.flag === 'closed') || (clipVan.waste && ['expired', 'bad_number', 'missing'].includes(clipVan.waste.flag))));
      btn.classList.toggle('warn', warn);
      q('span', btn).textContent = r.vehicles.length > 1 ? `Cars (${r.vehicles.length})` : r.vehicles.length ? 'Car' : 'Van';
      btn.classList.remove('hidden');
    } catch (e) { /* no car details */ }
  };
  if (btn) btn.addEventListener('click', () => {
    if (!clipInfo) return;
    const sheet = h(`<div class="vi-sheet" role="dialog" aria-label="Car tax and MOT"><div class="vi-sheet-inner">
      <div class="vi-sheet-head"><b>${clipInfo.length ? 'Car tax and MOT' : 'Writing on the van'}</b><button class="icon-btn ghost vi-close" aria-label="Close">✕</button></div>
      ${clipInfo.map(i => `<div class="vi-box">${infoHtml(i)}</div>`).join('')}
      ${clipVan && window.vanHtml ? `<div class="vi-box"><h3>Writing on the van</h3>${window.vanHtml(clipVan)}</div>` : ''}</div></div>`);
    clipInfo.forEach(i => wireLinks(sheet, i.plate));
    const close = () => sheet.remove();
    q('.vi-close', sheet).addEventListener('click', close);
    sheet.addEventListener('click', (e) => { if (e.target === sheet) close(); });
    $('#player').appendChild(sheet);
  });

  // ---- Settings > Car tax and MOT ----
  window.vehicleInfoCard = async function () {
    const s = settings = await api('/api/vehicle-info');
    const saved = (k) => s.saved[k] ? 'saved' : '';
    const card = h(`<div class="card wide vi-settings">
      <h2>Car tax and MOT</h2>
      <p>When a vehicle stops on your property and its number plate is read clearly, it's looked up with the
        official government services: make, colour and year, whether it's taxed, and its MOT. Add the MOT
        history service too for the model, mileage, failures and advisories. The answer shows on the vehicle
        alert, in Who's been and on the recording (Car button). Only the number plate is sent, nothing else.
        Each plate is looked up at most once a day. Your own cars aren't looked up.</p>
      <p class="vi-status ${s.on ? 'ok-box' : 'warn-box'}">${s.on ? (s.pretend ? 'On, with pretend answers (made up, for trying it).' : `On: ${[s.dvla && 'DVLA', s.mot && 'MOT history'].filter(Boolean).join(' and ')}.`) : 'Off until a DVLA key is added below (or turn on pretend answers to try it).'}
        ${s.last_error ? `<br><b>Last problem:</b> ${esc(s.last_error)}` : ''}</p>
      <label class="check"><input type="checkbox" class="vi-enabled" ${s.enabled ? 'checked' : ''}> Look up tax and MOT for number plates read</label>
      <label class="check"><input type="checkbox" class="vi-pretend" ${s.pretend ? 'checked' : ''}> Pretend answers (to try it without a key; nothing is sent)</label>
      <label class="check"><input type="checkbox" class="vi-recalls" ${s.recall_list !== false ? 'checked' : ''}> List the safety recalls for the make and model</label>
      <p class="muted small">Safety recalls: with the MOT history service (step 2) each vehicle shows whether it has a recall that hasn't been fixed.
        The DVSA's list of every recall is also downloaded to this PC once a week (nothing about you is sent) and matched to the make, model and year.
        ${s.recall_status ? (s.recall_status.have ? `The list has ${s.recall_status.count.toLocaleString('en-GB')} recalls${s.recall_status.updated ? ', downloaded ' + esc(new Date(s.recall_status.updated).toLocaleDateString('en-GB', {day: 'numeric', month: 'short'})) : ''}.` : 'The list downloads with the first lookup.') + (s.recall_status.error ? ' ' + esc(s.recall_status.error) + '.' : '') : ''}</p>

      <h3>1. DVLA key (tax, MOT status, make, colour, year)</h3>
      <ol class="small vi-steps">
        <li>Go to <a href="${esc(s.register.dvla)}" target="_blank" rel="noopener">register-for-ves.driver-vehicle-licensing.api.gov.uk</a> and fill in the form. Choose that you're an individual, and say it's for a home security camera that looks up vehicles parked on your property.</li>
        <li>The DVLA emails you an API key, usually within a few working days. It's free.</li>
        <li>Paste the key here.</li>
      </ol>
      <div class="field"><label>DVLA API key</label><input type="password" class="vi-dvla" autocomplete="off" placeholder="Paste the key" value="${saved('dvla_key')}"></div>

      <details class="vi-mot" ${s.mot ? 'open' : ''}><summary><b>2. MOT history (optional: model, mileage, failures, advisories)</b></summary>
      <ol class="small vi-steps">
        <li>Go to <a href="${esc(s.register.mot)}" target="_blank" rel="noopener">documentation.history.mot.api.gov.uk</a> and press <b>Register for an API key</b>. You need your name, email and address. It's free.</li>
        <li>The DVSA checks it (up to 5 working days) and emails you a <b>client ID</b>, <b>client secret</b>, <b>API key</b> and <b>token URL</b>.</li>
        <li>Paste all four here. The client secret runs out after 2 years, and the API key stops if it isn't used for 90 days.</li>
      </ol>
      <div class="field"><label>Client ID</label><input type="password" class="vi-mid" autocomplete="off" value="${saved('mot_client_id')}"></div>
      <div class="field"><label>Client secret</label><input type="password" class="vi-msec" autocomplete="off" value="${saved('mot_client_secret')}"></div>
      <div class="field"><label>API key</label><input type="password" class="vi-mkey" autocomplete="off" value="${saved('mot_api_key')}"></div>
      <div class="field"><label>Token URL</label><input type="text" class="vi-murl" placeholder="https://login.microsoftonline.com/…/oauth2/v2.0/token" value="${esc(s.mot_token_url || '')}"></div>
      </details>

      <div class="smart-opts"><button class="primary vi-save">Save</button></div>
      <h3>Try a number plate</h3>
      <div class="vi-try"><input class="vi-plate" placeholder="e.g. AB12 CDE" maxlength="10" autocapitalize="characters"><button class="vi-go">Look up</button></div>
      <div class="vi-result"></div>
      <p class="muted small">${s.remembered} plate${s.remembered === 1 ? '' : 's'} remembered for a day. Car values: Parkers has no way for apps to ask, so each car has a "Value on Parkers" link that opens their free valuation page with the plate copied.</p>
    </div>`);
    const val = (c) => { const v = q(c, card).value.trim(); return v; };
    q('.vi-save', card).addEventListener('click', async () => {
      try {
        const body = {enabled: q('.vi-enabled', card).checked, pretend: q('.vi-pretend', card).checked,
          recall_list: q('.vi-recalls', card).checked,
          dvla_key: val('.vi-dvla'), mot_client_id: val('.vi-mid'), mot_client_secret: val('.vi-msec'),
          mot_api_key: val('.vi-mkey'), mot_token_url: val('.vi-murl')};
        settings = await api('/api/vehicle-info', {method: 'PUT', body: JSON.stringify(body)});
        toast('Saved');
        const st = q('.vi-status', card);
        st.className = 'vi-status ' + (settings.on ? 'ok-box' : 'warn-box');
        st.textContent = settings.on ? (settings.pretend ? 'On, with pretend answers (made up, for trying it).' : `On: ${[settings.dvla && 'DVLA', settings.mot && 'MOT history'].filter(Boolean).join(' and ')}.`) : 'Off until a DVLA key is added above (or turn on pretend answers to try it).';
      } catch (e) { toast(e.message); }
    });
    const go = async () => {
      const plate = q('.vi-plate', card).value.replace(/[^A-Za-z0-9]/g, '');
      if (plate.length < 2) { toast('Type a number plate first'); return; }
      const out = q('.vi-result', card);
      out.innerHTML = '<p class="muted small">Looking it up…</p>';
      try {
        const i = await api(`/api/vehicle-info/plate/${encodeURIComponent(plate)}?fresh=1`);
        out.innerHTML = `<div class="vi-box">${infoHtml(i)}</div>`;
        wireLinks(out, i.plate || plate);
      } catch (e) { out.innerHTML = `<p class="warn-box">${esc(e.message)}</p>`; }
    };
    q('.vi-go', card).addEventListener('click', go);
    q('.vi-plate', card).addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    return card;
  };
})();
