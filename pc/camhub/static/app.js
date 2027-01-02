'use strict';
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

let status = {cameras: []};
let clipList = [];
let currentDay = null;
let filter = 'all';
let camFilter = '';
let playing = null;

async function api(path, opts = {}) {
  const r = await fetch(path, {credentials: 'same-origin', ...opts,
    headers: {'Content-Type': 'application/json', ...(opts.headers || {})}});
  if (r.status === 401) { location.href = '/login'; throw new Error('login'); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || j.error || r.statusText);
  return j;
}

function fmtBytes(n) {
  if (n == null) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i > 2 ? 1 : 0)} ${u[i]}`;
}
function fmtDur(s) {
  if (s == null) return '';
  s = Math.round(s); const m = Math.floor(s / 60);
  return m ? `${m}m ${String(s % 60).padStart(2, '0')}s` : `${s}s`;
}
function fmtDay(d) {
  const today = new Date(); const dt = new Date(d + 'T12:00:00');
  const diff = Math.round((new Date(today.toDateString()) - new Date(dt.toDateString())) / 86400000);
  if (diff === 0) return 'Today';
  if (diff === 1) return 'Yesterday';
  return dt.toLocaleDateString(undefined, {weekday: 'short', day: 'numeric', month: 'short'});
}
// Times are shown the same way everywhere: 24-hour clock, no seconds (e.g. 13:05).
const hhmm = (d) => new Date(d).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
function store(k, v) {
  try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { /* private window */ }
  return null;
}
function toast(text, onTap) {
  const t = document.createElement('div'); t.className = 'toast'; t.textContent = text;
  if (onTap) {
    // An alert you can tap (or click) to open its recording.
    t.classList.add('tappable'); t.setAttribute('role', 'button'); t.tabIndex = 0;
    t.addEventListener('click', () => { t.remove(); onTap(); });
  }
  document.body.appendChild(t); setTimeout(() => t.remove(), onTap ? 8000 : 5000);
}

// ---------- tabs ----------
function showTab(name) {
  // On phones the less-used pages (Stats, Weather, Doors, AI, Server, Settings) open from More
  // (phone.js), so More stays lit while one of them is showing.
  const phone = matchMedia('(max-width: 760px)').matches;
  const lit = phone && (window.MORE_TABS || []).includes(name) ? 'more' : name;
  $$('nav button').forEach(b => b.classList.toggle('active', b.dataset.tab === lit));
  $$('main > section').forEach(s => s.classList.toggle('hidden', s.id !== 'tab-' + name));
  // Only stream live video while the Live tab is open, to save bandwidth on phones.
  const grid = window.gridActive && window.gridActive();
  $$('#live img').forEach(img => {
    if (!img.dataset.src) return;   // a still picture (Ring doorbell), not a live stream
    if (name === 'live' && !grid) img.src = img.dataset.src + '?t=' + Date.now();
    else img.removeAttribute('src');
  });
  if (name !== 'live') $$('#live .cam').forEach(c => c.stopListening && c.stopListening());
  if (name === 'recordings') loadDays();
  if (name === 'live' || name === 'today') { loadGlance(); if (window.loadHome) window.loadHome(); }
  if (name === 'settings') loadSettings();
  if (name === 'ai' && window.loadAi) window.loadAi();
  if (name === 'smart' && window.loadSmart) window.loadSmart();
  if (name === 'seen' && window.loadSightings) window.loadSightings();
  if (name === 'stats' && window.loadStats) window.loadStats();
  if (name === 'weather' && window.loadWeather) window.loadWeather();
  if (name === 'doors' && window.loadDoors) window.loadDoors();
  if (name === 'perf' && window.loadPerf) window.loadPerf();
}
$$('nav button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
// On phones the tab bar is moved out of the top bar to sit directly in the page, below the
// scrolling middle (see the end of style.css). The frame is sized to the screen area that is
// actually visible, measured here, so the tabs and the player's buttons are always on screen.
(function pinTabBar() {
  const bar = $('nav'), header = $('header'), phone = matchMedia('(max-width: 760px)');
  const place = () => {
    if (phone.matches) { if (bar.parentElement !== document.body) $('main').after(bar); }
    else if (bar.parentElement !== header) $('.header-right', header).before(bar);
    fit();
  };
  const fit = () => {
    const vv = window.visualViewport;
    // While pinch-zoomed the visible area is smaller than the page, so keep the last size then.
    if (vv && vv.scale > 1.01) return;
    const h = Math.round(vv ? Math.min(vv.height, window.innerHeight) : window.innerHeight);
    if (h > 0) document.documentElement.style.setProperty('--app-h', h + 'px');
  };
  place();
  if (phone.addEventListener) phone.addEventListener('change', place); else phone.addListener(place);
  window.addEventListener('resize', fit);
  window.addEventListener('orientationchange', () => setTimeout(fit, 250));
  if (window.visualViewport) window.visualViewport.addEventListener('resize', fit);
  window.addEventListener('pageshow', fit);
})();
// The page scrolls inside <main> on phones and as a whole on PCs: go back to the top of either.
window.scrollPageTop = function () { window.scrollTo({top: 0}); const m = $('main'); if (m) m.scrollTop = 0; };
$('#logout').addEventListener('click', async () => {
  // A phone set up for away access forgets its key, and the PC forgets the phone.
  const rm = window.HomeCamera && window.HomeCamera.remoteInfo ? JSON.parse(window.HomeCamera.remoteInfo()) : null;
  if (rm && rm.paired) await fetch('/api/remote/devices/self', {method: 'DELETE'}).catch(() => {});
  await fetch('/api/logout', {method: 'POST'});
  if (window.HomeCamera && window.HomeCamera.signOut) window.HomeCamera.signOut();
  location.href = '/login';
});

// ---------- live ----------
function buildLive() {
  const wrap = $('#live');
  $$('.cam', wrap).forEach(c => c.stopListening && c.stopListening());
  wrap.innerHTML = '';
  if (!status.cameras.length) {
    wrap.innerHTML = '<div class="card empty">No camera is set up yet. <button class="primary" id="go-settings">Set up a camera</button> <button id="go-restore">Restore a backup</button></div>';
    $('#go-settings').addEventListener('click', () => showTab('settings'));
    $('#go-restore').addEventListener('click', () => { settingsSection = 'fullbackup'; showTab('settings'); });
  }
  for (const c of status.cameras) {
    const el = $('#cam-tpl').content.firstElementChild.cloneNode(true);
    el.dataset.cam = c.id;
    $('.name', el).textContent = c.name;
    const img = $('img', el);
    img.dataset.src = `/api/cameras/${c.id}/live.mjpg`;
    if (!(window.gridActive && window.gridActive())) img.src = img.dataset.src;
    img.addEventListener('error', () => {
      $('.msg', el).classList.remove('hidden');
      setTimeout(() => { if (img.getAttribute('src')) img.src = img.dataset.src + '?t=' + Date.now(); }, 3000);
    });
    img.addEventListener('load', () => $('.msg', el).classList.add('hidden'));
    $('.snap', el).addEventListener('click', () => {
      const a = document.createElement('a');
      a.href = `/api/cameras/${c.id}/snapshot.jpg?hd=1`;
      a.download = `${c.id}-${new Date().toISOString().replace(/[:.]/g, '-')}.jpg`;
      a.click();
    });
    $('.full', el).addEventListener('click', () => {
      // Full screen, swiping sideways between cameras (phone.js).
      if (window.openCamViewer) { window.openCamViewer(c.id); return; }
      const v = $('.video-wrap', el);
      (v.requestFullscreen || v.webkitRequestFullscreen || (() => {})).call(v);
    });
    setupPtz(el, c.id);
    setupZoom(el, c.id);
    setupListen(el, c.id);
    setupTalk(el, c.id);
    setupPositions(el, c.id);
    wrap.appendChild(el);
    if (window.setupCamPanel) window.setupCamPanel(el, c.id);
  }
  if (window.ringLiveTiles) window.ringLiveTiles(wrap);
  updateLive();
}

function updateLive() {
  for (const c of status.cameras) {
    const el = $(`#live .cam[data-cam="${c.id}"]`);
    if (!el) { buildLive(); return; }
    const pill = $('.state', el);
    const hidden = !!(c.tapo && c.tapo.privacy);      // a Tapo camera's privacy mode: no picture on purpose
    pill.className = 'pill state ' + (hidden ? 'off' : c.recording ? 'rec' : c.online ? 'ok' : 'off');
    pill.textContent = hidden ? 'Privacy on' : c.recording ? '● Recording' : c.online ? 'Watching' : 'Offline';
    const why = $('.why', el);
    why.textContent = c.online ? '' : (c.problem || '');
    why.classList.toggle('hidden', c.online || !c.problem);
    $('.ptz', el).classList.toggle('hidden', !c.ptz);
    $('.ptz-speed', el).classList.toggle('hidden', !c.ptz);
    $('.cam-tools', el).classList.toggle('hidden', !c.ptz);
    $('.ov-home', el).classList.toggle('hidden', !c.ptz);
    el.classList.toggle('has-ptz', !!c.ptz);
    $('.lens', el).classList.toggle('hidden', !c.ptz_zoom);
    $('.talk', el).classList.toggle('hidden', !c.talk);
    $('.positions', el).classList.toggle('hidden', !c.ptz);
    if (c.ptz && el.renderPositions) el.renderPositions(c);
    if (window.tapoRow) window.tapoRow(el, c);
    if (window.updateCamPanel) window.updateCamPanel(el, c);
  }
  if (window.orderLive) window.orderLive();
}

function setupPtz(el, camId) {
  const speed = () => parseFloat($('.ptz-speed input', el).value);
  const send = (body) => api(`/api/cameras/${camId}/ptz`, {method: 'POST', body: JSON.stringify(body)})
    .catch(e => toast('Pan and tilt: ' + e.message));
  $$('.ptz button[data-d]', el).forEach(b => {
    const [x, y] = b.dataset.d.split(',').map(Number);
    holdButton(b, () => send({action: 'move', pan: x * speed(), tilt: y * speed()}), () => send({action: 'stop'}));
  });
  $('.ptz .home', el).addEventListener('click', () => send({action: 'home'}));
  $('.ov-home', el).addEventListener('click', () => send({action: 'home'}));
  // Dragging the picture (when it isn't zoomed in) turns the camera, like dragging a map:
  // drag right to look further left. Only one move is sent each time the direction changes.
  let dir = '';
  el.steer = {
    available: () => el.classList.contains('has-ptz'),
    move(dx, dy) {
      const ax = Math.abs(dx) > 24 ? -Math.sign(dx) : 0, ay = Math.abs(dy) > 24 ? Math.sign(dy) : 0;
      const d = `${ax},${ay}`;
      if (d === (dir || '0,0')) return;
      dir = d;
      if (d === '0,0') send({action: 'stop'});
      else send({action: 'move', pan: ax * speed(), tilt: ay * speed()});
    },
    end() { if (dir && dir !== '0,0') send({action: 'stop'}); dir = ''; },
  };
  for (const [cls, dir] of [['.lens-in', 1], ['.lens-out', -1]]) {
    holdButton($(cls, el), () => send({action: 'move', pan: 0, tilt: 0, zoom: dir * speed()}), () => send({action: 'stop'}));
  }
}

// Calls start when a button is pressed and stop when it's let go, for mouse and touch alike.
function holdButton(b, start, stop) {
  let held = false;
  const down = (ev) => {
    ev.preventDefault(); b.setPointerCapture && ev.pointerId != null && b.setPointerCapture(ev.pointerId);
    if (held) return;
    held = true; b.classList.add('held'); start();
  };
  const up = () => { if (!held) return; held = false; b.classList.remove('held'); stop(); };
  b.addEventListener('pointerdown', down);
  b.addEventListener('pointerup', up);
  b.addEventListener('pointercancel', up);
  b.addEventListener('lostpointercapture', up);
  b.addEventListener('contextmenu', ev => ev.preventDefault());
}

