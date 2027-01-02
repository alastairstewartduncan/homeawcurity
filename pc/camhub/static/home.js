'use strict';
// The Today tab: one clear status, "All quiet" or "2 things to check"
// with what they are, and today's events underneath. The Live tab only shows the cameras, so the
// number of things to check is a badge on the Today button.
// The colours of the kinds (person, car, parcel, animal, door, movement) match the timeline.
(function () {
  const KINDS = {
    person: 'Person', vehicle: 'Car', parcel: 'Parcel', animal: 'Animal', door: 'Door',
    motion: 'Movement', bin: 'Bins', alert: 'Alert', health: 'Problem',
  };
  window.HOME_KINDS = KINDS;
  const ICONS = {
    person: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c.8-3.8 3.6-6 7-6s6.2 2.2 7 6"/>',
    vehicle: '<path d="M4 16.5V12l2-5h12l2 5v4.5M4 16.5h16M4 12h16"/><circle cx="7.5" cy="16.5" r="1.8"/><circle cx="16.5" cy="16.5" r="1.8"/>',
    parcel: '<path d="M12 3l8 4v10l-8 4-8-4V7z"/><path d="M4 7l8 4 8-4M12 11v10"/>',
    animal: '<circle cx="7" cy="9" r="1.8"/><circle cx="11" cy="5.8" r="1.8"/><circle cx="16" cy="6.5" r="1.8"/><circle cx="18.5" cy="11" r="1.8"/><path d="M8 17c0-3 2-5.5 4.5-5.5S17 14 17 17c0 2-1.6 3-3 3-1 0-1.5-.6-2-.6s-1 .6-2 .6c-1.3 0-2-1.2-2-3z"/>',
    door: '<rect x="6" y="3" width="12" height="18" rx="1.5"/><circle cx="14.5" cy="12" r="1"/>',
    motion: '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    bin: '<path d="M5 7h14M9 7V4.5h6V7M7 7l1 13h8l1-13M10.5 10.5v6M13.5 10.5v6"/>',
    alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
    health: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
  };
  const icon = (k) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[k] || ICONS.motion}</svg>`;
  window.homeKindIcon = icon;
  const e = (t) => (typeof esc === 'function' ? esc(t) : String(t == null ? '' : t));
  const tm = (iso) => String(iso || '').slice(11, 16);
  const camLabel = (id) => (id && typeof camName === 'function' ? camName(id) : '');

  const tab = document.getElementById('tab-today');
  const liveTab = document.getElementById('tab-live');
  const showing = () => !tab.classList.contains('hidden') || !liveTab.classList.contains('hidden');
  const box = document.createElement('div');
  box.id = 'home-status';
  box.className = 'home-status card hidden';
  box.setAttribute('aria-live', 'polite');
  box.innerHTML = `<div class="hs-top">
      <span class="hs-badge" aria-hidden="true"></span>
      <div class="hs-text"><h1 class="hs-head"></h1><p class="hs-detail"></p></div>
      <div class="hs-actions">
        <div class="hs-climate hidden"></div>
        <button class="hs-seen hidden" title="Mark every alert here as seen">Mark all seen</button>
        <button class="hs-more icon-btn ghost hidden" aria-expanded="true" aria-label="Show or hide the list" title="Show or hide the list">
          <svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
      </div>
    </div>
    <ul class="hs-checks"></ul>`;
  tab.prepend(box);
  // Today's counts (people, cars, parcels, animals) sit along the bottom of the status card.
  const glance = document.getElementById('glance');
  if (glance) box.appendChild(glance);
  // The status lists the health problems, so the separate banner isn't needed on this tab.
  document.body.classList.add('has-home-status');

  let H = null, open = null, loading = false, again = false;

  async function load() {
    if (loading) { again = true; return; }
    loading = true;
    try {
      H = await api('/api/home');
      draw();
      drawEvents();
    } catch (err) { /* the PC can't be reached: the offline bar says so */ }
    loading = false;
    if (again) { again = false; load(); }
  }
  window.loadHome = load;
  window.homeState = () => H;

  let soonTimer = null;
  function soon() { clearTimeout(soonTimer); soonTimer = setTimeout(load, 1500); }
  window.refreshHome = soon;

  function draw() {
    const cams = typeof allCams === 'function' ? allCams() : [];
    box.classList.toggle('hidden', !cams.length && !(H.checks || []).length);
    const check = H.state === 'check';
    box.classList.toggle('needs-check', check);
    box.classList.toggle('quiet', !check);
    $('.hs-badge', box).innerHTML = check
      ? '<svg viewBox="0 0 24 24"><path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/><path d="M12 8.5v4.5M12 16v.5"/></svg>'
      : '<svg viewBox="0 0 24 24"><path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/></svg>';
    $('.hs-head', box).textContent = H.headline;
    $('.hs-detail', box).textContent = H.detail + (H.away && !check ? ' Everyone is out, alerts are on.' : '');
    drawBadge(check ? (H.checks || []).length : 0);
    drawClimate();
    const list = $('.hs-checks', box);
    const checks = H.checks || [];
    if (open === null) open = true;
    const more = $('.hs-more', box);
    more.classList.toggle('hidden', !checks.length);
    more.setAttribute('aria-expanded', String(open));
    list.classList.toggle('hidden', !checks.length || !open);
    $('.hs-seen', box).classList.toggle('hidden', !checks.some(c => c.dismiss));
    list.innerHTML = '';
    for (const c of checks) {
      const li = document.createElement('li');
      li.className = 'hs-check k-' + c.kind;
      const pic = c.clip ? `/api/clips/${encodeURIComponent(c.clip)}/thumb?w=320` : c.picture;
      const cam = camLabel(c.camera);
      li.innerHTML = `<span class="hs-kind">${icon(c.kind)}</span>
        <div class="hs-what"><b>${e(c.title)}</b>
          <span class="muted small">${c.message ? e(c.message) + ' · ' : ''}${e(tm(c.time))}${cam && !String(c.title).startsWith(cam) ? ' · ' + e(cam) : ''}</span></div>
        ${pic ? `<span class="hs-pic" style="background-image:url('${e(pic)}')"></span>` : ''}
        <div class="hs-btns">
          ${c.clip ? '<button class="hs-go">Watch</button>' : c.tab || c.hash ? '<button class="hs-go">Open</button>' : c.picture ? '<button class="hs-go">Picture</button>' : ''}
          ${c.dismiss ? '<button class="hs-ok icon-btn" aria-label="Mark as seen" title="Mark as seen"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7"/></svg></button>' : ''}
        </div>`;
      const go = $('.hs-go', li);
      if (go) go.addEventListener('click', () => openThing(c));
      const pp = $('.hs-pic', li);
      if (pp) pp.addEventListener('click', () => openThing(c));
      const ok = $('.hs-ok', li);
      if (ok) ok.addEventListener('click', () => seen(c.key, li));
      list.appendChild(li);
      // On phones, swipe an alert sideways to mark it as seen (touch.js).
      if (c.dismiss && window.makeSwipeable) {
        window.makeSwipeable(li, {
          left: {label: 'Seen', cls: 'hide', away: true, run: () => seen(c.key)},
          right: {label: 'Seen', cls: 'good', away: true, run: () => seen(c.key)},
        });
      }
    }
  }

  function drawBadge(n) {
    const b = document.querySelector('nav button[data-tab="today"]'); if (!b) return;
    if (n) b.dataset.count = n > 9 ? '9+' : n; else delete b.dataset.count;
    b.setAttribute('aria-label', n ? `Today, ${n} ${n === 1 ? 'thing' : 'things'} to check` : 'Today');
  }

  // ---------- garden temperature (Sonoff sensors), tap for the graphs on Stats ----------
  const THERMO = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M10 13.5V5a2 2 0 1 1 4 0v8.5a4 4 0 1 1-4 0z"/><path d="M12 9v7"/></svg>';
  const SNOW = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5L12 7l2.5-2.5M9.5 19.5L12 17l2.5 2.5"/></svg>';
  function drawClimate() {
    const el = $('.hs-climate', box);
    const list = (H.climate || []).filter(c => c.temperature != null || c.humidity != null);
    el.classList.toggle('hidden', !list.length);
    el.innerHTML = '';
    const deg = (v) => `${Number(v).toFixed(1)}°`;
    for (const c of list) {
      const old = c.age > 30 * 60;
      const b = document.createElement('button');
      b.className = 'hs-temp' + (c.frosty ? ' frosty' : '') + (old ? ' old' : '');
      const bits = [];
      if (c.humidity != null) bits.push(`${Math.round(c.humidity)}%`);
      if (c.low != null && c.high != null) bits.push(`${deg(c.low)} to ${deg(c.high)} today`);
      if (old) bits.push('at ' + new Date(c.t * 1000).toTimeString().slice(0, 5));
      b.title = `${c.name}: ${c.temperature != null ? deg(c.temperature) + 'C' : ''}${c.frosty ? ', frost' : ''}. Tap for the graph.`;
      b.innerHTML = `${c.frosty ? SNOW : THERMO}
        <span class="ht-text"><b>${c.temperature != null ? e(deg(c.temperature)) + '<small>C</small>' : '–'}</b>
          <span class="ht-sub">${e(c.name)}${bits.length ? ' · ' + e(bits.join(' · ')) : ''}</span></span>`;
      b.addEventListener('click', openGarden);
      el.appendChild(b);
    }
  }

  function openGarden() {
    showTab('stats');
    window.scrollPageTop && window.scrollPageTop();
    // Stats draws itself after loading, so wait for the garden card to appear.
    let tries = 0;
    const find = () => {
      const card = document.querySelector('#tab-stats .st-garden');
      if (card) { card.scrollIntoView({behavior: 'smooth', block: 'start'}); return; }
      if (++tries < 20) setTimeout(find, 250);
    };
    setTimeout(find, 150);
  }

  function openThing(c) {
    if (c.clip && window.goToClipFromLive) { window.goToClipFromLive(c.clip); return; }
    if (c.hash && window.openTarget) { window.openTarget(c.hash); return; }
    if (c.tab) { showTab(c.tab); window.scrollPageTop && window.scrollPageTop(); return; }
    if (c.picture) window.open(c.picture, '_blank', 'noopener');
  }

  async function seen(key, li) {
    if (li) li.classList.add('going');
    try {
      H = await api('/api/home/seen', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(key ? {key} : {})});
      draw();
    } catch (err) { toast('Couldn\'t mark it as seen: ' + err.message); if (li) li.classList.remove('going'); }
  }
  $('.hs-seen', box).addEventListener('click', () => seen(null));
  $('.hs-more', box).addEventListener('click', () => { open = !open; draw(); });

  // ---------- today's events ----------
  function drawEvents() {
    const panel = document.getElementById('live-events');
    if (!panel) return;
    const cams = typeof allCams === 'function' ? allCams() : [];
    panel.classList.toggle('hidden', !cams.length);
    $('.le-head h2', panel).textContent = 'Today';
    const list = $('.le-list', panel);
    const events = H.events || [];
    if (!events.length) {
      list.innerHTML = '<p class="muted small">Nothing has happened yet today. Anything seen shows up here.</p>';
      return;
    }
    const multi = cams.length > 1;
    list.innerHTML = '';
    for (const ev of events.slice(0, 30)) {
      const b = document.createElement('button');
      b.className = 'le-item k-' + ev.kind;
      const pic = ev.clip ? `/api/clips/${encodeURIComponent(ev.clip)}/thumb?w=320` : ev.picture;
      const what = ev.alert_title || ev.title || (ev.kind === 'motion' ? 'Something moved' : KINDS[ev.kind]) || 'Something moved';
      const kinds = (ev.kinds && ev.kinds.length ? ev.kinds : [ev.kind]).map(k => KINDS[k] || k).join(', ');
      b.innerHTML = `<span class="le-thumb" ${pic ? `style="background-image:url('${e(pic)}')"` : ''}>${pic ? '' : icon(ev.kind)}</span>
        <span class="le-text"><b>${e(tm(ev.time))} <span class="le-kind"><i></i>${e(kinds)}</span></b>
          <span class="le-what">${e(what)}</span>
          ${multi && ev.camera ? `<span class="muted small">${e(camLabel(ev.camera))}${ev.duration ? ' · ' + e(fmtDur(ev.duration)) : ''}</span>`
            : ev.duration ? `<span class="muted small">${e(fmtDur(ev.duration))}</span>` : ''}</span>`;
      if (ev.clip) b.addEventListener('click', () => window.goToClipFromLive(ev.clip));
      else if (ev.kind === 'door') b.addEventListener('click', () => showTab('doors'));
      else if (ev.picture) b.addEventListener('click', () => window.open(ev.picture, '_blank', 'noopener'));
      else b.disabled = true;
      list.appendChild(b);
    }
  }

  // Anything that happens may change the status: look again shortly after each event.
  const prevEvent = window.onAlertEvent;
  window.onAlertEvent = function (ev) {
    if (prevEvent) prevEvent(ev);
    if (ev && ev.type !== 'heartbeat') soon();
  };
  setInterval(() => { if (showing() && !document.hidden) load(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && showing()) load(); });
  load();
})();
