'use strict';
// Doors tab: door, window, gate and letterbox sensors and the path motion sensor (Zigbee, doors.py).
// Also a strip on the Live tab ("All shut" or what's open) that opens this tab; on phones that
// strip is the way in, so the bottom bar keeps six tabs.
// Uses $, $$, api, esc, toast, hhmm, showTab and goToClipFromLive from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  let D = null;          // what /api/doors returned
  let log = [];
  let editing = null;    // sensor being edited
  let wrap = null;
  let pairTimer = null;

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
    repeater: '<rect x="7" y="4" width="10" height="13" rx="2"/><path d="M10 17v3M14 17v3M5 9a7 7 0 0 1 0 6M19 9a7 7 0 0 0 0 6"/>',
  };
  const icon = (role) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[role] || ICONS.door}</svg>`;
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

  // ---------- the strip on the Live tab ----------
  function strip() {
    let el = $('#doors-strip');
    const live = $('#tab-live');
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
    el.setAttribute('aria-label', el.textContent.replace(/\s+/g, ' ').trim() + '. Open the Doors tab');
  }

  // ---------- the tab ----------
  async function load() {
    wrap = $('#doors');
    try {
      [D, log] = await Promise.all([api('/api/doors'), api('/api/doors/log?limit=60').then(r => r.log)]);
    } catch (e) { if (wrap) wrap.innerHTML = `<div class="card wide">${esc(e.message)}</div>`; return; }
    strip();
    render();
  }
  window.loadDoors = load;

  function render() {
    if (!wrap || !D) return;
    const keep = document.activeElement && wrap.contains(document.activeElement) && document.activeElement.matches('input[type=text]');
    if (keep) return;   // don't redraw under someone typing a name
    wrap.innerHTML = '';
    if (!D.settings.enabled) { wrap.append(setupCard()); return; }
    wrap.append(headCard(), sensorsCard(), logCard(), settingsCard());
  }

  function radioLine() {
    const r = D.radio || {};
    const cls = r.state === 'running' ? 'ok-text' : r.state === 'starting' ? 'muted' : 'warn-text';
    return `<span class="${cls}">${esc(r.message || r.state || '')}</span>`;
  }

  function setupCard() {
    const card = h(`<div class="card wide doors-setup">
      <h2>Door and window sensors</h2>
      <p>See at a glance which doors and windows are open, get an alert with a photo when one opens while
        everyone's out, a "Post's arrived" alert from the letterbox flap, and path movement that only
        alerts once the camera sees someone too.</p>
      <p class="muted small">Works with Zigbee sensors (such as the Sonoff SNZB-04P and the Philips Hue outdoor
        motion sensor) through a Zigbee USB stick plugged into this PC (the Sonoff ZBDongle-E). Everything
        stays on your home network: no app, account or hub needed.</p>
      <div class="toolbar" style="margin-top:14px">
        <button class="primary dr-on">Turn on (stick plugged in)</button>
        <button class="dr-demo">Try it with pretend sensors</button>
      </div></div>`);
    card.querySelector('.dr-on').onclick = () => save({enabled: true, port: 'auto'});
    card.querySelector('.dr-demo').onclick = () => save({enabled: true, port: 'demo'});
    return card;
  }

  function headCard() {
    const r = D.radio || {};
    const pairing = r.pairing_seconds > 0;
    const demo = D.settings.port === 'demo';
    const card = h(`<div class="card wide doors-head">
      <div class="dr-head-row">
        <div><h2>${D.open.length ? esc(D.open.join(', ')) + (D.open.length === 1 ? ' is open' : ' are open') : 'All doors and windows shut'}</h2>
          <div class="small">${radioLine()}${demo ? ': use the Open, Shut and Set off buttons to try the alerts' : ''}</div></div>
        <button class="${pairing ? '' : 'primary'} dr-pair" ${r.state !== 'running' ? 'disabled' : ''}>${pairing ? `Looking for sensors… ${r.pairing_seconds}s` : 'Add a sensor'}</button>
      </div>
      ${pairing ? `<p class="dr-pair-help">Now hold the pairing button on the new sensor for about 5 seconds, until its light
        flashes. On the Sonoff SNZB-04P it's the small hole on the side (use a pin). On the Hue outdoor sensor, press the
        button under the back plate. Keep it close to this PC while it joins: it shows below within a minute.</p>` : ''}
    </div>`);
    card.querySelector('.dr-pair').onclick = async () => {
      try { D.radio = await api('/api/doors/pair', {method: 'POST'}); render(); tickPairing(); } catch (e) { toast(e.message); }
    };
    return card;
  }

  function tickPairing() {
    clearInterval(pairTimer);
    pairTimer = setInterval(() => {
      if (!D || !D.radio || D.radio.pairing_seconds <= 0 || $('#tab-doors').classList.contains('hidden')) { clearInterval(pairTimer); render(); return; }
      D.radio.pairing_seconds -= 1;
      const b = $('#doors .dr-pair');
      if (b) b.textContent = D.radio.pairing_seconds > 0 ? `Looking for sensors… ${D.radio.pairing_seconds}s` : 'Add a sensor';
    }, 1000);
  }

  function sensorsCard() {
    const card = h('<div class="card wide"><h2>Sensors</h2><div class="dr-grid"></div></div>');
    const grid = card.querySelector('.dr-grid');
    if (!D.sensors.length) grid.append(h('<p class="muted">No sensors yet. Press <b>Add a sensor</b>, then the button on the sensor.</p>'));
    D.sensors.forEach(s => grid.append(editing === s.ieee ? editTile(s) : tile(s)));
    return card;
  }

  function tile(s) {
    const [label, cls] = stateOf(s);
    const demo = D.settings.port === 'demo';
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
        <div class="dr-meta">${battery(s)}<span class="muted small" title="${esc([s.manufacturer, s.model].filter(Boolean).join(' '))}">heard ${esc(ago(s.heard))}</span></div>
      </div>
      <div class="dr-actions">
        ${demo && s.role !== 'repeater' ? (isContact(s.role)
          ? `<button class="small-btn dr-fake" data-what="contact" data-value="${s.open ? 0 : 1}">${s.open ? 'Shut' : 'Open'}</button>`
          : '<button class="small-btn dr-fake" data-what="motion" data-value="1">Set off</button>') : ''}
        ${s.role !== 'repeater' ? '<button class="ghost small-btn dr-edit" aria-label="Change">Change</button>' : ''}
      </div></div>`);
    const edit = t.querySelector('.dr-edit');
    if (edit) edit.onclick = () => { editing = s.ieee; render(); };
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
        <p class="muted small">${esc([s.manufacturer, s.model].filter(Boolean).join(' ') || 'Sensor')} · ${esc(s.ieee)}</p>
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
    t.querySelector('.dr-remove').onclick = async () => {
      if (!confirm(`Remove ${s.name}? To use it again, pair it again.`)) return;
      await api(`/api/doors/sensors/${encodeURIComponent(s.ieee)}`, {method: 'DELETE'});
      editing = null; load();
    };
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
    const s = D.settings;
    const card = h(`<div class="card wide"><h2>Choices</h2>
      <div class="dr-settings">
        <div class="field"><label for="dr-left">Alert when left open for (minutes)</label><input id="dr-left" type="number" min="0" max="720" value="${s.left_open_minutes}">
          <span class="hint">0 for never. When everyone goes out, you're also told if anything is still open.</span></div>
        <div class="field"><label for="dr-wait">Path: how long the camera has to see someone (seconds)</label><input id="dr-wait" type="number" min="5" max="120" value="${s.path_wait_seconds}"></div>
        <div class="field"><label for="dr-batt">Battery alert below (%)</label><input id="dr-batt" type="number" min="0" max="60" value="${s.low_battery}"></div>
        <div class="field"><label for="dr-port">Zigbee stick</label><select id="dr-port">
          <option value="auto" ${s.port === 'auto' ? 'selected' : ''}>Find it by itself</option>
          ${s.port !== 'auto' && s.port !== 'demo' ? `<option value="${esc(s.port)}" selected>${esc(s.port)}</option>` : ''}
          <option value="other">Choose a COM port…</option>
          <option value="demo" ${s.port === 'demo' ? 'selected' : ''}>Pretend sensors (try it out)</option></select></div>
      </div>
      <div class="toolbar"><span class="autosave-note muted small">Changes save by themselves.</span><span style="flex:1"></span>
        <button class="danger dr-off">Turn off door and window sensors</button></div></div>`);
    const num = (sel, key) => card.querySelector(sel).addEventListener('change', (e) => save({[key]: Number(e.target.value)}, false));
    num('#dr-left', 'left_open_minutes'); num('#dr-wait', 'path_wait_seconds'); num('#dr-batt', 'low_battery');
    card.querySelector('#dr-port').addEventListener('change', (e) => {
      let port = e.target.value;
      if (port === 'other') {
        port = (prompt('Which COM port is the Zigbee stick on? (for example COM3: see Device Manager > Ports)') || '').trim().toUpperCase();
        if (!port) { render(); return; }
      }
      save({port});
    });
    card.querySelector('.dr-off').onclick = () => { if (confirm('Turn off door and window sensors? Your sensors stay paired for next time.')) save({enabled: false}); };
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
      if (e.removed) { if (i >= 0) D.sensors.splice(i, 1); }
      else if (i >= 0) D.sensors[i] = e.state; else D.sensors.push(e.state);
      D.open = D.sensors.filter(s => s.open && ['door', 'window', 'gate'].includes(s.role)).map(s => s.name);
      if (e.paired) toast(`New sensor added: ${e.state.name}. Press Change to name it.`);
    }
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