// ---------- zoom ----------
// Zooms into the picture itself, which works with every camera. Cameras with a zoom lens
// also get Lens buttons (see setupPtz).
function setupZoom(el, camId) {
  const wrap = $('.video-wrap', el), img = $('img', wrap), level = $('.zoom .zoom-level', el);
  let z = 1, ox = 0, oy = 0;          // scale and offset in pixels
  const apply = () => {
    const w = wrap.clientWidth, h = wrap.clientHeight;
    z = Math.max(1, Math.min(8, z));
    ox = Math.min(0, Math.max(w - w * z, ox));
    oy = Math.min(0, Math.max(h - h * z, oy));
    img.style.transform = z === 1 ? '' : `translate(${ox}px, ${oy}px) scale(${z})`;
    wrap.classList.toggle('zoomed', z > 1);
    level.textContent = (Math.round(z * 10) / 10) + '×';
  };
  const zoomAt = (nz, cx, cy) => {      // keep the point under (cx, cy) still
    nz = Math.max(1, Math.min(8, nz));
    ox = cx - (cx - ox) * nz / z; oy = cy - (cy - oy) * nz / z; z = nz; apply();
  };
  const centre = () => [wrap.clientWidth / 2, wrap.clientHeight / 2];
  $('.zoom-in', el).addEventListener('click', () => zoomAt(z * 1.5, ...centre()));
  $('.zoom-out', el).addEventListener('click', () => zoomAt(z / 1.5, ...centre()));
  level.addEventListener('click', () => { z = 1; apply(); });
  const onTools = (ev) => ev.target.closest && ev.target.closest('.overlay-tools');
  wrap.addEventListener('wheel', ev => {
    if (onTools(ev)) return;
    ev.preventDefault();
    const r = wrap.getBoundingClientRect();
    zoomAt(z * (ev.deltaY < 0 ? 1.2 : 1 / 1.2), ev.clientX - r.left, ev.clientY - r.top);
  }, {passive: false});
  wrap.addEventListener('dblclick', ev => {
    if (onTools(ev)) return;
    const r = wrap.getBoundingClientRect();
    if (z > 1) { z = 1; apply(); } else zoomAt(2.5, ev.clientX - r.left, ev.clientY - r.top);
  });
  // Drag to look around when zoomed in; pinch with two fingers to zoom.
  const pts = new Map();
  let pinch = null, steerFrom = null;
  wrap.addEventListener('pointerdown', ev => {
    if (onTools(ev)) return;
    wrap.setPointerCapture(ev.pointerId);
    pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
    steerFrom = pts.size === 1 && z === 1 && el.steer && el.steer.available() ? [ev.clientX, ev.clientY] : null;
    if (pts.size === 2) {
      if (steerFrom) { steerFrom = null; el.steer.end(); }
      const [a, b] = [...pts.values()];
      pinch = {d: Math.hypot(a[0] - b[0], a[1] - b[1]), z};
    }
  });
  wrap.addEventListener('pointermove', ev => {
    const p = pts.get(ev.pointerId);
    if (!p) return;
    const r = wrap.getBoundingClientRect();
    if (pts.size === 2 && pinch) {
      pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
      const [a, b] = [...pts.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      zoomAt(pinch.z * d / pinch.d, (a[0] + b[0]) / 2 - r.left, (a[1] + b[1]) / 2 - r.top);
      return;
    }
    if (steerFrom) { el.steer.move(ev.clientX - steerFrom[0], ev.clientY - steerFrom[1]); return; }
    if (z > 1) { ox += ev.clientX - p[0]; oy += ev.clientY - p[1]; apply(); }
    pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
  });
  const end = ev => {
    pts.delete(ev.pointerId); if (pts.size < 2) pinch = null;
    if (steerFrom && !pts.size) { steerFrom = null; el.steer.end(); }
  };
  wrap.addEventListener('pointerup', end);
  wrap.addEventListener('pointercancel', end);
  window.addEventListener('resize', apply);
}

// ---------- saved positions and patrol ----------
function setupPositions(el, camId) {
  const box = $('.positions', el), chips = $('.chips', box), form = $('.add-form', box);
  let shown = '';
  const call = (path, opts) => api(`/api/cameras/${camId}${path}`, opts);
  const render = (c) => {
    const key = JSON.stringify([c.presets, c.patrol, c.patrol_seconds, c.follow_motion]);
    if (key === shown) return;
    shown = key;
    chips.innerHTML = '';
    for (const p of c.presets || []) {
      const b = document.createElement('button');
      b.className = 'chip';
      b.textContent = p.name;
      const x = document.createElement('span'); x.className = 'x'; x.textContent = '✕';
      b.appendChild(x);
      b.addEventListener('click', async () => {
        if (box.classList.contains('editing')) {
          if (!confirm(`Forget the position "${p.name}"?`)) return;
          await call(`/presets/${encodeURIComponent(p.token)}`, {method: 'DELETE'}).catch(e => toast(e.message));
        } else {
          await call(`/presets/${encodeURIComponent(p.token)}/go`, {method: 'POST'}).catch(e => toast('Position: ' + e.message));
        }
        refreshStatus().catch(() => {});
      });
      chips.appendChild(b);
    }
    const n = (c.presets || []).length;
    $('.edit-pos', box).classList.toggle('hidden', !n);
    if (!n) box.classList.remove('editing');
    $('.patrol', box).checked = !!c.patrol;
    $('.patrol', box).disabled = n < 2;
    $('.patrol', box).parentElement.title = n < 2 ? 'Save at least two positions to patrol between them.' : $('.patrol', box).parentElement.title;
    const secs = $('.patrol-secs', box);
    if (![...secs.options].some(o => o.value === String(c.patrol_seconds))) {
      secs.add(new Option(`${c.patrol_seconds} s`, c.patrol_seconds));
    }
    secs.value = String(c.patrol_seconds || 30);
    $('.follow', box).checked = !!c.follow_motion;
  };
  el.renderPositions = render;
  $('.add-pos', box).addEventListener('click', () => {
    form.classList.remove('hidden'); $('.add-pos', box).classList.add('hidden'); $('.pos-name', box).focus();
  });
  const close = () => { form.classList.add('hidden'); $('.add-pos', box).classList.remove('hidden'); $('.pos-name', box).value = ''; };
  $('.cancel-pos', box).addEventListener('click', close);
  const save = async () => {
    const name = $('.pos-name', box).value.trim();
    if (!name) { $('.pos-name', box).focus(); return; }
    try {
      await call('/presets', {method: 'POST', body: JSON.stringify({name})});
      toast(`Saved "${name}". Tap it to turn the camera back there.`);
      close();
      shown = '';
      await refreshStatus();
    } catch (e) { toast('Save position: ' + e.message); }
  };
  $('.save-pos', box).addEventListener('click', save);
  $('.pos-name', box).addEventListener('keydown', ev => { if (ev.key === 'Enter') save(); if (ev.key === 'Escape') close(); });
  $('.edit-pos', box).addEventListener('click', () => {
    box.classList.toggle('editing');
    $('.edit-pos', box).textContent = box.classList.contains('editing') ? 'Done' : 'Edit';
  });
  const patrol = (body) => call('/patrol', {method: 'PUT', body: JSON.stringify(body)})
    .then(() => { shown = ''; return refreshStatus(); }).catch(e => toast(e.message));
  $('.patrol', box).addEventListener('change', ev => patrol({enabled: ev.target.checked}));
  $('.patrol-secs', box).addEventListener('change', ev => patrol({dwell_seconds: parseInt(ev.target.value, 10)}));
  $('.follow', box).addEventListener('change', ev => patrol({follow_motion: ev.target.checked}));
}

// ---------- listen ----------
// The recorder sends plain 16-bit samples; we play them as they arrive to keep the delay short.
function setupListen(el, camId) {
  const b = $('.listen', el);
  let ctl = null;
  const label = (t) => { b.title = t; b.setAttribute('aria-label', t); };
  const off = () => {
    if (ctl) { ctl.abort(); ctl = null; }
    b.setAttribute('aria-pressed', 'false'); b.classList.remove('waiting'); label('Listen');
  };
  b.addEventListener('click', async () => {
    if (ctl) { off(); return; }
    ctl = new AbortController();
    const mine = ctl;
    b.setAttribute('aria-pressed', 'true'); b.classList.add('waiting'); label('Connecting to the sound…');
    const ac = new (window.AudioContext || window.webkitAudioContext)();
    mine.signal.addEventListener('abort', () => ac.close());
    try {
      const r = await fetch(`/api/cameras/${camId}/listen`, {credentials: 'same-origin', signal: mine.signal});
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || r.statusText);
      }
      b.classList.remove('waiting'); label('Stop listening');
      const rate = parseInt(r.headers.get('X-Sample-Rate') || '8000', 10);
      const reader = r.body.getReader();
      let next = 0, spare = null;
      while (true) {
        const {value, done} = await reader.read();
        if (done) break;
        let bytes = value;
        if (spare) { bytes = new Uint8Array(spare.length + value.length); bytes.set(spare); bytes.set(value, spare.length); spare = null; }
        if (bytes.length % 2) { spare = bytes.slice(-1); bytes = bytes.slice(0, -1); }
        if (!bytes.length) continue;
        const pcm = new Int16Array(bytes.buffer, bytes.byteOffset, bytes.length / 2);
        const buf = ac.createBuffer(1, pcm.length, rate);
        const ch = buf.getChannelData(0);
        for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
        const src = ac.createBufferSource(); src.buffer = buf; src.connect(ac.destination);
        // Start a little behind so small hiccups in the network don't cause gaps,
        // and catch up if we've fallen more than a second behind.
        if (next < ac.currentTime || next > ac.currentTime + 1) next = ac.currentTime + 0.25;
        src.start(next); next += buf.duration;
      }
      if (ctl === mine) toast('The sound from the camera stopped.');
    } catch (e) {
      if (e.name !== 'AbortError') toast('Listen: ' + e.message);
    }
    if (ctl === mine) off();
  });
  // Stop when leaving the Live tab.
  document.addEventListener('visibilitychange', () => { if (document.hidden) off(); });
  el.stopListening = off;
}

