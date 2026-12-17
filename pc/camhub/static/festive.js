'use strict';
// Festive fun (festive.py, /api/festive): in the Christmas season some recordings get Father
// Christmas and his sleigh flying over the picture, with a cracker joke. Only drawn in the app:
// the saved recordings and photos are never changed. "Festive photo" in the player's ⋯ menu
// makes a separate copy with the sleigh drawn in, to save or share.
// Reads clipList and playing from app.js; uses api, esc, toast and viewPhoto.
(function () {
  const SLEIGH = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 90"> <defs> <g id="deer"> <path d="M0 28c4-7 16-9 26-7l8-6c3-2 5-1 6 1l-3 5c2 1 3 3 2 5l-6 2-4 3c1 5-2 9-7 10l-1 0 7 9-3 2-9-9-5 1-6 8-3-2 5-8c-5-2-8-7-7-14l-6 6-2-2 6-8z" fill="#8a5a33"/> <path d="M33 15l-3-8m3 8l3-9m-3 9l-6-5m9-4l2-4m-2 4l4-1M30 7l-3-3m3 3l-4 1" stroke="#5b3a1e" stroke-width="2" stroke-linecap="round" fill="none"/> <circle cx="36.5" cy="19" r="1.2" fill="#1b1b1b"/> <path d="M12 23c4 2 10 2 14 0" stroke="#c99b5e" stroke-width="2" fill="none" stroke-linecap="round"/> </g> </defs> <g class="sl-deer"> <use href="#deer" x="176" y="22"/> <use href="#deer" x="222" y="12"/> <circle cx="265" cy="34" r="3.4" fill="#ff2b2b"/> <circle cx="265" cy="34" r="6" fill="#ff2b2b" opacity=".3"/> </g> <path d="M120 52 C150 48 170 45 190 45 M120 54 C160 50 210 40 236 34" stroke="#d4af37" stroke-width="1.4" fill="none"/> <path d="M86 40c6 0 12 2 14 6" stroke="none"/> <path d="M40 46c-6-12 2-24 14-22 6-6 12 0 10 6 8 6 6 16 0 18z" fill="#7a4b26"/> <path d="M52 26c2-3 6-3 8 0" stroke="#4d2e14" stroke-width="2" fill="none"/> <rect x="44" y="30" width="8" height="8" rx="1" fill="#2fa84f"/><path d="M48 30v8M44 34h8" stroke="#ffd43b" stroke-width="1.5"/> <circle cx="92" cy="40" r="13" fill="#d62828"/> <path d="M80 44h24" stroke="#1b1b1b" stroke-width="3"/><rect x="89" y="41.5" width="6" height="5" fill="none" stroke="#ffd43b" stroke-width="1.5"/> <circle cx="96" cy="22" r="7.5" fill="#f6c9a8"/> <path d="M88 23c0 8 4 13 9 13s8-5 8-12c-2 3-5 3-8 2-3 1-6 0-9-3z" fill="#fff"/> <path d="M93 27c2-1.5 6-1.5 8 0" stroke="#e8e8e8" stroke-width="2" fill="none" stroke-linecap="round"/> <circle cx="98.5" cy="20.5" r="1" fill="#1b1b1b"/><circle cx="101.5" cy="23.5" r="1.6" fill="#ef8f8f"/> <path d="M88 18c1-8 8-12 15-9l6 6-4 2c-3-3-7-4-11-2z" fill="#d62828"/> <path d="M87.5 19.5c3-3 10-4 16-1" stroke="#fff" stroke-width="3.2" fill="none" stroke-linecap="round"/> <circle cx="108" cy="17" r="2.8" fill="#fff"/> <path d="M100 38c6 0 12 4 16 12" stroke="#d62828" stroke-width="5" fill="none" stroke-linecap="round"/> <circle cx="117" cy="51" r="2.6" fill="#fff"/> <path d="M30 48h90c6 0 10-6 10-12l4 0c0 14-8 24-22 24H44c-10 0-16-6-14-12z" fill="#b5121b"/> <path d="M32 52h92" stroke="#ffd43b" stroke-width="2"/> <path d="M26 72h96c10 0 16-4 18-12" stroke="#d4af37" stroke-width="3" fill="none" stroke-linecap="round"/> <path d="M50 60v12M100 60v12" stroke="#d4af37" stroke-width="3"/> <path d="M26 72c-6 0-8-6-4-8" stroke="#d4af37" stroke-width="3" fill="none" stroke-linecap="round"/></svg>';
  const SLEIGH_URL = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(SLEIGH);

  // Cracker jokes, picked to suit what the recording shows.
  const JOKES = {
    parcel: [
      'Early delivery! Santa says the sack was getting heavy.',
      'What do you call Santa\'s helpers? Subordinate clauses.',
      'Why is Santa so good at karate? He has a black belt.',
      'Parcel spotted. Rudolph insists he didn\'t lick it.',
      'What do elves post their letters with? Elf-addressed envelopes.',
    ],
    person: [
      'Who\'s that? One of Santa\'s elves, checking who\'s naughty or nice.',
      'What do you call an elf who sings? A wrapper.',
      'Why was the elf crying? He lost his Christmas spirit at the door.',
      'What do snowmen have for breakfast? Snowflakes.',
      'What does Santa say at the door? Ho ho hope you\'re in!',
      'What do you call a man who claps at Christmas? Santa Claps.',
      'Why did the turkey join the band? Because it had the drumsticks.',
    ],
    vehicle: [
      'Nice car, but Santa still prefers the sleigh: nine reindeer power.',
      'Where do reindeer park? In the deer-way.',
      'What do you call a reindeer with no eyes? No idea.',
      'Why does Santa take the sleigh? He can\'t find a parking space for nine reindeer.',
    ],
    animal: [
      'Is that one of Santa\'s reindeer? It\'s Rudolph\'s night off.',
      'How do reindeer know when it\'s Christmas? They check the calen-deer.',
      'What do you call a cat on the beach at Christmas? Sandy Claws.',
      'What do sheep say at Christmas? Merry Christmas to ewe!',
    ],
    night: [
      'Flying past on a test run. Only a few more sleeps!',
      'Why does Santa go down chimneys? Because it soots him.',
      'What do you call Santa when he stops moving? Santa Pause.',
      'How does Santa keep his house warm? Central eating.',
      'Who delivers presents to cats? Santa Paws.',
    ],
    any: [
      'Why are Christmas trees bad at knitting? They keep dropping their needles.',
      'What do you get if you eat Christmas decorations? Tinsel-itis.',
      'What\'s every elf\'s favourite music? Wrap.',
      'What\'s Santa\'s favourite crisp? Crisp-mas.',
      'How do snowmen get around? By icicle.',
      'What do angry mice send at Christmas? Cross-mouse cards.',
      'Why was the snowman looking through the carrots? He was picking his nose.',
      'What did Adam say on the day before Christmas? It\'s Christmas, Eve!',
      'What\'s the best thing to put into a mince pie? Your teeth.',
      'Why didn\'t the skeleton go to the Christmas party? He had no body to go with.',
    ],
  };

  let state = null, loading = null;
  function load() {
    if (state) return Promise.resolve(state);
    if (!loading) loading = api('/api/festive').then(s => (state = s))
      .catch(() => {   // an older PC: just go by the date
        const d = new Date(); const season = d.getMonth() === 11 || (d.getMonth() === 0 && d.getDate() <= 6);
        return (state = {settings: {mode: 'season'}, season, active: season, old: true});
      }).finally(() => { loading = null; });
    return loading;
  }
  const on = () => !!(state && state.active);

  function hash(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }

  // Which recordings are special: parcels, Christmas Eve night and Christmas Day,
  // the first recording of each day, and about one in four of the rest.
  function special(c) {
    if (!c || !on()) return false;
    const t = new Date(c.start), m = t.getMonth(), d = t.getDate();
    if (c.parcel) return true;
    if (m === 11 && (d === 25 || (d === 24 && t.getHours() >= 17))) return true;
    const day = String(c.start).slice(0, 10);
    const sameDay = (typeof clipList !== 'undefined' ? clipList : []).filter(x => String(x.start).slice(0, 10) === day);
    if (sameDay.length && sameDay.reduce((a, b) => (a.start < b.start ? a : b)).id === c.id) return true;
    return hash(c.id) % 4 === 0;
  }
  function joke(c) {
    const t = new Date(c.start), h = t.getHours();
    const kind = c.parcel ? 'parcel' : c.animal ? 'animal' : c.vehicle && !c.person ? 'vehicle'
      : c.person ? 'person' : (h >= 17 || h < 7) ? 'night' : 'any';
    const pool = JOKES[kind];
    return pool[hash(c.id + 'j') % pool.length];
  }
  const findClip = (id) => (typeof clipList !== 'undefined' ? clipList : []).find(x => x.id === id);

  // ---------- the Recordings list ----------
  function decorateList() {
    const wrap = document.getElementById('clips'); if (!wrap) return;
    wrap.querySelectorAll('.clip[data-id]').forEach(b => {
      const thumb = b.querySelector('.thumb'); if (!thumb) return;
      const has = thumb.querySelector('.fx-sky');
      const c = findClip(b.dataset.id);
      if (!special(c)) { if (has) { has.remove(); const j = b.querySelector('.fx-joke'); if (j) j.remove(); } return; }
      if (has) return;
      const delay = (hash(c.id) % 5000) / 1000;
      thumb.insertAdjacentHTML('beforeend', `<span class="fx-sky" aria-hidden="true"><span class="fx-snow"></span>
        <span class="fx-sleigh" style="animation-delay:-${delay}s">${SLEIGH}</span></span>`);
      const meta = b.querySelector('.meta');
      if (meta) meta.insertAdjacentHTML('afterend', `<div class="fx-joke"><span aria-hidden="true">🎄</span> ${esc(joke(c))}</div>`);
    });
  }

  // ---------- the player ----------
  let shownFor = null;
  function decoratePlayer() {
    const stage = document.getElementById('stage'); if (!stage) return;
    const id = typeof playing !== 'undefined' ? playing : null;
    const c = findClip(id);
    const item = document.getElementById('festive-photo');
    if (item) item.classList.toggle('hidden', !special(c));
    if (shownFor === id) return;
    shownFor = id;
    stage.querySelectorAll('.fx-fly, .fx-bubble').forEach(e => e.remove());
    if (!special(c)) return;
    stage.insertAdjacentHTML('beforeend', `<div class="fx-fly" aria-hidden="true">${SLEIGH}</div>
      <div class="fx-bubble" role="status"><span aria-hidden="true">🎅</span><span>${esc(joke(c))}</span>
      <button type="button" class="fx-x" aria-label="Hide the joke">×</button></div>`);
    const bubble = stage.querySelector('.fx-bubble');
    bubble.querySelector('.fx-x').addEventListener('click', (e) => { e.stopPropagation(); bubble.remove(); });
    setTimeout(() => bubble.classList.add('fx-fade'), 9000);
    setTimeout(() => { bubble.remove(); const f = stage.querySelector('.fx-fly'); if (f) f.remove(); }, 10000);
  }

  function addMenuItem() {
    const menu = document.getElementById('player-menu'); if (!menu || document.getElementById('festive-photo')) return;
    const b = document.createElement('button');
    b.id = 'festive-photo'; b.className = 'hidden'; b.setAttribute('role', 'menuitem');
    b.title = 'A copy of the photo with Father Christmas and a joke drawn in, to save or share. The real photo isn\'t changed.';
    b.innerHTML = '<span class="i fx-i" aria-hidden="true">🎅</span>Festive photo';
    const ev = document.getElementById('evidence');
    menu.insertBefore(b, ev || null);
    b.addEventListener('click', async () => {
      menu.classList.add('hidden');
      const c = findClip(playing); if (!c) return;
      try {
        const url = await festivePhoto(c);
        const vid = document.getElementById('video'); if (vid) vid.pause();
        const title = document.querySelector('#player-title b');
        viewPhoto(url, (title ? title.textContent + ' · ' : '') + 'Festive photo', `${c.id.replace(/[^\w-]+/g, '-')}-festive.jpg`);
      } catch (e) { toast('Could not make the festive photo: ' + e.message); }
    });
  }

  const img = (src) => new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => bad(new Error('picture not loaded')); i.src = src; });

  function wrapText(g, text, maxW) {
    const words = text.split(' '), lines = []; let line = '';
    for (const w of words) { const t = line ? line + ' ' + w : w; if (g.measureText(t).width > maxW && line) { lines.push(line); line = w; } else line = t; }
    if (line) lines.push(line);
    return lines;
  }

  // The photo, with the sleigh flying across the sky, some snow and the joke along the bottom.
  async function festivePhoto(c) {
    const [photo, sleigh] = await Promise.all([img(`/api/clips/${encodeURIComponent(c.id)}/thumb?w=1920`), img(SLEIGH_URL)]);
    const W = photo.naturalWidth, H = photo.naturalHeight;
    const cv = document.createElement('canvas'); cv.width = W; cv.height = H;
    const g = cv.getContext('2d');
    g.drawImage(photo, 0, 0, W, H);
    // A soft glow behind the sleigh, so it shows up on bright daytime pictures too.
    const sw = W * 0.42, sh = sw * 90 / 300, sx = W * 0.52 - sw / 2 + (hash(c.id) % 100) / 100 * W * 0.3, sy = H * 0.05;
    const glow = g.createRadialGradient(sx + sw / 2, sy + sh / 2, 0, sx + sw / 2, sy + sh / 2, sw * 0.6);
    glow.addColorStop(0, 'rgba(255,255,255,.35)'); glow.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = glow; g.fillRect(sx - sw * 0.2, sy - sh, sw * 1.4, sh * 3);
    // Sparkly trail behind it.
    g.fillStyle = 'rgba(255,236,150,.9)';
    for (let i = 0; i < 18; i++) {
      const k = i / 18, r = (1 - k) * W * 0.004 + 1;
      g.beginPath(); g.arc(sx - k * W * 0.25, sy + sh * 0.75 + Math.sin(i * 1.7) * sh * 0.15 + k * sh * 0.6, r, 0, 7); g.fill();
    }
    g.drawImage(sleigh, sx, sy, sw, sh);
    // Snow.
    g.fillStyle = 'rgba(255,255,255,.85)';
    for (let i = 0; i < 160; i++) {
      const x = (hash('x' + i + c.id) % 10000) / 10000 * W, y = (hash('y' + i + c.id) % 10000) / 10000 * H * 0.8;
      g.beginPath(); g.arc(x, y, W * (0.0012 + (i % 4) * 0.0008), 0, 7); g.fill();
    }
    // The joke on a red banner.
    const fs = Math.round(W * 0.026), pad = fs * 0.8;
    g.font = `700 ${fs}px system-ui, -apple-system, Segoe UI, Roboto, sans-serif`;
    const lines = wrapText(g, '🎅 ' + joke(c), W - pad * 4);
    const bh = lines.length * fs * 1.3 + pad * 1.6, by = H - bh - H * 0.03;
    g.fillStyle = 'rgba(181,18,27,.88)';
    g.beginPath(); (g.roundRect ? g.roundRect(pad, by, W - pad * 2, bh, fs * 0.6) : g.rect(pad, by, W - pad * 2, bh)); g.fill();
    g.fillStyle = '#ffd43b'; g.fillRect(pad * 2, by + bh - pad * 0.45, W - pad * 4, Math.max(2, fs * 0.08));
    g.fillStyle = '#fff'; g.textBaseline = 'top';
    lines.forEach((l, i) => g.fillText(l, pad * 2, by + pad * 0.8 + i * fs * 1.3));
    const blob = await new Promise(ok => cv.toBlob(ok, 'image/jpeg', 0.9));
    if (!blob) throw new Error('picture too big');
    return URL.createObjectURL(blob);
  }

  // ---------- Settings > Updates and look ----------
  window.festiveCard = async function () {
    await load();
    if (state.old) return null;
    const card = document.createElement('div'); card.className = 'card fx-card';
    card.innerHTML = `<h2><span aria-hidden="true">🎅</span> Festive fun</h2>
      <p class="muted small">Father Christmas and his sleigh fly over some recordings, with a cracker joke.
        Only the app draws them: your real recordings, photos and evidence are never changed.
        Open one and pick <b>Festive photo</b> in the ⋯ menu for a copy to share.</p>
      <div class="seg fx-seg" role="radiogroup" aria-label="Festive fun">
        <button data-m="season" role="radio">1 Dec to 6 Jan</button><button data-m="always" role="radio">All year</button><button data-m="off" role="radio">Off</button>
      </div>`;
    const mark = m => card.querySelectorAll('.fx-seg button').forEach(b => {
      b.classList.toggle('active', b.dataset.m === m); b.setAttribute('aria-checked', String(b.dataset.m === m));
    });
    mark(state.settings.mode);
    card.querySelectorAll('.fx-seg button').forEach(b => b.addEventListener('click', async () => {
      try {
        state = await api('/api/festive', {method: 'PUT', body: JSON.stringify({mode: b.dataset.m})});
        mark(state.settings.mode); toast(state.active ? 'Ho ho ho!' : 'Saved');
        if (typeof renderClips === 'function' && document.getElementById('clips')) renderClips();
      } catch (e) { toast('Could not save: ' + e.message); }
    }));
    return card;
  };

  // Watch the list and the player, and decorate them as they're drawn.
  function start() {
    addMenuItem();
    const clips = document.getElementById('clips');
    if (clips) new MutationObserver(() => decorateList()).observe(clips, {childList: true});
    const title = document.getElementById('player-title');
    if (title) new MutationObserver(() => decoratePlayer()).observe(title, {childList: true});
    const player = document.getElementById('player');
    if (player) new MutationObserver(() => { if (player.classList.contains('hidden')) shownFor = null; })
      .observe(player, {attributes: true, attributeFilter: ['class']});
    load().then(() => { decorateList(); });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
