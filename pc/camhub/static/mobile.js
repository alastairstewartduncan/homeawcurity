'use strict';
// The phone app's layout: four tabs (Home, Activity, People, More), a Home screen with the live
// picture and one-tap buttons, one box to search or ask on Activity, and a recording page with
// what happened and what you can do under the video. PCs keep their own layout.
(function () {
  const mq = matchMedia('(max-width: 760px)');
  const phone = () => mq.matches;
  const SVG = (p, cls) => `<svg${cls ? ` class="${cls}"` : ''} viewBox="0 0 24 24" aria-hidden="true">${p}</svg>`;
  const e = (t) => esc(t);
  const P = {
    home: '<path d="M4 11l8-6.5 8 6.5"/><path d="M6.5 9.5V19h11V9.5"/><circle cx="12" cy="14" r="2.3"/>',
    activity: '<path d="M4 6h16M4 12h16M4 18h10"/>',
    people: '<circle cx="9" cy="8.5" r="3.2"/><path d="M3 19.5c.7-3.4 3.1-5.5 6-5.5s5.3 2.1 6 5.5"/><path d="M15.5 5.6a3.2 3.2 0 0 1 0 6M17.5 14.3c1.8.7 3 2.6 3.5 5.2"/>',
    away: '<path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/>',
    athome: '<path d="M4 11l8-6.5 8 6.5M6.5 9.5V19h11V9.5"/><path d="M10 19v-4h4v4"/>',
    snap: '<rect x="3" y="6" width="18" height="14" rx="2.5"/><circle cx="12" cy="13" r="3.5"/><path d="M8.5 6l1.5-2.5h4L15.5 6"/>',
    talk: '<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/>',
    listen: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
    light: '<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/>',
    full: '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    star: '<path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/>',
    share: '<path d="M12 15V4M7.5 8.5 12 4l4.5 4.5"/><path d="M5 12v6.5A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5V12"/>',
    photo: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><circle cx="9" cy="10" r="1.8"/><path d="M21 16l-5-5-8 8"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
    send: '<path d="M4 12l16-8-6 16-2.5-6.5z"/>',
    warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
    plate: '<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M7 12h10"/>',
  };
  const haptic = (k) => { try { window.HomeCamera && window.HomeCamera.haptic && window.HomeCamera.haptic(k || 'tick'); } catch (x) { /* older app */ } };

  // ---------- tabs: Home, Activity, People, More ----------
  const PHONE_TABS = {live: ['Home', P.home], recordings: ['Activity', P.activity], seen: ['People', P.people]};
  const TITLES = {live: 'Home', recordings: 'Activity', seen: 'People', smart: 'Smart alerts', stats: 'Stats',
    weather: 'Weather', doors: 'Sensors', ai: 'AI', perf: 'Server', settings: 'Settings'};
  const original = {};
  function labelTabs() {
    for (const [tab, [label, icon]] of Object.entries(PHONE_TABS)) {
      const b = document.querySelector(`nav button[data-tab="${tab}"]`);
      if (!b) continue;
      if (!(tab in original)) original[tab] = b.innerHTML;
      b.innerHTML = phone() ? SVG(icon) + `<span>${label}</span>` : original[tab];
    }
    setTitle();
  }
  // The top bar shows the page's name on phones (the logo stays beside it).
  const brand = document.querySelector('header .brand');
  const title = document.createElement('span');
  title.className = 'phone-title';
  if (brand) brand.appendChild(title);
  function currentTab() {
    const s = document.querySelector('main > section:not(.hidden)');
    return s ? s.id.replace('tab-', '') : 'live';
  }
  function setTitle() { title.textContent = TITLES[currentTab()] || 'A.S.D'; }

  const baseShowTab = window.showTab;
  window.showTab = function (name) {
    baseShowTab(name);
    if (typeof closeQuickPresence === 'function') closeQuickPresence();
    setTitle();
    document.body.dataset.tab = name;
    if (name === 'live') refreshQuick();
  };
  document.body.dataset.tab = currentTab();
  labelTabs();
  mq.addEventListener('change', labelTabs);

  // ---------- Home: one-tap buttons under the live picture ----------
  const live = document.getElementById('live');
  const quick = document.createElement('div');
  quick.className = 'quick-actions phone-only-block';
  quick.setAttribute('role', 'toolbar');
  quick.setAttribute('aria-label', 'Quick buttons');
  if (live) live.after(quick);
  // On phones the buttons sit straight under the first camera's picture (above its timeline).
  function placeQuick() {
    const cam = firstCam();
    // (mobile.css orders the camera's parts so the buttons come straight after the picture.)
    if (phone() && cam) { if (quick.parentElement !== cam) cam.appendChild(quick); }
    else if (live && quick.previousElementSibling !== live) live.after(quick);
  }
  mq.addEventListener('change', placeQuick);
  let light = null;   // {dev, on} the first light or switch in Smart home

  const firstCam = () => document.querySelector('#live > .cam[data-cam]');
  function tile(key, icon, label, sub, cls) {
    return `<button class="qa qa-${key}${cls ? ' ' + cls : ''}" data-q="${key}">${SVG(icon, 'i')}<b>${e(label)}</b>${sub ? `<small>${e(sub)}</small>` : ''}</button>`;
  }
  function drawQuick() {
    const cam = firstCam();
    const pill = document.getElementById('presence-pill');
    const pillText = pill && !pill.classList.contains('hidden') ? pill.textContent : '';
    const home = pill && pill.classList.contains('home');
    const [where, alerts] = pillText ? pillText.split(' · ') : ['', ''];
    const canTalk = cam && !cam.querySelector('.talk').classList.contains('hidden');
    const listening = cam && cam.querySelector('.listen').getAttribute('aria-pressed') === 'true';
    let html = '';
    if (pillText) html += tile('presence', home ? P.athome : P.away, where, alerts, home ? 'is-home' : 'is-away');
    if (cam) {
      html += tile('snap', P.snap, 'Snapshot', 'Save a picture');
      html += canTalk ? tile('talk', P.talk, 'Talk', 'Hold to speak')
        : tile('listen', P.listen, listening ? 'Listening' : 'Listen', listening ? 'Tap to stop' : 'Hear the garden', listening ? 'on' : '');
    }
    if (light) html += tile('light', P.light, light.dev.name || 'Light', light.on == null ? 'Tap to switch' : light.on ? 'On' : 'Off', light.on ? 'on' : '');
    else if (cam) html += tile('full', P.full, 'Full screen', 'Swipe cameras');
    quick.innerHTML = html;
    quick.classList.toggle('hidden', !html);
    const talk = quick.querySelector('.qa-talk');
    if (talk && cam) holdButton(talk, () => { haptic(); cam.talkStart && cam.talkStart(); }, () => cam.talkStop && cam.talkStop());
  }
  quick.addEventListener('click', async (ev) => {
    const b = ev.target.closest('.qa'); if (!b) return;
    const cam = firstCam();
    const q = b.dataset.q;
    if (q === 'talk') return;
    haptic();
    if (q === 'presence') document.getElementById('presence-pill').click();
    else if (q === 'snap' && cam) { cam.querySelector('.snap').click(); toast('Picture saved'); }
    else if (q === 'listen' && cam) { cam.querySelector('.listen').click(); setTimeout(drawQuick, 50); }
    else if (q === 'full' && cam) cam.querySelector('.full').click();
    else if (q === 'light' && light) {
      const want = light.on ? 'off' : 'on';
      b.disabled = true;
      try {
        const r = await api('/api/homelinks/try', {method: 'POST', body: JSON.stringify({device: light.dev, do: want})});
        if (r && r.ok === false) throw new Error(r.message || "It didn't answer");
        light.on = want === 'on';
        toast(`${light.dev.name || 'Light'} ${want}`);
      } catch (err) { toast(`Couldn't switch ${light.dev.name || 'the light'}: ${err.message}`); }
      drawQuick();
    }
  });
  async function findLight() {
    try {
      const h = await api('/api/homelinks');
      const dev = (h.devices || []).find(d => ['sonoff', 'hue', 'home_assistant'].includes(d.kind) && d.enabled !== false);
      if (!dev) { light = null; return; }
      light = {dev, on: light && light.dev.id === dev.id ? light.on : null};
      if (dev.kind === 'sonoff') {
        const s = await api('/api/homelinks/sonoff/state', {method: 'POST', body: JSON.stringify({device: dev})});
        if (s && s.ok && s.state && s.state.on != null) light.on = !!s.state.on;
      }
    } catch (err) { /* older PC, or no smart home: no light button */ }
  }
  let quickBusy = false;
  async function refreshQuick() {
    if (!phone() || quickBusy) { drawQuick(); return; }
    quickBusy = true;
    drawQuick();
    await findLight();
    quickBusy = false;
    drawQuick();
  }
  // Redraw when the cameras are built and when Home/Away changes.
  if (live) new MutationObserver(() => { placeQuick(); drawQuick(); }).observe(live, {childList: true});
  placeQuick();
  const pill = document.getElementById('presence-pill');
  if (pill) new MutationObserver(() => drawQuick()).observe(pill, {childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['class']});
  refreshQuick();

  // ---------- a camera that can't be reached: a short note with a way to fix it ----------
  function camProblems() {
    document.querySelectorAll('#live > .cam[data-cam]').forEach(cam => {
      const why = cam.querySelector('.why');
      let chip = cam.querySelector('.cam-chip');
      const show = why && !why.classList.contains('hidden') && why.textContent.trim();
      if (!show) { if (chip) chip.remove(); return; }
      if (!chip) {
        chip = document.createElement('div');
        chip.className = 'cam-chip';
        chip.innerHTML = `${SVG(P.warn, 'i')}<span>Can't reach the camera</span><button class="cc-fix">Fix</button><button class="cc-why">Why?</button>`;
        cam.querySelector('.video-wrap').appendChild(chip);
        chip.querySelector('.cc-fix').addEventListener('click', (ev) => { ev.stopPropagation(); showTab('settings'); });
        chip.querySelector('.cc-why').addEventListener('click', (ev) => { ev.stopPropagation(); toast(cam.querySelector('.why').textContent); });
      }
    });
  }
  if (live) new MutationObserver(camProblems).observe(live, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class']});

  // ---------- Activity: last night and the timelapses as one row of small cards ----------
  const recTab = document.getElementById('tab-recordings');
  const strips = recTab ? recTab.querySelectorAll(':scope > .ns-strip') : [];
  if (strips.length) {
    const row = document.createElement('div');
    row.className = 'highlights';
    strips[0].before(row);
    strips.forEach(st => row.appendChild(st));
  }

  // ---------- Activity: one box to search or ask ----------
  const ask = document.getElementById('ask');
  if (ask) {
    const one = document.createElement('form');
    one.className = 'one-search';
    one.setAttribute('role', 'search');
    one.innerHTML = `${SVG(P.search, 'i')}<input type="search" name="q" autocomplete="off" enterkeyhint="search"
        placeholder="Search or ask, e.g. when did the postman come?" aria-label="Search or ask about your recordings">
      <button type="submit" class="os-go" aria-label="Search">${SVG(P.send, 'i')}</button>`;
    ask.prepend(one);
    // A question goes to the AI; anything else is a search of what the recordings show.
    const QUESTION = /^(when|who|what|whats|what's|how|did|does|do|was|were|is|are|has|have|why|which|where|any|show me|tell me|can you)\b|\?\s*$/i;
    one.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const q = one.q.value.trim(); if (!q) return;
      one.q.blur();
      const asking = QUESTION.test(q);
      const form = asking ? ask.querySelector('.ask-form:not(.find-form):not(.one-search)') : ask.querySelector('.find-form');
      if (!form || !form.querySelector('input')) { toast('Search needs a newer version on the PC.'); return; }
      ask.classList.toggle('asking', asking);
      form.querySelector('input').value = q;
      if (form.requestSubmit) form.requestSubmit(); else form.querySelector('button').click();
    });
  }

  // ---------- the recording page: what happened, who, and what you can do ----------
  const player = document.getElementById('player');
  const info = document.createElement('div');
  info.className = 'clip-info phone-only-block';
  info.setAttribute('aria-live', 'polite');
  player.querySelector('.player-bar').after(info);

  const LABEL = {person: 'Person', vehicle: 'Car', parcel: 'Parcel', animal: 'Animal', motion: 'Movement'};
  function kindOf(c) {
    if (!c) return 'motion';
    return c.person ? 'person' : c.vehicle ? 'vehicle' : c.parcel ? 'parcel' : c.animal ? 'animal' : 'motion';
  }
  const fmtLong = (iso) => new Date(iso).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});

  window.onClipOpened = function (id, c) {
    const cam = c ? c.camera : clipCamera(id);
    const start = c ? c.start : clipStart(id);
    const kind = kindOf(c);
    const what = c ? (c.summary || c.caption || (c.seen || []).join(', ') || LABEL[kind]) : 'Recording';
    const chips = [];
    for (const s of (c && c.seen) || []) chips.push(`<span class="ci-chip">${SVG(P.people, 'i')}${e(s)}</span>`);
    for (const p of (c && c.plates) || []) chips.push(`<span class="ci-chip">${SVG(P.plate, 'i')}${e(p.plate || p)}</span>`);
    if (c && c.keep) chips.push(`<span class="ci-chip kept">${SVG(P.star, 'i')}Kept</span>`);
    // Other recordings from the same few minutes (another camera, or the moments either side).
    const t0 = new Date(start).getTime();
    const near = (typeof clipList !== 'undefined' ? clipList : [])
      .filter(x => x.id !== id && Math.abs(new Date(x.start).getTime() - t0) <= 5 * 60 * 1000)
      .sort((a, b) => a.start.localeCompare(b.start)).slice(0, 4);
    info.innerHTML = `
      <span class="ci-kind badge kind k-${kind}">${LABEL[kind]}</span>
      <h2 class="ci-title">${e(what)}</h2>
      <p class="ci-meta">${e(camName(cam))} · ${e(fmtLong(start))}${c && c.duration ? ' · ' + e(fmtDur(c.duration)) : ''}</p>
      ${chips.length ? `<div class="ci-chips">${chips.join('')}</div>` : ''}
      ${c ? `<div class="ci-actions">
        <button data-a="keep" class="${c.keep ? 'on' : ''}">${SVG(P.star, 'i')}<span>${c.keep ? 'Kept' : 'Keep'}</span></button>
        <button data-a="share">${SVG(P.share, 'i')}<span>${window.HomeCamera && HomeCamera.shareFile ? 'Share' : 'Save'}</span></button>
        <button data-a="photo">${SVG(P.photo, 'i')}<span>Photo</span></button>
        <button data-a="delete" class="danger">${SVG(P.trash, 'i')}<span>Delete</span></button>
      </div>` : ''}
      ${near.length ? `<h3 class="ci-sub">Same visit</h3><div class="ci-near">${near.map(x => `
        <button class="ci-row" data-id="${e(x.id)}"><span class="ci-thumb" style="background-image:url('/api/clips/${encodeURIComponent(x.id)}/thumb?w=320')"></span>
          <span class="ci-row-text"><b>${e(camName(x.camera))} · ${e(hhmm(new Date(x.start)))}</b>
          <small>${e(x.summary || x.caption || LABEL[kindOf(x)])}</small></span></button>`).join('')}</div>` : ''}`;
  };
  info.addEventListener('click', (ev) => {
    const row = ev.target.closest('.ci-row');
    if (row) { openClip(row.dataset.id); return; }
    const b = ev.target.closest('.ci-actions button'); if (!b) return;
    haptic();
    const a = b.dataset.a;
    if (a === 'keep') document.getElementById('keep').click();
    else if (a === 'delete') document.getElementById('delete').click();
    else if (a === 'photo') document.getElementById('view-photo').click();
    else if (a === 'share') {
      const url = new URL(document.getElementById('download').getAttribute('href'), location.href).href;
      if (window.HomeCamera && typeof HomeCamera.shareFile === 'function') { HomeCamera.shareFile(url); toast('Getting the video ready to share…'); }
      else document.getElementById('download').click();
    }
  });

  // ---------- Settings › Updates and look: fingerprint unlock (phone app only) ----------
  window.lockCard = function () {
    const app = window.HomeCamera;
    if (!app || typeof app.lockInfo !== 'function') return null;
    let st = {};
    try { st = JSON.parse(app.lockInfo()); } catch (x) { return null; }
    const card = document.createElement('div');
    card.className = 'card lock-card';
    card.innerHTML = `<h2>Fingerprint unlock</h2>
      <label class="check lk-row"><input type="checkbox" class="lk-on" ${st.on ? 'checked' : ''} ${st.available ? '' : 'disabled'}>
        Ask for your fingerprint or face when the app opens</label>
      <p class="muted small lk-note">${st.available
        ? 'Keeps your cameras private if someone else picks up your phone. You can use the phone\'s PIN instead.'
        : e(st.why || 'Set up a fingerprint, face or screen lock on this phone first, in the phone\'s own Settings.')}</p>`;
    const box = card.querySelector('.lk-on');
    box.addEventListener('change', () => {
      // The app checks it's really you before turning it on or off, then calls lockChanged.
      const want = box.checked;
      box.checked = !want;
      app.setLock(want);
    });
    window.lockChanged = (on) => { box.checked = !!on; toast(on ? 'Fingerprint unlock is on' : 'Fingerprint unlock is off'); };
    return card;
  };
})();