// ---------- talk ----------
// Hold the button to speak through the camera's speaker. In the phone app the app records
// the microphone itself, because Android only lets secure (https) pages use it.
function setupTalk(el, camId) {
  const b = $('.talk', el);
  let session = null;
  const start = async () => {
    if (window.HomeCamera && window.HomeCamera.startTalk) {
      window.HomeCamera.startTalk(camId);
      session = {native: true};
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      toast('Talk: this browser only allows the microphone on a secure (https) page or on this PC itself. Use the phone app, or open A.S.D Home Security at http://localhost:8080 on the PC.');
      return;
    }
    const s = session = {queue: [], stopped: false, seq: 0};
    try {
      s.stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}});
    } catch (e) {
      toast('Talk: the microphone was not allowed (' + e.message + ').');
      session = null; return;
    }
    if (s.stopped) { s.stream.getTracks().forEach(t => t.stop()); return; }
    s.ac = new (window.AudioContext || window.webkitAudioContext)();
    const src = s.ac.createMediaStreamSource(s.stream);
    const proc = s.ac.createScriptProcessor(2048, 1, 1);
    const ratio = s.ac.sampleRate / 8000;
    let pos = 0;
    proc.onaudioprocess = ev => {
      const inp = ev.inputBuffer.getChannelData(0);
      const out = [];
      for (; pos < inp.length; pos += ratio) {
        const v = Math.max(-1, Math.min(1, inp[Math.floor(pos)]));
        out.push(v < 0 ? v * 32768 : v * 32767);
      }
      pos -= inp.length;
      s.queue.push(Int16Array.from(out));
    };
    src.connect(proc); proc.connect(s.ac.destination);
    const flush = async () => {
      if (!s.queue.length) return;
      const n = s.queue.reduce((a, q) => a + q.length, 0);
      const all = new Int16Array(n); let o = 0;
      for (const q of s.queue.splice(0)) { all.set(q, o); o += q.length; }
      try {
        const r = await fetch(`/api/cameras/${camId}/talk?seq=${s.seq++}`, {method: 'POST', credentials: 'same-origin',
          headers: {'Content-Type': 'application/octet-stream'}, body: all.buffer});
        if (!r.ok && !s.failed) {
          s.failed = true;
          const j = await r.json().catch(() => ({}));
          toast('Talk: ' + (j.detail || r.statusText));
        }
      } catch (e) { /* the next chunk will try again */ }
    };
    s.timer = setInterval(flush, 200);
    s.flush = flush;
  };
  const stop = () => {
    const s = session; session = null;
    if (!s) return;
    if (s.native) { window.HomeCamera.stopTalk(); return; }
    s.stopped = true;
    clearInterval(s.timer);
    if (s.flush) s.flush();
    if (s.stream) s.stream.getTracks().forEach(t => t.stop());
    if (s.ac) s.ac.close();
  };
  holdButton(b, () => { if (!session) start(); }, stop);
  // The phone's Home screen has its own Talk button (mobile.js).
  el.talkStart = () => { if (!session) start(); };
  el.talkStop = stop;
}

// ---------- recordings ----------
let pickedDay = false;   // a day chosen with the date picker, kept even if nothing was recorded then
async function loadDays() {
  const days = await api('/api/days' + (camFilter ? `?camera=${camFilter}` : ''));
  const wrap = $('#days'); wrap.innerHTML = '';
  const pick = $('#day-pick');
  if (days.length) { pick.min = days[days.length - 1].date; pick.max = days[0].date; }
  if (!days.length && !pickedDay) {
    selecting = false; selected.clear(); updateSelBar();
    $('#clips').innerHTML = '<div class="empty">No recordings yet. Clips appear here when the camera sees movement.</div>'; return;
  }
  if (!currentDay || (!pickedDay && !days.find(d => d.date === currentDay))) currentDay = days[0].date;
  pick.value = currentDay;
  $('.day-pick-text').textContent = days.slice(0, 7).find(d => d.date === currentDay) ? 'Pick a day' : fmtDay(currentDay);
  $('.day-pick').classList.toggle('active', !days.slice(0, 7).find(d => d.date === currentDay));
  // The last week as buttons; older days are in the date picker.
  for (const d of days.slice(0, 7)) {
    const b = document.createElement('button');
    b.textContent = `${fmtDay(d.date)} (${d.count})`;
    b.classList.toggle('active', d.date === currentDay);
    b.addEventListener('click', () => { currentDay = d.date; pickedDay = false; selected.clear(); lastPicked = null; loadDays(); });
    wrap.appendChild(b);
  }
  const act = $('button.active', wrap);
  if (act) act.scrollIntoView({block: 'nearest', inline: 'nearest'});
  await loadClips();
}

async function loadClips() {
  const q = new URLSearchParams({date: currentDay}); if (camFilter) q.set('camera', camFilter);
  clipList = await api('/api/clips?' + q);
  renderClips();
}

// The filters: All, People, Cars ("vehicle") and Parcels; the last two only show on days that have them.
function visibleClips() { return clipList.filter(c => filter === 'all' || c[filter]); }
const FILTER_EMPTY = {person: 'people', vehicle: 'cars', parcel: 'parcels', animal: 'animals'};
function setFilter(f) {
  filter = FILTER_EMPTY[f] ? f : 'all';
  $$('#filter button').forEach(x => x.classList.toggle('active', x.dataset.f === filter));
}
function showFilterButtons() {
  for (const f of ['vehicle', 'parcel', 'animal']) {
    const b = $(`#filter button[data-f="${f}"]`);
    if (b) b.classList.toggle('hidden', filter !== f && !clipList.some(c => c[f]));
  }
}

// What a recording mainly shows, for its badge and colour (the same colours as the timeline).
const KIND_LABEL = {person: 'Person', vehicle: 'Car', parcel: 'Parcel', animal: 'Animal', motion: 'Movement'};
function clipKind(c) {
  if (!c) return 'motion';
  return c.person ? 'person' : c.vehicle ? 'vehicle' : c.parcel ? 'parcel' : c.animal ? 'animal' : 'motion';
}
function dayPart(d) {
  const h = d.getHours();
  return h < 6 ? 'Night' : h < 12 ? 'Morning' : h < 18 ? 'Afternoon' : 'Evening';
}

function renderClips() {
  const wrap = $('#clips'); wrap.innerHTML = '';
  const list = visibleClips();
  showFilterButtons();
  if (!list.length) {
    wrap.innerHTML = `<div class="empty">${filter !== 'all' ? `No recordings with ${FILTER_EMPTY[filter]} on ${esc(fmtDay(currentDay))}.`
      : `Nothing was recorded on ${esc(fmtDay(currentDay))}.`}</div>`;
    updateSelBar(); return;
  }
  const multi = allCams().length > 1;
  let lastPart = null;
  for (const c of list) {
    // Grouped by part of the day (newest first), so a long day is easy to scan.
    const part = dayPart(new Date(c.start));
    if (part !== lastPart) {
      lastPart = part;
      const h = document.createElement('div'); h.className = 'clip-group'; h.textContent = part;
      wrap.appendChild(h);
    }
    const kind = clipKind(c);
    const b = document.createElement('button'); b.className = 'clip k-' + kind;
    b.classList.toggle('current', playing === c.id);
    const t = new Date(c.start);
    b.innerHTML = `<div class="thumb" style="background-image:url('/api/clips/${c.id}/thumb?w=480')">
        <span class="badge kind k-${kind}">${KIND_LABEL[kind]}</span>
        ${c.parcel && kind !== 'parcel' ? '<span class="badge kind k-parcel">Parcel</span>' : ''}
        ${c.keep ? '<span class="badge keep" title="Kept: never shrunk or deleted automatically">★ Kept</span>' : ''}</div>
      <div class="meta"><span class="when">${hhmm(t)}${multi ? ' · ' + esc(camName(c.camera)) : ''}</span>
      <span class="muted">${fmtDur(c.duration)}</span></div>
      ${c.summary ? `<div class="ai-summary" title="Described by AI">${esc(c.summary)}</div>`
        : c.caption ? `<div class="ai-summary caption" title="What this recording shows (worked out on this PC)">${esc(c.caption)}</div>` : ''}
      ${(c.seen || []).length ? `<div class="clip-seen">${c.seen.map(s => `<span class="pill">${esc(s)}</span>`).join(' ')}</div>` : ''}`;
    b.dataset.id = c.id;
    b.classList.toggle('picked', selecting && selected.has(c.id));
    b.setAttribute('aria-pressed', selecting ? String(selected.has(c.id)) : 'false');
    b.insertAdjacentHTML('afterbegin', '<span class="tick" aria-hidden="true"></span>');
    b.addEventListener('click', (e) => {
      if (b.dataset.held) { delete b.dataset.held; return; }   // the long press already picked it
      if (selecting) pick(c.id, e.shiftKey); else openClip(c.id);
    });
    longPress(b, () => { b.dataset.held = '1'; if (!selecting) startSelect(); pick(c.id, false); });
    wrap.appendChild(b);
  }
  wrap.classList.toggle('selecting', selecting);
  updateSelBar();
}

// ---------- choosing several recordings (Select, or press and hold one) ----------
let selecting = false;
const selected = new Set();
let lastPicked = null;

function longPress(el, fire) {
  let timer = null, x = 0, y = 0;
  const cancel = () => { clearTimeout(timer); timer = null; };
  el.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    x = e.clientX; y = e.clientY; cancel();
    timer = setTimeout(() => { timer = null; if (navigator.vibrate) navigator.vibrate(15); fire(); }, 500);
  });
  el.addEventListener('pointermove', (e) => { if (timer && Math.hypot(e.clientX - x, e.clientY - y) > 10) cancel(); });
  ['pointerup', 'pointerleave', 'pointercancel'].forEach(t => el.addEventListener(t, cancel));
  el.addEventListener('contextmenu', (e) => { if (el.dataset.held || timer) e.preventDefault(); });
}

function startSelect() {
  selecting = true; selected.clear(); lastPicked = null;
  renderClips();
}
function stopSelect() {
  selecting = false; selected.clear(); lastPicked = null;
  renderClips();
}
function pick(id, range) {
  const list = visibleClips().map(c => c.id);
  if (range && lastPicked && list.includes(lastPicked)) {
    // Shift-click on the PC picks everything between the last one and this one.
    const [a, b] = [list.indexOf(lastPicked), list.indexOf(id)].sort((p, q) => p - q);
    list.slice(a, b + 1).forEach(x => selected.add(x));
  } else if (selected.has(id)) selected.delete(id);
  else selected.add(id);
  lastPicked = id;
  $$('#clips .clip').forEach(el => {
    el.classList.toggle('picked', selected.has(el.dataset.id));
    el.setAttribute('aria-pressed', String(selected.has(el.dataset.id)));
  });
  updateSelBar();
}
function pickedIds() { return visibleClips().map(c => c.id).filter(id => selected.has(id)); }
function updateSelBar() {
  const bar = $('#selbar'); if (!bar) return;
  bar.classList.toggle('hidden', !selecting);
  $('#sel-start').classList.toggle('hidden', selecting);
  if (!selecting) return;
  const n = pickedIds().length, total = visibleClips().length;
  $('#sel-count').textContent = n ? `${n} of ${total} selected` : 'Tap recordings to select them';
  $('#sel-all').textContent = n && n === total ? 'Select none' : 'Select all';
  $('#sel-all').disabled = !total;
  $('#sel-delete').disabled = !n;
  $('#sel-delete').textContent = n ? `Delete ${n}` : 'Delete';
}
$('#sel-start').addEventListener('click', startSelect);
$('#sel-cancel').addEventListener('click', stopSelect);
$('#sel-all').addEventListener('click', () => {
  const ids = visibleClips().map(c => c.id);
  if (ids.length && ids.every(id => selected.has(id))) selected.clear(); else ids.forEach(id => selected.add(id));
  renderClips();
});
$('#sel-delete').addEventListener('click', async () => {
  const ids = pickedIds(); if (!ids.length) return;
  const words = ids.length === 1 ? 'this recording' : `these ${ids.length} recordings`;
  if (!confirm(`Delete ${words} from ${fmtDay(currentDay)}? This can't be undone.`)) return;
  const btn = $('#sel-delete'); btn.disabled = true; btn.textContent = 'Deleting…';
  try {
    const r = await api('/api/clips/delete', {method: 'POST', body: JSON.stringify({ids})});
    const n = r.deleted.length, k = (r.kept || []).length;
    toast((n === 1 ? '1 recording deleted' : `${n} recordings deleted`)
      + (k ? `. ${k} marked Keep ${k === 1 ? 'was' : 'were'} left (delete ${k === 1 ? 'it' : 'them'} from the player)` : ''));
  } catch (e) {
    toast('Could not delete: ' + e.message);
  }
  selecting = false; selected.clear(); lastPicked = null;
  await loadDays();
  updateSelBar();
});
// Cameras plus Ring doorbells (which have recordings and alerts, but no live stream here).
// In the order picked on the Live tab (cams.js).
function allCams() { return sortCams(status.cameras.concat(status.extra_cameras || [])); }
function sortCams(list) {
  const order = status.camera_order || [];
  const at = (c) => { const i = order.indexOf(c.id); return i < 0 ? order.length : i; };
  return list.slice().sort((a, b) => at(a) - at(b));
}
function camName(id) { const c = allCams().find(x => x.id === id); return c ? c.name : id; }

