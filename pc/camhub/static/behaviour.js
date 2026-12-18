'use strict';
// Smart tab cards: suspicious behaviour (trying doors, peering in, crouching by cars, tools at night)
// and the animal and wildlife log. Uses api, esc, toast and goToClipFromLive from app.js; smart.js adds the cards.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const ICONS = {fox: '🦊', cat: '🐈', dog: '🐕', bird: '🐦', badger: '🦡', hedgehog: '🦔', deer: '🦌', squirrel: '🐿️',
    rabbit: '🐇', horse: '🐎', sheep: '🐑', cow: '🐄', other: '🐾'};

  function when(iso) {
    const d = new Date(iso); if (isNaN(d)) return iso || '';
    const today = new Date().toDateString() === d.toDateString();
    return d.toLocaleString([], today ? {hourCycle: 'h23', hour: '2-digit', minute: '2-digit'}
      : {weekday: 'short', day: 'numeric', month: 'short', hourCycle: 'h23', hour: '2-digit', minute: '2-digit'});
  }

  // ---------- suspicious behaviour ----------
  window.behaviourCard = function (data, send) {
    const b = data.settings.behaviour || {};
    const cams = Object.values(data.cameras || {});
    const doors = cams.some(c => (c.spots || []).some(s => s.kind === 'door'));
    const windows = cams.some(c => (c.spots || []).some(s => s.kind === 'window'));
    const card = h(`<div class="card wide smart-card">
      <h2>Suspicious behaviour</h2>
      <p class="muted" style="margin-top:0">Get an alert when someone does something a visitor wouldn't. All worked out on this PC.
        Family stay quiet when "only alert for people it doesn't recognise" is on.</p>
      <label class="check"><input type="checkbox" class="b-on"> Look out for suspicious behaviour</label>
      <div class="b-opts">
        <label class="check"><input type="checkbox" data-k="door_handle"> Someone trying a door's handle</label>
        ${doors ? '' : '<p class="muted small" style="margin:2px 0 6px 26px">Mark your doors first: Door, on the camera\'s picture below.</p>'}
        <label class="check"><input type="checkbox" data-k="peering"> Someone looking in a window</label>
        ${windows ? '' : '<p class="muted small" style="margin:2px 0 6px 26px">Mark your windows first: Window, on the camera\'s picture below.</p>'}
        <label class="check"><input type="checkbox" data-k="crouching"> Someone crouching down by a car</label>
        <label class="check">Someone carrying a knife, bar or bat
          <select class="b-tools"><option value="night">at night</option><option value="always">any time</option><option value="off">never</option></select></label>
        <label class="check">Alert
          <select class="b-when"><option value="always">always, even when someone's home</option><option value="away">only when nobody's home</option></select></label>
        <label class="check">How easily
          <select class="b-sens"><option value="low">only when it's clear</option><option value="normal">normal</option><option value="high">sooner (more alerts)</option></select></label>
      </div>
      ${data.detector_available === false ? '<p class="warn-box">The person detection model isn\'t installed, so this can\'t work yet.</p>' : ''}
    </div>`);
    const save = async (patch) => {
      try { await send('/api/smart/settings', 'PUT', {behaviour: patch}); toast('Saved'); } catch (e) { toast(e.message); }
    };
    const on = q('.b-on', card), opts = q('.b-opts', card);
    on.checked = b.enabled !== false;
    opts.classList.toggle('hidden', !on.checked);
    on.addEventListener('change', () => { opts.classList.toggle('hidden', !on.checked); save({enabled: on.checked}); });
    qa('input[data-k]', card).forEach(i => {
      i.checked = b[i.dataset.k] !== false;
      i.addEventListener('change', () => save({[i.dataset.k]: i.checked}));
    });
    for (const [cls, key, def] of [['.b-tools', 'tools', 'night'], ['.b-when', 'when', 'always'], ['.b-sens', 'sensitivity', 'normal']]) {
      const s = q(cls, card); s.value = b[key] || def;
      s.addEventListener('change', () => save({[key]: s.value}));
    }
    return card;
  };

  // ---------- car security (carwatch.py) ----------
  window.carSecurityCard = function (data, send) {
    const c = data.settings.car_security || {};
    const cams = Object.values(data.cameras || {});
    const spots = cams.some(x => (x.spots || []).some(s => s.kind === 'car'));
    const cars = (data.cars || []).length > 0;
    const card = h(`<div class="card wide smart-card">
      <h2>Car security</h2>
      <p class="muted" style="margin-top:0">Keeps an eye on your own cars on the drive. Your car is one you've added
        under Your cars, or any car parked in a car spot you've marked on the camera's picture. All worked out on this PC.</p>
      <label class="check"><input type="checkbox" class="c-on"> Watch over my cars</label>
      <div class="c-opts">
        ${cars || spots ? '' : '<p class="warn-box">Add your car under Your cars, or mark where it parks (Car spot, on the camera\'s picture below), so it knows which car is yours.</p>'}
        <div><label class="check"><input type="checkbox" data-k="lingering"> Someone hanging around my car for
          <select class="c-secs">${[10, 20, 30, 60, 120].map(n => `<option value="${n}">${n < 60 ? n + ' seconds' : n / 60 + ' min'}</option>`).join('')}</select></label></div>
        <div><label class="check"><input type="checkbox" data-k="moved"> My car being moved or driving off</label></div>
        <div><label class="check">Alert
          <select class="c-when"><option value="night_or_away">at night, or any time nobody's home</option>
            <option value="night">only at night</option><option value="away">only when nobody's home</option>
            <option value="always">always</option></select></label></div>
        <p class="muted small" style="margin:4px 0 0">No alert if family were recognised just before (they're probably driving it).
          "Nobody's home" needs Home and away set up with your phones.</p>
      </div>
    </div>`);
    const save = async (patch) => {
      try { await send('/api/smart/settings', 'PUT', {car_security: patch}); toast('Saved'); } catch (e) { toast(e.message); }
    };
    const on = q('.c-on', card), opts = q('.c-opts', card);
    on.checked = c.enabled !== false;
    opts.classList.toggle('hidden', !on.checked);
    on.addEventListener('change', () => { opts.classList.toggle('hidden', !on.checked); save({enabled: on.checked}); });
    qa('input[data-k]', card).forEach(i => {
      i.checked = c[i.dataset.k] !== false;
      i.addEventListener('change', () => save({[i.dataset.k]: i.checked}));
    });
    const secs = q('.c-secs', card); secs.value = String(c.linger_seconds || 20);
    if (!secs.value) secs.insertAdjacentHTML('beforeend', `<option value="${c.linger_seconds}" selected>${c.linger_seconds} seconds</option>`);
    secs.addEventListener('change', () => save({linger_seconds: +secs.value}));
    const wh = q('.c-when', card); wh.value = c.when || 'night_or_away';
    wh.addEventListener('change', () => save({when: wh.value}));
    return card;
  };

  // ---------- animals and wildlife ----------
  let filter = '';
  window.wildlifeCard = function () {
    const card = h(`<div class="card wide smart-card wildlife-card">
      <h2>Animals and wildlife</h2>
      <p class="muted" style="margin-top:0">Foxes, cats, birds and other visitors, with their pictures. Animals don't set off
        person alerts. Wrong animal? Change it and it learns.</p>
      <div class="wl-body"><p class="muted">Loading…</p></div>
    </div>`);
    load(card);
    return card;
  };

  async function load(card) {
    const body = q('.wl-body', card);
    let d;
    try { d = await api(`/api/wildlife?days=30${filter ? '&species=' + encodeURIComponent(filter) : ''}`); }
    catch (e) { body.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
    const s = d.settings;
    const names = Object.fromEntries(d.species.map(x => [x.id, x.name]));
    body.innerHTML = `
      <div class="wl-summary"></div>
      <div class="wl-list"></div>
      <h3>Settings</h3>
      <label class="check"><input type="checkbox" class="wl-on"> Keep the wildlife log</label>
      <label class="check"><input type="checkbox" class="wl-quiet"> Movement that's only an animal records without an alert</label>
      <p class="muted small" style="margin:10px 0 4px">Alert me when one of these visits:</p>
      <div class="wl-alerts"></div>
      <label class="check">Keep entries for <select class="wl-days">${[7, 30, 90, 180, 365].map(n => `<option value="${n}">${n} days</option>`).join('')}</select></label>
      ${d.closer_look ? '' : '<p class="muted small">The closer-look model isn\'t installed, so foxes, cats and dogs may be mixed up more often.</p>'}`;

    const sum = q('.wl-summary', body);
    if (!d.summary.length) sum.innerHTML = '<p class="muted">No animals seen in the last 30 days.</p>';
    for (const x of d.summary) {
      const chip = h(`<button class="wl-chip ${filter === x.species ? 'active' : ''}" title="Show only ${esc(x.name.toLowerCase())}">
        <span class="wl-ico">${ICONS[x.species] || '🐾'}</span><b>${esc(x.name)}</b>
        <span class="muted small">${x.week} this week · ${x.month} in 30 days${x.night ? ` · ${x.night} at night` : ''}</span></button>`);
      chip.addEventListener('click', () => { filter = filter === x.species ? '' : x.species; load(card); });
      sum.appendChild(chip);
    }

    const list = q('.wl-list', body);
    for (const e of d.entries.slice(0, 60)) {
      const img = e.crop || e.pic;
      const row = h(`<div class="act-row">
        ${img ? `<img class="zoomable" src="/api/wildlife/pics/${encodeURIComponent(img)}" data-full="/api/wildlife/pics/${encodeURIComponent(e.pic || img)}" alt="${esc(names[e.species] || 'Animal')}" loading="lazy">` : '<span class="noimg"></span>'}
        <div><b>${ICONS[e.species] || '🐾'} ${esc(names[e.species] || 'Animal')}${e.count > 1 ? ` × ${e.count}` : ''}</b>
          <div class="muted small">${esc(e.camera_name)} · ${esc(when(e.time))}${e.night ? ' · at night' : ''}</div></div>
        <div class="act-btns">
          <select class="wl-fix" aria-label="What animal was it?">${d.species.map(x => `<option value="${x.id}" ${x.id === e.species ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select>
          ${e.clip ? '<button class="watch">Watch</button>' : ''}
          <button class="danger rm" aria-label="Delete">✕</button></div></div>`);
      q('.wl-fix', row).addEventListener('change', async (ev) => {
        try { await api(`/api/wildlife/${e.id}`, {method: 'PUT', body: JSON.stringify({species: ev.target.value})}); toast('Thanks, noted'); load(card); }
        catch (err) { toast(err.message); }
      });
      const w = q('.watch', row);
      if (w) w.addEventListener('click', () => goToClipFromLive(e.clip));
      q('.rm', row).addEventListener('click', async () => {
        try { await api(`/api/wildlife/${e.id}`, {method: 'DELETE'}); row.remove(); } catch (err) { toast(err.message); }
      });
      list.appendChild(row);
    }

    const put = async (patch) => {
      try { await api('/api/wildlife/settings', {method: 'PUT', body: JSON.stringify(patch)}); toast('Saved'); } catch (e) { toast(e.message); }
    };
    const on = q('.wl-on', body), quiet = q('.wl-quiet', body), days = q('.wl-days', body);
    on.checked = s.enabled; quiet.checked = s.quiet; days.value = String(s.days);
    if (!days.value) days.insertAdjacentHTML('beforeend', `<option value="${s.days}" selected>${s.days} days</option>`);
    on.addEventListener('change', () => put({enabled: on.checked}));
    quiet.addEventListener('change', () => put({quiet: quiet.checked}));
    days.addEventListener('change', () => put({days: +days.value}));
    const al = q('.wl-alerts', body);
    for (const x of d.species) {
      const l = h(`<label class="check wl-alert"><input type="checkbox" value="${x.id}" ${s.alert.includes(x.id) ? 'checked' : ''}> ${ICONS[x.id] || ''} ${esc(x.name)}</label>`);
      q('input', l).addEventListener('change', () => put({alert: qa('input:checked', al).map(i => i.value)}));
      al.appendChild(l);
    }
  }
})();
