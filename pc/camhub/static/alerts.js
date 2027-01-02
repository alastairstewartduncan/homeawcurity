'use strict';
// Home/away mode and health alerts: the header switch, the problem banner on the Live tab,
// and the two cards in Settings. Uses helpers from app.js ($, api, esc, toast, status).

const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const phone = window.HomeCamera && window.HomeCamera.locationInfo ? window.HomeCamera : null;

function ago(epoch) {
  if (!epoch) return 'never';
  const s = Math.max(0, Date.now() / 1000 - epoch);
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(epoch * 1000).toLocaleDateString([], {day: 'numeric', month: 'short'});
}

function alertsText(p) {
  if (p.alerts === 'all') return 'alerts on';
  if (p.alerts === 'people') return 'people alerts only';
  return 'alerts paused';
}

// ---------- header switch and Live banner ----------
function renderPresencePill(p) {
  const pill = $('#presence-pill');
  if (!pill || !p) return;
  pill.classList.remove('hidden');
  pill.classList.toggle('home', p.where === 'home');
  pill.textContent = `${p.where === 'home' ? 'Home' : 'Away'} · ${alertsText(p)}`;
  pill.title = p.reason + '. Tap to switch between Home, Away and Automatic.';
  pill.setAttribute('aria-haspopup', 'menu');
}

// Tamper alerts carry a before and after picture.
function problemPic(p) {
  if (!p.picture || !String(p.picture).startsWith('/api/')) return '';
  return ` <a class="problem-pic" href="${esc(p.picture)}" target="_blank" rel="noopener">See before and now</a>`;
}

function renderHealthBanner(problems) {
  const b = $('#health-banner');
  if (!b) return;
  b.classList.toggle('hidden', !problems || !problems.length);
  b.innerHTML = (problems || []).map(p =>
    `<div><b>${esc(p.title)}</b> <span>${esc(p.message)}</span>${problemPic(p)}</div>`).join('');
}

window.onAlertStatus = function (st) {
  renderPresencePill(st.presence);
  renderHealthBanner(st.health);
};

window.onAlertEvent = function (e) {
  if (e.type === 'health' && e.state === 'problem') toast(`${e.title}. ${e.message}`);
  if (e.type === 'health' && e.state === 'ok') toast(e.title);
  if (e.type === 'area_note') toast(`${e.title}. ${e.message}`);
  if (e.type === 'presence') {
    toast(`${e.where === 'home' ? 'Home' : 'Away'}: ${alertsText(e)}`);
    const card = $('#presence-card');
    if (card && document.body.contains(card)) refreshPresenceCard(card);
    const m = $('#presence-quick');
    if (m) api('/api/presence').then(p => { status.presence = p; if (document.body.contains(m)) renderQuickPresence(m, p); }).catch(() => {});
  }
};

// Opens Settings at the Home and away card.
async function openPresenceSettings() {
  showTab('settings');
  // Settings are rebuilt when the tab opens; wait for the card, then bring it into view.
  for (let i = 0; i < 30; i++) {
    const card = $('#presence-card');
    if (card) { if (window.revealSettingsCard) window.revealSettingsCard(card); else card.scrollIntoView({behavior: 'smooth', block: 'start'}); break; }
    await new Promise(r => setTimeout(r, 100));
  }
}

// ---------- quick home/away: tap the pill ----------
// A small menu under the pill: Home, Away or Automatic in one tap, without going to Settings.
function closeQuickPresence() {
  const m = $('#presence-quick');
  if (m) m.parentNode.removeChild(m);
  document.removeEventListener('pointerdown', quickOutside, true);
}
function quickOutside(e) {
  const m = $('#presence-quick');
  const p = $('#presence-pill');
  if (m && !m.contains(e.target) && !(p && p.contains(e.target))) closeQuickPresence();
}

function autoText(p) {
  const active = (p.phones || []).filter(x => !x.stale);
  if (!active.length) return 'No phone is sharing its location yet, so Automatic keeps alerts on.';
  const home = active.filter(x => x.home).map(x => x.name);
  return home.length ? `Follows your phones: ${home.join(', ')} ${home.length === 1 ? 'is' : 'are'} home.`
    : 'Follows your phones: everyone is out.';
}