// A clip id is "<camera>_<YYYYMMDD>_<HHMMSS>": the camera and when it started.
function clipCamera(id) { return String(id).split('_').slice(0, -2).join('_'); }
function clipStart(id) {
  const [d, t] = String(id).split('_').slice(-2);
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}T${t.slice(0, 2)}:${t.slice(2, 4)}:${t.slice(4, 6)}`;
}
function liveCamera(id) { return status.cameras.find(x => x.id === id); }

// Zoom into a recording: pinch, mouse wheel, double-tap (zoom.js). While zoomed in the video's
// own controls would be blown up with the picture, so a small play button and Reset show instead.
const playerZoom = makeZoomable($('#stage'), $('#video'), {
  ignore: '.zoom-tools',
  onChange(z) {
    const v = $('#video'), on = z > 1;
    if (v.getAttribute('src')) v.controls = !on;
    $('#zoom-tools').classList.toggle('hidden', !on);
    $('#zoom-level').textContent = (Math.round(z * 10) / 10) + '×';
  },
});
$('#zoom-reset').addEventListener('click', () => playerZoom.reset());
$('#zoom-play').addEventListener('click', () => { const v = $('#video'); if (v.paused) v.play().catch(() => {}); else v.pause(); });
['play', 'pause', 'emptied'].forEach(t => $('#video').addEventListener(t, () => $('#zoom-play').classList.toggle('paused', $('#video').paused)));

// A recording opened from an alert while it's still being made: show its photo and wait for it.
let pendingClip = null, pendingTimer = null;
function stopPending() { pendingClip = null; clearInterval(pendingTimer); pendingTimer = null; }
async function checkPending() {
  const id = pendingClip; if (!id || playing !== id) { stopPending(); return; }
  try {
    const q = new URLSearchParams({date: clipStart(id).slice(0, 10)}); if (camFilter) q.set('camera', camFilter);
    const list = await api('/api/clips?' + q);
    if (pendingClip !== id || playing !== id) return;
    if (list.some(x => x.id === id)) { clipList = list; openClip(id); renderClips(); }
  } catch (e) { /* try again shortly */ }
}

function openClip(id) {
  playing = id;
  const c = clipList.find(x => x.id === id);
  const v = $('#video'), msg = $('#stage-msg');
  const cam = c ? c.camera : clipCamera(id);
  playerZoom.reset();
  stopPending();
  if (c) {
    v.removeAttribute('poster');
    v.controls = true;
    v.src = `/api/clips/${id}/video`;
    v.play().catch(() => {});
    msg.classList.add('hidden');
  } else {
    // Not in the list: still being recorded (an alert tapped straight away), or deleted.
    v.pause(); v.removeAttribute('src'); v.load();
    v.controls = false;
    v.poster = `/api/clips/${encodeURIComponent(id)}/thumb?w=1280`;
    const live = liveCamera(cam);
    const recording = !!(live && live.recording_clip === id);
    msg.innerHTML = recording
      ? '<span class="rec-dot"></span><b>Still recording</b><span>It plays here as soon as it finishes. Watch live to see what\'s happening now.</span>'
      : '<b>Getting this recording…</b><span>If it doesn\'t appear, it may have been deleted.</span>';
    msg.classList.remove('hidden');
    pendingClip = id;
    pendingTimer = setInterval(checkPending, recording ? 5000 : 3000);
    // Not recording and still missing after a while: say so.
    if (!recording) setTimeout(() => {
      if (pendingClip === id && playing === id && !(liveCamera(cam) || {}).recording) {
        msg.innerHTML = '<b>This recording isn\'t here</b><span>It may have been deleted, or it couldn\'t be saved.</span>';
      }
    }, 12000);
  }
  const start = c ? c.start : clipStart(id);
  const when = new Date(start);
  $('#player-title').innerHTML = `<b>${esc(camName(cam))} · ${esc(fmtDay(start.slice(0, 10)))} ${esc(hhmm(when))}</b>
       <span class="muted">${c ? esc(c.summary || c.caption || (c.seen || []).join(', ') || (c.person ? 'Person' : 'Motion')) : 'Recording'}</span>`;
  closeMenu();
  $('#watch-live').classList.toggle('hidden', !liveCamera(cam));
  $('#watch-live').dataset.cam = cam;
  $('#download').classList.toggle('hidden', !c);
  $('#delete').classList.toggle('hidden', !c);
  $('#keep').classList.toggle('hidden', !c);
  setKeepLabel(c);
  $('#describe').classList.toggle('hidden', !c || !!c.summary || !window.describeClip);
  $('#download').href = `/api/clips/${id}/video?download=1`;
  $('#photo').href = `/api/clips/${id}/thumb?w=0`;
  $('#photo').download = `${id.replace(/[^\w-]+/g, '-')}.jpg`;
  $('#evidence').dataset.url = `/api/evidence/clip/${encodeURIComponent(id)}`;
  $('#player').classList.remove('hidden');
  const list = visibleClips(); const i = list.findIndex(x => x.id === id);
  $('#prev').disabled = i <= 0; $('#next').disabled = i < 0 || i >= list.length - 1;
  history.replaceState(null, '', '#clip=' + id);
  if (window.vehicleInfoForClip) window.vehicleInfoForClip(id);
  if (window.onClipOpened) window.onClipOpened(id, c);
}
function closeMenu() {
  $('#player-menu').classList.add('hidden'); $('#player-more').setAttribute('aria-expanded', 'false');
}
$('#player-more').addEventListener('click', (e) => {
  e.stopPropagation();
  const open = $('#player-menu').classList.contains('hidden');
  $('#player-menu').classList.toggle('hidden', !open); $('#player-more').setAttribute('aria-expanded', String(open));
});
document.addEventListener('click', (e) => { if (!e.target.closest('.menu-wrap')) closeMenu(); });
$$('#player-menu a').forEach(a => a.addEventListener('click', () => setTimeout(closeMenu, 50)));
$('#evidence').addEventListener('click', (e) => { e.preventDefault(); exportEvidence(e.currentTarget.dataset.url); });
// Evidence export (evidence.py): the zip is made on the PC, then shared from the phone app's share
// sheet, or downloaded on a PC (and by older phone apps, into Downloads).
function exportEvidence(path) {
  const url = new URL(path, location.href).href;
  if (window.HomeCamera && typeof HomeCamera.shareFile === 'function') {
    HomeCamera.shareFile(url);
    toast('Making the evidence zip…');
    return;
  }
  toast('Making the evidence zip. It will download in a moment.');
  const a = document.createElement('a'); a.href = url; a.download = '';
  document.body.appendChild(a); a.click(); a.parentNode.removeChild(a);
}
window.exportEvidence = exportEvidence;
// Swipe the video left for the next (older) recording, right for the newer one.
(function swipe() {
  const v = $('#video'); let start = null;
  v.addEventListener('touchstart', (e) => {
    if (e.touches.length > 1 || playerZoom.zoomed()) { start = null; return; }
    const t = e.touches[0], r = v.getBoundingClientRect();
    // Not on the video's own controls along the bottom.
    start = e.touches.length === 1 && t.clientY < r.bottom - 70 ? [t.clientX, t.clientY, Date.now()] : null;
  }, {passive: true});
  v.addEventListener('touchend', (e) => {
    if (!start || e.touches.length || playerZoom.zoomed() || playerZoom.busy()) { if (!e.touches.length) start = null; return; }
    const t = e.changedTouches[0], dx = t.clientX - start[0], dy = t.clientY - start[1];
    if (Math.abs(dx) > 70 && Math.abs(dx) > 2 * Math.abs(dy) && Date.now() - start[2] < 600) step(dx < 0 ? 1 : -1);
    start = null;
  }, {passive: true});
})();
function closeClip() {
  closeMenu();
  stopPending();
  playerZoom.reset();
  const v = $('#video'); v.pause(); v.removeAttribute('src'); v.removeAttribute('poster'); v.load();
  $('#player').classList.add('hidden'); playing = null;
  history.replaceState(null, '', location.pathname);
  renderClips();
}
function step(d) {
  const list = visibleClips(); const i = list.findIndex(x => x.id === playing);
  if (list[i + d]) openClip(list[i + d].id);
}
$('#close').addEventListener('click', closeClip);

// Watch live: from a recording (or an alert) straight to that camera's live picture.
window.watchLive = function (camId) {
  if (!$('#player').classList.contains('hidden')) closeClip();
  showTab('live');
  const el = $(`#live .cam[data-cam="${CSS.escape(camId)}"]`);
  if (el && !(window.gridActive && window.gridActive())) {
    el.scrollIntoView({block: 'start', behavior: 'smooth'});
    el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1600);
  }
};
$('#watch-live').addEventListener('click', () => watchLive($('#watch-live').dataset.cam));

// ---------- photos, full screen with zoom ----------
const photoZoom = makeZoomable($('#photo-stage'), $('#photo-img'));
$('#photo-in').addEventListener('click', () => photoZoom.zoomIn());
$('#photo-out').addEventListener('click', () => photoZoom.zoomOut());
window.viewPhoto = function (src, title, fileName) {
  const img = $('#photo-img');
  photoZoom.reset();
  img.src = src;
  $('#photo-title').innerHTML = title ? `<b>${esc(title)}</b>` : '';
  $('#photo-save').href = src;
  $('#photo-save').download = fileName || 'photo.jpg';
  $('#photo-view').classList.remove('hidden');
};
function closePhoto() {
  $('#photo-view').classList.add('hidden');
  photoZoom.reset();
  $('#photo-img').removeAttribute('src');
}
$('#photo-close').addEventListener('click', closePhoto);
$('#view-photo').addEventListener('click', () => {
  closeMenu();
  if (!playing) return;
  $('#video').pause();
  viewPhoto(`/api/clips/${encodeURIComponent(playing)}/thumb?w=0`, $('#player-title b') ? $('#player-title b').textContent : '',
    `${playing.replace(/[^\w-]+/g, '-')}.jpg`);
});
// Alert pictures, Who's been pictures and so on: tap one to see it big and zoom in.
document.addEventListener('click', (e) => {
  const img = e.target.closest && e.target.closest('img.zoomable');
  if (!img || !img.getAttribute('src')) return;
  e.preventDefault(); e.stopPropagation();
  viewPhoto(img.dataset.full || img.src, img.dataset.title || img.alt || '');
}, true);

