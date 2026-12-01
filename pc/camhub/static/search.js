'use strict';
// Search recordings by description ("man in red coat", "white van", "dog"), run on the PC with a
// local picture-and-words model. A box at the top of the Recordings tab; results show the close-up
// that matched, and open the recording at that moment. Needs app.js and ai.js (goToClip).
(function () {
  const el = (html) => { const d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstElementChild; };
  const wrap = document.getElementById('ask');
  if (!wrap) return;
  const box = el(`<div class="find">
    <form class="ask-form find-form" role="search">
      <input name="q" type="search" placeholder="Find, e.g. man in red coat, white van, dog" autocomplete="off" aria-label="Find recordings by description">
      <select name="days" title="How far back to look"><option value="1">Today and last night</option><option value="7">Last 7 days</option><option value="30" selected>Last 30 days</option><option value="0">Everything</option></select>
      <select name="camera" title="Camera"></select>
      <button class="primary">Find</button>
    </form>
    <div class="find-result hidden" aria-live="polite"></div></div>`);
  wrap.prepend(box);
  const form = box.querySelector('form');
  const out = box.querySelector('.find-result');
  // The AI question box (ai.js) stays underneath, for questions rather than descriptions.
  const askInput = wrap.querySelector('.ask-form:not(.find-form) input');
  if (askInput) askInput.placeholder = 'Or ask the AI, e.g. when did the postman come?';
  const toggle = document.getElementById('ask-toggle');
  if (toggle) { toggle.title = 'Find recordings'; toggle.setAttribute('aria-label', 'Find recordings'); }

  function fillCameras() {
    const sel = form.camera; const was = sel.value;
    const cams = (typeof allCams === 'function' ? allCams() : status.cameras) || [];
    sel.innerHTML = '<option value="">All cameras</option>' + cams.map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('');
    sel.value = was; sel.classList.toggle('hidden', cams.length < 2);
  }
  fillCameras();
  document.querySelector('nav button[data-tab="recordings"]').addEventListener('click', fillCameras);

  const when = (iso) => new Date(iso).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  const kindName = {person: 'Person', vehicle: 'Vehicle', scene: 'Whole picture'};

  async function find(q) {
    out.classList.remove('hidden');
    out.innerHTML = '<div class="muted">Looking through your recordings…</div>';
    const params = new URLSearchParams({q, days: form.days.value});
    if (form.camera.value) params.set('camera', form.camera.value);
    let r;
    try { r = await api('/api/search?' + params); } catch (e) {
      out.innerHTML = `<div class="muted">${esc(e.message)}</div><button class="link find-close">Close</button>`;
      out.querySelector('.find-close').addEventListener('click', () => out.classList.add('hidden'));
      return;
    }
    const n = r.results.length;
    out.innerHTML = `<div class="find-head"><b>${n ? `${n} recording${n === 1 ? '' : 's'} that match “${esc(q)}”` : `Nothing found that matches “${esc(q)}”`}</b>
        <button class="link find-close">Close</button></div>
      ${r.pending ? `<div class="small muted">Still looking through ${r.pending} recording${r.pending === 1 ? '' : 's'}, so more may turn up soon.</div>` : ''}
      ${!n ? '<div class="small muted">Try fewer words, a colour, or a different description (e.g. “person with a bag”, “red car”, “cat”).</div>' : ''}
      <div class="clips find-clips"></div>`;
    out.querySelector('.find-close').addEventListener('click', () => out.classList.add('hidden'));
    const list = out.querySelector('.find-clips');
    for (const c of r.results) {
      const b = el(`<button class="clip find-clip">
          <div class="thumb"><img alt="" loading="lazy"><span class="badge find-match"></span></div>
          <div class="meta"><span></span><span class="muted"></span></div></button>`);
      // The close-up that matched (a person or vehicle); a whole-picture match needs none.
      if (c.kind === 'scene' || c.kind === 'caption' || !c.item) b.querySelector('img').remove();
      else b.querySelector('img').src = `/api/search/items/${c.item}.jpg`;
      b.querySelector('.thumb').style.backgroundImage = `url('/api/clips/${c.id}/thumb?w=480')`;
      b.querySelector('.find-match').textContent = c.match;
      b.querySelector('.find-match').classList.toggle('good', c.match === 'Good match' || c.match === 'Description matches');
      b.querySelector('.meta span').textContent = `${when(c.start)} · ${camName(c.camera)}`;
      b.querySelector('.meta .muted').textContent = kindName[c.kind] || '';
      if (c.caption) b.append(el(`<div class="ai-summary caption">${esc(c.caption)}</div>`));
      b.title = 'Open this recording';
      b.addEventListener('click', () => open(c));
      list.append(b);
    }
  }

  async function open(c) {
    await goToClip(c.id);
    // Jump to the moment that matched.
    const v = document.querySelector('#player video, .player:not(.hidden) video');
    if (v && c.at > 1) {
      const seek = () => { try { v.currentTime = Math.max(0, c.at - 1); } catch (e) { /* not ready */ } };
      if (v.readyState >= 1) seek(); else v.addEventListener('loadedmetadata', seek, {once: true});
    }
  }

  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const q = form.q.value.trim();
    if (q) find(q);
  });

  // ---------- Settings card ----------
  window.searchCard = async function () {
    let s;
    try { s = await api('/api/search/status'); } catch (e) { return el('<div class="card"><h2>Find by description</h2><p class="muted">Not available.</p></div>'); }
    const card = el(`<div class="card"><h2>Find by description</h2>
      <p class="muted" style="margin-top:0">Type what you're looking for at the top of the Recordings tab, such as
        “man in red coat”, “white van” or “dog”, and see the recordings that look like it. It works on this PC
        with a model that understands pictures and words: nothing is sent anywhere.</p>
      <label class="check" style="margin-bottom:12px"><input type="checkbox" class="sr-on"> Look through new recordings so they can be found</label>
      <div class="field"><label>Also look through older recordings from the last (days)</label><input type="number" class="sr-days" min="0" max="365">
        <div class="hint">Done in the background, a few seconds per recording. 0 for all of them.</div></div>
      <p class="small sr-state"></p>
      <div class="toolbar"><button class="sr-now">Look through older recordings now</button></div>
      <h3>Captions</h3>
      <label class="check"><input type="checkbox" class="cap-on"> Write a one-line caption for each recording</label>
      <div class="hint">Such as “Someone in a red coat walked up to the house and left a parcel”. Shown in the
        Recordings list and found by the Find box. Worked out on this PC from who and what was spotted, with the
        same picture-and-words model.</div>
      <p class="small cap-state"></p></div>`);
    const q = (c) => card.querySelector(c);
    q('.sr-on').checked = s.settings.enabled;
    q('.sr-days').value = s.settings.backfill_days;
    q('.sr-state').textContent = !s.available ? (s.error || 'The search model isn\'t installed on this PC. Update to the latest version.')
      : `${s.indexed || 0} recording${s.indexed === 1 ? '' : 's'} can be found${s.pending ? `; ${s.pending} still to look through` : ''}.`;
    const save = async () => {
      try {
        await api('/api/search/settings', {method: 'PUT', body: JSON.stringify({
          enabled: q('.sr-on').checked, backfill_days: parseInt(q('.sr-days').value, 10) || 0})});
        toast('Saved');
      } catch (e) { toast('Could not save: ' + e.message); }
    };
    let cs = null;
    try { cs = await api('/api/captions/status'); } catch (e) { /* older PC */ }
    if (!cs) { q('.cap-on').closest('label').remove(); }
    else {
      q('.cap-on').checked = cs.settings.enabled;
      q('.cap-state').textContent = cs.pending ? `${cs.pending} recording${cs.pending === 1 ? '' : 's'} still to caption.` : '';
      q('.cap-on').addEventListener('change', async () => {
        try {
          await api('/api/captions/settings', {method: 'PUT', body: JSON.stringify({enabled: q('.cap-on').checked})});
          toast('Saved');
        } catch (e) { toast('Could not save: ' + e.message); }
      });
    }
    q('.sr-on').addEventListener('change', save);
    q('.sr-days').addEventListener('change', save);
    q('.sr-now').addEventListener('click', async () => {
      try { const r = await api('/api/search/catch-up', {method: 'POST', body: '{}'}); toast(r.queued ? `Looking through ${r.queued} recording${r.queued === 1 ? '' : 's'}` : 'All caught up'); }
      catch (e) { toast(e.message); }
    });
    return card;
  };
})();