function renderQuickPresence(m, p) {
  const opt = (mode, title, sub) =>
    `<button class="pq-opt ${p.mode === mode ? 'active' : ''}" data-mode="${mode}" role="menuitemradio" aria-checked="${p.mode === mode}">
      <span class="pq-dot ${mode}"></span><span class="pq-txt"><b>${title}</b><small>${esc(sub)}</small></span></button>`;
  let setup = '';
  if (phone) {
    let info = {};
    try { info = JSON.parse(phone.locationInfo()); } catch (e) {}
    if (info.available && !(info.on && info.homeSet)) {
      setup = `<button class="link pq-setup">Switch by itself when this phone comes and goes ›</button>`;
    } else if (info.on && info.homeSet && info.permission !== 'always') {
      setup = `<p class="warn-text pq-note">This phone can't switch by itself until location is allowed "all the time".</p>
        <button class="link pq-setup">Fix in Settings ›</button>`;
    }
  }
  m.innerHTML = `<div class="pq-now"><b>${p.where === 'home' ? 'Home' : 'Away'}</b>, ${esc(alertsText(p))}
      <small>${esc(p.reason)}.</small></div>
    ${opt('auto', 'Automatic', autoText(p))}
    ${opt('home', 'Home', 'Alerts paused' + (p.home_alerts === 'people' ? ', except for people,' : '') + ' until a phone leaves.')}
    ${opt('away', 'Away', 'All alerts on until a phone comes home.')}
    ${setup}
    <button class="link pq-more">Phones, alert hours and more ›</button>`;
  $$('.pq-opt', m).forEach(b => b.addEventListener('click', async () => {
    if (window.HomeCamera && window.HomeCamera.haptic) { try { window.HomeCamera.haptic('tick'); } catch (e) {} }
    $$('.pq-opt', m).forEach(x => { x.disabled = true; });
    try {
      const np = await api('/api/presence', {method: 'PUT', body: JSON.stringify({mode: b.dataset.mode})});
      status.presence = np; renderPresencePill(np);
      closeQuickPresence();
    } catch (e) {
      toast('Could not change: ' + e.message);
      $$('.pq-opt', m).forEach(x => { x.disabled = false; });
    }
  }));
  $('.pq-more', m).addEventListener('click', () => { closeQuickPresence(); openPresenceSettings(); });
  const s = $('.pq-setup', m);
  if (s) s.addEventListener('click', () => { closeQuickPresence(); openPresenceSettings(); });
}

async function openQuickPresence() {
  if ($('#presence-quick')) { closeQuickPresence(); return; }
  const pill = $('#presence-pill');
  const m = document.createElement('div');
  m.id = 'presence-quick'; m.className = 'presence-quick'; m.setAttribute('role', 'menu');
  const r = pill.getBoundingClientRect();
  m.style.top = `${Math.round(r.bottom + 8)}px`;
  m.style.right = `${Math.max(8, Math.round(window.innerWidth - r.right))}px`;
  document.body.appendChild(m);
  if (status.presence) renderQuickPresence(m, status.presence);
  else m.innerHTML = '<div class="pq-now muted">Loading…</div>';
  document.addEventListener('pointerdown', quickOutside, true);
  try {
    const p = await api('/api/presence');
    status.presence = p; renderPresencePill(p);
    if (document.body.contains(m)) renderQuickPresence(m, p);
  } catch (e) {}
}

const pill = $('#presence-pill');
if (pill) pill.addEventListener('click', openQuickPresence);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeQuickPresence(); });
window.addEventListener('resize', closeQuickPresence);

// ---------- Settings: Home and away ----------
function scheduleRow(r) {
  const row = document.createElement('div'); row.className = 'sched-row';
  const days = r ? r.days : [0, 1, 2, 3, 4, 5, 6];
  row.innerHTML = `<div class="sched-days">${DAY_NAMES.map((d, i) =>
    `<label><input type="checkbox" value="${i}" ${days.includes(i) ? 'checked' : ''}>${d}</label>`).join('')}</div>
    <label>From <input type="time" class="s-start" value="${esc(r ? r.start : '23:00')}"></label>
    <label>to <input type="time" class="s-end" value="${esc(r ? r.end : '06:30')}"></label>
    <button class="danger s-rm" title="Remove">✕</button>`;
  $('.s-rm', row).addEventListener('click', () => row.remove());
  return row;
}

function readSchedule(card) {
  return $$('.sched-row', card).map(row => ({
    days: $$('.sched-days input', row).filter(i => i.checked).map(i => Number(i.value)),
    start: $('.s-start', row).value, end: $('.s-end', row).value,
  })).filter(r => r.days.length && r.start && r.end);
}