// The phone's Back button: close the top-most thing that's open. True if something was.
window.appBack = function () {
  if (!$('#photo-view').classList.contains('hidden')) { closePhoto(); return true; }
  if (!$('#player').classList.contains('hidden')) {
    if (!$('#player-menu').classList.contains('hidden')) closeMenu(); else closeClip();
    return true;
  }
  if (selecting) { stopSelect(); return true; }
  return false;
};
$('#prev').addEventListener('click', () => step(-1));
$('#next').addEventListener('click', () => step(1));
// Keep (the star): never shrunk to save space and never deleted automatically (shrink.py, storage.py).
function setKeepLabel(c) {
  const on = !!(c && c.keep);
  $('#keep span').textContent = on ? 'Stop keeping' : 'Keep this recording';
  $('#keep').classList.toggle('on', on);
}
$('#keep').addEventListener('click', async () => {
  closeMenu();
  const c = clipList.find(x => x.id === playing); if (!c) return;
  try {
    const r = await api(`/api/clips/${c.id}/keep`, {method: 'POST', body: JSON.stringify({keep: !c.keep})});
    c.keep = r.keep; setKeepLabel(c); renderClips();
    if (window.onClipOpened && playing === c.id) window.onClipOpened(c.id, c);
    toast(c.keep ? 'Kept. It won\'t be shrunk or deleted automatically.' : 'No longer kept');
  } catch (e) { toast('Could not change it: ' + e.message); }
});
$('#delete').addEventListener('click', async () => {
  closeMenu();
  const kc = clipList.find(x => x.id === playing);
  const ask = kc && kc.keep ? "This recording is marked Keep. Delete it anyway? This can't be undone."
    : "Delete this recording? This can't be undone.";
  if (!playing || !confirm(ask)) return;
  const id = playing; const list = visibleClips(); const i = list.findIndex(x => x.id === id);
  await api('/api/clips/' + id, {method: 'DELETE'});
  clipList = clipList.filter(x => x.id !== id);
  const nextClip = visibleClips()[Math.min(i, visibleClips().length - 1)];
  if (nextClip) openClip(nextClip.id); else { closeClip(); loadDays(); }
});
document.addEventListener('keydown', (e) => {
  if (!$('#photo-view').classList.contains('hidden')) {
    if (e.key === 'Escape') closePhoto();
    if (e.key === '+' || e.key === '=') photoZoom.zoomIn();
    if (e.key === '-') photoZoom.zoomOut();
    if (e.key === '0') photoZoom.reset();
    return;
  }
  if ($('#player').classList.contains('hidden')) {
    if (e.key === 'Escape' && selecting) stopSelect();
    return;
  }
  if (e.key === 'Escape') { if (!$('#player-menu').classList.contains('hidden')) closeMenu(); else closeClip(); }
  if (e.key === 'ArrowLeft' && e.altKey) step(-1);
  if (e.key === 'ArrowRight' && e.altKey) step(1);
  if (e.key === '+' || e.key === '=') playerZoom.zoomIn();
  if (e.key === '-') playerZoom.zoomOut();
  if (e.key === '0') playerZoom.reset();
});
$$('#filter button').forEach(b => b.addEventListener('click', () => { setFilter(b.dataset.f); renderClips(); }));
$('#cam-filter').addEventListener('change', (e) => { camFilter = e.target.value; currentDay = null; pickedDay = false; loadDays(); });
$('#day-pick').addEventListener('change', (e) => {
  if (!e.target.value) return;
  currentDay = e.target.value; pickedDay = true; selected.clear(); lastPicked = null; loadDays();
});
// On phones the "Ask your recordings" box stays tucked away until the search button is pressed.
$('#ask-toggle').addEventListener('click', () => {
  const ask = $('#ask'); const open = !ask.classList.contains('open');
  ask.classList.toggle('open', open);
  $('#ask-toggle').setAttribute('aria-expanded', String(open));
  if (open) { const i = $('input', ask); if (i) i.focus(); }
});

// ---------- settings ----------
const FIELDS = [
  ['person_only', 'Only record when a person is seen', 'bool',
    'Ignores cars, animals, trees and rain. Recording still continues while anything moves.'],
  ['sensitivity', 'Motion sensitivity', 'range', 'Higher picks up smaller changes. 1 to 10.', 1, 10, 1],
  ['min_area_percent', 'Minimum movement size (% of picture)', 'number', 'How much of the picture must change.', 0.05, 50, 0.05],
  ['person_confidence', 'Person detection certainty', 'range', 'Higher means fewer false alarms but may miss people far away.', 0.2, 0.95, 0.05],
  ['pre_seconds', 'Seconds before motion to keep', 'number', 'Held in memory, so nothing is written until motion.', 0, 30, 1],
  ['post_seconds', 'Seconds to keep recording after motion stops', 'number', '', 3, 120, 1],
  ['max_clip_minutes', 'Longest single clip (minutes)', 'number', 'Long activity is split into clips of this length.', 1, 60, 1],
];

// Settings come in sections, one shown at a time: a menu down the side on the PC, a row of
// buttons along the top on phones.
const SETTINGS_SECTIONS = [
  ['cameras', 'Cameras and motion', '<rect x="3" y="6" width="13" height="12" rx="2.5"/><path d="M16 10.5 21 8v8l-5-2.5"/>'],
  ['privacy', 'Privacy areas', '<path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/>'],
  ['alerts', 'Alerts', '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20a2 2 0 0 0 4 0"/>'],
  ['ring', 'Ring doorbell', '<rect x="7" y="3" width="10" height="18" rx="3"/><circle cx="12" cy="9" r="2.2"/><circle cx="12" cy="16" r="1.6"/>'],
  ['guard', 'Smart protection', '<path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/><path d="M12 8v4l2.5 1.5"/>'],
  ['area', 'Your area', '<path d="M12 21s-6.5-6-6.5-11a6.5 6.5 0 0 1 13 0c0 5-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>'],
  ['vehicles', 'Cars and vans', '<path d="M5 16V11.5L7 7h10l2 4.5V16M4 16h16v2.5H4zM5 11.5h14"/>'],
  ['smarthome', 'Smart home', '<path d="M4 11l8-6.5 8 6.5M6.5 9.5V19h11V9.5"/><path d="M10 19v-4h4v4"/>'],
  ['storage', 'Recordings and backup', '<ellipse cx="12" cy="6" rx="7.5" ry="2.5"/><path d="M4.5 6v12c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5V6M4.5 12c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5"/>'],
  ['fullbackup', 'Back up and restore', '<path d="M4 12a8 8 0 1 0 2.6-5.9L4 8.5M4 4v4.5h4.5"/><path d="M12 8v4.5l3 1.8"/>'],
  ['aiusage', 'AI usage and cost', '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'],
  ['away', 'Away from home and TV', '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.5 2.5 3.5 5.5 3.5 8.5s-1 6-3.5 8.5c-2.5-2.5-3.5-5.5-3.5-8.5s1-6 3.5-8.5z"/>'],
  ['app', 'Updates and look', '<path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/>'],
  ['news', "What's new", '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M5 18.5h6M5 21h10"/>'],
];
let settingsSection = store('settings-section') || 'cameras';
let settingsBuilding = null;

async function loadSettings() {
  // Opening the tab twice quickly shouldn't build everything twice.
  if (settingsBuilding) return settingsBuilding;
  settingsBuilding = buildSettings().finally(() => { settingsBuilding = null; });
  return settingsBuilding;
}

async function buildSettings() {
  // The same cards can be open under a camera on the Live tab: only one copy at a time.
  if (window.closeCamSettings) window.closeCamSettings();
  const groups = Object.fromEntries(SETTINGS_SECTIONS.map(([k]) => [k, []]));
  groups.cameras.push(await camerasCard());
  for (const c of status.cameras) {
    const s = await api(`/api/cameras/${c.id}/settings`);
    groups.cameras.push(settingsCard(c, s.motion));
    if (window.tapoCard) { const tc = await window.tapoCard(c); if (tc) groups.cameras.push(tc); }
    if (window.nightCard) { const nc = await window.nightCard(c); if (nc) groups.cameras.push(nc); }
    if (window.privacyCard) groups.privacy.push(await window.privacyCard(c));
  }
  if (!status.cameras.length) groups.privacy.push(note('Set up a camera first, then cover parts of its picture here.'));
  if (window.alertCards) for (const card of await window.alertCards()) groups.alerts.push(card);
  if (window.ringCard) groups.ring.push(await window.ringCard());
  if (window.homeLinksCard) groups.smarthome.push(await window.homeLinksCard());
  if (window.alexaCard) { try { const c = await window.alexaCard(); if (c) groups.smarthome.push(c); } catch (e) { /* older PC */ } }
  if (window.areaSettingsCard) { try { groups.area.push(await window.areaSettingsCard()); } catch (e) { /* older PC */ } }
  if (window.vehicleInfoCard) { try { groups.vehicles.push(await window.vehicleInfoCard()); } catch (e) { /* older PC */ } }
  if (window.companyCard) { try { groups.vehicles.push(await window.companyCard()); } catch (e) { /* older PC */ } }
  if (window.guardCards) for (const card of await window.guardCards()) groups.guard.push(card);
  groups.storage.push(storageCard());
  try { groups.storage.push(await shrinkCard()); } catch (e) { /* older PC */ }
  if (window.backupCard) groups.storage.push(await backupCard());
  if (window.fullBackupCards) { try { groups.fullbackup.push(...await window.fullBackupCards()); } catch (e) { /* older PC */ } }
  if (window.summaryCard) groups.storage.push(await window.summaryCard());
  if (window.timelapseCard) groups.storage.push(await window.timelapseCard());
  if (window.searchCard) groups.storage.push(await window.searchCard());
  if (window.aiUsageCard) { try { groups.aiusage.push(await window.aiUsageCard()); } catch (e) { /* older PC */ } }
  if (window.remoteCard) groups.away.push(await window.remoteCard());
  if (window.tvCard) groups.away.push(window.tvCard());
  if (window.tvAppsCard) { try { groups.away.push(await window.tvAppsCard()); } catch (e) { /* older PC */ } }
  if (window.updatesCard) groups.app.push(await window.updatesCard());
  if (window.appearanceCard) groups.app.push(window.appearanceCard());
  if (window.festiveCard) { try { const c = await window.festiveCard(); if (c) groups.app.push(c); } catch (e) { /* older PC */ } }
  if (window.lockCard) { const c = window.lockCard(); if (c) groups.app.push(c); }
  if (window.tourCard) groups.app.push(window.tourCard());
  groups.app.push(aboutCard());
  if (window.releaseNotesCard) groups.news.push(await window.releaseNotesCard());

  const wrap = $('#settings'), nav = $('#settings-nav');
  wrap.innerHTML = ''; nav.innerHTML = '';
  if (!groups[settingsSection] || !groups[settingsSection].length) settingsSection = 'cameras';
  for (const [key, name, icon] of SETTINGS_SECTIONS) {
    if (!groups[key].length) continue;
    const pane = document.createElement('div');
    pane.className = 'settings settings-pane'; pane.dataset.sec = key; pane.id = 'set-' + key;
    pane.setAttribute('role', 'tabpanel');
    pane.innerHTML = `<h1 class="pane-title">${esc(name)}</h1>`;
    for (const card of groups[key]) pane.appendChild(card);
    wrap.appendChild(pane);
    const b = document.createElement('button');
    b.type = 'button'; b.dataset.sec = key; b.setAttribute('role', 'tab'); b.setAttribute('aria-controls', pane.id);
    b.innerHTML = `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${icon}</svg><span>${esc(name)}</span>`;
    b.addEventListener('click', () => showSettingsSection(key, true));
    nav.appendChild(b);
  }
  setupAutoSave(wrap);
  tuckHelp(wrap);
  showSettingsSection(settingsSection);
  if (window.tidySettings) window.tidySettings(wrap);
}

