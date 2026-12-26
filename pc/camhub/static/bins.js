'use strict';
// Bin day card in the Smart tab (bins.py): which bins go out when, the spot the camera checks,
// teaching it what "bins there" looks like, and when to nudge. Needs app.js (api, esc, toast,
// showTab) and smart.js (loadSmart).
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const DOT = {black: '#2b2f36', grey: '#8a929c', green: '#2f9e44', blue: '#2f6fd6', brown: '#7a4a21', red: '#d03b3b',
    purple: '#7b3fb5', yellow: '#e0b400', burgundy: '#7d1f3a', white: '#f3f4f6'};
  const dot = (c) => `<i class="bn-dot" style="background:${DOT[c] || DOT.black}"></i>`;
  const day = (iso) => new Date(iso + 'T12:00').toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'});
  const cap = (t) => t[0].toUpperCase() + t.slice(1);
  const localIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  window.binsCard = function () {
    const card = h(`<div class="card wide smart-card bins-card"><h2>Bin day</h2><div class="bn-body"><p class="muted">Loading…</p></div></div>`);
    load(card);
    return card;
  };

  async function load(card) {
    try { draw(card, await api('/api/bins')); }
    catch (e) { card.querySelector('.bn-body').innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  }

  function draw(card, d) {
    const s = d.settings, body = card.querySelector('.bn-body');
    const put = async (patch, quiet) => {
      try { draw(card, await api('/api/bins', {method: 'PUT', body: JSON.stringify(patch)})); if (!quiet) toast('Saved'); }
      catch (e) { toast('Could not save: ' + e.message); }
    };
    const post = async (path, b) => {
      try { draw(card, await api('/api/bins/' + path, {method: 'POST', body: JSON.stringify(b || {})})); return true; }
      catch (e) { toast(e.message); return false; }
    };
    body.innerHTML = `
      <p class="muted" style="margin-top:0">Reminds you the evening before if the bins aren't out. The camera checks first, so
        there's no nudge when they already are. Worked out on this PC.</p>
      <label class="check"><input type="checkbox" class="bn-on" ${s.enabled ? 'checked' : ''}> Remind me about the bins</label>
      <h3>Your bins</h3><div class="bn-list"></div>
      <div class="toolbar"><button class="bn-add">Add a bin</button></div>
      <div class="bn-next"></div>
      <h3>Where the camera looks</h3><div class="bn-spot"></div>
      <h3>When to remind me</h3>
      <div class="bn-times">${[['evening', 'The evening before, at'], ['late', 'Again if they\'re still not out, at'], ['morning', 'On the morning, at']].map(([k, t]) =>
        `<label class="check"><input type="checkbox" data-k="${k}" ${s[k] ? 'checked' : ''}> ${t} <input type="time" data-t="${k}_time" value="${esc(s[k + '_time'])}" aria-label="${t}"></label>`).join('')}</div>
      <div class="field"><label for="bn-echo">Say it on an Echo too</label>
        <span><select id="bn-echo" class="bn-echo"><option value="">No, just the phones</option>${d.speakers.map(x =>
          `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')}</select>
          ${s.speaker ? '<button class="bn-try">Try it</button>' : ''}</span>
        <div class="hint">${d.speakers.length ? 'Uses your Voice Monkey announcement.' : 'Add a Voice Monkey announce link in Settings, Smart home, and it appears here.'}
          ${d.voice_error ? `<br><b>Last time it didn't work:</b> ${esc(d.voice_error)}` : ''}</div></div>`;
    const q = (c) => body.querySelector(c);
    q('.bn-on').addEventListener('change', (e) => put({enabled: e.target.checked}));
    bins(q('.bn-list'), q('.bn-add'), d, put);
    next(q('.bn-next'), d, put, post);
    spot(q('.bn-spot'), d, put, post);
    body.querySelectorAll('.bn-times input').forEach(i => i.addEventListener('change', () => {
      if (i.dataset.t && !i.value) return;
      put({[i.dataset.k || i.dataset.t]: i.dataset.k ? i.checked : i.value});
    }));
    const echo = q('.bn-echo');
    echo.value = s.speaker;
    echo.addEventListener('change', () => put({speaker: echo.value}));
    const t = q('.bn-try');
    if (t) t.addEventListener('click', async () => {
      t.disabled = true;
      try { await api('/api/bins/say', {method: 'POST'}); toast('Sent to the Echo'); } catch (e) { toast(e.message); }
      t.disabled = false;
    });
  }

  // ---------- which bins, and when ----------
  function bins(list, add, d, put) {
    const all = d.settings.bins;
    if (!all.length) list.innerHTML = '<p class="muted small">None yet. Add each bin with the next day it\'s collected.</p>';
    all.forEach((b, i) => {
      const row = h(`<div class="bn-row">
        <label class="bn-col">${dot(b.colour)}<select data-f="colour" aria-label="Colour">${d.colours.map(c => `<option value="${c}" ${c === b.colour ? 'selected' : ''}>${cap(c)}</option>`).join('')}</select></label>
        <input data-f="name" maxlength="40" value="${esc(b.name)}" aria-label="Name">
        <label class="bn-when"><span>Next</span><input type="date" data-f="next" value="${esc(b.next)}"></label>
        <select data-f="every" aria-label="How often">${[[1, 'Every week'], [2, 'Every 2 weeks'], [3, 'Every 3 weeks'], [4, 'Every 4 weeks']].map(([n, t]) =>
          `<option value="${n}" ${n === b.every ? 'selected' : ''}>${t}</option>`).join('')}</select>
        <button class="ghost danger bn-rm" aria-label="Remove ${esc(b.name)}">Remove</button></div>`);
      row.querySelectorAll('[data-f]').forEach(el => el.addEventListener('change', () => {
        if (el.dataset.f === 'next' && !el.value) return;
        const copy = all.map(x => ({...x})), me = copy[i], old = me.colour;
        me[el.dataset.f] = el.dataset.f === 'every' ? Number(el.value) : el.value;
        // "Blue bin" follows its colour until it's given a name of its own.
        if (el.dataset.f === 'colour' && me.name === `${cap(old)} bin`) me.name = `${cap(me.colour)} bin`;
        put({bins: copy});
      }));
      row.querySelector('.bn-rm').addEventListener('click', () => put({bins: all.filter((_, j) => j !== i)}));
      list.appendChild(row);
    });
    add.addEventListener('click', () => {
      const colour = d.colours.find(c => !all.some(b => b.colour === c)) || 'black';
      const t = new Date(); t.setDate(t.getDate() + 1);
      const patch = {bins: [...all, {colour, name: `${cap(colour)} bin`, next: all.length ? all[0].next : localIso(t), every: all.length ? 2 : 1}]};
      if (!all.length) patch.enabled = true;
      put(patch);
    });
  }

  // ---------- the next few collections, and moving one for a bank holiday ----------
  function next(box, d, put, post) {
    if (!d.next.length && !d.skipped.length) return;
    box.innerHTML = '<h3>Coming up</h3>';
    const moves = d.settings.moves;
    for (const c of d.next.slice(0, 5)) {
      const moved = c.date !== c.usual, soon = c.words === 'today' || c.words === 'tomorrow';
      const row = h(`<div class="bn-up${soon ? ' soon' : ''}"><div><b>${soon ? cap(c.words) + ', ' : ''}${esc(day(c.date))}</b>
          ${moved ? `<span class="muted small">usually ${esc(day(c.usual))}</span>` : ''}
          <div class="small">${c.bins.map(b => `<span class="bn-tag">${dot(b.colour)}${esc(b.name)}</span>`).join(' ')}</div></div>
        <div class="bn-btns">${c.done ? `<span class="bn-out">Out ✓</span><button class="ghost bn-undo">Undo</button>` : soon ? '<button class="bn-done">They\'re out</button>' : ''}
          <button class="ghost bn-move">${moved ? 'Moved' : 'Change day'}</button></div>
        <div class="bn-edit hidden"><label>Collected on <input type="date" value="${esc(c.date)}"></label>
          <button class="primary bn-ok">Save</button><button class="bn-skip">No collection</button>
          ${moved ? '<button class="bn-back">Back to usual</button>' : ''}</div></div>`);
      const q = (x) => row.querySelector(x);
      const setMove = (to) => { const m = {...moves}; if (to === null) delete m[c.usual]; else m[c.usual] = to; put({moves: m}); };
      q('.bn-move').addEventListener('click', () => q('.bn-edit').classList.toggle('hidden'));
      q('.bn-ok').addEventListener('click', () => { const v = q('.bn-edit input').value; if (v) setMove(v === c.usual ? null : v); });
      q('.bn-skip').addEventListener('click', () => setMove(''));
      if (moved) q('.bn-back').addEventListener('click', () => setMove(null));
      if (q('.bn-done')) q('.bn-done').addEventListener('click', () => post('done', {date: c.date, out: true}));
      if (q('.bn-undo')) q('.bn-undo').addEventListener('click', () => post('done', {date: c.date, out: false}));
      box.appendChild(row);
    }
    for (const k of d.skipped) {
      const row = h(`<div class="bn-up"><div><b>${esc(day(k))}</b> <span class="muted small">no collection</span></div><button class="ghost">Put back</button></div>`);
      row.querySelector('button').addEventListener('click', () => { const m = {...moves}; delete m[k]; put({moves: m}); });
      box.appendChild(row);
    }
  }

  // ---------- the spot on the picture ----------
  function spot(box, d, put, post) {
    const s = d.settings, set = s.camera && s.area.length === 4;
    box.innerHTML = `
      <div class="field"><label for="bn-cam">Camera</label><select id="bn-cam" class="bn-cam"><option value="">None: just remind me</option>${d.cameras.map(c =>
        `<option value="${esc(c.id)}" ${c.id === s.camera ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></div>
      ${s.camera ? `<div class="field"><label for="bn-where">What it's looking at</label><select id="bn-where" class="bn-where">
          <option value="kerb">Where the bins stand when they're out</option>
          <option value="home">Where the bins usually live (empty means they're out)</option></select></div>
        <p class="muted small">Drag a box on the picture around that spot, big enough for all the bins. It works best with the camera
          left in one position.</p>
        <div class="zone-editor smart-editor"><img alt="The camera's picture"><canvas></canvas></div>` : ''}
      <div class="bn-look"></div>`;
    const q = (x) => box.querySelector(x);
    q('.bn-cam').addEventListener('change', (e) => put({camera: e.target.value, area: []}));
    if (!s.camera) return;
    q('.bn-where').value = s.where;
    q('.bn-where').addEventListener('change', (e) => put({where: e.target.value}));
    editor(q('.zone-editor'), s, (area) => put({area}));
    if (set) looked(q('.bn-look'), d, post);
  }

  function looked(box, d, post) {
    const l = d.last, t = d.taught;
    const says = !l ? '' : l.present === null ? `<b>Can't tell.</b> ${esc(l.why)}`
      : `<b>${l.present ? 'Bins are there' : 'No bins there'}</b>, so they're ${l.out ? 'out' : 'not out yet'}.${l.how === 'words' ? ' This is a first guess: tell it if it\'s right.' : ''}`;
    const need = [t.bins ? '' : 'with the bins there', t.none ? '' : 'without them'].filter(Boolean).join(' and once ');
    box.innerHTML = `${l ? `<div class="bn-seen">${l.picture ? `<img src="/api/bins/last.jpg?t=${encodeURIComponent(l.time)}" alt="The spot, close up">` : ''}
        <div><p>${says}</p>${l.picture ? `<p class="small muted">What's in this picture?</p>
          <div class="bn-btns"><button class="bn-yes">Bins are there</button><button class="bn-no">No bins there</button></div>` : ''}</div></div>` : ''}
      <div class="toolbar"><button class="bn-now">${l ? 'Look again' : 'Look now'}</button></div>
      <p class="muted small">${need ? `To teach it your spot, press Look and answer once ${need}. A night picture of each helps too.`
        : `Taught from ${t.bins + t.none} pictures. Correct it whenever it's wrong. A night picture of each helps most.`}</p>`;
    const now = box.querySelector('.bn-now');
    now.addEventListener('click', async () => {
      now.disabled = true; now.textContent = 'Looking…';
      if (!await post('look')) { now.disabled = false; now.textContent = 'Look now'; }
    });
    const teach = async (present) => { if (await post('teach', {present})) toast('Thanks, it will remember that'); };
    if (l && l.picture) {
      box.querySelector('.bn-yes').addEventListener('click', () => teach(true));
      box.querySelector('.bn-no').addEventListener('click', () => teach(false));
    }
  }

  function editor(el, s, done) {
    const img = el.querySelector('img'), canvas = el.querySelector('canvas');
    let drag = null;
    const paint = () => {
      const r = canvas.getBoundingClientRect(), k = devicePixelRatio;
      canvas.width = Math.max(1, r.width * k); canvas.height = Math.max(1, r.height * k);
      const c = canvas.getContext('2d'), a = drag ? [...drag.a, ...drag.b] : s.area;
      if (a.length !== 4) return;
      const x = Math.min(a[0], a[2]) * canvas.width, y = Math.min(a[1], a[3]) * canvas.height;
      const w = Math.abs(a[2] - a[0]) * canvas.width, hh = Math.abs(a[3] - a[1]) * canvas.height;
      c.fillStyle = 'rgba(60,207,145,.18)'; c.fillRect(x, y, w, hh);
      c.strokeStyle = '#3ccf91'; c.lineWidth = 3 * k; c.strokeRect(x, y, w, hh);
    };
    img.addEventListener('load', () => { el.style.aspectRatio = `${img.naturalWidth}/${img.naturalHeight}`; paint(); });
    img.addEventListener('error', () => { el.classList.add('no-picture'); paint(); });
    img.src = `/api/cameras/${encodeURIComponent(s.camera)}/snapshot.jpg?t=${Date.now()}`;
    const at = (e) => {
      const r = canvas.getBoundingClientRect(), f = (v) => Math.max(0, Math.min(1, v));
      return [f((e.clientX - r.left) / r.width), f((e.clientY - r.top) / r.height)];
    };
    canvas.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      if (canvas.setPointerCapture) canvas.setPointerCapture(e.pointerId);
      drag = {a: at(e), b: at(e)};
    });
    canvas.addEventListener('pointermove', (e) => { if (drag) { drag.b = at(e); paint(); } });
    canvas.addEventListener('pointerup', (e) => {
      if (!drag) return;
      const a = drag.a, b = at(e); drag = null;
      if (Math.abs(a[0] - b[0]) > 0.02 && Math.abs(a[1] - b[1]) > 0.02) done([...a, ...b]);
      else { paint(); toast('Drag across the picture to draw a box.'); }
    });
    canvas.addEventListener('pointercancel', () => { drag = null; paint(); });
    new ResizeObserver(paint).observe(el);
  }

  // The reminder on the phone, and Open on the home screen, land on this card.
  async function openBins() {
    if (!/smart=bins/.test(location.hash) || typeof showTab !== 'function') return;
    showTab('smart');
    if (window.loadSmart) await window.loadSmart();
    const c = document.querySelector('.bins-card'); if (c) c.scrollIntoView({behavior: 'smooth'});
  }
  window.addEventListener('load', openBins);
  window.addEventListener('hashchange', openBins);
})();
