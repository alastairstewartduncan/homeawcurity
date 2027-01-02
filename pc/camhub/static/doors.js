'use strict';
// Sensors tab: room temperatures (rooms.py), and door, window, gate and letterbox sensors and the path
// motion sensor (doors.py), all Zigbee. Also strips on the Live tab: the rooms, and "All shut" or what's open.
// Tapping either opens this tab.
// Uses $, $$, api, esc, toast, hhmm, showTab and goToClipFromLive from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  let D = null;          // what /api/doors returned
  let log = [];
  let editing = null;    // sensor being edited
  let wrap = null;
  let pairTimer = null;
  let autoPaired = false;               // pairing opened by itself once, for the first sensors
  let graph = {id: '', hours: 24, end: 0, data: null};
  const ROOM_NAMES = ['Living room', 'Kitchen', 'Hall', 'Dining room', 'Main bedroom', 'Bedroom 2', 'Bedroom 3',
    'Bathroom', 'Landing', 'Office', 'Utility', 'Loft', 'Garage'];

  const KINDS = [['door', 'Door'], ['window', 'Window'], ['gate', 'Gate'], ['letterbox', 'Letterbox flap'],
    ['path', 'Path motion (checks with the camera)'], ['motion', 'Motion']];
  const ALERTS = [['on', 'When alerts are on (everyone out, or alert hours)'], ['always', 'Always'], ['never', 'Never (just log it)']];
  const ICONS = {
    door: '<rect x="6" y="3" width="12" height="18" rx="1.5"/><circle cx="14.5" cy="12" r="1"/>',
    window: '<rect x="4" y="4" width="16" height="16" rx="1.5"/><path d="M12 4v16M4 12h16"/>',
    gate: '<path d="M4 20V6M20 20V6M4 9h16M4 15h16M9 9v6M15 9v6"/>',
    letterbox: '<rect x="3" y="8" width="18" height="8" rx="2"/><path d="M7 12h10"/>',
    path: '<circle cx="13" cy="4.5" r="1.8"/><path d="M10 21l2-6 3 3v3M8 12l3-4 3 3 3 1M12 15l-1-4"/>',
    motion: '<circle cx="13" cy="4.5" r="1.8"/><path d="M10 21l2-6 3 3v3M8 12l3-4 3 3 3 1M12 15l-1-4"/>',
    room: '<path d="M10 13.5V5a2 2 0 1 1 4 0v8.5a4 4 0 1 1-4 0z"/><path d="M12 9v7"/>',
    repeater: '<rect x="7" y="4" width="10" height="13" rx="2"/><path d="M10 17v3M14 17v3M5 9a7 7 0 0 1 0 6M19 9a7 7 0 0 0 0 6"/>',
  };
  const icon = (role) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[role] || ICONS.door}</svg>`;
  const deg = (v) => `${Number(v).toFixed(1)}°`;
  const rooms = () => (D ? D.sensors.filter(s => s.role === 'room') : []);
  const others = () => (D ? D.sensors.filter(s => s.role !== 'room') : []);
  const FEEL = {cold: ['Cold', 'cold'], cool: ['Cool', 'cool'], comfortable: ['Comfortable', 'ok'], warm: ['Warm', 'hot'],
    hot: ['Hot', 'hot'], damp: ['Damp', 'damp']};
  const isContact = (r) => ['door', 'window', 'gate', 'letterbox'].includes(r);

  function when(t) {
    if (!t) return '';
    const d = new Date(t * 1000);
    const today = new Date().toDateString() === d.toDateString();
    return (today ? '' : d.toLocaleDateString([], {day: 'numeric', month: 'short'}) + ' ') + hhmm(d);
  }
  function ago(t) {
    if (!t) return 'not heard from yet';
    const s = Date.now() / 1000 - t;
    if (s < 90) return 'just now';
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return when(t);
  }

  function stateOf(s) {
    if (s.left) return ['Left the network', 'warn'];
    if (s.role === 'repeater') return ['Repeater', 'muted'];
    if (!s.role) return ["Joined, but the app can't use this kind yet", 'muted'];
    if (s.open == null) return ['Waiting for it', 'muted'];
    if (isContact(s.role)) {
      if (s.role === 'letterbox') return s.open ? ['Flap open', 'warn'] : ['Shut', 'ok'];
      return s.open ? ['Open', 'warn'] : ['Shut', 'ok'];
    }
    return s.open ? ['Movement', 'warn'] : ['Quiet', 'ok'];
  }

  function battery(s) {
    if (s.battery == null) return s.role === 'repeater' ? '' : '<span class="muted small">battery: not known yet</span>';
    const low = s.battery <= (D.settings.low_battery || 15);
    return `<span class="dr-batt ${low ? 'low' : ''}" title="Battery ${s.battery}%"><i style="width:${Math.max(4, s.battery)}%"></i></span>
      <span class="small ${low ? 'warn-text' : 'muted'}">${s.battery}%</span>`;
  }

  // ---------- the strips on the Today tab ----------
  function roomStrip() {
    let el = $('#rooms-strip');
    const list = rooms().filter(s => s.room && s.room.temperature != null);
    if (!D || !D.settings.enabled || !list.length) { if (el) el.remove(); return; }
    if (!el) {
      el = h('<button class="doors-strip rooms-strip" id="rooms-strip" type="button"></button>');
      el.addEventListener('click', () => showTab('doors'));
      const after = $('#doors-strip') || $('#glance');
      if (after) after.before(el); else $('#tab-today').prepend(el);
    }
    el.innerHTML = `${icon('room')}<span class="rs-list">${list.map(s => `<span class="rs-room ${s.room.stale ? 'old' : ''}">
      <span class="muted">${esc(s.name)}</span> <b>${deg(s.room.temperature)}</b></span>`).join('')}</span>
      <span class="doors-strip-go" aria-hidden="true">›</span>`;
    el.setAttribute('aria-label', 'Room temperatures: ' + list.map(s => `${s.name} ${deg(s.room.temperature)}`).join(', ') + '. Open the Sensors tab');
  }

  function strip() {
    doorStrip();
    roomStrip();
  }

  function doorStrip() {
    let el = $('#doors-strip');
    const live = $('#tab-today');
    if (!live) return;
    const sensors = D ? D.sensors.filter(s => ['door', 'window', 'gate'].includes(s.role)) : [];
    if (!D || !D.settings.enabled || !sensors.length) { if (el) el.remove(); return; }
    if (!el) {
      el = h('<button class="doors-strip" id="doors-strip" type="button"></button>');
      el.addEventListener('click', () => showTab('doors'));
      const glance = $('#glance');
      if (glance) glance.before(el); else live.prepend(el);
    }
    const open = sensors.filter(s => s.open);
    const lowBatt = D.sensors.filter(s => s.battery != null && s.battery <= (D.settings.low_battery || 15));
    el.classList.toggle('some-open', !!open.length);
    el.innerHTML = `${icon(open.length ? 'door' : 'door')}
      <span><b>${open.length ? esc(open.map(s => s.name).join(', ')) + (open.length === 1 ? ' is open' : ' are open')
        : 'All doors and windows shut'}</b>${lowBatt.length ? ` <span class="muted small">· ${lowBatt.length === 1 ? esc(lowBatt[0].name) + ' needs a battery' : lowBatt.length + ' need batteries'}</span>` : ''}</span>
      <span class="doors-strip-go" aria-hidden="true">›</span>`;
    el.setAttribute('aria-label', el.textContent.replace(/\s+/g, ' ').trim() + '. Open the Sensors tab');
  }

  // ---------- the tab ----------
  async function load() {
    wrap = $('#doors');
    try {
      [D, log] = await Promise.all([api('/api/doors'), api('/api/doors/log?limit=60').then(r => r.log)]);
    } catch (e) { if (wrap) wrap.innerHTML = `<div class="card wide">${esc(e.message)}</div>`; return; }
    strip();
    render();
    tickPairing();
    loadGraph();
    // The stick is in and there's nothing on it yet: start looking for sensors straight away.
    if (!autoPaired && D.settings.enabled && D.settings.port !== 'demo' && !D.sensors.length && !D.joining.length
        && D.radio.state === 'running' && !D.radio.pairing_seconds) { autoPaired = true; pair(); }
    // Starting, or waiting for a stick to be plugged in: look again shortly.
    clearTimeout(waiting);
    if ((D.settings.enabled ? D.radio.state !== 'running' : true) && !$('#tab-doors').classList.contains('hidden')) {
      waiting = setTimeout(() => { if (!$('#tab-doors').classList.contains('hidden') && editing == null) load(); }, 5000);
    }
  }
  let waiting = null;
  window.loadDoors = load;

  function render() {
    if (!wrap || !D) return;
    const keep = document.activeElement && wrap.contains(document.activeElement) && document.activeElement.matches('input[type=text]');
    if (keep) return;   // don't redraw under someone typing a name
    wrap.innerHTML = '';
    if (!D.settings.enabled) { wrap.append(setupCard()); return; }
    wrap.append(headCard());
    if (rooms().length) wrap.append(roomsCard());
    if (graph.data && rooms().length) wrap.append(graphCard());
    if (others().length) wrap.append(sensorsCard());
    if (others().length) wrap.append(logCard());
    wrap.append(settingsCard());
  }

  function radioLine() {
    const r = D.radio || {};
    const cls = r.state === 'running' ? 'ok-text' : r.state === 'starting' ? 'muted' : 'warn-text';
    return `<span class="${cls}">${esc(r.message || r.state || '')}</span>`;
  }

  function setupCard() {
    const maybe = (D.found || []).filter(f => f.sure === 'maybe');
    const stick = (D.found || []).find(f => f.sure !== 'maybe');
    const card = h(`<div class="card wide doors-setup">
      <h2>Room, door and window sensors</h2>
      <p>Small wireless sensors show the temperature and humidity in each room, with graphs and a nudge if a room
        gets cold or damp. Others tell you which doors and windows are open, and when the post arrives.</p>
      <ol class="dr-steps">
        <li><b>Plug the Sonoff Zigbee stick into this PC.</b> It's found and set up by itself. A short USB extension
          lead keeps it clear of the PC, which helps its range.</li>
        <li><b>Hold the button on each sensor</b> until its light flashes. The app works out what it is.</li>
        <li><b>Say which room it's in,</b> and that's it.</li>
      </ol>
      <p class="dr-look"><span class="dr-dot ${D.asking || stick ? 'on' : ''}"></span>${D.asking ? `Checking the stick on ${esc(D.asking)}…`
        : stick ? `Found ${esc(stick.name)} on ${esc(stick.port)}` : D.settings.auto_setup ? 'Looking for the stick: plug it in whenever you like' : 'Sensors are turned off'}</p>
      ${maybe.length && !stick ? `<p class="muted small">There's something on ${maybe.map(f => `${esc(f.port)} (${esc(f.name)})`).join(' and ')} that might be
        a Zigbee stick. If it is, press Turn on.</p>` : ''}
      <div class="toolbar" style="margin-top:14px">
        <button class="${stick || maybe.length || !D.settings.auto_setup ? 'primary' : ''} dr-on">Turn on</button>
        <button class="dr-demo">Try it with pretend sensors</button>
      </div>
      <p class="muted small">Works with Sonoff's Zigbee sticks (ZBDongle-E, ZBDongle-P, Dongle Plus MG24, Dongle Lite MG21) and sensors:
        SNZB-02B, 02P and 02D for rooms, SNZB-04P for doors and windows, and the Philips Hue outdoor motion sensor.
        Everything stays on your home network: no app, account or hub needed.</p></div>`);
    card.querySelector('.dr-on').onclick = () => save({enabled: true, port: 'auto'});
    card.querySelector('.dr-demo').onclick = () => save({enabled: true, port: 'demo'});
    return card;
  }

  function headline() {
    const doors = D.sensors.filter(s => ['door', 'window', 'gate'].includes(s.role));
    if (D.open.length) return esc(D.open.join(', ')) + (D.open.length === 1 ? ' is open' : ' are open');
    if (doors.length) return 'All doors and windows shut';
    const r = rooms().filter(s => s.room && s.room.temperature != null && !s.room.stale);
    if (r.length > 1) {
      const by = r.slice().sort((a, b) => a.room.temperature - b.room.temperature), lo = by[0], hi = by[by.length - 1];
      return `${esc(hi.name)} is warmest at ${deg(hi.room.temperature)}, ${esc(lo.name)} coolest at ${deg(lo.room.temperature)}`;
    }
    return r.length ? `${esc(r[0].name)} is ${deg(r[0].room.temperature)}` : D.sensors.length ? 'Sensors' : 'No sensors yet';
  }

  function headCard() {
    const r = D.radio || {};
    const pairing = r.pairing_seconds > 0;
    const demo = D.settings.port === 'demo';
    const real = demo && (D.found || []).find(f => f.sure !== 'maybe');
    const card = h(`<div class="card wide doors-head">
      <div class="dr-head-row">
        <div><h2>${headline()}</h2>
          <div class="small">${radioLine()}${demo && others().length ? ': use the Open, Shut and Set off buttons to try the alerts' : ''}</div></div>
        <button class="${pairing ? '' : 'primary'} dr-pair" ${r.state !== 'running' ? 'disabled' : ''}>${pairing ? pairText() : 'Add sensors'}</button>
      </div>
      ${demo ? `<p class="dr-pair-help">${real ? `Your stick is plugged in (${esc(real.name)} on ${esc(real.port)}). ` : 'These are pretend sensors. '}
        <button class="${real ? 'primary ' : ''}small-btn dr-real">Use the real stick</button></p>` : ''}
      ${pairing && !demo ? `<div class="dr-pair-help"><b>Hold the button on the new sensor for about 5 seconds, until its light flashes.</b>
        Keep it close to this PC while it joins. You can do several, one after another.
        <ul><li>Sonoff room sensors (SNZB-02B, 02P, 02D): the button on the sensor. If a new one has a plastic tab in the battery slot, pull it out first.</li>
        <li>Sonoff door sensor (SNZB-04P): the small button on the side (use a pin if it's a hole).</li>
        <li>Hue outdoor sensor: the button under the back plate.</li></ul></div>` : ''}
      ${D.joining.map(j => `<p class="dr-pair-help ${j.failed ? 'bad' : ''}">${j.failed
        ? "A sensor joined but went to sleep before it said what it is. Move it closer to the PC and hold its button again."
        : 'Found a sensor. Looking up what it is…'}</p>`).join('')}
    </div>`);
    card.querySelector('.dr-pair').onclick = pair;
    const use = card.querySelector('.dr-real');
    if (use) use.onclick = () => save({port: 'auto'});
    return card;
  }

  const pairText = () => `Looking for sensors… ${D.radio.pairing_seconds}s`;
  async function pair() {
    try { D.radio = await api('/api/doors/pair', {method: 'POST'}); render(); tickPairing(); } catch (e) { toast(e.message); }
  }

  function tickPairing() {
    clearInterval(pairTimer);
    if (!D || !D.radio || !(D.radio.pairing_seconds > 0)) return;
    pairTimer = setInterval(() => {
      if (!D || !D.radio || D.radio.pairing_seconds <= 0 || $('#tab-doors').classList.contains('hidden')) { clearInterval(pairTimer); render(); return; }
      D.radio.pairing_seconds -= 1;
      const b = $('#doors .dr-pair');
      if (b) b.textContent = D.radio.pairing_seconds > 0 ? pairText() : 'Add sensors';
    }, 1000);
  }

  // ---------- rooms ----------
  function roomsCard() {
    const card = h('<div class="card wide"><h2>Rooms</h2><p class="muted small">Comparisons, damp and mould tips are in the <a href="/climate/">Room Climate app</a>.</p><div class="dr-grid rm-grid"></div></div>');
    const grid = card.querySelector('.rm-grid');
    rooms().sort((a, b) => a.name.localeCompare(b.name)).forEach(s => grid.append(
      editing === s.ieee ? editRoom(s) : (s.settings || {}).name ? roomTile(s) : nameRoom(s)));
    return card;
  }

  function roomTile(s) {
    const r = s.room || {};
    const [word, cls] = r.stale ? ['Not heard from lately', 'old'] : FEEL[r.feel] || ['Waiting for its first reading', 'old'];
    const t = h(`<div class="rm-tile ${cls} ${graph.id === s.ieee ? 'picked' : ''}" data-ieee="${esc(s.ieee)}">
      <button class="rm-main" aria-label="${esc(s.name)}: show the graph">
        <span class="rm-name">${esc(s.name)}</span>
        <span class="rm-now"><b>${r.temperature != null ? deg(r.temperature) : '–'}</b>${r.humidity != null ? `<span class="rm-hum">${Math.round(r.humidity)}%<small> humidity</small></span>` : ''}</span>
        <span class="rm-feel">${esc(word)}</span>
        <span class="muted small">${r.low != null ? `Today ${deg(r.low)} to ${deg(r.high)}` : ''}</span></button>
      <div class="dr-meta">${battery(s)}<span class="muted small" title="${esc(s.label || s.model || '')}">${esc(ago(r.t || s.heard))}</span>
        <button class="ghost small-btn dr-edit" aria-label="Change ${esc(s.name)}">Change</button></div></div>`);
    t.querySelector('.rm-main').onclick = () => { graph.id = s.ieee; graph.end = 0; loadGraph(true); };
    t.querySelector('.dr-edit').onclick = () => { editing = s.ieee; render(); };
    return t;
  }

  const putRoom = async (s, body) => {
    try {
      await api(`/api/doors/sensors/${encodeURIComponent(s.ieee)}`, {method: 'PUT', body: JSON.stringify(body)});
    } catch (e) { toast(e.message); return; }
    editing = null;
    if (document.activeElement) document.activeElement.blur();
    await load();
  };
  const freeNames = () => { const used = rooms().map(s => s.name.toLowerCase()); return ROOM_NAMES.filter(n => !used.includes(n.toLowerCase())); };

  // Just joined: which room is it in?
  function nameRoom(s) {
    const r = s.room || {};
    const t = h(`<div class="rm-tile naming" data-ieee="${esc(s.ieee)}">
      <div><b>New sensor. Which room is it in?</b>
        <span class="muted small">${esc(s.label || 'Temperature sensor')}${r.temperature != null ? ` · reads ${deg(r.temperature)} now` : ''}</span></div>
      <div class="rm-chips">${freeNames().map(n => `<button class="small-btn" data-n="${esc(n)}">${esc(n)}</button>`).join('')}</div>
      <form class="rm-own"><input type="text" maxlength="40" aria-label="Another name" placeholder="Another name"><button class="small-btn">Save</button></form></div>`);
    t.querySelectorAll('.rm-chips button').forEach(b => { b.onclick = () => putRoom(s, {name: b.dataset.n}); });
    t.querySelector('form').onsubmit = (e) => { e.preventDefault(); const v = t.querySelector('input').value.trim(); if (v) putRoom(s, {name: v}); };
    return t;
  }

  function editRoom(s) {
    const c = s.settings || {};
    const t = h(`<div class="rm-tile naming" data-ieee="${esc(s.ieee)}">
      <div class="dr-form">
        <div class="field"><label for="rm-name">Room</label><input id="rm-name" type="text" maxlength="40" list="rm-names" value="${esc(c.name || '')}">
          <datalist id="rm-names">${freeNames().map(n => `<option value="${esc(n)}">`).join('')}</datalist></div>
        <label class="check"><input type="checkbox" id="rm-alert" ${c.alert !== 'never' ? 'checked' : ''}> Tell me if this room gets cold or damp</label>
        <p class="muted small">${esc(s.label || s.model || 'Sensor')} · ${esc(s.ieee)}</p>
        <div class="toolbar"><button class="primary dr-save">Done</button><span style="flex:1"></span><button class="danger dr-remove">Remove</button></div>
      </div></div>`);
    t.querySelector('.dr-save').onclick = () => putRoom(s, {name: t.querySelector('#rm-name').value, alert: t.querySelector('#rm-alert').checked ? 'on' : 'never'});
    t.querySelector('.dr-remove').onclick = () => remove(s);
    return t;
  }

  async function remove(s) {
    if (!confirm(`Remove ${s.name}? To use it again, pair it again.`)) return;
    try { await api(`/api/doors/sensors/${encodeURIComponent(s.ieee)}`, {method: 'DELETE'}); } catch (e) { toast(e.message); return; }
    editing = null; load();
  }

  // ---------- a room's graph (drawn by stats.js, like the garden's) ----------
  async function loadGraph(jump = false) {
    const list = rooms().filter(s => (s.settings || {}).name);
    if (!list.length || !window.climateCharts) { graph.data = null; return; }
    if (!list.some(s => s.ieee === graph.id)) { graph.id = list.slice().sort((a, b) => a.name.localeCompare(b.name))[0].ieee; graph.end = 0; }
    const want = `${graph.id}|${graph.hours}|${graph.end}`;
    let data;
    try {
      data = await api(`/api/rooms/history?${new URLSearchParams({sensor: graph.id, hours: graph.hours, end: graph.end})}`);
    } catch (e) { if (jump) toast(e.message); return; }
    if (want !== `${graph.id}|${graph.hours}|${graph.end}`) return;    // something else was picked meanwhile
    graph.data = data;
    if (editing == null) render();
    const card = $('#doors .rm-graph');
    if (jump && card) card.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  }

  function graphCard() {
    const g = graph.data, C = window.climateCharts, span = g.hours * 3600, t1 = (v) => `${Number(v).toFixed(1)}°C`;
    const card = h(`<div class="card wide st-garden rm-graph"><div class="st-bar">
        <div><h2>${esc(g.name)}</h2><p class="muted">${g.min != null ? `Low ${t1(g.min)}, high ${t1(g.max)} ${g.live ? `in the last ${C.RANGE_WORD[g.hours] || 'while'}` : 'then'}` : 'The graph fills in as readings arrive.'}</p></div>
        <div class="cl-ctl">
          <div class="seg cl-range" role="group" aria-label="Period">${C.RANGES.map(([hh, l]) => `<button data-h="${hh}" class="${hh === g.hours ? 'active' : ''}">${l}</button>`).join('')}</div>
          <div class="cl-nav"><button class="cl-back" aria-label="Earlier" ${g.first != null && g.end - span > g.first ? '' : 'disabled'}>‹</button>
            <span class="cl-when">${esc(C.periodLabel(g))}</span>
            <button class="cl-fwd" aria-label="Later" ${g.live ? 'disabled' : ''}>›</button></div>
        </div></div>
      <h3>Temperature</h3><div class="rm-t"></div><h3>Humidity</h3><div class="rm-h"></div></div>`);
    const go = (hours, end) => { graph.hours = hours; graph.end = end > 0 && end < Date.now() / 1000 - 60 ? Math.round(end) : 0; loadGraph(); };
    card.querySelectorAll('.cl-range button').forEach(b => { b.onclick = () => go(+b.dataset.h, graph.end); });
    card.querySelector('.cl-back').onclick = () => go(g.hours, g.end - span);
    card.querySelector('.cl-fwd').onclick = () => go(g.hours, g.end + span);
    const rs = D.rooms;
    card.querySelector('.rm-t').append(C.timeChart(g.points, 'temperature', t1, rs.cold_alert ? rs.cold_below : null, null, g.daily, g));
    card.querySelector('.rm-h').append(C.timeChart(g.points, 'humidity', (v) => `${Math.round(v)}%`, null, [0, 100], g.daily, g));
    return card;
  }

  // ---------- doors, windows and the rest ----------
  function sensorsCard() {
    const card = h(`<div class="card wide"><h2>${rooms().length ? 'Doors, windows and more' : 'Sensors'}</h2><div class="dr-grid"></div></div>`);
    const grid = card.querySelector('.dr-grid');
    others().forEach(s => grid.append(editing === s.ieee ? editTile(s) : tile(s)));
    return card;
  }

  function tile(s) {
    const [label, cls] = stateOf(s);
    const demo = D.settings.port === 'demo' && s.role;
    const cam = D.cameras.find(c => c.id === (s.settings || {}).camera);
    const extra = [];
    if (s.since && s.role !== 'repeater') extra.push(`${s.open ? 'since' : 'last'} ${when(s.since)}`);
    if (s.temperature != null) extra.push(`${s.temperature}°C`);
    if (cam) extra.push(`camera: ${cam.name}`);
    const t = h(`<div class="dr-tile ${cls}" data-ieee="${esc(s.ieee)}">
      <div class="dr-ic">${icon(s.role)}</div>
      <div class="dr-body">
        <div class="dr-name">${esc(s.name)}</div>
        <div class="dr-state"><b class="${cls}-text">${esc(label)}</b>${extra.length ? ` <span class="muted small">· ${esc(extra.join(' · '))}</span>` : ''}</div>
        <div class="dr-meta">${battery(s)}<span class="muted small" title="${esc(s.label || s.model || '')}">heard ${esc(ago(s.heard))}</span></div>
      </div>
      <div class="dr-actions">
        ${demo && s.role !== 'repeater' ? (isContact(s.role)
          ? `<button class="small-btn dr-fake" data-what="contact" data-value="${s.open ? 0 : 1}">${s.open ? 'Shut' : 'Open'}</button>`
          : '<button class="small-btn dr-fake" data-what="motion" data-value="1">Set off</button>') : ''}
        ${s.role && s.role !== 'repeater' ? '<button class="ghost small-btn dr-edit" aria-label="Change">Change</button>' : ''}
        ${!s.role || s.role === 'repeater' ? '<button class="ghost small-btn dr-remove">Remove</button>' : ''}
      </div></div>`);
    const edit = t.querySelector('.dr-edit');
    if (edit) edit.onclick = () => { editing = s.ieee; render(); };
    const gone = t.querySelector('.dr-remove');
    if (gone) gone.onclick = () => remove(s);
    const fake = t.querySelector('.dr-fake');
    if (fake) fake.onclick = async () => {
      await api('/api/doors/demo', {method: 'POST', body: JSON.stringify({sensor: s.ieee, what: fake.dataset.what, value: fake.dataset.value === '1'})});
      if (fake.dataset.what === 'motion') setTimeout(() => api('/api/doors/demo', {method: 'POST',
        body: JSON.stringify({sensor: s.ieee, what: 'motion', value: false})}), 1500);
    };
    return t;
  }

  function editTile(s) {
    const c = s.settings || {};
    const cam = D.cameras.find(x => x.id === c.camera);
    const opts = (list, v) => list.map(([k, t]) => `<option value="${esc(k)}" ${k === v ? 'selected' : ''}>${esc(t)}</option>`).join('');
    const t = h(`<div class="dr-tile editing" data-ieee="${esc(s.ieee)}">
      <div class="dr-ic">${icon(c.role)}</div>
      <div class="dr-body dr-form">
        <div class="field"><label for="dr-name">Name</label><input id="dr-name" type="text" maxlength="40" value="${esc(c.name || '')}" placeholder="${esc(s.name)}"></div>
        <div class="field"><label for="dr-role">What it's on</label><select id="dr-role">${opts(KINDS, c.role)}</select></div>
        <div class="field"><label for="dr-cam">Camera that can see it</label><select id="dr-cam">
          <option value="">None</option>${D.cameras.map(x => `<option value="${esc(x.id)}" ${x.id === c.camera ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select>
          <span class="hint">For a photo with the alert${isContact(c.role) && c.role !== 'letterbox' ? ' and a recording' : ''}.</span></div>
        <div class="field dr-preset ${c.role === 'path' && cam && cam.presets.length ? '' : 'hidden'}"><label for="dr-preset">Turn the camera to</label>
          <select id="dr-preset"><option value="">Leave it where it is</option>${cam ? cam.presets.map(p =>
            `<option value="${esc(p.token)}" ${p.token === c.preset ? 'selected' : ''}>${esc(p.name)}</option>`).join('') : ''}</select></div>
        <div class="field"><label for="dr-alert">Alert my phone</label><select id="dr-alert">${opts(ALERTS, c.alert)}</select>
          ${c.role === 'letterbox' ? '<span class="hint">Post alerts come whether you\'re home or not, unless set to Never.</span>' : ''}</div>
        ${isContact(c.role) && c.role !== 'letterbox' ? `<label class="check"><input type="checkbox" id="dr-record" ${c.record ? 'checked' : ''}> Record on the camera when it opens</label>` : ''}
        ${c.role === 'path' ? `<label class="check"><input type="checkbox" id="dr-confirm" ${c.confirm ? 'checked' : ''}> Only alert when the camera sees someone too</label>` : ''}
        <p class="muted small">${esc(s.label || s.model || 'Sensor')} · ${esc(s.ieee)}</p>
        <div class="toolbar"><button class="primary dr-save">Done</button><span style="flex:1"></span><button class="danger dr-remove">Remove</button></div>
      </div></div>`);
    const val = (sel) => { const el = t.querySelector(sel); return el ? (el.type === 'checkbox' ? el.checked : el.value) : undefined; };
    const body = () => {
      const b = {name: val('#dr-name'), role: val('#dr-role'), camera: val('#dr-cam'), alert: val('#dr-alert')};
      if (val('#dr-preset') !== undefined) b.preset = val('#dr-preset');
      if (val('#dr-record') !== undefined) b.record = val('#dr-record');
      if (val('#dr-confirm') !== undefined) b.confirm = val('#dr-confirm');
      return b;
    };
    const put = async (redraw) => {
      try {
        s.settings = await api(`/api/doors/sensors/${encodeURIComponent(s.ieee)}`, {method: 'PUT', body: JSON.stringify(body())});
        if (redraw) { D = await api('/api/doors'); render(); strip(); }
      } catch (e) { toast(e.message); }
    };
    // Changes that alter which choices make sense redraw the form.
    ['#dr-role', '#dr-cam'].forEach(sel => t.querySelector(sel).addEventListener('change', () => put(true)));
    ['#dr-alert', '#dr-preset', '#dr-record', '#dr-confirm'].forEach(sel => { const el = t.querySelector(sel); if (el) el.addEventListener('change', () => put(false)); });
    t.querySelector('.dr-save').onclick = async () => { await put(false); editing = null; await load(); };
    t.querySelector('.dr-remove').onclick = () => remove(s);
    return t;
  }

  const WHAT = {opened: 'opened', closed: 'shut', post: 'post arrived', motion: 'movement', person: 'someone seen',
    'left open': 'left open', paired: 'paired'};
  function logCard() {
    const card = h(`<div class="card wide"><h2>Recently</h2>${log.length ? '' : '<p class="muted">Nothing yet. Openings, post and path movement will show here.</p>'}
      <div class="dr-log"></div></div>`);
    const list = card.querySelector('.dr-log');
    log.slice(0, 40).forEach(e => {
      const row = h(`<div class="dr-ev">
        <span class="dr-ev-t">${esc(when(e.t))}</span>
        <span><b>${esc(e.name || '')}</b> ${esc(WHAT[e.what] || e.what)}${e.detail ? ` <span class="muted small">· ${esc(e.detail)}</span>` : ''}</span>
        ${e.picture ? `<img class="zoomable" loading="lazy" src="${esc(e.picture)}" alt="Photo when ${esc(e.name)} ${esc(WHAT[e.what] || e.what)}">` : '<span></span>'}
        ${e.clip ? `<button class="link dr-watch" data-clip="${esc(e.clip)}">Watch</button>` : '<span></span>'}</div>`);
      const w = row.querySelector('.dr-watch');
      if (w) w.onclick = () => goToClipFromLive(e.clip);
      list.append(row);
    });
    return card;
  }

  function settingsCard() {
    const s = D.settings, rs = D.rooms;
    const doors = others().length > 0, hide = doors ? '' : 'hidden';
    const card = h(`<div class="card wide"><h2>Choices</h2>
      <div class="dr-settings">
        <div class="field ${rooms().length ? '' : 'hidden'}"><label for="rm-cold">Tell me when a room is colder than</label>
          <span class="rm-set"><input id="rm-cold-on" type="checkbox" aria-label="Cold room alert" ${rs.cold_alert ? 'checked' : ''}><input id="rm-cold" type="number" step="0.5" min="-10" max="25" value="${rs.cold_below}"> °C</span></div>
        <div class="field ${rooms().length ? '' : 'hidden'}"><label for="rm-damp">Tell me when a room is damper than</label>
          <span class="rm-set"><input id="rm-damp-on" type="checkbox" aria-label="Damp room alert" ${rs.damp_alert ? 'checked' : ''}><input id="rm-damp" type="number" min="40" max="95" value="${rs.damp_above}"> % for
            <input id="rm-hours" type="number" min="1" max="48" value="${rs.damp_hours}" aria-label="Hours"> hours</span>
          <span class="hint">So a shower or cooking doesn't set it off. Use Change on a room to leave it out.</span></div>
        <div class="field ${hide}"><label for="dr-left">Alert when left open for (minutes)</label><input id="dr-left" type="number" min="0" max="720" value="${s.left_open_minutes}">
          <span class="hint">0 for never. When everyone goes out, you're also told if anything is still open.</span></div>
        <div class="field ${hide}"><label for="dr-wait">Path: how long the camera has to see someone (seconds)</label><input id="dr-wait" type="number" min="5" max="120" value="${s.path_wait_seconds}"></div>
        <div class="field"><label for="dr-batt">Battery alert below (%)</label><input id="dr-batt" type="number" min="0" max="60" value="${s.low_battery}"></div>
        <div class="field"><label for="dr-port">Zigbee stick</label><select id="dr-port">
          <option value="auto" ${s.port === 'auto' ? 'selected' : ''}>Find it by itself</option>
          ${s.port !== 'auto' && s.port !== 'demo' ? `<option value="${esc(s.port)}" selected>${esc(s.port)}</option>` : ''}
          <option value="other">Choose a COM port…</option>
          <option value="demo" ${s.port === 'demo' ? 'selected' : ''}>Pretend sensors (try it out)</option></select></div>
      </div>
      <div class="toolbar"><span class="autosave-note muted small">Changes save by themselves.</span><span style="flex:1"></span>
        <button class="danger dr-off">Turn off sensors</button></div></div>`);
    const num = (sel, key) => card.querySelector(sel).addEventListener('change', (e) => save({[key]: Number(e.target.value)}, false));
    num('#dr-left', 'left_open_minutes'); num('#dr-wait', 'path_wait_seconds'); num('#dr-batt', 'low_battery');
    const putRooms = async () => {
      const v = (id) => card.querySelector(id);
      try {
        D.rooms = await api('/api/rooms/settings', {method: 'PUT', body: JSON.stringify({cold_alert: v('#rm-cold-on').checked, cold_below: v('#rm-cold').value,
          damp_alert: v('#rm-damp-on').checked, damp_above: v('#rm-damp').value, damp_hours: v('#rm-hours').value})});
        toast('Saved');
      } catch (e) { toast(e.message); }
    };
    card.querySelectorAll('[id^=rm-]').forEach(x => x.addEventListener('change', putRooms));
    card.querySelector('#dr-port').addEventListener('change', (e) => {
      let port = e.target.value;
      if (port === 'other') {
        port = (prompt('Which COM port is the Zigbee stick on? (for example COM3: see Device Manager > Ports)') || '').trim().toUpperCase();
        if (!port) { render(); return; }
      }
      save({port});
    });
    card.querySelector('.dr-off').onclick = () => { if (confirm('Turn off all sensors? Your sensors stay paired for next time.')) save({enabled: false}); };
    return card;
  }

  async function save(body, reload = true) {
    try {
      await api('/api/doors/settings', {method: 'PUT', body: JSON.stringify(body)});
      if (reload) setTimeout(load, body.enabled || body.port ? 1200 : 0);
    } catch (e) { toast(e.message); }
  }

  // ---------- live updates ----------
  let redraw = null;
  window.onDoorEvent = (e) => {
    if (!D) return;
    if (e.type === 'door_state' && e.state) {
      const i = D.sensors.findIndex(s => s.ieee === e.sensor);
      const j = D.joining.findIndex(x => x.ieee === e.sensor);
      if (j >= 0) D.joining.splice(j, 1);
      if (e.state.joining || e.state.failed) { if (i < 0) D.joining.push({ieee: e.sensor, failed: !!e.state.failed}); }
      else if (i >= 0) D.sensors[i] = e.state;
      else if (e.state.role || e.state.kind === 'other') D.sensors.push(e.state);
      D.open = D.sensors.filter(s => s.open && ['door', 'window', 'gate'].includes(s.role)).map(s => s.name);
      if (e.paired) toast(e.state.role === 'room' ? `${e.state.label || 'Room sensor'} added. Pick its room.` : `New sensor added: ${e.state.name}. Press Change to name it.`);
      if (e.paired) setTimeout(load, 1200);      // pairing stays open a little longer for the next one
    } else if (e.type === 'door_state' && e.removed) D.sensors = D.sensors.filter(s => s.ieee !== e.sensor);
    else if (e.type === 'zigbee_found') setTimeout(load, 1500);
    strip();
    const tab = $('#tab-doors');
    if (tab && !tab.classList.contains('hidden') && editing == null) {
      clearTimeout(redraw);
      // Log rows (photos) come a moment later than the state change.
      redraw = setTimeout(() => (e.type === 'door_state' ? render() : load()), e.type === 'door_state' ? 100 : 800);
    }
  };

  // The strip on the Live tab, from the start.
  api('/api/doors').then(d => { D = d; strip(); }).catch(() => {});
})();