function showSettingsSection(key, user) {
  settingsSection = key; store('settings-section', key);
  $$('#settings-nav button').forEach(b => {
    const on = b.dataset.sec === key;
    b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
    if (on && user) b.scrollIntoView({block: 'nearest', inline: 'center', behavior: 'smooth'});
  });
  $$('#settings .settings-pane').forEach(p => p.classList.toggle('hidden', p.dataset.sec !== key));
  if (key === 'news' && window.markNotesSeen) window.markNotesSeen();
  if (user) window.scrollPageTop();
}
// Brings a settings card into view, switching to its section first.
window.revealSettingsCard = function (card) {
  if (window.clearSettingsSearch) window.clearSettingsSearch();
  const pane = card.closest('.settings-pane');
  if (pane) showSettingsSection(pane.dataset.sec);
  for (let d = card.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
  card.scrollIntoView({behavior: 'smooth', block: 'start'});
};

function note(text) {
  const d = document.createElement('div'); d.className = 'card wide muted'; d.textContent = text; return d;
}

// ---------- settings that save by themselves ----------
// These cards save a moment after anything in them changes, so their Save button is hidden.
// The motion and alert-hours cards keep theirs too, because drawing an area or removing a
// row of times isn't a change to a field.
const AUTO_SAVE = [
  ['.save-storage'], ['.save-health'], ['.ns-save'], ['.up-save'], ['.nt-save'],
  ['.bk-save', {skip: (t) => t.id === 'bk-pick' && !t.value}],
  ['.gr-save'], ['.gn-save'], ['.gf-save'],
  ['.save-presence', {keep: true}], ['.save-motion', {keep: true}],
  // Your area keeps its Save button for the postcode, which is only looked up when it's pressed.
  ['.ar-save', {keep: true, skip: (t) => t.classList.contains('ar-pc')}],
];
function setupAutoSave(root) {
  for (const card of $$('.card', root)) {
    const rule = AUTO_SAVE.find(([sel]) => $(sel, card));
    if (!rule || card.dataset.autosave) continue;
    const [sel, opt = {}] = rule;
    card.dataset.autosave = '1';
    let timer = null;
    card.addEventListener('change', (ev) => {
      const t = ev.target;
      if (!t.matches('input, select, textarea') || t.type === 'file' || (opt.skip && opt.skip(t))) return;
      clearTimeout(timer);
      timer = setTimeout(() => { const b = $(sel, card); if (b && !b.disabled) b.click(); }, 600);
    });
    if (opt.keep) continue;
    // Some cards redraw themselves after saving; keep the button hidden when they do.
    const hide = () => {
      const b = $(sel, card); if (!b || b.classList.contains('hidden')) return;
      b.classList.add('hidden');
      if (!$('.autosave-note', card)) b.insertAdjacentHTML('afterend', '<span class="autosave-note muted small">Changes save by themselves.</span>');
    };
    hide();
    new MutationObserver(hide).observe(card, {childList: true, subtree: true});
  }
}

// ---------- help text tucked behind an (i) button ----------
// Long explanations under a card's title are hidden until asked for, so the switches come first.
function tuckHelp(root) {
  for (const card of $$('.card', root)) {
    const h2 = $(':scope > h2', card);
    if (!h2) continue;
    const long = $$(':scope > p, :scope > .smart-opts + p.small, :scope > p.small', card)
      .filter(p => !p.dataset.tucked && !p.classList.contains('warn-box') && !$('input, select, button, a', p)
        && p.textContent.trim().length > 150);
    if (!long.length) continue;
    long.forEach(p => { p.dataset.tucked = '1'; p.classList.add('tucked'); });
    if ($('.help-btn', h2)) continue;
    h2.classList.add('has-help');
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'help-btn'; b.setAttribute('aria-expanded', 'false');
    b.title = 'How this works'; b.setAttribute('aria-label', 'How this works');
    b.innerHTML = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.6v.1"/></svg>';
    b.addEventListener('click', () => {
      const open = !card.classList.contains('help-open');
      card.classList.toggle('help-open', open); b.setAttribute('aria-expanded', String(open));
    });
    h2.appendChild(b);
  }
}
window.tuckHelp = tuckHelp;
// The Smart tab redraws its cards as you use it, so tuck the help again each time.
(function watchSmart() {
  const box = $('#smart'); if (!box) return;
  let t = null;
  new MutationObserver(() => { clearTimeout(t); t = setTimeout(() => tuckHelp(box), 30); })
    .observe(box, {childList: true, subtree: true});
})();

function versionText() {
  const v = (status.version || {}).version || 'dev';
  return v === 'dev' ? 'development copy' : 'version ' + v;
}

function aboutCard() {
  const v = status.version || {};
  const card = document.createElement('div'); card.className = 'card';
  const phone = window.HomeCamera && window.HomeCamera.appVersion ? window.HomeCamera.appVersion() : '';
  const built = v.built ? new Date(v.built) : null;
  card.innerHTML = `<h2>About</h2>
    <p><b>A.S.D Home Security ${esc(versionText())}</b> on this PC${built && !isNaN(built) ?
      `, built ${esc(built.toLocaleString([], {dateStyle: 'medium', timeStyle: 'short', hourCycle: 'h23'}))}` : ''}.</p>
    ${phone ? `<p>Phone app: version ${esc(phone)}.</p>` : ''}
    <p class="muted">Each new download has a higher version number. Updates install by themselves (see
      Updates above), or run the newest HomeCameraSetup.exe from the
      <a href="https://github.com/alastairstewartduncan/homeawcurity/releases/tag/latest" target="_blank" rel="noopener">download page</a>.
      Your settings and recordings are kept.</p>
    ${v.commit ? `<p class="muted">Build ${esc(v.commit)}</p>` : ''}
    ${window.openReleaseNotes ? '<p><a href="#" class="about-news">See what\'s new in each version</a></p>' : ''}`;
  const news = card.querySelector('.about-news');
  if (news) news.addEventListener('click', (e) => { e.preventDefault(); window.openReleaseNotes(); });
  return card;
}

function esc(t) { const d = document.createElement('div'); d.textContent = t == null ? '' : String(t); return d.innerHTML; }

async function camerasCard() {
  const cams = await api('/api/cameras');
  const card = document.createElement('div'); card.className = 'card wide';
  card.innerHTML = `<h2>Cameras</h2>
    <p class="muted" style="margin-top:0">Enter the camera's IP address and login, then press <b>Find and save</b>.
    A.S.D Home Security searches the camera for its video and starts using it straight away.
    Don't know the IP address? Scan your network and pick the camera from the list.</p>`;
  if (window.scanBox) {
    card.appendChild(window.scanBox((found) => {
      $$('.cam-form.new', card).forEach(x => x.remove());
      const f = cameraForm(null, found);
      $('.cam-scan', card).after(f);
      f.scrollIntoView({block: 'center', behavior: 'smooth'});
      $('[name=password]', f).focus({preventScroll: true});
    }));
  }
  if (allCams().length > 1 && window.openCamOrder) {
    const o = document.createElement('button'); o.className = 'cam-order-btn'; o.textContent = 'Change camera order';
    o.addEventListener('click', () => window.openCamOrder());
    card.appendChild(o);
  }
  for (const c of cams) card.appendChild(cameraForm(c));
  const add = document.createElement('button'); add.textContent = '+ Add a camera';
  add.addEventListener('click', () => { card.insertBefore(cameraForm(null), add); add.remove(); });
  if (cams.length) card.appendChild(add); else card.appendChild(cameraForm(null));
  return card;
}

// `found` is a camera picked from a network scan, to fill in a new form.
function cameraForm(c, found = null) {
  const f = document.createElement('div'); f.className = 'cam-form' + (c ? '' : ' new');
  const id = c ? c.id : 'new';
  f.innerHTML = `
    <div class="cam-form-head"><b>${c ? esc(c.name) : 'New camera'}</b>
      <span class="pill ${c && c.configured ? 'ok' : 'off'}">${c ? (c.configured ? 'Set up' : 'Not found yet') : 'New'}</span></div>
    <div class="grid-form">
      <label>Name<input name="name" value="${esc(c ? c.name : found ? found.name || found.model || 'Camera' : 'Front')}" maxlength="40"></label>
      <label>IP address<input name="ip" value="${esc(c ? c.ip : found ? found.ip : '')}" placeholder="192.168.1.50" inputmode="decimal"></label>
      <label>User name<input name="user" value="${esc(c ? c.user || 'admin' : 'admin')}" autocomplete="off"></label>
      <label>Password<input name="password" type="password" autocomplete="new-password"
        placeholder="${c && c.has_password ? 'Unchanged' : 'Camera password'}"></label>
      <label>ONVIF port<input name="onvif_port" value="${esc(c ? c.onvif_port : (found && found.onvif_port) || 8888)}" inputmode="numeric"></label>
    </div>
    <div class="toolbar"><button class="primary find">Find and save</button>
      ${c && c.configured ? '<button class="diag">Check video</button>' : ''}
      ${c ? '<button class="danger remove">Remove camera</button>' : ''}</div>
    <pre class="find-log hidden"></pre>`;
  const val = (n) => $(`[name=${n}]`, f).value;
  $('.find', f).addEventListener('click', async (ev) => {
    const btn = ev.target; const log = $('.find-log', f);
    btn.disabled = true; btn.textContent = 'Searching… (up to a minute)';
    log.classList.remove('hidden'); log.textContent = 'Looking for the camera…';
    try {
      const r = await api('/api/cameras/setup', {method: 'POST', body: JSON.stringify({
        id: c ? c.id : null, name: val('name'), ip: val('ip'), user: val('user'),
        password: val('password'), onvif_port: val('onvif_port'),
        rtsp_port: found && found.ip === val('ip').trim() ? found.rtsp_port : null})});
      log.textContent = r.log.join('\n');
      if (r.ok) {
        toast('Camera saved');
        await refreshStatus(); buildLive();
        setTimeout(() => { if (!$('#tab-settings').classList.contains('hidden')) loadSettings(); }, 1500);
      }
    } catch (e) { log.textContent = e.message; }
    btn.disabled = false; btn.textContent = 'Find and save';
  });
  const diag = $('.diag', f);
  if (diag) diag.addEventListener('click', async () => {
    const log = $('.find-log', f);
    diag.disabled = true; diag.textContent = 'Checking… (a few minutes)';
    log.classList.remove('hidden');
    log.textContent = 'Trying different ways to read the camera\'s video. The camera pauses while this runs.';
    try {
      const r = await api(`/api/cameras/${c.id}/diagnose`, {method: 'POST'});
      log.textContent = r.log.join('\n');
      try { await navigator.clipboard.writeText(log.textContent); toast('Result copied, ready to paste'); } catch (e) {}
    } catch (e) { log.textContent = e.message; }
    diag.disabled = false; diag.textContent = 'Check video';
  });
  const rm = $('.remove', f);
  if (rm) rm.addEventListener('click', async () => {
    if (!confirm(`Remove ${c.name}? Its recordings are kept.`)) return;
    await api('/api/cameras/' + c.id, {method: 'DELETE'});
    await refreshStatus(); buildLive();
    if (!$('#tab-settings').classList.contains('hidden')) loadSettings();
  });
  return f;
}

function storageCard() {
  const st = status.storage || {};
  const card = document.createElement('div'); card.className = 'card';
  card.innerHTML = `<h2>Storage</h2>
    <p>Recordings use <b>${fmtBytes(st.recordings_bytes)}</b>. The disk has <b>${fmtBytes(st.disk_free)}</b> free of ${fmtBytes(st.disk_total)}.</p>
    <div class="field"><label for="keep-days">Keep recordings for (days)</label>
      <input type="number" id="keep-days" min="0" max="3650" value="${status.retention_days}">
      <div class="hint">0 keeps them until space runs low.</div></div>
    <div class="field"><label for="min-free">Always leave free (GB)</label>
      <input type="number" id="min-free" min="0" max="10000" value="${status.min_free_gb}">
      <div class="hint">The oldest clips are deleted first if free space drops below this.</div></div>
    <button class="primary save-storage">Save</button>
    <p class="muted">Person detection: ${status.person_detection ? 'ready' : 'model not installed, so every motion records'}.</p>`;
  $('.save-storage', card).addEventListener('click', async () => {
    try {
      const r = await api('/api/storage', {method: 'PUT', body: JSON.stringify({
        retention_days: $('#keep-days', card).value, min_free_gb: $('#min-free', card).value})});
      status.retention_days = r.retention_days; status.min_free_gb = r.min_free_gb;
      toast('Storage settings saved');
    } catch (e) { toast('Could not save: ' + e.message); }
  });
  return card;
}

// Shrink older recordings (shrink.py): re-made smaller after a few days, Keep and evidence left alone.
async function shrinkCard() {
  const s = await api('/api/shrink');
  const card = document.createElement('div'); card.className = 'card';
  const render = (s) => {
    const done = s.clips ? `So far <b>${s.clips}</b> recording${s.clips === 1 ? '' : 's'} shrunk, saving <b>${fmtBytes(s.saved_bytes)}</b>.` : 'Nothing shrunk yet.';
    const waiting = s.enabled && s.waiting ? ` ${s.waiting} waiting${s.working_on ? ', one being shrunk now' : ''}.` : '';
    $('.shrink-done', card).innerHTML = done + waiting;
  };
  card.innerHTML = `<h2>Shrink older recordings</h2>
    <p class="muted">Older recordings are made again more efficiently, often at well under half the size, so the disk holds many more days. They still look the same. It runs quietly in the background.</p>
    <div class="field"><label class="check"><input type="checkbox" id="shrink-on" ${s.enabled ? 'checked' : ''}> Shrink older recordings</label></div>
    <div class="field"><label for="shrink-days">Shrink recordings older than (days)</label>
      <input type="number" id="shrink-days" min="1" max="365" value="${s.after_days}"></div>
    <div class="field"><label for="shrink-size">Picture size</label>
      <select id="shrink-size">
        <option value="full" ${s.size === 'full' ? 'selected' : ''}>Full size (sharpest)</option>
        <option value="hd" ${s.size === 'hd' ? 'selected' : ''}>1080p (smallest)</option>
      </select></div>
    <div class="hint">Full size keeps number plates and faces as sharp as they were. Never shrunk: recordings you mark <b>Keep</b> (★ in the player's ⋯ menu), recordings exported as evidence, and your off-site backups, which keep the original.</div>
    <p class="shrink-done"></p>`;
  render(s);
  const save = async () => {
    try {
      const r = await api('/api/shrink', {method: 'PUT', body: JSON.stringify({
        enabled: $('#shrink-on', card).checked, after_days: $('#shrink-days', card).value, size: $('#shrink-size', card).value})});
      $('#shrink-days', card).value = r.after_days;
      render(r); toast('Saved');
    } catch (e) { toast('Could not save: ' + e.message); }
  };
  ['#shrink-on', '#shrink-days', '#shrink-size'].forEach(sel => $(sel, card).addEventListener('change', save));
  return card;
}

function settingsCard(cam, m) {
  const card = document.createElement('div'); card.className = 'card';
  card.innerHTML = `<h2>Motion: ${esc(cam.name)}</h2>`;
  const inputs = {};
  for (const [key, label, type, hint, min, max, stepv] of FIELDS) {
    const f = document.createElement('div'); f.className = 'field';
    const id = `${cam.id}-${key}`;
    let input;
    if (type === 'bool') {
      input = Object.assign(document.createElement('input'), {type: 'checkbox', id, checked: !!m[key]});
    } else {
      input = Object.assign(document.createElement('input'), {type, id, min, max, step: stepv, value: m[key]});
    }
    const lab = Object.assign(document.createElement('label'), {htmlFor: id, textContent: label});
    f.append(lab);
    if (type === 'range') {
      const out = document.createElement('span'); out.className = 'muted'; out.textContent = m[key];
      input.addEventListener('input', () => out.textContent = input.value);
      f.append(out, input);
    } else f.append(input);
    if (hint) { const h = document.createElement('div'); h.className = 'hint'; h.textContent = hint; f.append(h); }
    inputs[key] = input;
    card.appendChild(f);
  }

  // Ignore zones
  const zones = JSON.parse(JSON.stringify(m.ignore_zones || []));
  let draft = [];
  const zh = document.createElement('div');
  zh.innerHTML = `<h2 style="margin-top:8px">Areas to ignore</h2>
    <p class="muted" style="margin-top:0">Tap around an area (a road, a tree, next door's garden) to outline it, then press Finish area. Movement and people there are ignored.</p>
    <div class="zone-editor"><img alt=""><canvas></canvas></div>
    <div class="zone-list"></div>
    <div class="toolbar"><button class="finish primary">Finish area</button><button class="undo">Undo point</button></div>`;
  card.appendChild(zh);
  const img = $('img', zh); const canvas = $('canvas', zh); const editor = $('.zone-editor', zh);
  img.src = `/api/cameras/${cam.id}/snapshot.jpg?t=${Date.now()}`;
  img.addEventListener('load', () => { editor.style.aspectRatio = `${img.naturalWidth}/${img.naturalHeight}`; draw(); });
  function draw() {
    const r = canvas.getBoundingClientRect();
    canvas.width = r.width * devicePixelRatio; canvas.height = r.height * devicePixelRatio;
    const ctx = canvas.getContext('2d'); const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H); ctx.lineWidth = 2 * devicePixelRatio;
    for (const z of zones) {
      ctx.beginPath(); z.points.forEach(([x, y], i) => i ? ctx.lineTo(x * W, y * H) : ctx.moveTo(x * W, y * H));
      ctx.closePath(); ctx.fillStyle = 'rgba(255,77,79,.35)'; ctx.fill(); ctx.strokeStyle = '#ff4d4f'; ctx.stroke();
    }
    if (draft.length) {
      ctx.beginPath(); draft.forEach(([x, y], i) => i ? ctx.lineTo(x * W, y * H) : ctx.moveTo(x * W, y * H));
      ctx.strokeStyle = '#4ea1ff'; ctx.stroke();
      for (const [x, y] of draft) { ctx.beginPath(); ctx.arc(x * W, y * H, 4 * devicePixelRatio, 0, 7); ctx.fillStyle = '#4ea1ff'; ctx.fill(); }
    }
    const list = $('.zone-list', zh); list.innerHTML = '';
    zones.forEach((z, i) => {
      const p = document.createElement('span'); p.className = 'pill';
      p.innerHTML = `${esc(z.name)} <button title="Remove">✕</button>`;
      $('button', p).addEventListener('click', () => { zones.splice(i, 1); draw(); });
      list.appendChild(p);
    });
  }
  canvas.addEventListener('pointerdown', (e) => {
    const r = canvas.getBoundingClientRect();
    draft.push([+((e.clientX - r.left) / r.width).toFixed(4), +((e.clientY - r.top) / r.height).toFixed(4)]);
    draw();
  });
  $('.finish', zh).addEventListener('click', () => {
    if (draft.length < 3) { toast('Tap at least 3 points to make an area.'); return; }
    zones.push({name: `Area ${zones.length + 1}`, points: draft}); draft = []; draw();
  });
  $('.undo', zh).addEventListener('click', () => { draft.pop(); draw(); });
  window.addEventListener('resize', draw);

  const save = document.createElement('button'); save.className = 'primary save-motion'; save.textContent = 'Save areas';
  save.style.marginTop = '12px';
  save.addEventListener('click', async () => {
    if (draft.length >= 3) { zones.push({name: `Area ${zones.length + 1}`, points: draft}); draft = []; }
    const motion = {ignore_zones: zones};
    for (const [key, , type] of FIELDS) motion[key] = type === 'bool' ? inputs[key].checked : parseFloat(inputs[key].value);
    try { await api(`/api/cameras/${cam.id}/settings`, {method: 'PUT', body: JSON.stringify({motion})}); toast('Settings saved'); draw(); }
    catch (e) { toast('Could not save: ' + e.message); }
  });
  card.appendChild(save);
  return card;
}

