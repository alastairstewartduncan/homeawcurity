'use strict';
// A Tapo camera's own features (tapo.py): the light, siren and privacy buttons under its live
// picture, and its card in Settings > Cameras. Uses $, $$, api, esc, toast from app.js.
(function () {
  const ICON = {
    light: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.8 10.6c.9.8 1.3 1.5 1.3 2.4h5c0-.9.4-1.6 1.3-2.4A6 6 0 0 0 12 3z"/>',
    siren: '<path d="M6 18v-5a6 6 0 0 1 12 0v5M4 18h16v3H4zM12 2v2M4 5l1.5 1.5M20 5l-1.5 1.5"/>',
    privacy: '<path d="M3 3l18 18M10 6.2A9.6 9.6 0 0 1 12 6c5 0 8.5 4 9.5 6-.4.9-1.4 2.3-2.9 3.6M6.3 7.7C4.200 9 3 10.9 2.5 12c1 2 4.5 6 9.5 6 1.5 0 2.9-.4 4.1-.9"/>',
  };
  const svg = (k) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;
  const act = (camId, body) => api(`/api/cameras/${camId}/tapo`, {method: 'POST', body: JSON.stringify(body)});
  const left = (s) => s >= 90 ? `${Math.round(s / 60)} min left` : `${s} s left`;

  const PRIVACY_ASK = 'Turn privacy mode on? The camera stops showing a picture, so nothing is recorded and there are no alerts from it until you turn it off.';
  const SIREN_ASK = 'Sound the siren now? It is loud, and stops by itself after 30 seconds.';

  // ---------- under the live picture ----------
  window.tapoRow = function (el, c) {
    const row = $('.tapo-row', el), t = c.tapo;
    row.classList.toggle('hidden', !t || !t.ready);
    if (!t || !t.ready || row.dataset.busy) return;
    const key = JSON.stringify(t);
    if (row.dataset.key === key) return;
    row.dataset.key = key;
    const btn = (k, on, name, sub, off) => `<button class="tp-btn tp-${k}${on ? ' on' : ''}" data-k="${k}" aria-pressed="${on}"
      ${off ? 'disabled' : ''}>${svg(k)}<span><b>${name}</b><small>${sub}</small></span></button>`;
    const focus = document.activeElement && row.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    row.innerHTML = (t.light == null ? '' : btn('light', t.light, 'Spotlight', t.light ? (t.light_left ? left(t.light_left) : 'On') : 'Off', t.privacy))
      + btn('siren', t.siren, 'Siren', t.siren ? 'Tap to stop' : 'Off', t.privacy && !t.siren)
      + (t.privacy == null ? '' : btn('privacy', t.privacy, 'Privacy', t.privacy ? 'On: not recording' : 'Off'));
    if (focus) { const b = $(`[data-k="${focus}"]`, row); if (b) b.focus(); }
    $$('.tp-btn', row).forEach(b => b.addEventListener('click', async () => {
      const k = b.dataset.k, on = b.getAttribute('aria-pressed') !== 'true';
      if (on && k === 'siren' && !confirm(SIREN_ASK)) return;
      if (on && k === 'privacy' && !confirm(PRIVACY_ASK)) return;
      row.dataset.busy = '1';
      $$('.tp-btn', row).forEach(x => { x.disabled = true; });
      $('small', b).textContent = on ? 'Turning on…' : 'Turning off…';
      try {
        const s = await act(c.id, {do: k, on});
        const v = s.values;
        c.tapo = {ready: s.ready, light: v.light ? v.light.on : null, light_left: s.light_left, siren: s.siren,
          privacy: v.privacy == null ? null : v.privacy};
      } catch (e) { toast(e.message); }
      delete row.dataset.busy; row.dataset.key = '';
      window.tapoRow(el, c);
    }));
  };

  // ---------- Settings > Cameras ----------
  window.tapoCard = async function (c) {
    if (!c.tapo) return null;
    let s;
    try { s = await api(`/api/cameras/${c.id}/tapo`); } catch (e) { return null; }
    const card = document.createElement('div'); card.className = 'card tapo-card';
    const opts = (list, now) => (list.some(x => String(x.value) === String(now)) ? '' : `<option value="" selected>Something else</option>`)
      + list.map(x => `<option value="${esc(String(x.value))}" ${String(x.value) === String(now) ? 'selected' : ''}>${esc(x.label)}</option>`).join('');

    function signIn(open) {
      return `<details class="tp-login" ${open ? 'open' : ''}><summary>${s.has_password ? 'Change the TP-Link password' : 'Add your TP-Link password'}</summary>
        <p class="hint">This is the password you sign in to the Tapo app with, not the camera account you made for the video.
          ${s.ready && !s.has_password ? 'It lets you talk through the camera.' : 'Newer Tapo cameras need it for the spotlight and siren, and talking always does.'}
          It's kept on this PC and only used to sign in to the camera over your home network.</p>
        <ol class="hint"><li>In the Tapo app, tap <b>Me › Third-Party Services › Third-Party Compatibility</b> and turn it on.</li>
          <li>Close the Tapo app fully and wait about 30 seconds.</li><li>Type the password here and press Connect.</li></ol>
        <div class="field"><label for="tp-pw-${esc(c.id)}">TP-Link password</label><input type="password" class="tp-pw" id="tp-pw-${esc(c.id)}"
          autocomplete="off" placeholder="${s.has_password ? 'Saved (type to replace)' : ''}"></div>
        <div class="toolbar"><button class="primary tp-connect">Connect</button>
          ${s.has_password ? '<button class="tp-forget">Forget the password</button>' : ''}</div></details>`;
    }

    function draw() {
      const v = s.values, id = esc(c.id);
      let html = `<h2>Tapo features: ${esc(c.name)}</h2>`;
      if (!s.ready) {
        html += `<p class="muted" style="margin-top:0">Connect to use this camera's spotlight, siren, privacy mode and more from here.</p>
          ${s.error ? `<p class="warn-text">${esc(s.error.text)}</p>` : s.blocked ? '<p class="warn-text">The camera didn\'t accept the login last time.</p>'
            : '<p class="muted">Connecting to the camera… This can take a minute after starting up.</p>'}
          ${signIn(s.blocked || (s.error && s.error.kind === 'login'))}
          ${s.blocked || (s.error && s.error.kind === 'login') ? '' : '<div class="toolbar"><button class="tp-again">Try again</button></div>'}`;
      } else {
        const i = s.info || {};
        html += `<p style="margin-top:0"><span class="pill ok">Connected</span> ${esc([i.model, i.firmware && `firmware ${i.firmware}`].filter(Boolean).join(', '))}</p>`;
        if (v.privacy) html += '<p class="warn-text">Privacy mode is on: this camera isn\'t recording. Turn it off under the live picture.</p>';
        if (v.light) {
          if (v.light.brightness) html += `<div class="field"><label for="tp-br-${id}">Spotlight brightness</label>
            <select id="tp-br-${id}" data-do="brightness">${opts([1, 2, 3, 4, 5].map(n => ({value: n, label: n === 1 ? '1 (dimmest)' : n === 5 ? '5 (brightest)' : n})), v.light.brightness)}</select></div>`;
          if (v.light.minutes) html += `<div class="field"><label for="tp-mn-${id}">Spotlight goes off after</label>
            <select id="tp-mn-${id}" data-do="light_minutes">${opts(s.light_minutes.map(n => ({value: n, label: `${n} minutes`})), v.light.minutes)}</select></div>`;
        }
        if (v.night) html += `<div class="field"><label for="tp-nv-${id}">Night vision</label>
          <select id="tp-nv-${id}" data-do="night">${opts(v.night.kind === 'style' ? s.night_styles : s.night_switch, v.night.mode)}</select></div>`;
        if (v.volume != null) html += `<div class="field"><label for="tp-vo-${id}">Speaker volume</label>
          <input type="range" min="0" max="100" step="5" id="tp-vo-${id}" data-do="volume" value="${v.volume}"></div>`;
        if (v.led != null) html += `<div class="field"><label for="tp-led-${id}">Status light on the camera</label>
          <input type="checkbox" id="tp-led-${id}" class="tp-led" ${v.led ? 'checked' : ''}></div>`;
        if (v.alarm) html += `<h3>The camera's own alarm</h3>
          <p class="hint">When this is on, the camera itself sounds off every time it sees movement, family included. For strangers only,
            leave it off and add a rule in Settings › Smart home with "Tapo camera light and siren".</p>
          <div class="checks"><label><input type="checkbox" class="tp-al" data-a="on" ${v.alarm.on ? 'checked' : ''}> Alarm on movement</label>
            <label><input type="checkbox" class="tp-al" data-a="sound" ${v.alarm.sound ? 'checked' : ''}> Siren</label>
            <label><input type="checkbox" class="tp-al" data-a="light" ${v.alarm.light ? 'checked' : ''}> Flashing light</label></div>
          ${v.alarm.volume ? `<div class="field"><label for="tp-av-${id}">Alarm loudness</label><select id="tp-av-${id}" class="tp-av">${
            opts([{value: 'low', label: 'Low'}, {value: 'normal', label: 'Normal'}, {value: 'high', label: 'High'}], v.alarm.volume)}</select></div>` : ''}`;
        if (v.card) html += `<p class="hint">Memory card: ${esc(v.card.status)}${v.card.free && v.card.total ? `, ${esc(v.card.free)} free of ${esc(v.card.total)}` : ''}.</p>`;
        html += `<p class="hint">${s.can_talk ? '✓ Hold to talk works on this camera.' : 'To talk through this camera, add your TP-Link password below.'}</p>
          ${signIn(false)}<div class="toolbar"><button class="tp-reboot">Restart the camera</button></div>`;
      }
      card.innerHTML = html;
      bind();
    }

    async function go(fn, done) {
      $$('button, input, select', card).forEach(x => { x.disabled = true; });
      try { s = await fn(); if (done) toast(done); }
      catch (e) {
        toast(e.message);
        try { s = await api(`/api/cameras/${c.id}/tapo`); } catch (e2) { /* keep what we had */ }
      }
      draw();
    }
    const put = (body, done) => go(() => api(`/api/cameras/${c.id}/tapo`, {method: 'PUT', body: JSON.stringify(body)}), done);

    function bind() {
      const on = (sel, ev, fn) => { const x = $(sel, card); if (x) x.addEventListener(ev, fn); };
      on('.tp-connect', 'click', () => {
        const pw = $('.tp-pw', card).value;
        if (!pw && !s.has_password) { toast('Type your TP-Link password first'); return; }
        put(pw ? {password: pw, enabled: true} : {enabled: true}, 'Connected to the camera');
      });
      on('.tp-pw', 'keydown', e => { if (e.key === 'Enter') $('.tp-connect', card).click(); });
      on('.tp-again', 'click', () => put({enabled: true}, 'Connected to the camera'));
      on('.tp-forget', 'click', () => put({clear_password: true}, 'Password forgotten'));
      on('.tp-led', 'change', e => go(() => act(c.id, {do: 'led', on: e.target.checked}), 'Saved'));
      on('.tp-av', 'change', e => go(() => act(c.id, {do: 'alarm', volume: e.target.value}), 'Saved'));
      on('.tp-reboot', 'click', () => {
        if (confirm('Restart the camera? It stops recording for a minute or two.')) go(() => act(c.id, {do: 'reboot'}), 'The camera is restarting');
      });
      $$('.tp-al', card).forEach(x => x.addEventListener('change', () => go(() => act(c.id, {do: 'alarm', [x.dataset.a]: x.checked}), 'Saved')));
      $$('[data-do]', card).forEach(x => x.addEventListener('change', () => {
        if (x.value !== '') go(() => act(c.id, {do: x.dataset.do, value: x.dataset.do === 'night' ? x.value : Number(x.value)}), 'Saved');
      }));
    }
    draw();
    return card;
  };
})();
