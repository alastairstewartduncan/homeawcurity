// The TV apps: Home Security and the Beer Fridge, worked with a TV remote (arrows, OK, Back, play).
// One script for both: window.ASDTV = {app: 'home' or 'fridge', base: the PC's address ('' when
// this PC served the page)}. It runs inside the Samsung app (tvstart.html loads it) and at
// /tv/home and /tv/fridge in any TV's browser. See tvapps.py for linking and what a TV may ask for.
//
// Written for TVs back to 2018, whose browser is Chrome 56: no ?. or ??, no {...spread} of objects,
// no padStart, no AbortController, no Promise.finally.
(function () {
  'use strict';
  const TV = window.ASDTV;
  const FRIDGE = TV.app === 'fridge';
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.prototype.slice.call((el || document).querySelectorAll(s));
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const two = n => (n < 10 ? '0' : '') + n;
  const t1 = v => v == null ? '–' : (+v).toFixed(1);
  const hm = t => { const d = new Date(t * 1000); return two(d.getHours()) + ':' + two(d.getMinutes()); };
  const BLANK = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==';
  const DAY = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const MONTH = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

  const KEY = 'asd-tv-key';
  let key = null;
  try { key = localStorage.getItem(KEY); } catch (e) { /* linked again each time */ }
  function keep(k) {
    key = k;
    try { if (k) localStorage.setItem(KEY, k); else localStorage.removeItem(KEY); } catch (e) { /* as above */ }
  }

  // ---------- talking to the PC ----------
  const url = path => TV.base + '/tv/app/' + key + '/' + path.replace(/^\/api\//, '');
  let lost = 0;
  function get(path, opt) {
    return fetch(url(path), opt).then(r => {
      reached();
      if (r.status === 401) { if (key) { keep(null); link(); } throw new Error('This TV isn\'t linked'); }
      return r.json().then(j => { if (!r.ok) throw new Error(j.detail || j.error || 'Something went wrong'); return j; });
    }, e => { missed(); throw e; });
  }
  function reached() {
    if (lost > 1) { const b = $('.lost'); if (b) b.remove(); lives.forEach(l => l.start()); }
    lost = 0;
  }
  function missed() {
    if (++lost === 2 && root) root.insertAdjacentHTML('beforeend', '<div class="lost">Can\'t reach the PC. Trying again…</div>');
  }

  // ---------- layers and the remote ----------
  // The top layer gets the remote. A layer is {el, back(), key(name)}; key returns true if it used it.
  let root = null;
  let layers = [];
  const top = () => layers[layers.length - 1];
  function push(layer) { layer.was = document.activeElement; layers.push(layer); root.appendChild(layer.el); }
  function pop() {
    const l = layers.pop();
    if (l.close) l.close();
    l.el.remove();
    if (l.was && l.was.isConnected !== false && document.contains(l.was)) l.was.focus();
    else focusFirst();
  }

  const NAMES = {37: 'left', 38: 'up', 39: 'right', 40: 'down', 13: 'ok', 32: 'ok', 27: 'back', 8: 'back', 10009: 'back',
    415: 'play', 19: 'pause', 10252: 'playpause', 413: 'stop', 412: 'rewind', 417: 'forward', 427: 'chup', 428: 'chdown'};
  document.addEventListener('keydown', ev => {
    const k = NAMES[ev.keyCode];
    if (!k || !layers.length) return;
    arriving = false;
    const l = top();
    if (l.key && l.key(k)) { ev.preventDefault(); return; }
    if (k === 'back') { if (l.back() !== false) ev.preventDefault(); return; }
    if (k === 'ok') {
      const a = document.activeElement;
      if (a && a.classList.contains('f')) { ev.preventDefault(); if (!ev.repeat) a.click(); }
      return;
    }
    if (k === 'left' || k === 'right' || k === 'up' || k === 'down') { ev.preventDefault(); move(k); }
  });

  const shown = el => el.offsetWidth > 0 && el.offsetHeight > 0;
  function move(dir) {
    const box = top().el, now = document.activeElement;
    const all = $$('.f', box).filter(shown);
    if (!all.length) return;
    if (!now || all.indexOf(now) < 0) { focusOn(all[0]); return; }
    const inRail = !!now.closest('.rail');
    const a = now.getBoundingClientRect();
    const ax = (a.left + a.right) / 2, ay = (a.top + a.bottom) / 2;
    let best = null, cost = 1e9;
    all.forEach(el => {
      if (el === now) return;
      const rail = !!el.closest('.rail');
      // Up and down stay in the menu, or in the page. Left and right cross between them.
      if (rail !== inRail && (dir === 'up' || dir === 'down')) return;
      const b = el.getBoundingClientRect();
      const across = dir === 'left' || dir === 'right';
      const gap = {left: a.left - b.right, right: b.left - a.right, up: a.top - b.bottom, down: b.top - a.bottom}[dir];
      if (gap < -4) return;
      // How far out of line it is: nothing if the two overlap.
      const off = across ? Math.max(0, b.top - a.bottom, a.top - b.bottom) : Math.max(0, b.left - a.right, a.left - b.right);
      const mid = across ? Math.abs((b.top + b.bottom) / 2 - ay) : Math.abs((b.left + b.right) / 2 - ax);
      const c = gap + off * 4 + mid * .3 + (rail !== inRail ? 400 : 0);
      if (c < cost) { cost = c; best = el; }
    });
    if (!best) return;
    if (!inRail && best.closest('.rail')) best = $('.rail .on') || best;
    focusOn(best);
  }
  function focusOn(el) {
    el.focus();
    const s = el.closest('.scroll');
    if (!s) return;
    // Keep what's picked in the middle of the page, rather than at its edge.
    const e = el.getBoundingClientRect(), b = s.getBoundingClientRect();
    s.scrollTop += (e.top + e.bottom) / 2 - (b.top + b.bottom) / 2;
  }
  function focusFirst() {
    const l = top();
    const el = $('.view .f.on', l.el) || $('.view .f', l.el) || $('.rail .on', l.el) || $('.f', l.el);
    if (el) focusOn(el);
  }

  // Redraws part of the page only if it changed, and keeps the remote where it was.
  function put(el, html) {
    if (!el || el.tvHtml === html) return;
    const a = document.activeElement;
    const k = a && el.contains(a) ? a.getAttribute('data-k') : null;
    const had = a && el.contains(a);
    el.innerHTML = el.tvHtml = html;
    if (had) {
      const again = $$('.f', el).filter(x => x.getAttribute('data-k') === k)[0] || $('.f', el);
      if (again) focusOn(again); else focusFirst();
    }
  }
  const actions = {};
  document.addEventListener('click', ev => {
    const el = ev.target.closest && ev.target.closest('.f');
    if (!el || !top() || !top().el.contains(el)) return;
    const fn = actions[el.getAttribute('data-a')];
    if (fn) fn(el.getAttribute('data-v'), el);
  });
  // For the TV remotes that point at the screen.
  document.addEventListener('mouseover', ev => { const el = ev.target.closest && ev.target.closest('.f'); if (el && top() && top().el.contains(el)) el.focus(); });
  const attrs = (a, v, k) => `tabindex="-1" data-a="${a}" data-v="${esc(v)}" data-k="${esc(k || a + ':' + v)}"`;

  // ---------- live pictures ----------
  // A moving picture where the TV can show one, else (or with many cameras) a new picture each second.
  let lives = [];
  let still = false;
  class Live {
    constructor(img, cam, many) {
      this.img = img; this.cam = cam; this.many = many; this.dead = false; this.timer = null; this.turn = 0;
      lives.push(this);
      this.start();
    }
    path(what) { return url('cameras/' + encodeURIComponent(this.cam) + '/' + what) + '?t=' + Date.now(); }
    start() {
      clearTimeout(this.timer);
      const turn = ++this.turn;
      if (this.dead) return;
      if (still || this.many) { this.snap(turn); return; }
      const img = this.img;
      img.onload = null;
      img.onerror = () => { if (turn === this.turn) this.timer = setTimeout(() => this.start(), 3000); };
      img.src = this.path('live.mjpg');
      // Some TVs never show this kind of picture, and say nothing about it.
      this.timer = setTimeout(() => {
        if (turn !== this.turn || this.dead || img.naturalWidth) return;
        const test = new Image();
        test.onload = () => { if (turn === this.turn && !img.naturalWidth) { still = true; this.start(); } };
        test.onerror = () => { if (turn === this.turn) this.start(); };
        test.src = this.path('snapshot.jpg');
      }, 8000);
    }
    snap(turn) {
      if (turn !== this.turn || this.dead) return;
      const next = new Image();
      const again = ms => { this.timer = setTimeout(() => this.snap(turn), ms); };
      next.onload = () => { if (turn === this.turn) { this.img.src = next.src; again(1000); } };
      next.onerror = () => again(4000);
      next.src = this.path('snapshot.jpg');
    }
    stop() {
      this.dead = true; this.turn++;
      clearTimeout(this.timer);
      this.img.onerror = null;
      this.img.src = BLANK;     // ends the stream; taking the picture off the page doesn't
      lives = lives.filter(l => l !== this);
    }
  }
  const stopLives = () => lives.slice().forEach(l => l.stop());

  // ---------- the frame ----------
  const ICON = {
    home: '<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    cams: '<path d="M3 7h11a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1zM15 11l7-4v10l-7-4"/>',
    recs: '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    fridge: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M5 9h14M15 5v2M15 12v4"/>',
    bar: '<path d="M6 3h12l-1.5 17a1.5 1.5 0 0 1-1.5 1.4H9a1.5 1.5 0 0 1-1.5-1.4zM6.5 8h11"/>',
    hist: '<path d="M3 3v18h18M7 15l4-5 3 3 5-7"/>',
    stock: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M5 9h14M15 5v2M15 12v4"/>',
    ask: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.4A8 8 0 1 1 21 12z"/>',
  };
  const HOME_TABS = [['home', 'Home'], ['cams', 'Cameras'], ['recs', 'Recordings'], ['fridge', 'Beer Fridge']];
  const FRIDGE_TABS = [['bar', 'Bar'], ['hist', 'History'], ['stock', 'Stock'], ['ask', 'Ask']];
  const TABS = FRIDGE ? FRIDGE_TABS : HOME_TABS;
  let tab = TABS[0][0];
  let view = null;
  let timer = null;
  let status = {cameras: [], extra_cameras: []};
  let home = null;
  let S = null;              // the fridge's summary

  function frame() {
    root.innerHTML = '';
    layers = [];
    const el = document.createElement('div');
    el.innerHTML = `<div class="rail"><div class="logo"><img alt="" src="${TV.base}${FRIDGE ? '/static/fridge-icon.svg' : '/favicon.svg'}">
        <b>${FRIDGE ? 'Beer Fridge' : 'Home Security'}</b></div>
      ${TABS.map(t => `<div class="f" ${attrs('tab', t[0])}><svg viewBox="0 0 24 24">${ICON[t[0]]}</svg>${t[1]}</div>`).join('')}
      <div class="foot"><b class="clock"></b><span class="muted garden"></span></div></div><div class="view"></div>`;
    push({el, back() {
      // Back goes to the menu first, then leaves the app (in a browser, the browser decides).
      if (!document.activeElement.closest('.rail')) { focusOn($('.rail .on')); return true; }
      if (tab !== TABS[0][0]) { open(TABS[0][0]); focusOn($('.rail .on')); return true; }
      if (TV.leave) { TV.leave(); return true; }
      return false;
    }});
    view = $('.view', el);
    clock();
    open(tab);
  }
  function clock() {
    const c = $('.clock'); if (!c) return;
    const d = new Date();
    c.textContent = two(d.getHours()) + ':' + two(d.getMinutes());
    const g = home && home.climate && home.climate[0] ? home.climate[0].temperature : S && S.temps ? S.temps.garden : null;
    $('.garden').textContent = g == null ? '' : 'Garden ' + t1(g) + '°C';
  }

  const SCREENS = {};
  function open(name) {
    tab = name;
    clearTimeout(timer);
    stopLives();
    $$('.rail .f').forEach(b => b.classList.toggle('on', b.getAttribute('data-v') === name));
    view.innerHTML = '';
    arriving = true;
    SCREENS[name]();
    focusFirst();
  }
  // Once a page just opened has something to pick, the remote goes to it, unless a button was pressed meanwhile.
  let arriving = false;
  function arrive() {
    if (!arriving || layers.length > 1 || !$('.view .f')) return;
    arriving = false;
    focusFirst();
  }
  actions.tab = open;
  // Runs fn now and then again every so often, while this tab is open and the TV is showing the app.
  function every(ms, fn) {
    const mine = tab, box = view.firstElementChild;
    const go = () => {
      if (mine !== tab || view.firstElementChild !== box) return;
      const next = () => { if (mine === tab && view.firstElementChild === box) timer = setTimeout(go, ms); };
      if (document.hidden) { next(); return; }
      Promise.resolve().then(fn).then(next, e => { if (window.console) console.warn(e); next(); });
    };
    clearTimeout(timer);
    go();
  }

  // ---------- Home ----------
  const camName = id => { const c = status.cameras.concat(status.extra_cameras || []).filter(x => x.id === id)[0]; return c ? c.name : id || ''; };
  const pic = (src, cls) => `<div class="pic ${cls || ''}">${src ? `<img alt="" src="${esc(url(src))}" onerror="this.style.visibility='hidden'">` : ''}</div>`;
  const thumb = (id, w) => 'clips/' + encodeURIComponent(id) + '/thumb?w=' + w;
  // An alert's own picture, or else its recording's.
  const shot = c => c.picture ? pic(c.picture) : c.clip ? pic(thumb(c.clip, 480)) : '';
  const secs = s => { s = Math.round(s || 0); return Math.floor(s / 60) + ':' + two(s % 60); };
  const KINDS = {person: 'Person', vehicle: 'Vehicle', parcel: 'Parcel', animal: 'Animal', door: 'Door', motion: 'Movement', alert: 'Alert'};

  // A camera's tile: the picture, its name, a red dot while recording.
  const camTile = (c, cls, style) => `<div class="f pic ${cls || ''}" ${style ? `style="${style}"` : ''} ${attrs('cam', c.id)}><img alt="">
    <div class="tag"><i></i>${esc(c.name)}</div><div class="offmsg">Camera offline</div></div>`;
  function camStates() {
    status.cameras.forEach(c => $$('.pic[data-a="cam"]').forEach(t => {
      if (t.getAttribute('data-v') !== c.id) return;
      t.classList.toggle('rec', !!c.recording); t.classList.toggle('off', !c.online);
    }));
  }
  const loadStatus = () => get('status').then(s => { status = s; });

  SCREENS.home = function () {
    view.innerHTML = `<div class="homecols"><div class="main"><div class="livebox"></div><div class="strip"></div></div><div class="side">
      <div class="st"></div><div class="fr"></div></div></div>`;
    let ids = null;
    every(15000, () => Promise.all([loadStatus(), get('home'), FRIDGE ? null : get('fridgeapp').catch(() => null)]).then(r => {
      if (tab !== 'home') return;
      home = r[1]; S = r[2];
      const cam = status.cameras.filter(c => c.online)[0] || status.cameras[0];
      if (ids !== (cam ? cam.id : '')) {
        stopLives();
        ids = cam ? cam.id : '';
        const box = $('.livebox', view);
        put(box, cam ? camTile(cam, 'wide') : '<div class="card empty">No camera is set up yet. Add one in Settings on the PC or phone.</div>');
        if (cam) new Live($('.livebox img', view), cam.id);
      }
      camStates();
      const recs = home.events.filter(e => e.clip && e.duration != null).slice(0, 4);
      list = recs.map(e => ({id: e.clip, camera: e.camera, start: e.time, duration: e.duration, text: e.alert_title || e.title, kind: e.kind}));
      put($('.strip', view), recs.length ? list.map(clipCard).join('') : '<div class="muted">No recordings today.</div>');
      put($('.st', view), `<div class="card status ${home.state === 'quiet' ? 'quiet' : 'check'}"><b>${esc(home.headline)}</b><span class="muted">${esc(home.checks.length ? '' : home.detail)}</span>
        ${home.checks.slice(0, 4).map(c => `<div class="f check" ${attrs('check', c.key)}>${shot(c)}
          <div><b>${esc(c.title)}</b><span class="muted small">${esc(String(c.time || '').slice(11, 16))} ${esc(c.message)}</span></div></div>`).join('')}</div>`);
      put($('.fr', view), S && S.has && S.has.fridge ? `<div class="f fcard" ${attrs('tab', 'fridge')}><div class="t">${t1(S.temps.fridge)}°</div>
        <div><b>Beer Fridge</b><div class="muted">${esc(S.drinkability ? S.drinkability.words + '. ' + S.drinkability.quip : S.mood.mood)}</div></div></div>` : '');
      clock(); arrive();
    }));
  };
  actions.check = k => {
    const c = home.checks.filter(x => x.key === k)[0];
    if (!c) return;
    if (c.clip) play([{id: c.clip, camera: c.camera, start: c.time, text: c.title}], 0);
    else if (c.picture) picture(c);
    else if (c.camera && status.cameras.some(x => x.id === c.camera)) watch(c.camera);
  };

  // ---------- Cameras ----------
  SCREENS.cams = function () {
    view.innerHTML = '<div class="cams"></div>';
    let ids = null;
    every(10000, () => loadStatus().then(() => {
      if (tab !== 'cams') return;
      const cams = status.cameras, now = cams.map(c => c.id).join();
      const box = $('.cams', view);
      if (now !== ids) {
        ids = now;
        stopLives();
        // As many columns as makes the pictures biggest.
        const W = box.clientWidth, H = box.clientHeight, m = parseFloat(getComputedStyle(document.documentElement).fontSize);
        let w = 0;
        for (let n = 1; n <= cams.length; n++) w = Math.max(w, Math.min(W / n - m, (H / Math.ceil(cams.length / n) - m) * 16 / 9));
        w = Math.floor(w);
        put(box, cams.map(c => camTile(c, '', `width:${w}px;height:${Math.floor(w * 9 / 16)}px`)).join('') || '<div class="empty">No camera is set up yet.</div>');
        cams.forEach((c, i) => new Live($$('.pic img', box)[i], c.id, cams.length > 3));
      }
      camStates(); arrive();
    }));
  };

  // One camera on the whole screen. Left and right change camera.
  function watch(id) {
    let live = null, idle = null;
    const paused = lives.slice();
    paused.forEach(l => { l.turn++; clearTimeout(l.timer); l.img.src = BLANK; });
    const el = document.createElement('div');
    el.className = 'full';
    el.innerHTML = '<div class="pic fit"><img alt=""></div><div class="bar"><b></b> <span class="muted"></span></div>';
    const show = () => {
      if (live) live.stop();
      $('.bar b', el).textContent = camName(id);
      $('.bar span', el).textContent = 'Live' + (status.cameras.length > 1 ? '. Left and right change camera.' : '');
      live = new Live($('img', el), id);
      wake();
    };
    const wake = () => { el.classList.remove('idle'); clearTimeout(idle); idle = setTimeout(() => el.classList.add('idle'), 5000); };
    const step = n => {
      const c = status.cameras, i = c.map(x => x.id).indexOf(id);
      if (c.length > 1) { id = c[(i + n + c.length) % c.length].id; show(); } else wake();
    };
    push({el, back: pop, close() { clearTimeout(idle); live.stop(); screenSaver(true); if (!document.hidden) paused.forEach(l => l.start()); },
      key(k) {
        if (k === 'back') return false;
        if (k === 'right' || k === 'chup') step(1); else if (k === 'left' || k === 'chdown') step(-1); else wake();
        return true;
      }});
    screenSaver(false);
    show();
  }
  actions.cam = watch;
  // A camera is worth watching for hours, so the TV's screen saver waits. Only while one fills the screen.
  function screenSaver(on) {
    try {
      const s = window.webapis.appcommon;
      s.setScreenSaver(on ? s.AppCommonScreenSaverState.SCREEN_SAVER_ON : s.AppCommonScreenSaverState.SCREEN_SAVER_OFF);
    } catch (e) { /* not a Samsung TV */ }
  }

  function picture(c) {
    const el = document.createElement('div');
    el.className = 'full';
    el.innerHTML = `${pic(c.picture, 'fit')}<div class="bar"><b>${esc(c.title)}</b> <span class="muted">${esc(String(c.time || '').slice(11, 16))} ${esc(c.message)}</span></div>`;
    push({el, back: pop, key: k => { if (k === 'ok') pop(); return k !== 'back'; }});
  }

  // ---------- Recordings ----------
  let list = [];             // what the player steps through
  let day = null, kind = 'all', most = 40;
  const dayName = d => {
    const t = new Date(), x = new Date(d + 'T12:00:00');
    const n = Math.round((new Date(t.getFullYear(), t.getMonth(), t.getDate(), 12) - x) / 86400000);
    return n === 0 ? 'Today' : n === 1 ? 'Yesterday' : DAY[x.getDay()].slice(0, 3) + ' ' + x.getDate() + ' ' + MONTH[x.getMonth()].slice(0, 3);
  };
  const clipKind = c => ['parcel', 'person', 'vehicle', 'animal'].filter(k => c[k])[0] || 'motion';
  const clipCard = c => `<div class="f clip" ${attrs('play', c.id)}><div class="pic wide"><img alt="" src="${esc(url(thumb(c.id, 480)))}" onerror="this.style.visibility='hidden'">
    <span class="len">${secs(c.duration)}</span></div><div class="txt"><b><i class="dot ${c.kind}"></i>${esc(String(c.start).slice(11, 16))}</b> <span class="muted small">${esc(camName(c.camera))}</span>
    <div>${esc(c.text || KINDS[c.kind] || '')}</div></div></div>`;
  SCREENS.recs = function () {
    view.innerHTML = '<div class="days chips"></div><div class="kinds chips"></div><div class="scroll" style="top:14.5rem"><div class="clips"></div></div>';
    most = 40;
    let days = [];
    every(30000, () => Promise.all([get('days'), loadStatus()]).then(r => {
      days = r[0].slice(0, 7);
      if (!days.some(d => d.date === day)) day = days.length ? days[0].date : null;
      return day ? get('clips?date=' + day) : [];
    }).then(clips => {
      if (tab !== 'recs') return;
      put($('.days', view), days.map(d => `<div class="f chip ${d.date === day ? 'on' : ''}" ${attrs('day', d.date)}>${dayName(d.date)}<small>${d.count}</small></div>`).join(''));
      const has = clips.map(clipKind);
      const kinds = ['all'].concat(['person', 'vehicle', 'parcel', 'animal'].filter(k => has.indexOf(k) >= 0 || k === kind));
      put($('.kinds', view), kinds.map(k => `<div class="f chip ${k === kind ? 'on' : ''}" ${attrs('kind', k)}>${{all: 'Everything', person: 'People', vehicle: 'Vehicles', parcel: 'Parcels', animal: 'Animals'}[k]}</div>`).join(''));
      list = clips.filter((c, i) => kind === 'all' || c[kind]).map(c => ({id: c.id, camera: c.camera, start: c.start, duration: c.duration,
        text: c.caption || c.summary || (c.seen || []).join(', '), kind: clipKind(c)}));
      put($('.clips', view), list.slice(0, most).map(clipCard).join('')
        + (list.length > most ? `<div class="f clip" ${attrs('more', '')}><div class="empty">${list.length - most} more</div></div>` : '')
        || '<div class="empty" style="width:100%">No recordings here.</div>');
      arrive();
    }));
  };
  const again = name => { const k = document.activeElement.getAttribute('data-k'); SCREENS[name](); waitFor(k); };
  // After a page is drawn afresh, puts the remote back on the button that was pressed.
  function waitFor(k) {
    const mine = tab;
    let n = 0;
    (function look() {
      if (tab !== mine || n++ > 60) return;
      const el = $$('.f', view).filter(x => x.getAttribute('data-k') === k)[0];
      if (el) focusOn(el); else setTimeout(look, 50);
    })();
  }
  actions.day = d => { day = d; again('recs'); };
  actions.kind = k => { kind = k; again('recs'); };
  actions.more = () => { const at = list[most]; most += 40; put($('.clips', view), list.slice(0, most).map(clipCard).join('') + (list.length > most ? `<div class="f clip" ${attrs('more', '')}><div class="empty">${list.length - most} more</div></div>` : '')); if (at) waitFor('play:' + at.id); };
  actions.play = id => { const i = list.map(c => c.id).indexOf(id); if (i >= 0) play(list, i); };

  // OK pauses, left and right skip ten seconds, up and down (or channel) go to the next or previous one.
  function play(items, i) {
    items = items.slice();
    const paused = lives.slice();
    paused.forEach(l => { l.turn++; clearTimeout(l.timer); l.img.src = BLANK; });
    const el = document.createElement('div');
    el.className = 'full';
    el.innerHTML = '<video></video><div class="mid"></div><div class="bar"><b></b> <span class="muted"></span><div class="line"><i></i></div><div class="muted small how"></div></div>';
    const v = $('video', el), mid = $('.mid', el);
    let idle = null;
    const wake = () => { el.classList.remove('idle'); clearTimeout(idle); idle = setTimeout(() => { if (!v.paused) el.classList.add('idle'); }, 4000); };
    const go = () => { const p = v.play(); if (p && p.catch) p.catch(() => { if (v.paused && !v.error) mid.textContent = 'Press OK to play'; }); };
    const show = () => {
      const c = items[i];
      mid.textContent = '';
      $('.bar b', el).textContent = dayName(String(c.start).slice(0, 10)) + ' ' + String(c.start).slice(11, 16) + ', ' + camName(c.camera);
      $('.bar span', el).textContent = c.text || '';
      $('.how', el).textContent = 'OK to pause, left and right to skip' + (items.length > 1 ? ', up and down for the next or previous recording' : '');
      v.src = url('clips/' + encodeURIComponent(c.id) + '/video');
      go(); wake();
    };
    const step = n => { if (items[i + n]) { i += n; show(); } else wake(); };
    v.onplaying = () => { mid.textContent = ''; wake(); };
    v.onpause = () => { if (!v.ended) mid.textContent = 'Paused'; wake(); };
    v.onended = () => { mid.textContent = 'Press OK to play it again'; wake(); };
    v.onerror = () => { mid.textContent = "This recording can't be played on the TV."; wake(); };
    v.ontimeupdate = () => { $('.line i', el).style.width = (v.duration ? 100 * v.currentTime / v.duration : 0) + '%'; };
    const skip = s => { if (v.duration) v.currentTime = Math.max(0, Math.min(v.duration - .2, v.currentTime + s)); wake(); };
    push({el, back: pop,
      close() { clearTimeout(idle); v.onerror = v.onpause = null; v.pause(); v.removeAttribute('src'); v.load(); if (!document.hidden) paused.forEach(l => l.start()); },
      key(k) {
        if (k === 'back') return false;
        if (k === 'stop') pop();
        else if (k === 'ok' || k === 'playpause') { if (v.paused) go(); else v.pause(); }
        else if (k === 'play') go();
        else if (k === 'pause') v.pause();
        else if (k === 'right' || k === 'forward') skip(10);
        else if (k === 'left' || k === 'rewind') skip(-10);
        else if (k === 'down' || k === 'chdown') step(1);
        else if (k === 'up' || k === 'chup') step(-1);
        return true;
      }, hide() { v.pause(); }});
    show();
  }

  // ---------- Beer Fridge ----------
  const COL = {fridge: '#2e9ad0', garage: '#e08a2b', garden: '#b366d6'};
  const NAME = {fridge: 'Fridge', garage: 'Garage', garden: 'Garden'};
  let sub = 'bar';
  let period = 'day', back = 0;
  // In the security app the fridge is one tab, with its pages along the top.
  const page = () => FRIDGE ? tab : sub;
  function fridgePage(name) {
    if (FRIDGE) { view.innerHTML = '<div class="fp"></div>'; return $('.fp', view); }
    view.innerHTML = `<div><div class="chips">${FRIDGE_TABS.map(t => `<div class="f chip ${t[0] === name ? 'on' : ''}" ${attrs('sub', t[0])}>${t[1]}</div>`).join('')}</div><div class="fp"></div></div>`;
    return $('.fp', view);
  }
  SCREENS.fridge = () => SCREENS[sub]();
  actions.sub = s => { sub = s; clearTimeout(timer); SCREENS[s](); waitFor('sub:' + s); };

  SCREENS.bar = function () {
    const el = fridgePage('bar');
    every(30000, () => get('fridgeapp').then(s => {
      if (page() !== 'bar' || !document.contains(el)) return;
      S = s; clock();
      const D = s.drinkability, P = s.pint, warn = {door: 'The door looks left open!', warm: 'The fridge is too warm!', cold: 'The fridge is freezing!'};
      const on = Object.keys(warn).filter(k => s.state && s.state[k]);
      if (!s.has.fridge) { put(el, '<div class="empty">No fridge sensor yet. Add one in the security app, under Weather, Extra readings.</div>'); return; }
      const cell = w => `<div class="card"><h3>${NAME[w]}</h3><div class="big" style="font-size:4.6rem;color:${COL[w]}">${t1(s.temps[w])}<small>°C</small></div>
        <div class="muted small">${s.range24[w] ? 'Low ' + t1(s.range24[w].low) + '°, high ' + t1(s.range24[w].high) + '° in 24 hours' : 'No readings'}</div></div>`;
      put(el, (on.length ? `<div class="warn">${on.map(k => warn[k]).join(' ')}</div>` : '')
        + `<div class="bar3"><div class="card"><h3>Fridge now</h3><div class="big" style="color:var(--ice)">${t1(s.temps.fridge)}<small>°C</small></div>
            <div class="word">${esc(s.mood.emoji)} ${esc(s.mood.mood)}</div><div class="muted">${esc(s.mood.line)}</div></div>
          <div class="card"><h3>Drinkability</h3><div class="big" style="color:var(--gold)">${D ? D.score : '–'}<small>/100</small></div>
            <div class="meter"><i style="width:${D ? D.score : 0}%"></i></div><div class="word">${D ? esc(D.words) : 'Unknown'}</div><div class="muted">${D ? esc(D.quip) : ''}</div></div>
          <div class="card"><h3>Pint of the day</h3>${P ? `<div class="word" style="font-size:2.7rem;margin-top:0">${esc(P.name || P.style_name)}</div>
            <div class="muted">${esc(P.why)}</div><div style="margin-top:.8rem">Serve in ${esc(P.glass)}.</div>` : '<div class="muted">Nothing picked yet.</div>'}</div></div>
        <div class="bar3"><div class="card" style="flex:1.35"><h3>Best from the fridge now</h3>${(s.recommend || []).slice(0, 4).map(d => `<div class="drink"><div class="e">${esc(d.emoji)}</div><b>${esc(d.beers && d.beers.length ? d.beers[0] : d.name)}</b><span>${esc(d.words)}</span></div>`).join('')}</div>
          ${s.has.garage ? cell('garage') : ''}${s.has.garden ? cell('garden') : ''}</div>
        <div class="card nums"><div><b>${s.doors ? s.doors.today : '–'}</b><span class="muted small">door openings today</span></div>
          <div><b>${s.stock_total}</b><span class="muted small">drinks in stock</span></div>
          <div><b>${s.in_range_pct == null ? '–' : s.in_range_pct + '%'}</b><span class="muted small">of the time just right</span></div>
          <div><b>${s.index.score}</b><span class="muted small">Lancashire Fridge Index</span></div></div>`);
    }));
  };

  SCREENS.hist = function () {
    const el = fridgePage('hist');
    el.innerHTML = '<div class="chips ps"></div><div class="card chart"></div><div class="card nums" style="margin-top:1.6rem"></div>';
    every(60000, () => get(`fridgeapp/history?period=${period}&offset=${back}`).then(h => {
      if (page() !== 'hist' || !document.contains(el)) return;
      put($('.ps', el), ['day', 'week', 'month', 'year'].map(p => `<div class="f chip ${p === period ? 'on' : ''}" ${attrs('period', p)}>${p[0].toUpperCase() + p.slice(1)}</div>`).join('')
        + `<div class="f chip ${h.has_older ? '' : 'off'}" ${attrs('shift', '-1')}>Earlier</div><div class="f chip ${back ? '' : 'off'}" ${attrs('shift', '1')}>Later</div>`);
      put($('.chart', el), `<div class="row" style="justify-content:space-between;margin-bottom:1rem"><b>${esc(h.label)}</b><div>${['fridge', 'garage', 'garden'].filter(w => h.series[w].length).map(w =>
        `<span class="key"><i style="background:${COL[w]}"></i>${NAME[w]}</span>`).join('')}</div></div>${chart(h)}`);
      const f = h.stats.fridge;
      put($('.nums', el), `<div><b>${f ? t1(f.avg) + '°' : '–'}</b><span class="muted small">fridge on average</span></div>
        <div><b>${f ? t1(f.low) + '° to ' + t1(f.high) + '°' : '–'}</b><span class="muted small">fridge low and high</span></div>
        <div><b>${h.doors_total}</b><span class="muted small">door openings</span></div>
        <div><b>${h.compressor && h.compressor.runs != null ? h.compressor.runs : '–'}</b><span class="muted small">compressor runs</span></div>
        <div><b>${h.drunk}</b><span class="muted small">drinks taken out</span></div>`);
      arrive();
      if (el.tvWait) { const k = el.tvWait; el.tvWait = null; waitFor(k); }
    }));
  };
  function chart(h) {
    const m = parseFloat(getComputedStyle(document.documentElement).fontSize);
    // Drawn at its real size, so the writing isn't stretched.
    const W = Math.round($('.chart', view).clientWidth - 3.7 * m), H = Math.round((FRIDGE ? 40 : 34) * m), L = 4.4 * m, B = 2.6 * m, names = ['garden', 'garage', 'fridge'];
    let lo = 1e9, hi = -1e9;
    names.forEach(w => h.series[w].forEach(p => { if (p.avg != null) { lo = Math.min(lo, p.avg); hi = Math.max(hi, p.avg); } }));
    if (lo > hi) return '<div class="empty">No readings for this time.</div>';
    const gap = [1, 2, 5, 10, 20].filter(g => (hi - lo) / g <= 7)[0] || 20;
    lo = Math.floor(lo / gap) * gap; hi = Math.ceil(hi / gap) * gap; if (hi === lo) hi += gap;
    const x = t => L + (W - L - 10) * (t - h.from) / (h.to - h.from), y = v => 10 + (H - B - 10) * (hi - v) / (hi - lo);
    let s = '';
    for (let v = lo; v <= hi; v += gap) s += `<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="#2a3854"/><text x="${L - 10}" y="${y(v) + .45 * m}" text-anchor="end">${v}°</text>`;
    const n = {day: 8, week: 7, month: 8, year: 12}[h.period];
    for (let i = 0; i < n; i++) {
      const t = h.from + (h.to - h.from) * (i + (h.period === 'year' || h.period === 'week' ? .5 : 0)) / n, d = new Date(t * 1000);
      const text = h.period === 'day' ? hm(t) : h.period === 'week' ? DAY[d.getDay()].slice(0, 3) : h.period === 'month' ? d.getDate() + ' ' + MONTH[d.getMonth()].slice(0, 3) : MONTH[d.getMonth()].slice(0, 3);
      s += `<text x="${x(t)}" y="${H - .4 * m}" text-anchor="${i || h.period === 'year' || h.period === 'week' ? 'middle' : 'start'}">${text}</text>`;
    }
    const step = h.step === 'day' ? 86400 : h.step;
    names.forEach(w => {
      let d = '', last = null;
      // A gap in the readings is a gap in the line.
      h.series[w].forEach(p => { if (p.avg == null) return; d += (last != null && p.t - last < step * 3.5 ? 'L' : 'M') + x(p.t).toFixed(1) + ' ' + y(p.avg).toFixed(1); last = p.t; });
      if (d) s += `<path d="${d}" fill="none" stroke="${COL[w]}" stroke-width="${w === 'fridge' ? 4 : 2.5}" stroke-linejoin="round" stroke-linecap="round"/>`;
    });
    return `<svg viewBox="0 0 ${W} ${H}">${s}</svg>`;
  }
  const redraw = () => { const k = document.activeElement.getAttribute('data-k'); clearTimeout(timer); SCREENS.hist(); $('.fp', view).tvWait = k; };
  actions.period = p => { period = p; back = 0; redraw(); };
  actions.shift = (n, el) => { if (el.classList.contains('off')) return; back = Math.min(0, back + (+n)); redraw(); };

  SCREENS.stock = function () {
    const el = fridgePage('stock');
    every(30000, () => get('fridgeapp').then(s => {
      if (page() !== 'stock' || !document.contains(el)) return;
      S = s; clock();
      if (!$('.scroll', el)) el.innerHTML = `<h2></h2><div class="scroll" style="top:${FRIDGE ? 8 : 13.5}rem"><div class="beers"></div></div>`;
      put($('h2', el), s.stock.length ? `${s.stock_total} drinks in the fridge` : '');
      // Each can be picked only so the remote can scroll a long list.
      put($('.beers', el), s.stock.map(b => `<div class="f beer" ${attrs('none', b.id)}><div class="n">${b.count}</div><div><b>${esc(b.name)}</b><span class="muted small">${esc(b.style_name)}${b.abv ? ', ' + b.abv + '%' : ''}</span></div></div>`).join('')
        || '<div class="empty" style="width:100%">Nothing in stock. Add your drinks in the Beer Fridge app on your phone.</div>');
      arrive();
    }));
  };

  let answer = null;         // {q, text}
  SCREENS.ask = function () {
    const el = fridgePage('ask');
    get('fridgeapp/ask').then(a => {
      if (page() !== 'ask' || !document.contains(el)) return;
      // Saying you're having one takes it off the stock, which is too easy to press by mistake here.
      const qs = a.suggestions.filter(q => !/^I'm having/.test(q)).slice(0, 9);
      el.innerHTML = `<h2>Ask ${esc(a.bartender)}</h2><div class="askcols"><div class="qs">${qs.map(q => `<div class="f q" ${attrs('ask', q)}>${esc(q)}</div>`).join('')}</div><div class="card an"></div></div>`;
      el.tvName = a.bartender;
      showAnswer();
      arrive();
    }).catch(e => { if (document.contains(el)) put(el, `<div class="empty">${esc(e.message)}</div>`); });
  };
  function showAnswer() {
    const a = $('.an', view); if (!a) return;
    const who = $('.fp', view).tvName || 'the bartender';
    put(a, answer ? `<h3>${esc(answer.q)}</h3>${esc(answer.text)}` : `<span class="muted">Pick a question and ${esc(who)} will answer.</span>`);
  }
  actions.none = () => {};
  actions.ask = q => {
    const mine = answer = {q, text: 'Thinking…'};
    showAnswer();
    const tell = t => { if (mine === answer) { mine.text = t; showAnswer(); } };
    get('fridgeapp/ask', {method: 'POST', body: JSON.stringify({q})}).then(j => {
      let tries = 0;
      (function look() {
        if (mine !== answer) return;
        get('fridgeapp/ask/' + j.id).then(r => {
          if (r.done) { tell(r.answer || r.error || 'No answer this time. Ask again.'); return; }
          if (r.steps.length) tell(r.steps[r.steps.length - 1].text);
          setTimeout(look, 1000);
        }, e => { if (++tries > 5) tell(e.message); else setTimeout(look, 2000); });
      })();
    }).catch(e => tell(e.message));
  };

  // ---------- alerts that pop up while the TV app is on ----------
  let known = null;
  function alerts() {
    if (!key || FRIDGE || document.hidden) return;
    get('home').then(h => {
      home = h; clock();
      const keys = h.checks.map(c => c.key);
      const fresh = known ? h.checks.filter(c => known.indexOf(c.key) < 0) : [];
      known = keys;
      if (!fresh.length) return;
      const c = fresh[0], old = $('.pop');
      if (old) old.remove();
      root.insertAdjacentHTML('beforeend', `<div class="pop">${shot(c)}<div><b>${esc(c.title)}</b><span class="muted">${esc(c.message)}</span></div></div>`);
      const box = $('.pop');
      setTimeout(() => box.remove(), 15000);
    }).catch(() => {});
  }

  // ---------- linking this TV ----------
  let linking = 0;
  function link() {
    const mine = ++linking;
    clearTimeout(timer); stopLives();
    while (layers.length) { const l = layers.pop(); if (l.close) l.close(); }
    root.innerHTML = '';
    known = null;
    const el = document.createElement('div');
    el.className = 'centre';
    push({el, back() { if (TV.leave) { TV.leave(); return true; } return false; }});
    const problem = text => {
      el.innerHTML = `<h1>Can't link this TV yet</h1><p class="muted">${esc(text)}</p><div class="f btn" ${attrs('relink', '')}>Try again</div>`;
      focusFirst();
    };
    fetch(TV.base + '/tv/link', {method: 'POST', body: JSON.stringify({app: TV.app})}).then(r => r.json()).then(j => {
      if (mine !== linking) return;
      if (!j.code) { problem(j.error || 'Something went wrong.'); return; }
      el.innerHTML = `<h1>Link this TV</h1><p>On your phone or PC, open A.S.D Home Security, then <b>Settings</b>, then <b>Away from home and TV</b>. Type this code under <b>TV app</b>.</p>
        <div class="code">${j.code.slice(0, 3)} ${j.code.slice(3)}</div><p class="muted">You only need to do this once.</p>`;
      const until = Date.now() + j.seconds * 1000;
      (function look() {
        if (mine !== linking) return;
        if (Date.now() > until) { link(); return; }
        fetch(TV.base + '/tv/link/' + j.id).then(r => r.json()).then(s => {
          if (mine !== linking) return;
          if (s.state === 'linked') { linking++; keep(s.key); begin(); }
          else if (s.state === 'gone') link();
          else setTimeout(look, 2500);
        }).catch(() => setTimeout(look, 5000));
      })();
    }).catch(() => { if (mine === linking) problem("The PC didn't answer. Is it switched on?"); });
  }
  actions.relink = link;

  // ---------- starting ----------
  function begin() { lost = 0; frame(); alerts(); }
  document.addEventListener('visibilitychange', () => {
    if (!key || !layers.length) return;
    if (document.hidden) {
      layers.forEach(l => { if (l.hide) l.hide(); });
      lives.forEach(l => { l.turn++; clearTimeout(l.timer); l.img.src = BLANK; });
    } else {
      // Only what's on top is showing: a camera on the whole screen, or the page.
      const box = top().el;
      lives.forEach(l => { if (box.contains(l.img)) l.start(); });
      alerts();
    }
  });
  TV.start = function () {
    root = document.createElement('div');
    root.className = 'tv' + (FRIDGE ? ' fridge' : '');
    document.body.appendChild(root);
    setInterval(clock, 5000);
    setInterval(alerts, 15000);
    if (key) begin(); else link();
  };
  if (!TV.holdStart) TV.start();
})();