function phoneSection(card, p) {
  const box = $('.this-phone', card);
  if (!phone) {
    box.innerHTML = `<p class="muted">To switch automatically, open the <b>A.S.D Home Security</b> app on each phone,
      go to Settings > Home and away, and press <b>Use this phone's location</b>.</p>`;
    return;
  }
  let info = {};
  try { info = JSON.parse(phone.locationInfo()); } catch (e) {}
  const listed = (p.phones || []).some(x => x.id === info.phoneId);
  if (!info.available) {
    box.innerHTML = `<p class="muted">This phone can't share its location: it needs Google Play services.
      You can still switch between Home and Away above.</p>`;
    return;
  }
  if (info.on && info.homeSet) {
    box.innerHTML = `<p><b>This phone</b> (${esc(info.name)}) tells A.S.D Home Security when it arrives home or leaves.
      ${info.permission !== 'always' ? '<br><span class="warn-text">Location is not allowed "all the time" yet, so it cannot switch by itself. Press Fix.</span>' : ''}</p>
      <div class="toolbar">
        <label>Home area <select class="radius">${[100, 150, 250, 500].map(m =>
          `<option value="${m}" ${m === info.radius ? 'selected' : ''}>${m} m around the house</option>`).join('')}</select></label>
        <button class="set-home">I'm at home: set it here</button>
        ${info.permission !== 'always' ? '<button class="primary fix">Fix</button>' : ''}
        <button class="danger loc-off">Stop using this phone</button>
      </div>`;
  } else {
    box.innerHTML = `<p><b>This phone</b> isn't sharing its location${listed ? '' : ' yet'}.
      While you're at home, press the button. Your phone will ask to use your location
      "all the time" so it can tell A.S.D Home Security when you come and go. Only "home" or "out" is sent to your PC,
      never where you are.</p>
      <div class="toolbar">
        <label>Home area <select class="radius">${[100, 150, 250, 500].map(m =>
          `<option value="${m}" ${m === 150 ? 'selected' : ''}>${m} m around the house</option>`).join('')}</select></label>
        <button class="primary set-home">Use this phone's location</button>
      </div>`;
  }
  const radius = () => Number(($('.radius', box) || {}).value || 150);
  const setHome = $('.set-home', box);
  if (setHome) setHome.addEventListener('click', () => { setHome.disabled = true; phone.locationSetHome(radius()); });
  const fix = $('.fix', box);
  if (fix) fix.addEventListener('click', () => phone.locationSetHome(radius()));
  const off = $('.loc-off', box);
  if (off) off.addEventListener('click', async () => {
    phone.locationOff();
    try { await api('/api/presence/phones/' + encodeURIComponent(info.phoneId), {method: 'DELETE'}); } catch (e) {}
    refreshPresenceCard(card);
  });
}

// Called by the phone app when setting up its location finishes (or fails).
window.onPhoneLocation = function (result) {
  let r = {};
  try { r = typeof result === 'string' ? JSON.parse(result) : result; } catch (e) {}
  if (r.message) toast(r.message);
  const card = $('#presence-card');
  if (card) refreshPresenceCard(card);
};

async function refreshPresenceCard(card) {
  let p;
  try { p = await api('/api/presence'); } catch (e) { return; }
  status.presence = p; renderPresencePill(p);
  $('.where', card).innerHTML = `<b>${p.where === 'home' ? 'Home' : 'Away'}</b>, ${esc(alertsText(p))}.
    <span class="muted">${esc(p.reason)}.</span>`;
  $$('.mode button', card).forEach(b => b.classList.toggle('active', b.dataset.mode === p.mode));
  $('.mode-hint', card).textContent = p.mode === 'auto'
    ? 'Follows your phones: alerts pause while anyone is home.'
    : `Set by hand. It goes back to automatic when a phone arrives home or leaves.`;
  const list = $('.phones', card);
  list.innerHTML = p.phones.length ? p.phones.map(x =>
    `<div class="phone-row"><span>${esc(x.name)}</span>
      <span class="pill ${x.stale ? 'off' : x.home ? 'ok' : ''}">${x.stale ? 'not heard from' : x.home ? 'home' : 'out'}</span>
      <span class="muted">${esc(ago(x.seen))}</span>
      <button class="forget" data-id="${esc(x.id)}" title="Stop counting this phone">✕</button></div>`).join('')
    : '<p class="muted">No phones yet.</p>';
  $$('.forget', list).forEach(b => b.addEventListener('click', async () => {
    if (!confirm('Stop counting this phone? Set it up again in the app to add it back.')) return;
    await api('/api/presence/phones/' + encodeURIComponent(b.dataset.id), {method: 'DELETE'});
    refreshPresenceCard(card);
  }));
  phoneSection(card, p);
  return p;
}

