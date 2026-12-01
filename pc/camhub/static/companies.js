// Company check (companies.py): the writing read on a van that stopped, and whether the business it
// names is a registered, active company on Companies House. Shows in Who's been for a vehicle, on
// recordings (Car / Van button, with vehinfo.js) and in Settings > Company check, where the key goes.
// Uses $, api, esc and toast from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (sel, el) => el.querySelector(sel);
  const fmtDate = (s) => {
    if (!s) return '';
    const d = new Date(String(s).slice(0, 10) + 'T12:00:00');
    return isNaN(d) ? String(s) : d.toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  };
  const phone = (p) => p.length === 11 ? (p.startsWith('07') || p.startsWith('01') && p[2] !== '1' ? p.slice(0, 5) + ' ' + p.slice(5) : p.slice(0, 3) + ' ' + p.slice(3, 7) + ' ' + p.slice(7)) : p;
  const badge = (ok, text) => `<span class="vi-badge ${ok === true ? 'ok' : ok === false ? 'bad' : ''}">${esc(text)}</span>`;

  // A Companies House answer, as HTML.
  function companyHtml(c) {
    if (!c) return '';
    if (c.off) return `<p class="muted small">Company check is off. Add a free Companies House key in Settings &gt; Company check.</p>`;
    if (c.error) return `<p class="muted small">Couldn't check ${esc(c.name)}: ${esc(c.error)}</p>`;
    const b = c.best;
    const flag = c.flag === 'ok' ? badge(true, 'Registered and active') : c.flag === 'late' ? badge(null, 'Active, filings overdue')
      : c.flag === 'closed' ? badge(false, b ? b.status_words : 'Closed') : badge(null, 'Not a registered company');
    const facts = b ? [b.type, b.number && 'No. ' + b.number, b.started && 'Started ' + fmtDate(b.started),
      b.does, b.address].filter(Boolean) : [];
    const others = (c.others || []).length ? `<details class="vi-history"><summary>Other companies with similar names (${c.others.length})</summary><ul>
      ${c.others.map(o => `<li><b>${esc(o.name)}</b> <span class="muted small">${esc([o.status_words, o.number, o.address].filter(Boolean).join(' · '))}</span></li>`).join('')}</ul></details>` : '';
    return `<div class="vi-badges">${flag}${c.pretend ? badge(null, 'Pretend') : ''}${b && b.insolvency_history ? badge(null, 'Has been insolvent before') : ''}</div>
      <p class="small" style="margin:4px 0">${esc(c.verdict || '')}</p>
      ${facts.length ? `<div class="muted small">${esc(facts.join(' · '))}</div>` : ''}
      ${others}
      <div class="vi-links"><a href="${esc(c.link)}" target="_blank" rel="noopener">Search Companies House</a>${b && b.number ? `<a href="https://find-and-update.company-information.service.gov.uk/company/${encodeURIComponent(b.number)}" target="_blank" rel="noopener">Company page</a>` : ''}</div>`;
  }

  // The writing read on a van, with its Companies House check.
  window.vanHtml = function (v) {
    if (!v) return '';
    const names = v.names || [];
    const bits = [];
    if (names.length) bits.push(`<div class="vi-name"><b>${esc(names[0])}</b>${names.length > 1 ? ` <span class="muted small">(also read: ${esc(names.slice(1).join(', '))})</span>` : ''}</div>`);
    const contact = [...(v.phones || []).map(p => `<a href="tel:${esc(p)}">${esc(phone(p))}</a>`),
      ...(v.websites || []).map(w => esc(w))];
    if (contact.length) bits.push(`<div class="small">${contact.join(' · ')}</div>`);
    if (v.company) bits.push(companyHtml(v.company));
    else if (names.length) bits.push('<p class="muted small">Not checked on Companies House.</p>');
    bits.push(`<div class="muted small">Read on this PC from the recording${v.time ? ', ' + esc(new Date(v.time).toLocaleString('en-GB', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false})) : ''}. Writing can be misread.</div>`);
    return bits.join('');
  };

  // Who's been: a box with the writing on this vehicle, if any was read.
  window.vanBox = function (plate, sightingIds) {
    const box = h('<div class="vi-box hidden"><h3>Writing on the van</h3><div class="vi-body"></div></div>');
    const ids = (sightingIds || []).slice(0, 100).join(',');
    api(`/api/companies/van?plate=${encodeURIComponent(plate || '')}&sightings=${encodeURIComponent(ids)}`).then(r => {
      if (!r.van) return;
      q('.vi-body', box).innerHTML = window.vanHtml(r.van);
      box.classList.remove('hidden');
    }).catch(() => { /* older PC */ });
    return box;
  };

  // ---- Settings > Company check ----
  window.companyCard = async function () {
    const s = await api('/api/companies');
    const status = (s) => s.on ? (s.pretend ? 'On, with pretend answers (made up, for trying it).' : 'On.') : 'Off until a Companies House key is added below (or turn on pretend answers to try it).';
    const card = h(`<div class="card wide vi-settings">
      <h2>Company check (vans)</h2>
      <p>When a van stops on your property, the writing on it (business name, phone number, website) is read on this PC.
        The business name is then checked on Companies House: whether it's a registered company, whether it's still active,
        when it started, where it's based and whether its accounts are late. It shows on the parked vehicle alert, in Who's been
        and on the recording. Only the name read off the van is sent, never a picture.</p>
      <p class="muted small">Lots of genuine tradespeople are sole traders, who aren't on Companies House, so "not a registered company"
        isn't a warning on its own. A name that matches a dissolved company is the one to look at twice.</p>
      <p class="vi-status ${s.on ? 'ok-box' : 'warn-box'}">${status(s)}${s.last_error ? `<br><b>Last problem:</b> ${esc(s.last_error)}` : ''}</p>
      <label class="check"><input type="checkbox" class="co-enabled" ${s.enabled ? 'checked' : ''}> Check business names on Companies House</label>
      <label class="check"><input type="checkbox" class="co-vans" ${s.read_vans ? 'checked' : ''}> Read the writing on vehicles that stop</label>
      <label class="check"><input type="checkbox" class="co-pretend" ${s.pretend ? 'checked' : ''}> Pretend answers (to try it without a key; nothing is sent)</label>
      <h3>Companies House key (free)</h3>
      <ol class="small vi-steps">
        <li>Go to <a href="${esc(s.register)}" target="_blank" rel="noopener">developer.company-information.service.gov.uk</a> and create an account (email and password).</li>
        <li>Press <b>Create an application</b>, give it a name such as "Home camera", and choose <b>Live</b>.</li>
        <li>Press <b>Create new key</b>, choose <b>REST</b>, and copy the API key it shows. It's free and works straight away.</li>
        <li>Paste the key here.</li>
      </ol>
      <div class="field"><label>Companies House API key</label><input type="password" class="co-key" autocomplete="off" placeholder="Paste the key" value="${s.saved ? 'saved' : ''}"></div>
      <div class="smart-opts"><button class="primary co-save">Save</button></div>
      <h3>Check a business name</h3>
      <div class="vi-try"><input class="co-name" placeholder="e.g. Smith & Sons Plumbing" maxlength="100"><button class="co-go">Check</button></div>
      <div class="co-result"></div>
      <p class="muted small">${s.vans} van${s.vans === 1 ? '' : 's'} read so far.</p>
    </div>`);
    q('.co-save', card).addEventListener('click', async () => {
      try {
        const r = await api('/api/companies', {method: 'PUT', body: JSON.stringify({
          enabled: q('.co-enabled', card).checked, read_vans: q('.co-vans', card).checked,
          pretend: q('.co-pretend', card).checked, api_key: q('.co-key', card).value.trim()})});
        toast('Saved');
        const st = q('.vi-status', card);
        st.className = 'vi-status ' + (r.on ? 'ok-box' : 'warn-box');
        st.textContent = status(r);
      } catch (e) { toast(e.message); }
    });
    const go = async () => {
      const name = q('.co-name', card).value.trim();
      if (name.length < 3) { toast('Type a business name first'); return; }
      const out = q('.co-result', card);
      out.innerHTML = '<p class="muted small">Checking…</p>';
      try {
        const c = await api(`/api/companies/check?fresh=1&name=${encodeURIComponent(name)}`);
        out.innerHTML = `<div class="vi-box">${companyHtml(c)}</div>`;
      } catch (e) { out.innerHTML = `<p class="warn-box">${esc(e.message)}</p>`; }
    };
    q('.co-go', card).addEventListener('click', go);
    q('.co-name', card).addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    return card;
  };
})();