// ---------- latest recordings beside (PC) or under (phone) the live picture ----------
let latestTimer = null;
function refreshLatest(soon) {
  clearTimeout(latestTimer);
  latestTimer = setTimeout(loadLatest, soon ? 1500 : 0);
}
async function loadLatest() {
  // The home screen (home.js) shows today's events here, with the status above the picture.
  // It's loaded after this file, so wait for the whole page before deciding.
  if (document.readyState === 'loading') await new Promise(r => document.addEventListener('DOMContentLoaded', r, {once: true}));
  if (window.loadHome) { window.loadHome(); return; }
  const box = $('#live-events'); if (!box) return;
  let clips = [];
  try {
    const days = await api('/api/days');
    // Today's, topped up from the day before so the list isn't empty first thing in the morning.
    for (const d of days.slice(0, 2)) {
      if (clips.length >= 8) break;
      clips = clips.concat(await api('/api/clips?' + new URLSearchParams({date: d.date})));
    }
  } catch (e) { return; }
  box.classList.toggle('hidden', !status.cameras.length);
  const list = $('.le-list', box);
  if (!clips.length) { list.innerHTML = '<p class="muted small">Nothing recorded yet. New recordings show up here.</p>'; return; }
  const multi = allCams().length > 1;
  list.innerHTML = '';
  for (const c of clips.slice(0, 8)) {
    const what = c.summary || c.caption || (c.seen || []).join(', ') || (c.person ? 'Person' : 'Movement');
    const b = document.createElement('button'); b.className = 'le-item';
    b.innerHTML = `<span class="le-thumb" style="background-image:url('/api/clips/${encodeURIComponent(c.id)}/thumb?w=320')"></span>
      <span class="le-text"><b>${esc(fmtDay(c.start.slice(0, 10)))} ${esc(hhmm(c.start))}</b>
        <span class="le-what ${c.person ? 'person' : ''}">${esc(what)}</span>
        <span class="muted small">${multi ? esc(camName(c.camera)) + ' · ' : ''}${esc(fmtDur(c.duration))}</span></span>`;
    b.addEventListener('click', () => goToClipFromLive(c.id));
    list.appendChild(b);
  }
}
$('#live-events .le-all').addEventListener('click', () => showTab('recordings'));

// Opens a recording from anywhere: the Recordings tab on its day, with the player open.
async function goToClipFromLive(id) {
  currentDay = clipStart(id).slice(0, 10);
  pickedDay = true;
  // Show every recording of the day, so the one asked for is in the list.
  setFilter('all');
  if (camFilter && camFilter !== clipCamera(id)) { camFilter = ''; $('#cam-filter').value = ''; }
  closePhoto();
  showTab('recordings');
  await Promise.all([loadDays(), refreshStatus()]);
  openClip(id);
}

// Links into the app: "#clip=<id>" (alerts and notifications), and the phone app asking to open
// one while the page is already showing (openTarget, so the same alert tapped twice still works).
function openFromHash() {
  const m = location.hash.match(/clip=([\w-]+)/);
  if (m && m[1] !== playing) goToClipFromLive(m[1]);
  // "#tab=weather" (the phone's weather widget) opens that tab.
  const t = location.hash.match(/tab=(\w+)/);
  if (t && document.getElementById('tab-' + t[1])) { showTab(t[1]); window.scrollPageTop && window.scrollPageTop(); }
}
window.addEventListener('hashchange', () => { lastLinkAt = Date.now(); openFromHash(); });

// No live video while the page can't be seen (the app in the background, a browser tab behind
// others, a PC screen locked): the PC stops making pictures for it, and the phone saves data.
document.addEventListener('visibilitychange', () => {
  const grid = window.gridActive && window.gridActive();
  if (grid) return;     // grid.js looks after its own pictures
  const open = !$('#tab-live').classList.contains('hidden');
  $$('#live img').forEach(img => {
    if (!img.dataset.src) return;
    if (document.hidden) img.removeAttribute('src');
    else if (open && !img.getAttribute('src')) img.src = img.dataset.src + '?t=' + Date.now();
  });
});

