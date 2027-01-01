'use strict';
// Settings > Smart home: lights, sirens and Alexa routines that switch on when the camera sees
// something. Uses $, $$, api, esc, toast, status from app.js and scheduleRow/readSchedule from alerts.js.
(function () {
  const ACTION_NAMES = {on: 'Turn on', off: 'Turn off', flash: 'Flash', run: 'Start it', send: 'Send a message'};
  const newId = (p) => p + Math.random().toString(16).slice(2, 10);

  const HELP = {
    home_assistant: `In Home Assistant, click your name (bottom left), open <b>Security</b>, and under
      <b>Long-lived access tokens</b> press <b>Create token</b>. Copy it in here. The address is usually
      <b>http://homeassistant.local:8123</b>. Alexa and Google devices linked to Home Assistant work too.`,
    hue: `Enter the Hue Bridge's address (press <b>Find</b> to look for it), then press the round button on top
      of the bridge and press <b>Pair</b> within 30 seconds.`,
    alexa: `Alexa can't be switched on directly, so use a free helper such as <b>Voice Monkey</b>
      (voicemonkey.io). In its <b>API Playground</b>, pick <b>Announce</b> (an Echo speaks your words) or
      <b>Routine Trigger</b> (starts an Alexa routine, for example "turn on the porch light"), set
      <b>Integration</b> to <b>GET URL</b>, press <b>Copy</b> and paste it in here. A copied curl command
      works too. Add one of these for each announcement or routine.`,
    webhook: `Calls a web address, for other systems such as IFTTT, Node-RED or a smart plug with a web link.
      You can put {camera}, {event} and {time} in the address or message.`,
    mqtt: `Sends a message to an MQTT broker (for example Mosquitto, used by Home Assistant, Node-RED or
      Zigbee2MQTT). "Send a message" sends the details as JSON; "Turn on" and "Turn off" send ON or OFF.`,
    tapo: `Switches a Tapo camera's own <b>spotlight</b> or <b>siren</b>. Connect the camera's Tapo features first, in
      <b>Settings › Cameras</b>. The siren stops by itself after 30 seconds.`,
    sonoff: `Controls a Sonoff switch directly over your home network, without the eWeLink cloud. Press
      <b>Find</b> to look for it. Normal eWeLink switches need <b>LAN control</b> turned on in the eWeLink app and
      the switch's <b>device key</b>. Switches in DIY mode or flashed with Tasmota need no key.`,
  };
  const FIELD_INFO = {
    home_assistant: [['url', 'Address', 'http://homeassistant.local:8123'], ['token', 'Access token', '', 'secret']],
    hue: [['host', 'Bridge address', '192.168.0.10']],
    alexa: [['url', 'Trigger link', 'https://api-v3.voicemonkey.io/announce?token=…', 'secret']],
    webhook: [['url', 'Web address', 'https://…'], ['method', 'Send as', '', 'method'],
      ['body', 'Message (optional)', 'Leave empty to send the details as JSON']],
    mqtt: [['host', 'Broker address', '192.168.0.20'], ['port', 'Port', '1883'], ['username', 'User name', ''],
      ['password', 'Password', '', 'secret'], ['topic', 'Topic', 'homecamera/alert']],
    tapo: [['camera', 'Camera', '', 'tapo-camera']],
    sonoff: [['mode', 'Firmware', '', 'mode'], ['host', 'Address', '192.168.0.50'],
      ['deviceid', 'Device ID', '1000abcdef', 'not-tasmota'], ['device_key', 'Device key', '', 'secret-lan'],
      ['username', 'Tasmota user name (if set)', '', 'tasmota'], ['device_key', 'Tasmota password (if set)', '', 'secret-tasmota']],
  };
  const SONOFF_MODES = {lan: 'eWeLink with LAN control', diy: 'DIY mode', tasmota: 'Tasmota'};
  const sonoffState = {};  // device id -> {on, temperature, humidity} or {error}

  let M = null;           // {devices, rules, kinds, events, activity}
  const targets = {};     // device id -> [{id, name}] or {error}
  let card = null;
  let editing = null;     // device id open for editing

  const devById = (id) => M.devices.find(d => d.id === id);
  const kindActions = (dev) => (dev && M.kinds[dev.kind] ? M.kinds[dev.kind].actions : []);
  const needsTarget = (dev) => dev && ['home_assistant', 'hue', 'tapo'].includes(dev.kind);
  const tapoCams = () => (status.cameras || []).filter(c => c.tapo);
  const canTurnOff = (dev) => kindActions(dev).includes('off');

  async function loadTargets(dev, force) {
    if (!needsTarget(dev) || (targets[dev.id] && !force)) return;
    targets[dev.id] = {loading: true};
    try {
      const r = await api('/api/homelinks/targets', {method: 'POST', body: JSON.stringify({device: dev})});
      targets[dev.id] = r.ok ? r.targets : {error: r.message};
    } catch (e) { targets[dev.id] = {error: e.message}; }
  }

  // ---------- devices ----------
  function deviceRow(d) {
    const open = editing === d.id;
    const t = targets[d.id];
    const state = d.kind === 'tapo' ? '' : d.kind === 'sonoff' ? sonoffBadge(d) : !needsTarget(d) ? '' : (t && t.error ? `<span class="warn-text" title="${esc(t.error)}">⚠ Can't connect (press Edit)</span>`
      : Array.isArray(t) ? `<span class="ok-text">✓ Connected, ${t.length} found</span>` : '');
    let html = `<div class="hl-dev" data-id="${esc(d.id)}"><div class="hl-dev-head">
      <b>${esc(d.name)}</b> <span class="muted">${esc(M.kinds[d.kind].name)}</span> ${state}
      <span style="flex:1"></span>
      <button class="hl-edit">${open ? 'Done' : 'Edit'}</button><button class="danger hl-rm" title="Remove">✕</button></div>`;
    if (open) {
      if (t && t.error) html += `<p class="warn-text">${esc(t.error)}</p>`;
      html += `<p class="hint">${HELP[d.kind]}</p>
        <div class="field"><label>Name</label><input type="text" data-f="name" value="${esc(d.name)}"></div>`;
      const mode = d.mode || 'lan';
      for (const [f, label, ph, type] of FIELD_INFO[d.kind]) {
        if ((type === 'not-tasmota' && mode === 'tasmota') || (type === 'tasmota' && mode !== 'tasmota')
          || (type === 'secret-lan' && mode !== 'lan') || (type === 'secret-tasmota' && mode !== 'tasmota')) continue;
        if (type === 'tapo-camera') {
          html += `<div class="field"><label>${label}</label><select data-f="camera">${tapoCams().map(c =>
            `<option value="${esc(c.id)}" ${c.id === d.camera ? 'selected' : ''}>${esc(c.name)}</option>`).join('')
            || '<option value="">No Tapo camera set up yet</option>'}</select></div>`;
        } else if (type === 'mode') {
          html += `<div class="field"><label>${label}</label><select data-f="mode">${Object.entries(SONOFF_MODES).map(([k, v]) =>
            `<option value="${k}" ${k === mode ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></div>`;
        } else if (type === 'method') {
          html += `<div class="field"><label>${label}</label><select data-f="method">
            <option value="POST" ${d.method !== 'GET' ? 'selected' : ''}>POST (with message)</option>
            <option value="GET" ${d.method === 'GET' ? 'selected' : ''}>GET (just open the link)</option></select></div>`;
        } else if (type && type.startsWith('secret')) {
          const has = d['has_' + f];
          html += `<div class="field"><label>${label}</label><input type="password" data-f="${f}" autocomplete="off"
            placeholder="${has ? 'Saved (type to replace)' : esc(ph)}" value="${esc(d[f] || '')}"></div>`;
          if (has && d[f + '_hint'] && !d[f]) html += `<p class="muted small hl-saved">Saved link: ${esc(d[f + '_hint'])}…</p>`;
        } else {
          html += `<div class="field"><label>${label}</label><input type="text" data-f="${f}"
            placeholder="${esc(ph)}" value="${esc(d[f] == null ? '' : d[f])}"></div>`;
        }
      }
      if (d.kind === 'sonoff') {
        html += `<div class="toolbar"><button class="hl-sfind">Find</button><button class="hl-scheck">Check connection</button></div>`;
        if (mode === 'lan') html += ewelinkBox(d);
      }
      if (d.kind === 'hue') {
        html += `<div class="toolbar"><button class="hl-find">Find</button><button class="hl-pair">Pair</button>
          <span class="muted">${d.has_username || d.username ? '✓ Paired' : 'Not paired yet'}</span></div>`;
      }
      if (d.kind !== 'sonoff') html += `<div class="toolbar">${needsTarget(d) && d.kind !== 'tapo' ? '<button class="hl-check">Check connection</button>'
        : `<button class="hl-try">${d.kind === 'tapo' ? 'Try the spotlight' : 'Try it now'}</button>`}<span class="hl-try-result" role="status"></span></div>`;
    }
    return html + '</div>';
  }

  function sonoffBadge(d) {
    const s = sonoffState[d.id];
    let txt = '';
    if (s && s.error) txt = `<span class="warn-text" title="${esc(s.error)}">⚠ Can't reach it</span>`;
    else if (s && !s.loading) {
      const bits = [s.on === true ? '<b class="ok-text">On</b>' : s.on === false ? 'Off'
        : s.unknown ? '<span class="ok-text" title="It will show on or off after it is next switched">✓ Connected</span>' : ''];
      if (s.temperature != null) bits.push(`${Number(s.temperature).toFixed(1)}°C`);
      if (s.humidity != null) bits.push(`${Math.round(s.humidity)}% humidity`);
      txt = `<span>${bits.filter(Boolean).join(' · ')}</span>`;
    }
    return `${txt} <button class="hl-son" title="Turn on">On</button><button class="hl-soff" title="Turn off">Off</button>`;
  }

  async function loadSonoff(d) {
    if (d.kind !== 'sonoff' || !d.host) return;
    sonoffState[d.id] = {loading: true};
    try {
      const r = await api('/api/homelinks/sonoff/state', {method: 'POST', body: JSON.stringify({device: d})});
      sonoffState[d.id] = r.ok ? r.state : {error: r.message};
    } catch (e) { sonoffState[d.id] = {error: e.message}; }
  }

  const EW = {app_id: '', app_secret: ''};   // kept only while this page is open
  const ewReturn = () => location.origin + '/ewelink/callback';

  function ewelinkBox(d) {
    const has = d.device_key || d.has_device_key;
    return `<details class="hl-ew" ${has ? '' : 'open'}><summary>${has ? '✓ Device key saved. Get it again from eWeLink'
        : 'Get the device key from eWeLink (once)'}</summary>
      <p class="hint">The key is only kept in your eWeLink account, so this signs in to eWeLink once, copies the
        key, and forgets the sign-in. After that the switch is controlled only over your home network.</p>
      <ol class="hint">
        <li>Sign up free at <b>dev.ewelink.cc</b> with your eWeLink account and create an app
          (approval can take a day or two).</li>
        <li>In the app's settings, set the <b>Redirect URL</b> to exactly:<br><code>${esc(ewReturn())}</code></li>
        <li>Copy its <b>App ID</b> and <b>App Secret</b> in here, press <b>Sign in to eWeLink</b> and sign in on
          eWeLink's own page. Your password is typed there, never here.</li>
      </ol>
      <div class="field"><label>App ID</label><input type="text" class="ew-id" value="${esc(EW.app_id)}" autocomplete="off"></div>
      <div class="field"><label>App Secret (not saved)</label><input type="password" class="ew-secret"
        value="${esc(EW.app_secret)}" autocomplete="off"></div>
      <div class="toolbar"><button class="ew-go">Sign in to eWeLink</button></div></details>`;
  }

  async function ewelinkSignIn(d, btn) {
    const win = window.open('', '_blank');
    btn.disabled = true; btn.textContent = 'Waiting for eWeLink…';
    try {
      const r = await api('/api/homelinks/ewelink/start', {method: 'POST',
        body: JSON.stringify({app_id: EW.app_id, app_secret: EW.app_secret, redirect: ewReturn()})});
      if (!r.ok) { if (win) win.close(); toast(r.message); return; }
      if (win) win.location = r.url; else location.assign(r.url);
      for (let i = 0; i < 450; i++) {
        await new Promise(res => setTimeout(res, 2000));
        const x = await api('/api/homelinks/ewelink/result?state=' + encodeURIComponent(r.state));
        if (!x.done) continue;
        if (!x.ok) { toast(x.message); return; }
        const list = x.switches || [];
        const pick = list.find(k => k.deviceid === d.deviceid) || (list.length === 1 ? list[0] : null);
        if (!pick) {
          toast(list.length ? `eWeLink has ${list.length} switches but none with device ID ${d.deviceid || '(blank)'}. Press Find first.`
            : 'eWeLink didn\'t list any switches with a device key.');
          return;
        }
        d.device_key = pick.devicekey;
        if (!d.deviceid) d.deviceid = pick.deviceid;
        EW.app_secret = '';
        toast(`Got the key for ${pick.name || pick.deviceid}. Saving…`);
        await save(true); await loadSonoff(d); draw();
        return;
      }
      toast('The eWeLink sign-in took too long. Try again.');
    } catch (e) { toast(e.message); } finally { btn.disabled = false; btn.textContent = 'Sign in to eWeLink'; }
  }

  function bindSonoff(row, d) {
    const ewId = $('.ew-id', row), ewSecret = $('.ew-secret', row), ewGo = $('.ew-go', row);
    if (ewId) ewId.addEventListener('input', () => { EW.app_id = ewId.value.trim(); });
    if (ewSecret) ewSecret.addEventListener('input', () => { EW.app_secret = ewSecret.value.trim(); });
    if (ewGo) ewGo.addEventListener('click', () => ewelinkSignIn(d, ewGo));
    for (const [cls, what] of [['.hl-son', 'on'], ['.hl-soff', 'off']]) {
      const b = $(cls, row);
      if (b) b.addEventListener('click', async () => {
        b.disabled = true;
        try {
          const r = await api('/api/homelinks/try', {method: 'POST', body: JSON.stringify({device: d, do: what})});
          if (!r.ok) toast(r.message);
          await new Promise(res => setTimeout(res, 600));
          await loadSonoff(d); draw();
        } catch (e) { toast(e.message); }
        b.disabled = false;
      });
    }
    const find = $('.hl-sfind', row);
    if (find) find.addEventListener('click', async () => {
      find.disabled = true; find.textContent = 'Looking…';
      try {
        const r = await api('/api/homelinks/sonoff/find?near=' + encodeURIComponent(d.host || ''));
        const list = r.switches || [];
        const pick = list.find(x => x.deviceid === d.deviceid) || list.find(x => x.host === d.host) || list[0];
        if (pick) {
          Object.assign(d, {host: pick.host, port: pick.port, mode: pick.mode});
          if (pick.deviceid) d.deviceid = pick.deviceid;
          toast(`Found ${list.length > 1 ? list.length + ' switches; using the one ' : 'a switch '}at ${pick.host}`);
          await loadSonoff(d); draw();
        } else toast(r.message || 'No Sonoff found. Check LAN control is on in the eWeLink app, or type its address.');
      } catch (e) { toast(e.message); }
      find.disabled = false; find.textContent = 'Find';
    });
    const check = $('.hl-scheck', row);
    if (check) check.addEventListener('click', async () => {
      check.disabled = true; await loadSonoff(d); draw();
      const s = sonoffState[d.id];
      toast(!s ? 'Add its address first' : s.error ? s.error : (s.on == null ? 'Connected. Press On or Off to check it switches.' : `Connected. It's ${s.on ? 'on' : 'off'}.`));
    });
  }

  function bindDevice(row) {
    const d = devById(row.dataset.id);
    if (d.kind === 'sonoff') bindSonoff(row, d);
    $('.hl-edit', row).addEventListener('click', () => {
      editing = editing === d.id ? null : d.id;
      if (editing === null) loadTargets(d, true).then(draw); else draw();
    });
    $('.hl-rm', row).addEventListener('click', () => {
      if (!confirm(`Remove ${d.name}? Rules that use it lose those steps.`)) return;
      M.devices = M.devices.filter(x => x !== d);
      M.rules.forEach(r => { r.actions = r.actions.filter(a => a.device !== d.id); });
      draw();
    });
    $$('[data-f]', row).forEach(inp => inp.addEventListener('input', () => {
      d[inp.dataset.f] = inp.value;
      if (inp.dataset.f === 'name') $('.hl-dev-head b', row).textContent = inp.value;
    }));
    const modeSel = $('[data-f="mode"]', row);
    if (modeSel) modeSel.addEventListener('change', () => { d.mode = modeSel.value; draw(); });
    const find = $('.hl-find', row);
    if (find) find.addEventListener('click', async () => {
      find.disabled = true;
      try {
        const r = await api('/api/homelinks/hue/find');
        if (r.bridges.length) { d.host = r.bridges[0]; toast(`Found a Hue Bridge at ${d.host}`); draw(); }
        else toast('No Hue Bridge found. Its address is in the Hue app: Settings > Bridges > (i).');
      } catch (e) { toast(e.message); }
      find.disabled = false;
    });
    const pair = $('.hl-pair', row);
    if (pair) pair.addEventListener('click', async () => {
      pair.disabled = true;
      try {
        const r = await api('/api/homelinks/hue/pair', {method: 'POST', body: JSON.stringify({host: d.host})});
        if (r.ok) { d.username = r.username; toast('Paired with the Hue Bridge. Press Save to keep it.');
          await loadTargets(d, true); draw(); }
        else toast(r.message);
      } catch (e) { toast(e.message); }
      pair.disabled = false;
    });
    const check = $('.hl-check', row);
    if (check) check.addEventListener('click', async () => {
      check.disabled = true; await loadTargets(d, true); draw();
      const t = targets[d.id];
      toast(t.error ? t.error : `Connected. Found ${t.length} lights, switches and scenes.`);
    });
    const tryIt = $('.hl-try', row);
    if (tryIt) tryIt.addEventListener('click', async () => {
      // Show how it went next to the button, not only in a pop-up that's easy to miss.
      const out = $('.hl-try-result', row);
      const show = (ok, text) => {
        out.className = 'hl-try-result ' + (ok ? 'ok-text' : 'warn-text');
        out.textContent = (ok ? '✓ ' : '⚠ ') + text;
      };
      tryIt.disabled = true;
      out.className = 'hl-try-result muted'; out.textContent = 'Trying…';
      try {
        const r = await api('/api/homelinks/try', {method: 'POST',
          body: JSON.stringify({device: d, do: kindActions(d)[0]})});
        show(r.ok, r.ok ? `Done: ${r.message}` : r.message);
        toast(r.ok ? `Done: ${r.message}` : r.message);
        if (r.activity) {
          M.activity = r.activity;
          const box = $('.hl-activity', card); if (box) box.innerHTML = activityHtml();
        }
      } catch (e) {
        show(false, `Couldn't ask the recorder (${e.message})`);
        toast(e.message);
      }
      tryIt.disabled = false;
    });
  }

  // ---------- rules ----------
  function actionRow(a, i) {
    const dev = devById(a.device);
    const acts = kindActions(dev);
    const t = dev ? targets[dev.id] : null;
    let target = '';
    if (needsTarget(dev)) {
      if (Array.isArray(t)) {
        if (dev.kind === 'tapo' && !a.target) a.target = 'light';
        const known = t.some(x => x.id === a.target);
        target = `<select class="a-target"><option value="">Choose…</option>${t.map(x =>
          `<option value="${esc(x.id)}" ${x.id === a.target ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}
          ${a.target && !known ? `<option value="${esc(a.target)}" selected>${esc(a.target)}</option>` : ''}</select>`;
      } else {
        target = `<input type="text" class="a-target" value="${esc(a.target || '')}"
          placeholder="${dev.kind === 'hue' ? 'light:1 or group:1' : 'light.porch'}"
          title="${t && t.error ? esc(t.error) : 'Press Check connection on the device to choose from a list'}">`;
      }
    } else if (dev && dev.kind === 'mqtt') {
      target = `<input type="text" class="a-target" value="${esc(a.target || '')}" placeholder="Topic: ${esc(dev.topic || 'homecamera/alert')}">`;
    }
    const timed = !(dev && dev.kind === 'tapo' && a.target === 'siren') && canTurnOff(dev) && (a.do === 'on' || a.do === 'flash');
    return `<div class="hl-action" data-i="${i}">
      <select class="a-dev">${M.devices.map(d =>
        `<option value="${esc(d.id)}" ${d.id === a.device ? 'selected' : ''}>${esc(d.name)}</option>`).join('')}</select>
      <select class="a-do">${acts.map(x =>
        `<option value="${x}" ${x === a.do ? 'selected' : ''}>${ACTION_NAMES[x]}</option>`).join('')}</select>
      ${target}
      ${timed ? `<label class="check">then off after <input type="number" class="a-mins num" min="0" max="720"
        value="${a.for_minutes || 0}"> min</label>` : ''}
      <button class="danger a-rm" title="Remove this step">✕</button></div>`;
  }

  function ruleBox(r) {
    const cams = status.cameras || [];
    return `<div class="hl-rule" data-id="${esc(r.id)}">
      <div class="hl-dev-head"><label class="check"><input type="checkbox" class="r-on" ${r.enabled ? 'checked' : ''}></label>
        <input type="text" class="r-name" value="${esc(r.name)}" aria-label="Rule name">
        <span style="flex:1"></span><button class="r-try">Try now</button><button class="danger r-rm" title="Remove rule">✕</button></div>
      <div class="hl-sub">When the camera sees</div>
      <div class="checks">${M.events.map(e => `<label><input type="checkbox" class="r-ev" value="${e.id}"
        ${r.events.includes(e.id) ? 'checked' : ''}>${esc(e.name)}</label>`).join('')}</div>
      ${r.events.includes('clock') ? `<div class="hl-sub">At these times</div>
        <div class="r-at">${(r.at || []).map(atRow).join('')}</div>
        <button class="link r-add-at">＋ Add a time</button>` : ''}
      ${cams.length > 1 ? `<div class="hl-sub">On</div><div class="checks">${cams.map(c =>
        `<label><input type="checkbox" class="r-cam" value="${esc(c.id)}" ${!r.cameras.length || r.cameras.includes(c.id) ? 'checked' : ''}>${esc(c.name)}</label>`).join('')}</div>` : ''}
      <div class="hl-sub">Active</div>
      <div class="seg r-when"><button data-w="always" class="${r.when === 'always' ? 'active' : ''}">Any time</button>
        <button data-w="hours" class="${r.when === 'hours' ? 'active' : ''}">Only at these times</button></div>
      <div class="sched ${r.when === 'hours' ? '' : 'hidden'}"></div>
      ${r.when === 'hours' ? '<button class="link r-add-sched">＋ Add times</button>' : ''}
      <div class="checks"><label><input type="checkbox" class="r-away" ${r.only_away ? 'checked' : ''}>
        Only when nobody's home</label>
        <label>Don't repeat for <input type="number" class="r-cool num" min="0" max="240" value="${r.cooldown_minutes}"> min</label></div>
      <div class="hl-sub">Then</div>
      ${r.actions.map(actionRow).join('') || '<p class="muted">Nothing yet.</p>'}
      ${M.devices.length ? '<button class="link r-add-act">＋ Add a step</button>'
        : '<p class="muted">Add a device above first.</p>'}
    </div>`;
  }

  const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  function atRow(t) {
    return `<div class="sched-row r-at-row"><div class="sched-days">${DAYS.map((n, i) =>
      `<label><input type="checkbox" value="${i}" ${t.days.includes(i) ? 'checked' : ''}>${n}</label>`).join('')}</div>
      <label>At <input type="time" class="at-time" value="${esc(t.time)}"></label>
      <button class="danger at-del" title="Remove">✕</button></div>`;
  }

  function readAt(box, r) {
    if (!$('.r-at', box)) return;
    r.at = $$('.r-at-row', box).map(row => ({
      days: $$('.sched-days input', row).filter(i => i.checked).map(i => Number(i.value)),
      time: $('.at-time', row).value})).filter(t => t.days.length && t.time);
  }

  function readRuleSchedule(box, r) {
    if (r.when === 'hours') r.schedule = readSchedule($('.sched', box));
    readAt(box, r);
  }

  function bindRule(box) {
    const r = M.rules.find(x => x.id === box.dataset.id);
    if (r.when === 'hours') r.schedule.forEach(s => $('.sched', box).appendChild(scheduleRow(s)));
    const sync = () => readRuleSchedule(box, r);
    $('.sched', box).addEventListener('change', sync);
    $('.sched', box).addEventListener('click', () => setTimeout(sync));
    $('.r-on', box).addEventListener('change', e => { r.enabled = e.target.checked; });
    $('.r-name', box).addEventListener('input', e => { r.name = e.target.value; });
    $('.r-away', box).addEventListener('change', e => { r.only_away = e.target.checked; });
    $('.r-cool', box).addEventListener('input', e => { r.cooldown_minutes = Number(e.target.value) || 0; });
    $$('.r-ev', box).forEach(c => c.addEventListener('change', () => {
      sync();
      r.events = $$('.r-ev', box).filter(x => x.checked).map(x => x.value);
      if (c.value === 'clock') {
        if (c.checked && !(r.at || []).length) r.at = [{days: [0, 1, 2, 3, 4, 5, 6], time: '18:00'}];
        draw();
      }
    }));
    const atBox = $('.r-at', box);
    if (atBox) {
      atBox.addEventListener('change', sync);
      $$('.at-del', box).forEach((b, i) => b.addEventListener('click', () => { sync(); r.at.splice(i, 1); draw(); }));
      $('.r-add-at', box).addEventListener('click', () => {
        sync(); r.at = (r.at || []).concat([{days: [0, 1, 2, 3, 4, 5, 6], time: '18:00'}]); draw(); });
    }
    $$('.r-cam', box).forEach(c => c.addEventListener('change', () => {
      const on = $$('.r-cam', box).filter(x => x.checked).map(x => x.value);
      r.cameras = on.length === $$('.r-cam', box).length ? [] : on; }));
    $$('.r-when button', box).forEach(b => b.addEventListener('click', () => {
      sync(); r.when = b.dataset.w;
      if (r.when === 'hours' && !r.schedule.length) r.schedule = JSON.parse(JSON.stringify(M.default_rule.schedule));
      draw();
    }));
    const addSched = $('.r-add-sched', box);
    if (addSched) addSched.addEventListener('click', () => { $('.sched', box).appendChild(scheduleRow(null)); sync(); });
    $('.r-rm', box).addEventListener('click', () => {
      if (!confirm(`Remove the rule "${r.name}"?`)) return;
      M.rules = M.rules.filter(x => x !== r); draw();
    });
    $('.r-try', box).addEventListener('click', async (ev) => {
      ev.target.disabled = true;
      try {
        await save(true);
        const res = await api(`/api/homelinks/rules/${encodeURIComponent(r.id)}/try`, {method: 'POST'});
        const bad = res.results.filter(x => !x.ok);
        toast(!res.results.length ? 'This rule has no steps yet'
          : bad.length ? `${bad[0].device}: ${bad[0].message}` : 'Done. Everything in the rule worked.');
        refreshActivity();
      } catch (e) { toast(e.message); }
      ev.target.disabled = false;
    });
    const addAct = $('.r-add-act', box);
    if (addAct) addAct.addEventListener('click', () => {
      const dev = M.devices[0];
      r.actions.push({device: dev.id, do: kindActions(dev)[0], target: '', for_minutes: dev.kind === 'alexa' ? 0 : 5});
      draw();
    });
    $$('.hl-action', box).forEach(row => {
      const a = r.actions[Number(row.dataset.i)];
      $('.a-dev', row).addEventListener('change', async e => {
        a.device = e.target.value; const dev = devById(a.device);
        if (!kindActions(dev).includes(a.do)) a.do = kindActions(dev)[0];
        a.target = ''; await loadTargets(dev); draw();
      });
      $('.a-do', row).addEventListener('change', e => { a.do = e.target.value; draw(); });
      const tg = $('.a-target', row);
      if (tg) tg.addEventListener(tg.tagName === 'SELECT' ? 'change' : 'input', e => {
        a.target = e.target.value;
        if (devById(a.device).kind === 'tapo') { if (a.target === 'siren') a.for_minutes = 0; draw(); }
      });
      const mins = $('.a-mins', row);
      if (mins) mins.addEventListener('input', e => { a.for_minutes = Number(e.target.value) || 0; });
      $('.a-rm', row).addEventListener('click', () => { r.actions.splice(Number(row.dataset.i), 1); draw(); });
    });
  }

  // ---------- card ----------
  function activityHtml() {
    const rows = (M.activity || []).slice(0, 8);
    if (!rows.length) return '<p class="muted">Nothing has been switched yet.</p>';
    return rows.map(x => `<div class="hl-log ${x.ok ? '' : 'warn-text'}">${x.ok ? '✓' : '⚠'}
      ${esc(new Date(x.time).toLocaleString([], {weekday: 'short', hourCycle: 'h23', hour: '2-digit', minute: '2-digit'}))}:
      ${esc(x.rule)} → ${esc(x.device)}${x.ok ? '' : ': ' + esc(x.message)}</div>`).join('');
  }

  async function refreshActivity() {
    try { M.activity = (await api('/api/homelinks')).activity; } catch (e) { return; }
    const box = card && $('.hl-activity', card);
    if (box) box.innerHTML = activityHtml();
  }

  function draw() {
    // Keep what's typed into time boxes before rebuilding.
    $$('.hl-rule', card).forEach(box => {
      const r = M.rules.find(x => x.id === box.dataset.id); if (r) readRuleSchedule(box, r);
    });
    card.innerHTML = `<h2>Smart home</h2>
      <p class="muted" style="margin-top:0">Switch on lights, sound a siren or start an Alexa routine when the
        camera sees something, for example the porch light when a stranger comes to the door at night.</p>
      <h3>Your devices</h3>
      <div class="hl-devs">${M.devices.map(deviceRow).join('') || '<p class="muted">None yet.</p>'}</div>
      <div class="toolbar"><select class="hl-kind">${Object.entries(M.kinds).map(([k, v]) =>
        `<option value="${k}">${esc(v.name)}</option>`).join('')}</select><button class="hl-add">＋ Add</button></div>
      <h3>Rules</h3>
      <div class="hl-rules">${M.rules.map(ruleBox).join('') || '<p class="muted">No rules yet.</p>'}</div>
      <button class="link hl-add-rule">＋ Add a rule</button>
      <h3>Recently</h3><div class="hl-activity">${activityHtml()}</div>
      <div class="toolbar" style="margin-top:12px"><button class="primary hl-save">Save</button></div>`;
    $$('.hl-dev', card).forEach(bindDevice);
    $$('.hl-rule', card).forEach(bindRule);
    $('.hl-add', card).addEventListener('click', () => {
      const kind = $('.hl-kind', card).value;
      const d = {id: newId('d'), kind, name: M.kinds[kind].name};
      if (kind === 'webhook') d.method = 'POST';
      if (kind === 'mqtt') { d.port = 1883; d.topic = 'homecamera/alert'; }
      if (kind === 'sonoff') { d.port = 8081; d.mode = 'lan'; }
      if (kind === 'tapo') { d.camera = (tapoCams()[0] || {}).id || ''; loadTargets(d).then(draw); }
      M.devices.push(d); editing = d.id; draw();
    });
    $('.hl-add-rule', card).addEventListener('click', () => {
      const r = JSON.parse(JSON.stringify(M.default_rule)); r.id = newId('r');
      if (M.rules.length) r.name = 'New rule';
      M.rules.push(r); draw();
    });
    $('.hl-save', card).addEventListener('click', () => save(false));
  }

  async function save(quiet) {
    $$('.hl-rule', card).forEach(box => {
      const r = M.rules.find(x => x.id === box.dataset.id); if (r) readRuleSchedule(box, r);
    });
    const bad = M.rules.find(r => r.enabled && r.actions.length && !r.events.length);
    if (bad && !quiet) { toast(`Choose what sets off "${bad.name}"`); return; }
    const noTime = M.rules.find(r => r.enabled && r.events.includes('clock') && !(r.at || []).length);
    if (noTime && !quiet) { toast(`Add a time to "${noTime.name}"`); return; }
    const res = await api('/api/homelinks', {method: 'PUT',
      body: JSON.stringify({devices: M.devices, rules: M.rules})});
    const kept = {kinds: M.kinds, events: M.events, default_rule: M.default_rule};
    M = Object.assign(res, kept);
    if (!quiet) { toast('Smart home settings saved'); draw(); }
  }

  window.homeLinksCard = async function () {
    card = document.createElement('div'); card.className = 'card hl-card';
    editing = null;
    try { M = await api('/api/homelinks'); } catch (e) {
      card.innerHTML = `<h2>Smart home</h2><p class="muted">Not available: ${esc(e.message)}</p>`;
      return card;
    }
    draw();
    let touched = false;
    card.addEventListener('input', () => { touched = true; });
    // Fetch the lights and switches in the background, so rules can show their names.
    Promise.all(M.devices.map(d => d.kind === 'sonoff' ? loadSonoff(d) : loadTargets(d))).then(() => { if (!editing && !touched) draw(); });
    return card;
  };
})();