async function presenceCard() {
  const card = document.createElement('div'); card.className = 'card'; card.id = 'presence-card';
  card.innerHTML = `<h2>Home and away</h2>
    <p class="where"></p>
    <div class="seg mode">
      <button data-mode="auto">Automatic</button><button data-mode="home">Home</button><button data-mode="away">Away</button>
    </div>
    <div class="hint mode-hint"></div>
    <h3>Phones</h3>
    <div class="phones"></div>
    <div class="this-phone"></div>
    <h3>While someone is home</h3>
    <div class="field"><label for="home-alerts">Still alert me for</label>
      <select id="home-alerts"><option value="none">Nothing</option><option value="people">People only</option></select>
      <div class="hint">Recording carries on as normal. Only the phone alerts are held back.</div></div>
    <h3>Alert hours</h3>
    <p class="hint" style="margin-top:0">Alerts are always on at these times, even when you're home. Handy overnight.</p>
    <div class="sched"></div>
    <div class="toolbar"><button class="add-sched">+ Add alert hours</button>
      <div style="flex:1"></div><button class="primary save-presence">Save</button></div>`;
  $$('.mode button', card).forEach(b => b.addEventListener('click', async () => {
    try { await api('/api/presence', {method: 'PUT', body: JSON.stringify({mode: b.dataset.mode})}); }
    catch (e) { toast('Could not change: ' + e.message); }
    refreshPresenceCard(card);
  }));
  $('.add-sched', card).addEventListener('click', () => $('.sched', card).appendChild(scheduleRow(null)));
  $('.save-presence', card).addEventListener('click', async () => {
    try {
      const p = await api('/api/presence', {method: 'PUT', body: JSON.stringify({
        home_alerts: $('#home-alerts', card).value, schedule: readSchedule(card)})});
      $('.sched', card).innerHTML = '';
      p.schedule.forEach(r => $('.sched', card).appendChild(scheduleRow(r)));
      toast('Home and away settings saved');
      refreshPresenceCard(card);
    } catch (e) { toast('Could not save: ' + e.message); }
  });
  const p = await refreshPresenceCard(card);
  if (p) {
    $('#home-alerts', card).value = p.home_alerts;
    p.schedule.forEach(r => $('.sched', card).appendChild(scheduleRow(r)));
  }
  return card;
}

