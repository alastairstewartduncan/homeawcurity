'use strict';
// Ring doorbell: Settings > Ring doorbell (sign in, choices, recent presses) and a picture tile
// on the Live tab. Uses $, $$, api, esc, toast, hhmm, status, refreshStatus from app.js.
(function () {
  let R = null;          // what /api/ring returned
  let card = null;
  let pending = null;    // {email, password, message} while Ring waits for the code
  const fresh = {};      // device id -> picture taken just now

  const MOTION = [['away', 'Only when nobody is home (follows home and away)'],
    ['always', 'Always'], ['never', 'Never (doorbell presses only)']];
  const POLL = [[5, 'Every 5 seconds'], [8, 'Every 8 seconds'], [15, 'Every 15 seconds'], [30, 'Every 30 seconds']];

  function when(t) {
    if (!t) return '';
    const d = new Date(t);
    const today = new Date().toDateString() === d.toDateString();
    return (today ? '' : d.toLocaleDateString([], {day: 'numeric', month: 'short'}) + ' ') + hhmm(d);
  }

  function recentHtml() {
    if (!R.recent.length) return '<p class="muted">Nothing yet. Presses and movement will show here.</p>';
    return '<div class="ring-recent">' + R.recent.slice(0, 8).map(e => `<div class="ring-ev">
      ${e.picture ? `<img class="zoomable" loading="lazy" src="${esc(e.picture)}" alt="${esc(e.title)}">` : '<span class="ring-nopic"></span>'}
      <span><b>${esc(e.title)}</b><br><span class="muted small">${esc(when(e.time))}${e.clip ? ' · recording saved' : ''}</span></span>
      ${e.clip ? `<button class="link ring-play" data-clip="${esc(e.clip)}">Watch</button>` : ''}</div>`).join('') + '</div>';
  }

  function signInHtml() {
    const s = R.settings;
    return `<p>Get your Ring doorbell's presses and movement here too: alerts on your phone with a picture,
        Who's been entries, smart home links (for example the porch light) and, with a Ring Protect plan,
        its recordings in Recordings.</p>
      <p class="warn-box small">Ring doorbells have no local video, so this goes through Ring's own servers
        using the same unofficial connection the Ring app uses. Ring could change it at any time, and
        then only the Ring alerts would stop: your other cameras never depend on it. Your password goes
        straight to Ring and isn't saved. Ring gives this PC a sign-in key instead, which is kept
        encrypted on this PC.</p>
      ${pending ? `<p class="ok-text">${esc(pending.message)}</p>
        <div class="field"><label for="ring-code">Code</label><input id="ring-code" class="ring-code" type="text"
          inputmode="numeric" autocomplete="one-time-code" maxlength="10" placeholder="123456"></div>
        <div class="toolbar"><button class="primary ring-verify">Verify</button>
          <button class="ring-cancel">Start again</button></div>`
      : `<div class="field"><label for="ring-email">Ring email</label><input id="ring-email" class="ring-email"
          type="email" autocomplete="username" value="${esc(s.email || '')}"></div>
        <div class="field"><label for="ring-pw">Ring password</label><input id="ring-pw" class="ring-pw"
          type="password" autocomplete="current-password"></div>
        <div class="toolbar"><button class="primary ring-signin">Sign in to Ring</button></div>`}
      <p class="muted small ring-msg"></p>`;
  }

  function signedInHtml() {
    const s = R.settings, st = R.status || {};
    const cls = st.state === 'ok' ? 'ok-text' : st.state === 'off' || st.state === 'paused' ? 'muted' : 'warn-text';
    const devs = R.devices.length ? R.devices.map(d => `<label class="check ring-dev">
        <input type="checkbox" data-dev="${d.id}" ${d.use ? 'checked' : ''}> ${esc(d.name)}
        <span class="muted small">${d.doorbell ? 'doorbell' : 'camera'}${d.battery != null && d.battery !== '' ? ` · battery ${esc(d.battery)}%` : ''}${d.shared ? ' · shared with you' : ''}</span></label>`).join('')
      : '<p class="muted">No Ring doorbells found on this account yet.</p>';
    return `<p class="${cls}">${esc(st.message || '')}</p>
      <label class="check"><input type="checkbox" class="ring-on" ${s.enabled ? 'checked' : ''}> Use the Ring doorbell</label>
      <h3>Doorbells</h3><div class="ring-devs">${devs}</div>
      <h3>Alerts</h3>
      <label class="check"><input type="checkbox" class="ring-ding" ${s.ding_alerts ? 'checked' : ''}> Alert my phone when the doorbell is pressed</label>
      <div class="field ring-wide"><label for="ring-motion">Alert for movement at the door</label>
        <select id="ring-motion" class="ring-motion">${MOTION.map(([v, t]) =>
          `<option value="${v}" ${s.motion_alerts === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>
      <label class="check"><input type="checkbox" class="ring-record" ${s.record ? 'checked' : ''}> Save Ring's recordings in Recordings
        <span class="muted small">(needs a Ring Protect plan)</span></label><br>
      <label class="check"><input type="checkbox" class="ring-log" ${s.log_people ? 'checked' : ''}> Add visitors to Who's been
        <span class="muted small">(when Who's been is on)</span></label>
      <div class="field" style="margin-top:12px"><label for="ring-poll">Check Ring for presses</label>
        <select id="ring-poll" class="ring-poll">${POLL.map(([v, t]) =>
          `<option value="${v}" ${Number(s.poll_seconds) === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>
        <span class="hint">Ring doesn't tell this PC straight away, so it checks. More often means quicker alerts.</span></div>
      <h3>Recently</h3>${recentHtml()}
      <div class="toolbar" style="margin-top:12px"><span class="autosave-note muted small">Changes save by themselves.</span>
        <span style="flex:1"></span><button class="danger ring-signout">Sign out of Ring</button></div>`;
  }

  function draw() {
    card.innerHTML = `<h2>Ring doorbell</h2>` + (R.signed_in ? signedInHtml() : signInHtml());
    if (window.tuckHelp) window.tuckHelp(card.parentElement || card);
    bind();
  }

  function msg(text, bad) {
    const m = $('.ring-msg', card); if (!m) { toast(text); return; }
    m.textContent = text; m.className = 'small ring-msg ' + (bad ? 'warn-text' : 'muted');
  }

  async function signIn(code) {
    const email = pending ? pending.email : ($('.ring-email', card).value || '').trim();
    const password = pending ? pending.password : $('.ring-pw', card).value;
    if (!email || !password) { msg('Enter the email and password you use for the Ring app.', true); return; }
    const btn = $('.ring-signin, .ring-verify', card); if (btn) btn.disabled = true;
    msg('Talking to Ring…');
    let r;
    try {
      r = await api('/api/ring/signin', {method: 'POST', body: JSON.stringify({email, password, code: code || ''})});
    } catch (e) { r = {ok: false, message: e.message}; }
    if (r.ok) {
      pending = null; R = r; draw(); toast('Signed in to Ring');
      if (window.refreshStatus) refreshStatus();
      return;
    }
    if (r.need_code) {
      pending = {email, password, message: r.message}; draw();
      const c = $('.ring-code', card); if (c) c.focus();
      return;
    }
    if (btn) btn.disabled = false;
    msg(r.message || "Couldn't sign in", true);
  }

  async function save() {
    const devices = {};
    $$('[data-dev]', card).forEach(i => { devices[i.dataset.dev] = {use: i.checked}; });
    const body = {enabled: $('.ring-on', card).checked, ding_alerts: $('.ring-ding', card).checked,
      motion_alerts: $('.ring-motion', card).value, record: $('.ring-record', card).checked,
      log_people: $('.ring-log', card).checked, poll_seconds: Number($('.ring-poll', card).value), devices};
    try { R = await api('/api/ring', {method: 'PUT', body: JSON.stringify(body)}); toast('Ring settings saved'); }
    catch (e) { toast("Couldn't save: " + e.message); }
    if (window.refreshStatus) refreshStatus();
  }

  function bind() {
    const on = (sel, ev, fn) => { const el = $(sel, card); if (el) el.addEventListener(ev, fn); };
    on('.ring-signin', 'click', () => signIn());
    on('.ring-pw', 'keydown', (e) => { if (e.key === 'Enter') signIn(); });
    on('.ring-verify', 'click', () => {
      const c = ($('.ring-code', card).value || '').replace(/\s/g, '');
      if (!c) { msg('Enter the code Ring sent you.', true); return; }
      signIn(c);
    });
    on('.ring-code', 'keydown', (e) => { if (e.key === 'Enter') $('.ring-verify', card).click(); });
    on('.ring-cancel', 'click', () => { pending = null; draw(); });
    on('.ring-signout', 'click', async () => {
      if (!confirm('Sign out of Ring? Ring alerts stop until you sign in again. Recordings already saved are kept.')) return;
      R = await api('/api/ring/signout', {method: 'POST'}); draw();
      if (window.refreshStatus) refreshStatus();
    });
    if (R.signed_in) {
      let t = null;
      card.addEventListener('change', (e) => {
        if (!e.target.matches('input, select')) return;
        clearTimeout(t); t = setTimeout(save, 500);
      });
    }
    $$('.ring-play', card).forEach(b => b.addEventListener('click', () => {
      if (window.goToClipFromLive) window.goToClipFromLive(b.dataset.clip);
      else location.hash = 'clip=' + b.dataset.clip;
    }));
  }

  window.ringCard = async function () {
    card = document.createElement('div'); card.className = 'card ring-card';
    try { R = await api('/api/ring'); } catch (e) {
      card.innerHTML = `<h2>Ring doorbell</h2><p class="muted">Not available: ${esc(e.message)}</p>`;
      return card;
    }
    draw();
    return card;
  };

  // ---------- Live tab: a picture from each doorbell ----------
  let tiles = null;
  async function drawTiles(wrap) {
    let r;
    try { r = await api('/api/ring'); } catch (e) { return; }
    R = R && card && card.isConnected ? R : r;
    const use = r.signed_in && r.settings.enabled ? r.devices.filter(x => x.use) : [];
    $$('.ring-tile', wrap).forEach(t => { if (!use.some(d => String(d.id) === t.dataset.ring)) t.remove(); });
    for (const d of use) {
      const last = r.recent.find(e => e.camera === d.camera);
      const pic = fresh[d.id] || (last && last.picture);
      let el = $$('.ring-tile', wrap).find(t => t.dataset.ring === String(d.id));
      const made = !el;
      if (made) {
        el = document.createElement('div'); el.className = 'cam ring-tile'; el.dataset.ring = d.id; el.dataset.key = d.camera;
        el.innerHTML = `<div class="cam-head"><span class="name"></span><span class="pill">Ring</span></div>
          <div class="video-wrap ring-pic"></div>
          <button class="cam-drop" type="button" aria-expanded="false"><span>Controls and settings</span><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
          <div class="cam-panel hidden"><div class="cam-tools"><button class="ring-new">New picture</button>
            <span class="muted small ring-last"></span>
            <span class="muted small" style="flex-basis:100%">Ring's live video only plays in the Ring app; this shows its pictures.</span></div></div>`;
        $('.ring-new', el).addEventListener('click', async (ev) => {
          const b = ev.currentTarget; b.disabled = true; b.textContent = 'Asking the doorbell…';
          try {
            const res = await api(`/api/ring/devices/${d.id}/picture`, {method: 'POST'});
            if (res.ok) { fresh[d.id] = res.picture; await drawTiles(wrap); } else toast(res.message);
          } catch (e) { toast(e.message); }
          b.disabled = false; b.textContent = 'New picture';
        });
        wrap.appendChild(el);
        if (window.setupCamPanel) window.setupCamPanel(el, d.camera, true);
      }
      $('.name', el).textContent = d.name;
      $('.ring-last', el).textContent = last ? `${last.title} · ${when(last.time)}` : 'No presses yet';
      const box = $('.ring-pic', el);
      if (made || box.dataset.pic !== (pic || '')) {
        box.dataset.pic = pic || '';
        box.innerHTML = pic ? `<img alt="Latest picture from ${esc(d.name)}" src="${esc(pic)}" data-src="${esc(pic)}">`
          : '<div class="msg">No picture yet</div>';
      }
    }
    if (window.orderLive) window.orderLive();
    // With a doorbell to show, the "no camera yet" note isn't needed on the Live tab.
    const empty = $(':scope > .empty', wrap);
    if (empty) empty.classList.toggle('hidden', !!$('.ring-tile', wrap));
  }
  window.ringLiveTiles = function (wrap) { tiles = wrap; drawTiles(wrap); };

  // A press or movement: show it straight away in the viewer.
  window.onRingEvent = function (e) {
    if (e.type === 'doorbell' || e.type === 'doorbell_motion') {
      if (e.type === 'doorbell') toast(e.title);
      if (tiles) drawTiles(tiles);
      if (card && card.isConnected && R && R.signed_in) {
        api('/api/ring').then(r => { R = r; if (!card.contains(document.activeElement)) draw(); }).catch(() => {});
      }
    }
  };
})();
