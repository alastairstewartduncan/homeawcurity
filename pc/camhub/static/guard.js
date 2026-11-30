'use strict';
// Settings > Smart protection: the automatic response, what's normal, and alerts held back by
// thumbs down. Also the thumbs up/down buttons on alerts (window.rateAlert).
// Uses $, $$, api, esc, toast and status from app.js.
(function () {
  const SURE = {
    cautious: 'Cautious: only when it is very sure',
    balanced: 'Balanced',
    eager: 'Eager: respond sooner',
  };
  const BAND_HOURS = {night: '00:00 to 06:00', morning: '06:00 to 12:00', afternoon: '12:00 to 18:00', evening: '18:00 to 24:00'};

  // ---------- thumbs up and down ----------
  // a: the alert (its type, camera, time, rule ...). btn: the button pressed (its row gets marked).
  window.rateAlert = async function (a, vote, btn) {
    const row = btn && btn.closest('.rate');
    try {
      const body = Object.assign({}, a, {vote});
      const r = await api('/api/guard/vote', {method: 'POST', body: JSON.stringify(body)});
      toast(r.said);
      if (row) {
        $$('button', row).forEach(b => { b.disabled = true; b.classList.toggle('chosen', b.dataset.vote === vote); });
      }
    } catch (e) { toast('Could not save that: ' + e.message); }
  };

  window.rateButtons = function () {
    return `<span class="rate" role="group" aria-label="Was this alert useful?">
      <button class="icon-btn ghost" data-vote="up" title="Useful" aria-label="Useful">
        <svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 11v9H4v-9zM7 11l4-7c1.5 0 2.5 1 2.2 2.6L12.6 10H18a2 2 0 0 1 2 2.3l-1.1 6A2 2 0 0 1 17 20H7"/></svg></button>
      <button class="icon-btn ghost" data-vote="down" title="Not useful: fewer alerts like this" aria-label="Not useful">
        <svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M17 13V4h3v9zM17 13l-4 7c-1.5 0-2.5-1-2.2-2.6l.6-3.4H6a2 2 0 0 1-2-2.3l1.1-6A2 2 0 0 1 7 4h10"/></svg></button>
    </span>`;
  };

  window.wireRateButtons = function (el, a) {
    $$('.rate button', el).forEach(b => b.addEventListener('click', (ev) => {
      ev.stopPropagation(); window.rateAlert(a, b.dataset.vote, b);
    }));
  };

  // ---------- settings ----------
  let G = null;

  async function load() {
    G = await api('/api/guard');
    return G;
  }

  async function save(part, body, card) {
    try {
      G = await api('/api/guard/' + part, {method: 'PUT', body: JSON.stringify(body)});
      if (card && card.refresh) card.refresh();
    } catch (e) { toast('Could not save: ' + e.message); }
  }

  function options(list, current, extra) {
    return extra.concat(list.map(d => [d.id, d.name])).map(([v, n]) =>
      `<option value="${esc(v)}" ${v === current ? 'selected' : ''}>${esc(n)}</option>`).join('');
  }

  function responseCard() {
    const card = document.createElement('div'); card.className = 'card wide'; card.id = 'response-card';
    card.refresh = () => fill();
    function fill() {
      const R = G.response, s = R.settings;
      card.innerHTML = `<h2>Automatic response</h2>
        <p class="muted" style="margin-top:0">When you're away and it's sure something is wrong, it acts straight
          away and tells your phone what it did.</p>
        <p>It adds up the last few minutes at a camera. A stranger counts for a fair amount, someone hanging around
          or lingering at an odd hour for a lot, a door opening while you're out the most, and everything counts for
          more after dark. Recognising family cancels it, and a parcel delivery counts for less. Then it waits
          before it can run again.</p>
        <div class="field"><label for="gr-on">Respond automatically</label>
          <input type="checkbox" id="gr-on" ${s.enabled ? 'checked' : ''}></div>
        <div class="field"><label for="gr-away">Only when nobody is home</label>
          <input type="checkbox" id="gr-away" ${s.only_away ? 'checked' : ''}>
          <div class="hint">Uses Home and away. ${R.away ? 'Right now: away.' : 'Right now: someone is home.'}</div></div>
        <div class="field"><label for="gr-sure">How sure it must be</label>
          <select id="gr-sure">${Object.entries(SURE).map(([k, n]) => `<option value="${k}" ${k === s.sureness ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>
          <div class="hint">Balanced: a stranger at night, or a stranger who hangs around in the day.</div></div>
        <h3>What it does</h3>
        <div class="field"><label for="gr-light">Switch on a light</label>
          <input type="checkbox" id="gr-light" ${s.light ? 'checked' : ''}></div>
        <div class="field"><label for="gr-light-dev">Which light</label>
          <select id="gr-light-dev">${options(R.lights, s.light_device, [['auto', `The first one found${R.light_now && s.light_device === 'auto' ? ` (${R.light_now})` : ''}`]])}</select>
          ${R.lights.length ? '' : '<div class="hint">Add your garden light under Settings &gt; Smart home first.</div>'}</div>
        <div class="field"><label for="gr-light-target">Light or room name (Hue and Home Assistant)</label>
          <input id="gr-light-target" value="${esc(s.light_target)}" placeholder="optional" style="max-width:180px"></div>
        <div class="field"><label for="gr-light-min">For (minutes)</label>
          <input type="number" id="gr-light-min" min="1" max="120" value="${esc(s.light_minutes)}"></div>
        <div class="field"><label for="gr-dark">Only after dark</label>
          <input type="checkbox" id="gr-dark" ${s.light_dark_only ? 'checked' : ''}>
          <div class="hint">Dark from <input type="time" id="gr-dark-from" value="${esc(s.dark_from)}"> until
            <input type="time" id="gr-dark-until" value="${esc(s.dark_until)}">. ${R.dark ? 'It counts as dark now.' : ''}</div></div>
        <div class="field"><label for="gr-alexa">Alexa warning</label>
          <input type="checkbox" id="gr-alexa" ${s.alexa ? 'checked' : ''}></div>
        <div class="field"><label for="gr-alexa-dev">Which Alexa link</label>
          <select id="gr-alexa-dev">${options(R.alexas, s.alexa_device, [['auto', `The first one found${R.alexa_now && s.alexa_device === 'auto' ? ` (${R.alexa_now})` : ''}`]])}</select>
          <div class="hint">Add a Voice Monkey <b>Announce</b> link under Smart home, with words such as
            "You are being recorded. The owner has been told."</div></div>
        <div class="field"><label for="gr-follow">Camera follows them</label>
          <input type="checkbox" id="gr-follow" ${s.follow ? 'checked' : ''}>
          <div class="hint">For up to <input type="number" id="gr-follow-s" min="10" max="600" value="${esc(s.follow_seconds)}"> seconds.
            Needs "Our property" drawn in the Smart tab.</div></div>
        <div class="field"><label for="gr-evidence">Save an evidence pack</label>
          <input type="checkbox" id="gr-evidence" ${s.evidence ? 'checked' : ''}>
          <div class="hint">The recordings, photos and who was seen, as a zip kept on this PC once the recordings finish.</div></div>
        <div class="field"><label for="gr-cool">Wait before running again (minutes)</label>
          <input type="number" id="gr-cool" min="1" max="240" value="${esc(s.cooldown_minutes)}"></div>
        <div class="toolbar"><button class="gr-test">Try it now</button><button class="gr-stop">Stop (light off)</button>
          <div style="flex:1"></div><button class="primary gr-save">Save</button></div>
        ${R.history.length ? `<h3>Recently</h3>${R.history.map(h => `<p class="small"><b>${esc((h.time || '').slice(11, 16))}</b>
          ${esc(h.camera_name)}${h.test ? ' (test)' : ''}: ${esc(h.message)}</p>`).join('')}` : ''}
        ${R.packs.length ? `<h3>Evidence packs</h3>${R.packs.map(p => `<p class="small"><a href="/api/guard/packs/${encodeURIComponent(p.file)}" download>${esc(p.file)}</a>
          <span class="muted">${(p.bytes / 1e6).toFixed(1)} MB</span></p>`).join('')}` : ''}`;
      $('.gr-save', card).addEventListener('click', () => save('response', {
        enabled: $('#gr-on', card).checked, only_away: $('#gr-away', card).checked, sureness: $('#gr-sure', card).value,
        light: $('#gr-light', card).checked, light_device: $('#gr-light-dev', card).value,
        light_target: $('#gr-light-target', card).value, light_minutes: $('#gr-light-min', card).value,
        light_dark_only: $('#gr-dark', card).checked, dark_from: $('#gr-dark-from', card).value || '16:30',
        dark_until: $('#gr-dark-until', card).value || '07:30', alexa: $('#gr-alexa', card).checked,
        alexa_device: $('#gr-alexa-dev', card).value, follow: $('#gr-follow', card).checked,
        follow_seconds: $('#gr-follow-s', card).value, evidence: $('#gr-evidence', card).checked,
        cooldown_minutes: $('#gr-cool', card).value}));
      $('.gr-test', card).addEventListener('click', async (ev) => {
        if (!confirm('Run the automatic response now? The light comes on and Alexa speaks.')) return;
        ev.target.disabled = true;
        try {
          const r = await api('/api/guard/response/test', {method: 'POST', body: '{}'});
          G = {routine: r.routine, feedback: r.feedback, response: r.response};
          toast(r.message); fill();
        } catch (e) { toast('Could not run it: ' + e.message); ev.target.disabled = false; }
      });
      $('.gr-stop', card).addEventListener('click', async () => {
        try {
          const r = await api('/api/guard/response/stop', {method: 'POST', body: '{}'});
          toast(r.done.length ? 'Stopped: ' + r.done.join(', ') : 'Nothing to stop');
        } catch (e) { toast('Could not stop: ' + e.message); }
      });
    }
    fill();
    return card;
  }

  function hourStrip(hours) {
    return `<div class="g-strip" aria-hidden="true">${hours.map((p, h) =>
      `<span title="${String(h).padStart(2, '0')}:00 · ${p}% of days" style="--h:${Math.max(4, p)}%" class="${p < 10 ? 'rare' : ''}"></span>`).join('')}</div>
      <div class="g-strip-axis small muted"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div>`;
  }

  function routineCard() {
    const card = document.createElement('div'); card.className = 'card wide'; card.id = 'routine-card';
    card.refresh = () => fill();
    function fill() {
      const R = G.routine, s = R.settings;
      const progress = R.learning
        ? `<p><span class="pill">Learning: ${R.learned_days} of ${s.learn_days} days</span></p>`
        : `<p><span class="pill ok">Learned from the last ${R.learned_days} days</span></p>`;
      card.innerHTML = `<h2>What's normal</h2>
        <p class="muted" style="margin-top:0">It learns when people usually come and go at each camera, and alerts you
          about what's out of the ordinary. All worked out on this PC.</p>
        <p>After a week it alerts for someone at a time when nobody normally is (such as 3 AM), someone lingering at
          such a time, and a vehicle that isn't yours driving past again and again. Press the thumbs down on one of
          those alerts and it learns that it's normal.</p>
        ${progress}
        ${R.cameras.map(c => `<h3>${esc(c.name)}: when people are usually seen</h3>${hourStrip(c.hours.person)}
          ${((c.normal || {}).person || []).length ? `<p class="small">Marked normal: ${c.normal.person.map(h =>
            `<button class="chip g-forget" data-cam="${esc(c.camera)}" data-hour="${h}" title="Flag this hour again">${String(h).padStart(2, '0')}:00 ✕</button>`).join(' ')}</p>` : ''}`).join('')}
        <div class="field"><label for="gn-on">Learn what's normal</label>
          <input type="checkbox" id="gn-on" ${s.enabled ? 'checked' : ''}></div>
        <div class="field"><label for="gn-unusual">Alert for people at unusual times</label>
          <input type="checkbox" id="gn-unusual" ${s.unusual_alerts ? 'checked' : ''}></div>
        <div class="field"><label for="gn-rare">Unusual means seen on fewer than (% of days)</label>
          <input type="number" id="gn-rare" min="1" max="50" value="${esc(s.rare_percent)}"></div>
        <div class="field"><label for="gn-linger">Lingering after (minutes, 0 is off)</label>
          <input type="number" id="gn-linger" min="0" max="60" value="${esc(s.linger_minutes)}">
          <div class="hint">At an unusual time. While it's still learning, 11 PM to 5 AM counts.</div></div>
        <div class="field"><label for="gn-passes">Same vehicle passing (times, 0 is off)</label>
          <input type="number" id="gn-passes" min="0" max="10" value="${esc(s.repeat_passes)}">
          <div class="hint">Within <input type="number" id="gn-mins" min="5" max="240" value="${esc(s.repeat_minutes)}"> minutes.
            Matched by colour, so two cars of the same colour can be mistaken for one. Your own cars (Smart tab) are left out.</div></div>
        <div class="field"><label for="gn-days">Days to learn before alerting</label>
          <input type="number" id="gn-days" min="1" max="28" value="${esc(s.learn_days)}"></div>
        <button class="primary gn-save">Save</button>`;
      $('.gn-save', card).addEventListener('click', () => save('routine', {
        enabled: $('#gn-on', card).checked, unusual_alerts: $('#gn-unusual', card).checked,
        rare_percent: $('#gn-rare', card).value, linger_minutes: $('#gn-linger', card).value,
        repeat_passes: $('#gn-passes', card).value, repeat_minutes: $('#gn-mins', card).value,
        learn_days: $('#gn-days', card).value}));
      $$('.g-forget', card).forEach(b => b.addEventListener('click', async () => {
        try {
          G = await api('/api/guard/normal/forget', {method: 'POST', body: JSON.stringify({camera: b.dataset.cam, kind: 'person', hour: +b.dataset.hour})});
          fill();
        } catch (e) { toast('Could not change: ' + e.message); }
      }));
    }
    fill();
    return card;
  }

  function feedbackCard() {
    const card = document.createElement('div'); card.className = 'card wide'; card.id = 'feedback-card';
    card.refresh = () => fill();
    function fill() {
      const F = G.feedback, s = F.settings;
      card.innerHTML = `<h2>Fewer false alarms</h2>
        <p class="muted" style="margin-top:0">Every alert has a thumbs up and down, on your phone and in the Smart tab.</p>
        <p>Votes count for the same camera, kind of alert (and line or area) and time of day. After a few thumbs down
          and no thumbs up, those alerts are held back: still recorded and listed, just no phone alert. Unusual-time,
          lingering, automatic response, tamper and doorbell alerts are never held back.</p>
        <p class="small muted">${F.ups} thumbs up and ${F.downs} thumbs down so far.</p>
        <div class="field"><label for="gf-on">Learn from thumbs down</label>
          <input type="checkbox" id="gf-on" ${s.enabled ? 'checked' : ''}></div>
        <div class="field"><label for="gf-after">Hold back after this many thumbs down</label>
          <input type="number" id="gf-after" min="2" max="10" value="${esc(s.mute_after)}"></div>
        <h3>Held back</h3>
        ${F.muted.length ? F.muted.map(m => `<div class="phone-row"><span>${esc(m.words)}${BAND_HOURS[m.key.split('|')[2]] ? ` <span class="muted small">(${BAND_HOURS[m.key.split('|')[2]]})</span>` : ''}</span>
          <button class="gf-undo" data-key="${esc(m.key)}">Alert again</button></div>`).join('') : '<p class="muted">Nothing. Every alert still comes through.</p>'}
        <button class="primary gf-save">Save</button>`;
      $('.gf-save', card).addEventListener('click', () => save('feedback', {
        enabled: $('#gf-on', card).checked, mute_after: $('#gf-after', card).value}));
      $$('.gf-undo', card).forEach(b => b.addEventListener('click', async () => {
        try {
          G = await api('/api/guard/unmute', {method: 'POST', body: JSON.stringify({key: b.dataset.key})});
          toast('Those alerts will come through again'); fill();
        } catch (e) { toast('Could not change: ' + e.message); }
      }));
    }
    fill();
    return card;
  }

  window.guardCards = async function () {
    try { await load(); } catch (e) { return []; }
    return [responseCard(), routineCard(), feedbackCard()];
  };

  // Phone notification "Stop" and toasts for automatic responses.
  window.onGuardEvent = function (e) {
    if (e.type === 'auto_evidence') toast('Evidence pack saved: ' + e.file);
  };
})();