// Phones: coming back to the app after 5 minutes or more opens on the live picture again,
// unless a notification tap or link is opening something else.
let lastLinkAt = 0, hiddenAt = 0;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { hiddenAt = Date.now(); return; }
  if (!hiddenAt || Date.now() - hiddenAt < 300000) return;
  if (!matchMedia('(max-width: 760px)').matches) return;
  const back = Date.now();
  setTimeout(() => {
    if (lastLinkAt >= back - 1000) return;
    if ($('#tab-live').classList.contains('hidden')) showTab('live');
    if (window.scrollPageTop) window.scrollPageTop();
  }, 800);
});
window.openTarget = function (target) {
  lastLinkAt = Date.now();
  target = String(target || '');
  if (/^[\w-]+$/.test(target) && !/^stats$/.test(target)) { goToClipFromLive(target); return true; }
  history.replaceState(null, '', location.pathname);
  location.hash = target;
  return true;
};

// ---------- today at a glance (top of the Today tab) ----------
const GLANCE = [
  ['person', 'people', 'People', 'Recordings today with people in them',
    '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c.8-3.8 3.6-6 7-6s6.2 2.2 7 6"/>'],
  ['vehicle', 'vehicles', 'Cars', 'Recordings today with a car stopping',
    '<path d="M4 16.5V12l2-5h12l2 5v4.5M4 16.5h16M4 12h16"/><circle cx="7.5" cy="16.5" r="1.8"/><circle cx="16.5" cy="16.5" r="1.8"/>'],
  ['parcel', 'parcels', 'Parcels', 'Parcels left on the doorstep today',
    '<path d="M12 3l8 4v10l-8 4-8-4V7z"/><path d="M4 7l8 4 8-4M12 11v10M8 5l8 4"/>'],
  ['animal', 'animals', 'Animals', 'Recordings today with an animal in them',
    '<circle cx="7" cy="9" r="1.8"/><circle cx="11" cy="5.8" r="1.8"/><circle cx="16" cy="6.5" r="1.8"/><circle cx="18.5" cy="11" r="1.8"/><path d="M8 17c0-3 2-5.5 4.5-5.5S17 14 17 17c0 2-1.6 3-3 3-1 0-1.5-.6-2-.6s-1 .6-2 .6c-1.3 0-2-1.2-2-3z"/>'],
];
let glanceTimer = null, glanceDay = null;
function refreshGlance(soon) { clearTimeout(glanceTimer); glanceTimer = setTimeout(loadGlance, soon ? 2000 : 0); }
async function loadGlance() {
  const box = $('#glance'); if (!box) return;
  let t;
  try { t = await api('/api/today'); } catch (e) { return; }
  glanceDay = t.date;
  box.classList.toggle('hidden', !allCams().length);
  box.innerHTML = '<span class="glance-label">Today</span>';
  for (const [f, key, label, tip, icon] of GLANCE) {
    if (f === 'animal' && !t[key]) continue;   // shown once an animal has been seen today
    const off = f !== 'person' && t.on && t.on[f] === false && !t[key];
    const b = document.createElement('button');
    b.className = 'glance-item ' + f + (off ? ' off' : '') + (t[key] ? ' some' : '');
    b.dataset.f = f;
    b.title = off ? `${label} aren't being looked for. Tap to turn this on in the Smart tab.` : `${tip}. Tap to see them.`;
    if (f === 'parcel' && t.parcel_hint && !off) b.title += ' ' + t.parcel_hint;
    b.innerHTML = `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${icon}</svg>
      <b>${off ? '–' : t[key]}</b><span>${label}<i class="g-today"> today</i></span>`;
    b.addEventListener('click', () => {
      if (off) { showTab('smart'); return; }
      currentDay = t.date; pickedDay = true; camFilter = ''; $('#cam-filter').value = '';
      setFilter(f); selected.clear();
      showTab('recordings');
      window.scrollPageTop();
    });
    box.appendChild(b);
  }
}
// After midnight the counts start again.
setInterval(() => {
  const d = new Date(); const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  if (glanceDay && glanceDay !== today) loadGlance();
}, 60000);

// The first time a phone shows a camera that can turn, say that the picture can be swiped.
function steerHint() {
  if (store('steer-hint') || !matchMedia('(max-width: 760px)').matches) return;
  const el = $('#live .cam.has-ptz'); if (!el) return;
  store('steer-hint', '1');
  const h = $('.steer-hint', el); h.classList.remove('hidden');
  setTimeout(() => h.classList.add('hidden'), 5000);
}

// ---------- lost connection to the PC ----------
// The page stays up when the PC goes away (off, asleep, power cut, no internet), so say so
// instead of showing an old picture: when it was last seen, and keep trying by itself.
let pcSeenAt = Date.now();
let pcMisses = 0;
let pcOffline = false;
function seenText(ms) {
  const d = new Date(ms);
  const time = d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false});
  const s = Math.max(0, (Date.now() - ms) / 1000);
  const ago = s < 90 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago`
    : s < 86400 ? `${Math.round(s / 3600)} h ago` : d.toLocaleDateString([], {day: 'numeric', month: 'short'});
  const day = new Date().toDateString() === d.toDateString() ? 'today' : d.toLocaleDateString([], {day: 'numeric', month: 'short'});
  return `${day} at ${time} (${ago})`;
}
function renderOffline() {
  let bar = $('#offline-bar');
  if (!pcOffline) { if (bar) bar.classList.add('hidden'); return; }
  if (!bar) {
    bar = document.createElement('div'); bar.id = 'offline-bar'; bar.className = 'offline-bar';
    bar.setAttribute('role', 'alert');
    bar.innerHTML = `<span class="ob-dot"></span><div class="ob-txt"><b>Can't reach your PC</b><small></small></div>
      <button class="primary ob-retry">Try again</button>`;
    $('.ob-retry', bar).addEventListener('click', async (e) => {
      e.target.disabled = true; e.target.textContent = 'Trying…';
      await refreshStatus();
      e.target.disabled = false; e.target.textContent = 'Try again';
      if (pcOffline) toast('Still no answer from your PC');
    });
    $('main').prepend(bar);
  }
  bar.classList.remove('hidden');
  $('.ob-txt small', bar).textContent = `Last seen ${seenText(pcSeenAt)}. It may be off, asleep or without internet. Trying again every 15 seconds.`;
}
function pcAnswered() {
  pcSeenAt = Date.now(); pcMisses = 0;
  if (pcOffline) {
    pcOffline = false; renderOffline();
    toast('Connected to your PC again');
    if (!$$('#live .cam').length) buildLive();
  }
}
function pcMissed() {
  // One miss can be a blip: say so after two in a row (about 15 seconds).
  if (++pcMisses >= 2) { pcOffline = true; renderOffline(); }
}

// ---------- status and live events ----------
let lastExtra = null;
async function refreshStatus() {
  try {
    status = await api('/api/status');
    pcAnswered();
    updateLive();
    if (window.onAlertStatus) window.onAlertStatus(status);
    const sel = $('#cam-filter');
    const cams = allCams();
    // A Ring doorbell added or removed: redraw the Live tab's tiles.
    const extra = (status.extra_cameras || []).map(c => c.id).join(',');
    if (extra !== lastExtra) {
      const first = lastExtra === null; lastExtra = extra;
      if (!first && window.ringLiveTiles) window.ringLiveTiles($('#live'));
    }
    sel.classList.toggle('hidden', cams.length < 2);
    if (sel.options.length !== cams.length + 1) {
      sel.innerHTML = '<option value="">All cameras</option>' +
        cams.map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('');
      sel.value = camFilter;
    }
  } catch (e) {
    // A network failure (not an error answer from the PC) means it can't be reached.
    if (e instanceof TypeError) pcMissed();
  }
}

// Many events can arrive close together (a catch-up of captions sends hundreds): ask the PC
// for its status and redraw the recordings list at most once a moment, not once per event.
let statusTimer = null, clipsTimer = null;
function statusSoon() {
  if (statusTimer) return;
  statusTimer = setTimeout(() => { statusTimer = null; refreshStatus(); }, 1000);
}
function clipsSoon() {
  clearTimeout(clipsTimer);
  clipsTimer = setTimeout(() => { if (!playing && !selecting) renderClips(); }, 400);
}
const BOOKKEEPING = new Set(['clip_captioned', 'clip_described']);

function listen() {
  const es = new EventSource('/api/events');
  // The event stream drops at once when the PC goes away: check now rather than in 15 seconds.
  es.onerror = () => { if (!pcOffline) setTimeout(refreshStatus, 1500); };
  es.onopen = () => { if (pcOffline) refreshStatus(); };
  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    const watch = e.clip ? () => goToClipFromLive(e.clip) : null;
    if (e.type === 'clip_started') toast(`${e.camera_name}: ${e.person ? 'person seen' : 'movement'}, recording${watch ? '. Tap to watch' : ''}`, watch);
    if (e.type === 'person') toast(`${e.camera_name}: person seen${watch ? '. Tap to watch' : ''}`, watch);
    if ((e.type === 'clip_saved' || e.type === 'clip_failed') && e.clip === pendingClip) {
      if (e.type === 'clip_saved') checkPending();
      else { $('#stage-msg').innerHTML = '<b>This recording couldn\'t be saved</b><span>Watch live to see what\'s happening now.</span>'; stopPending(); }
    }
    if (e.type === 'backup') toast(e.ok ? e.message : 'Off-site backup problem: ' + e.message);
    if (e.type === 'clip_described') {
      const c = clipList.find(x => x.id === e.clip);
      if (c) { c.summary = e.summary; c.tags = e.tags; clipsSoon(); }
    }
    if (e.type === 'clip_captioned') {
      const c = clipList.find(x => x.id === e.clip);
      if (c && c.caption !== e.caption) { c.caption = e.caption; clipsSoon(); }
    }
    if (e.type === 'ai_digest') toast('Morning digest: ' + (e.text || '').split('\n')[0]);
    if (e.type === 'ai_alert') {
      toast(`${e.camera_name} · ${e.agent_name}: ${e.message}`);
      if (window.refreshAiActivity && !$('#tab-ai').classList.contains('hidden')) window.refreshAiActivity();
    }
    if (!BOOKKEEPING.has(e.type)) statusSoon();
    if (e.type === 'clip_saved' || e.type === 'clip_started' || e.type === 'clip_described') refreshLatest(true);
    if (e.type === 'clip_saved' || e.type === 'clip_failed' || e.type === 'vehicle' || e.type === 'parcel_arrived') refreshGlance(true);
    if (e.type === 'clip_captioned') refreshLatest(true);
    if (window.onAlertEvent) window.onAlertEvent(e);
    if (window.onSummaryEvent) window.onSummaryEvent(e);
    if (window.onGuardEvent) window.onGuardEvent(e);
    if (e.doors && window.onDoorEvent) window.onDoorEvent(e);
    if (e.ring && window.onRingEvent) window.onRingEvent(e);
    else if (e.smart && window.onSmartEvent) window.onSmartEvent(e);
    if (e.type === 'clip_saved' && !$('#tab-recordings').classList.contains('hidden') && !playing) loadDays();
  };
}

(async function init() {
  await refreshStatus();
  if (pcMisses) { await new Promise(r => setTimeout(r, 1500)); await refreshStatus(); }
  buildLive();
  steerHint();
  loadLatest();
  loadGlance();
  listen();
  // Not while the page is hidden (the phone app in the background, a tab behind others): it
  // catches up as soon as it's shown again.
  setInterval(() => { if (!document.hidden) refreshStatus(); }, 15000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) statusSoon(); });
  setInterval(() => { if (pcOffline) renderOffline(); }, 30000);
  setInterval(() => { if (!$('#tab-today').classList.contains('hidden')) loadGlance(); }, 300000);
  const m = location.hash.match(/clip=([\w-]+)/);
  if (m) await goToClipFromLive(m[1]);
  else if (/tab=\w+/.test(location.hash)) openFromHash();
})();