// ---------- Settings: Health alerts ----------
async function healthCard() {
  const card = document.createElement('div'); card.className = 'card';
  let h = {problems: [], settings: {}};
  try { h = await api('/api/health'); } catch (e) {}
  const s = h.settings;
  card.innerHTML = `<h2>Health alerts</h2>
    <p class="muted" style="margin-top:0">Your phone is told when something needs looking at, whether you're home or away.</p>
    <div class="problems">${h.problems.length ? h.problems.map(p =>
      `<p class="warn-text"><b>${esc(p.title)}</b><br>${esc(p.message)}${problemPic(p)}</p>`).join('') : '<p>Everything is working.</p>'}</div>
    <div class="field"><label for="offline-min">Camera offline for (minutes)</label>
      <input type="number" id="offline-min" min="0" max="1440" value="${esc(s.camera_offline_minutes)}">
      <div class="hint">Alert when a camera has sent no video for this long. 0 turns it off.</div></div>
    <div class="field"><label for="disk-alerts">Disk nearly full, or recordings folder missing</label>
      <input type="checkbox" id="disk-alerts" ${s.disk_alerts ? 'checked' : ''}></div>
    <div class="field"><label for="rec-alerts">A recording couldn't be saved</label>
      <input type="checkbox" id="rec-alerts" ${s.recording_alerts ? 'checked' : ''}></div>
    <div class="field"><label for="tamper-alerts">Camera covered, blurred, blacked out or moved</label>
      <input type="checkbox" id="tamper-alerts" ${s.tamper_alerts ? 'checked' : ''}>
      <div class="hint">Alerts when a camera's picture suddenly goes black, is covered or smeared, or the
        camera is knocked or turned, with a before and now picture. Slow changes (nightfall, fog, the
        infrared switching on) and this PC turning the camera don't count.</div></div>
    <div class="field"><label for="stall-alerts">Recording stopped</label>
      <input type="checkbox" id="stall-alerts" ${s.stall_alerts ? 'checked' : ''}>
      <div class="hint">When a camera is connected but no video has come through for 2 minutes. The PC
        reconnects to it by itself too.</div></div>
    <div class="field"><label for="restart-alerts">The recorder or PC restarted</label>
      <input type="checkbox" id="restart-alerts" ${s.restart_alerts ? 'checked' : ''}>
      <div class="hint">After a crash, power cut or automatic update restart, with how long nothing was
        recorded. Restarts you ask for (Restart shortcut, updates) don't count.</div></div>
    <div class="field"><label for="pc-alerts">The PC is overloaded, too hot or out of memory</label>
      <input type="checkbox" id="pc-alerts" ${s.pc_alerts ? 'checked' : ''}>
      <div class="hint">Judged over 10 minutes, so short bursts don't count.</div></div>
    <div class="field"><label for="cpu-busy">Overloaded when the processor is busier than (%)</label>
      <input type="number" id="cpu-busy" min="50" max="100" value="${esc(s.cpu_busy_percent ?? 90)}"></div>
    <div class="field"><label for="cpu-hot">Too hot above (°C)</label>
      <input type="number" id="cpu-hot" min="50" max="110" value="${esc(s.cpu_hot_c ?? 85)}">
      <div class="hint">Only if the PC reports its temperature. Many desktop PCs don't.</div></div>
    <div class="pc-now"></div>
    <div class="field"><label for="tamper-sens">How quickly</label>
      <select id="tamper-sens">
        <option value="low">Low: only after 45 seconds, big changes</option>
        <option value="normal">Normal: after 20 seconds</option>
        <option value="high">High: after 10 seconds, smaller changes</option>
      </select></div>
    <p class="hint">The phone app also warns you itself if it can't reach this PC for 15 minutes,
      for example after a power cut. You can turn that off in the phone's notification settings
      ("Can't reach the PC").</p>
    <button class="primary save-health">Save</button>`;
  $('#tamper-sens', card).value = s.tamper_sensitivity || 'normal';
  // Move the tamper "How quickly" choice back under its own tick box.
  $('#tamper-alerts', card).closest('.field').after($('#tamper-sens', card).closest('.field'));
  $('.pc-now', card).innerHTML = pcLine(h.pc);
  $('.save-health', card).addEventListener('click', async () => {
    try {
      await api('/api/health', {method: 'PUT', body: JSON.stringify({
        camera_offline_minutes: $('#offline-min', card).value,
        disk_alerts: $('#disk-alerts', card).checked, recording_alerts: $('#rec-alerts', card).checked,
        tamper_alerts: $('#tamper-alerts', card).checked, tamper_sensitivity: $('#tamper-sens', card).value,
        stall_alerts: $('#stall-alerts', card).checked, restart_alerts: $('#restart-alerts', card).checked,
        pc_alerts: $('#pc-alerts', card).checked, cpu_busy_percent: $('#cpu-busy', card).value,
        cpu_hot_c: $('#cpu-hot', card).value})});
      toast('Health alert settings saved');
    } catch (e) { toast('Could not save: ' + e.message); }
  });
  return card;
}

// "This PC now: processor 12%, 54°C, memory 41% used, on since 08:15 Mon 30 Nov"
function pcLine(pc) {
  if (!pc) return '';
  const bits = [];
  if (pc.cpu_average != null) bits.push(`processor ${pc.cpu_average}% busy`);
  if (pc.temperature_c != null) bits.push(`${Math.round(pc.temperature_c)}°C`);
  if (pc.memory) bits.push(`memory ${Math.round(pc.memory.used_percent)}% used`);
  if (pc.up_since) {
    const d = new Date(pc.up_since * 1000);
    bits.push('on since ' + d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false}) + ' ' +
      d.toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'}));
  }
  return bits.length ? `<p class="hint">This PC now: ${esc(bits.join(', '))}.</p>` : '';
}

window.alertCards = async function () {
  return [await presenceCard(), await healthCard()];
};

// ---------- "#presence=away" (the phone app's shortcuts: press and hold its icon) ----------
(function presenceFromLink() {
  const NAMES = {home: 'Home', away: 'Away', auto: 'Automatic'};
  async function go() {
    const m = location.hash.match(/^#presence=(home|away|auto)$/);
    if (!m) return;
    history.replaceState(null, '', location.pathname);
    try {
      const np = await api('/api/presence', {method: 'PUT', body: JSON.stringify({mode: m[1]})});
      status.presence = np; renderPresencePill(np);
      toast(`Set to ${NAMES[m[1]]}: ${alertsText(np)}`);
    } catch (e) { toast('Could not change home or away: ' + e.message); }
  }
  window.addEventListener('hashchange', go);
  go();
})();
