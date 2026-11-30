'use strict';
// Day timelapses: each camera's whole day as a short video, made just after midnight. A strip on
// the Recordings tab (under the night summaries), a player with marks where something was
// recorded, download, and a Settings card.
(function () {
  const el = (html) => { const d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstElementChild; };
  const pad = (n) => String(n).padStart(2, '0');
  const dayOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const dayLabel = (date) => {
    const t = new Date(); if (date === dayOf(t)) return 'Today so far';
    t.setDate(t.getDate() - 1); if (date === dayOf(t)) return 'Yesterday';
    return new Date(date + 'T12:00:00').toLocaleDateString(undefined, {weekday: 'short', day: 'numeric', month: 'short'});
  };
  let data = null;

  const strip = el(`<div class="ns-strip lapse-strip hidden"><div class="ns-head"><b>Day timelapses</b><span class="muted tl-note"></span>
      <button class="link tl-today">Make today's so far</button></div><div class="ns-list"></div></div>`);
  const recTab = document.getElementById('tab-recordings');
  recTab.insertBefore(strip, recTab.querySelector('.toolbar'));

  async function load() {
    try { data = await api('/api/timelapses'); } catch (e) { return; }
    render();
    if (data.busy) setTimeout(load, 4000);
  }

  function render() {
    const list = strip.querySelector('.ns-list');
    const items = (data.items || []).filter(i => i.video);
    const on = data.settings && data.settings.enabled;
    strip.classList.toggle('hidden', !items.length && !data.busy && !on);
    strip.querySelector('.tl-note').textContent = data.busy ? `Making a timelapse… ${Math.round((data.progress || 0) * 100)}%`
      : (!items.length ? 'The first one appears after midnight.' : '');
    strip.querySelector('.tl-today').classList.toggle('hidden', !!data.busy || !on);
    list.innerHTML = '';
    for (const s of items.slice(0, 21)) {
      const b = el(`<button class="ns-card"><div class="ns-thumb"></div><div class="ns-meta"><b></b><span class="muted"></span></div></button>`);
      if (s.picture) b.querySelector('.ns-thumb').style.backgroundImage = `url('/api/timelapses/${s.date}/${s.camera}/picture.jpg?m=${encodeURIComponent(s.made || '')}')`;
      b.querySelector('b').textContent = dayLabel(s.date) + (status.cameras.length > 1 ? ' · ' + (s.camera_name || s.camera) : '');
      b.querySelector('.muted').textContent = `${s.from}–${s.to} · ${Math.round(s.seconds)}s`;
      b.addEventListener('click', () => open(s.date, s.camera));
      list.appendChild(b);
    }
  }

  strip.querySelector('.tl-today').addEventListener('click', async () => {
    try {
      await api('/api/timelapses/make', {method: 'POST', body: '{}'});
      toast('Making today\'s timelapse so far. It appears here in a minute or two.');
      setTimeout(load, 1500);
    } catch (e) { toast(e.message); }
  });

  // ---------- player ----------
  const player = el(`<div class="player hidden ns-player lapse-player" role="dialog" aria-label="Timelapse">
      <video controls playsinline preload="auto" loop></video>
      <div class="ns-chapters"></div>
      <div class="player-bar">
        <div class="title"></div>
        <a class="tl-dl"><button>Download</button></a>
        <button class="primary tl-close">Close</button>
      </div></div>`);
  document.body.appendChild(player);
  const video = player.querySelector('video');

  async function open(date, cam) {
    let s;
    try { s = await api(`/api/timelapses/${date}/${cam}`); } catch (e) { toast(e.message); return; }
    player.querySelector('.title').textContent = `${s.camera_name || s.camera} · ${new Date(date + 'T12:00:00').toLocaleDateString(undefined, {weekday: 'long', day: 'numeric', month: 'short'})} · ${s.text}`;
    player.querySelector('.tl-dl').href = `/api/timelapses/${date}/${cam}/video?download=1`;
    video.src = `/api/timelapses/${date}/${cam}/video?m=${encodeURIComponent(s.made || '')}`;
    video.play().catch(() => {});
    const ch = player.querySelector('.ns-chapters');
    ch.innerHTML = '';
    if ((s.marks || []).length) {
      ch.append(el('<span class="small muted" style="align-self:center">Recorded at:</span>'));
      for (const m of s.marks.slice(0, 60)) {
        const b = el('<button class="chip"></button>');
        b.textContent = m.time;
        b.title = 'Jump to this point in the timelapse';
        b.addEventListener('click', () => { video.currentTime = m.t; video.play().catch(() => {}); });
        ch.appendChild(b);
      }
    }
    ch.classList.toggle('hidden', !ch.children.length);
    player.classList.remove('hidden');
  }

  function close() {
    video.pause(); video.removeAttribute('src'); video.load();
    player.classList.add('hidden');
  }
  player.querySelector('.tl-close').addEventListener('click', close);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !player.classList.contains('hidden')) close(); });
  // The phone's Back button closes the player first.
  const prevBack = window.appBack;
  window.appBack = function () {
    if (!player.classList.contains('hidden')) { close(); return true; }
    return prevBack ? prevBack() : false;
  };

  // ---------- Settings card ----------
  window.timelapseCard = async function () {
    if (!data) await load();
    const s = (data && data.settings) || {};
    const mem = (data && data.memory) || {};
    const card = el(`<div class="card"><h2>Day timelapse</h2>
      <p class="muted" style="margin-top:0">Each camera's whole day squeezed into a short video, made just after
        midnight, with the time on the picture and a red mark while something was being recorded. A picture is
        kept in memory every couple of minutes, so nothing extra is written to the disk during the day.</p>
      <label class="check" style="margin-bottom:12px"><input type="checkbox" class="tl-on"> Make a timelapse of every day</label>
      <div class="field"><label>Length of each video</label>
        <select class="tl-secs"><option value="15">15 seconds</option><option value="30">30 seconds</option>
          <option value="60">1 minute</option><option value="120">2 minutes</option></select>
        <div class="hint tl-every"></div></div>
      <div class="field"><label>Made at</label><input type="time" class="tl-ready"></div>
      <div class="field"><label>Keep timelapses for (days)</label><input type="number" class="tl-keep" min="1" max="365"></div>
      <div class="toolbar"><button class="tl-now">Make today's so far</button></div></div>`);
    const q = (c) => card.querySelector(c);
    q('.tl-on').checked = s.enabled !== false;
    q('.tl-secs').value = String(s.seconds || 30);
    if (!q('.tl-secs').value) q('.tl-secs').add(new Option(`${s.seconds} seconds`, s.seconds, true, true));
    q('.tl-ready').value = s.ready || '00:10';
    q('.tl-keep').value = s.keep_days || 14;
    const every = () => {
      const secs = Math.max(20, Math.min(600, Math.round(86400 / (parseInt(q('.tl-secs').value, 10) * 25))));
      q('.tl-every').textContent = `A picture every ${secs >= 60 ? Math.round(secs / 60 * 10) / 10 + ' minutes' : secs + ' seconds'}.`
        + (mem.pictures ? ` ${mem.pictures} held in memory today (${mem.megabytes} MB).` : '');
    };
    every();
    const save = async () => {
      every();
      try {
        await api('/api/timelapses/settings', {method: 'PUT', body: JSON.stringify({
          enabled: q('.tl-on').checked, seconds: parseInt(q('.tl-secs').value, 10),
          ready: q('.tl-ready').value, keep_days: parseInt(q('.tl-keep').value, 10)})});
        toast('Timelapse settings saved');
        load();
      } catch (e) { toast('Could not save: ' + e.message); }
    };
    for (const c of ['.tl-on', '.tl-secs', '.tl-ready', '.tl-keep']) q(c).addEventListener('change', save);
    q('.tl-now').addEventListener('click', () => strip.querySelector('.tl-today').click());
    return card;
  };

  document.querySelector('nav button[data-tab="recordings"]').addEventListener('click', load);
  const prevEvent = window.onSummaryEvent;
  window.onSummaryEvent = (e) => {
    if (prevEvent) prevEvent(e);
    if (e.type === 'timelapse') load();
  };
  load();
})();
