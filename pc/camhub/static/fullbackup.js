'use strict';
// Settings > Back up and restore: everything in one encrypted file, and putting it back
// (fullbackup.py). Uses $, $$, api, esc, fmtBytes and toast from app.js.
(function () {
  const inApp = () => !!window.HomeCamera;      // the phone app can't pick a file to send
  const when = (t) => new Date(typeof t === 'number' ? t * 1000 : t).toLocaleString('en-GB',
    {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  const day = (d) => new Date(d + 'T12:00:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  const post = (path, body) => api('/api/fullbackup/' + path, {method: 'POST', body: JSON.stringify(body || {})});
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));

  // Waits for a backup being made or opened to finish. Returns the last status, or throws what went wrong.
  async function settle() {
    for (;;) {
      await sleep(700);
      const d = await api('/api/fullbackup');
      if (d.busy) continue;
      if (d.error) throw new Error(d.error);
      return d;
    }
  }

  function historyList(h) {
    return h && h.length ? `<ul class="fb-list">${h.map(x => `<li><b>${esc(x.name)}</b>: ${Number(x.count).toLocaleString('en-GB')} since ${esc(day(x.since))}</li>`).join('')}</ul>` : '';
  }

  // ---------- making backups ----------
  function makeCard(card, d) {
    const sug = d.suggestions || [];
    const known = !d.folder || sug.some(x => x.path === d.folder);
    const last = d.last;
    const state = d.problem ? `<span class="warn-text">⚠ ${esc(d.problem)}</span>`
      : last ? `<span class="ok-text">✓ Last backup:</span> ${esc(when(last.at))} (${fmtBytes(last.size)}).${last.warning ? ` <span class="warn-text">⚠ ${esc(last.warning)}</span>` : ''}`
      : d.has_password ? '<span class="muted">No backup made yet.</span>'
      : '<span class="muted">Choose a backup password to start.</span>';
    card.innerHTML = `<h2>Back up everything</h2>
      <p class="fb-intro">One file with all your settings, sign-ins, sensors, known faces and cars, and the whole history of
        temperatures, weather, noise and visitors. Camera videos aren't included.</p>
      <p class="fb-state">${state}</p>
      <div class="field"><label for="fb-pw">${d.has_password ? 'Change the backup password' : 'Backup password'}</label>
        <input type="password" id="fb-pw" class="fb-text" autocomplete="new-password" placeholder="${d.has_password ? 'Leave empty to keep it' : 'At least 8 characters'}">
        <div class="hint">You need this to restore, so keep it somewhere safe. It can't be recovered, because the backup holds
          your passwords.${d.has_password ? ' A new password is for new backups; older ones keep the old one.' : ''}</div></div>
      <div class="field"><label for="fb-auto">Back up by itself</label>
        <select id="fb-auto">${[['daily', 'Every night'], ['weekly', 'Every week'], ['off', 'Off']].map(([k, t]) => `<option value="${k}" ${d.auto === k ? 'selected' : ''}>${t}</option>`).join('')}</select></div>
      <div class="field"><label for="fb-where">Save to</label>
        <select id="fb-where"><option value="">This computer only</option>
          ${sug.map(x => `<option value="${esc(x.path)}" ${x.path === d.folder ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}
          <option value="*" ${known ? '' : 'selected'}>A USB drive or other folder…</option></select>
        <input type="text" id="fb-folder" class="fb-text ${known ? 'hidden' : ''}" aria-label="Folder" placeholder="E:\\" value="${known ? '' : esc(d.folder)}">
        <div class="hint fb-only ${d.folder ? 'hidden' : ''}">If this computer breaks, a backup kept only on it is lost too. Choose somewhere else, or download a copy from Restore a backup.</div></div>
      <div class="field"><label for="fb-keep">Backups to keep</label><input type="number" id="fb-keep" min="1" max="60" value="${d.keep}"></div>
      <div class="toolbar"><button class="primary fb-save">Save</button>
        <button class="fb-now" ${d.has_password ? '' : 'disabled'}>Back up now</button></div>`;
    const where = $('#fb-where', card), other = $('#fb-folder', card);
    where.addEventListener('change', () => {
      other.classList.toggle('hidden', where.value !== '*');
      $('.fb-only', card).classList.toggle('hidden', where.value !== '');
    });
    $('.fb-save', card).addEventListener('click', async (ev) => {
      ev.target.disabled = true;
      const first = !d.has_password && $('#fb-pw', card).value;
      try {
        await api('/api/fullbackup', {method: 'PUT', body: JSON.stringify({password: $('#fb-pw', card).value, auto: $('#fb-auto', card).value,
          folder: where.value === '*' ? other.value : where.value, keep: $('#fb-keep', card).value})});
        toast('Backup settings saved');
        if (first) await now(card); else await redraw(card);
      } catch (e) { toast(e.message); ev.target.disabled = false; }
    });
    $('.fb-now', card).addEventListener('click', () => now(card));
  }

  async function now(card) {
    $$('button', card).forEach(b => { b.disabled = true; });
    $('.fb-state', card).innerHTML = '<span class="muted">Backing up… this can take a few minutes.</span>';
    try { await post('run'); await settle(); toast('Backup finished'); } catch (e) { toast('Backup: ' + e.message); }
    await redraw(card);
  }

  // ---------- restoring ----------
  function restoreCard(card, d) {
    const files = d.files || [];
    card.innerHTML = `<h2>Restore a backup</h2>
      <p class="fb-intro">On a new or reinstalled computer, open your latest backup here to make it exactly as the old one was.</p>
      ${files.length ? `<div class="fb-files">${files.map((f, i) => `<div class="fb-file">
        <label><input type="radio" name="fb-file" value="${esc(f.id)}" ${i ? '' : 'checked'}>
          <span><b>${esc(when(f.created))}</b><br><span class="muted small">${esc(f.where)} · ${fmtBytes(f.size)}</span></span></label>
        <a class="button" href="/api/fullbackup/files/${esc(f.id)}" download="${esc(f.name)}">Download</a>
        <button type="button" class="fb-del" data-id="${esc(f.id)}" aria-label="Delete the backup from ${esc(when(f.created))}">Delete</button></div>`).join('')}</div>`
        : '<p class="muted">No backups were found on this computer, or in its OneDrive or Google Drive.</p>'}
      ${inApp() ? '<p class="muted small">To restore from a file, open A.S.D Home Security in a browser on the computer.</p>'
        : `<div class="field"><label for="fb-up">${files.length ? 'Or use a backup file' : 'Use a backup file'}</label>
        <input type="file" id="fb-up" class="fb-pick" accept=".asdbackup"></div>`}
      <div class="field"><label for="fb-open-pw">Backup password</label>
        <input type="password" id="fb-open-pw" class="fb-text" autocomplete="off"></div>
      <p class="fb-msg" role="status"></p>
      <div class="toolbar"><button class="primary fb-open">Open backup</button>
        ${d.can_undo ? '<button class="fb-undo">Undo the last restore</button>' : ''}</div>
      <div class="fb-ready"></div>`;
    const msg = $('.fb-msg', card);
    const say = (t, bad) => { msg.className = 'fb-msg ' + (bad ? 'warn-text' : 'muted'); msg.textContent = t; };
    $$('.fb-del', card).forEach(b => b.addEventListener('click', async () => {
      if (!confirm('Delete this backup for good?')) return;
      try { await api('/api/fullbackup/files/' + b.dataset.id, {method: 'DELETE'}); } catch (e) { toast(e.message); }
      redraw(card);
    }));
    const up = $('#fb-up', card);
    if (up) up.addEventListener('change', () => { if (up.files[0]) $$('[name=fb-file]', card).forEach(r => { r.checked = false; }); });
    $$('[name=fb-file]', card).forEach(r => r.addEventListener('change', () => { if (up) up.value = ''; }));
    $('.fb-open', card).addEventListener('click', async (ev) => {
      const btn = ev.target, pw = $('#fb-open-pw', card).value;
      const picked = $('[name=fb-file]:checked', card), file = up && up.files[0];
      if (!file && !picked) { say('Choose a backup first.', true); return; }
      if (!pw) { say('Type the backup password.', true); return; }
      btn.disabled = true; $('.fb-ready', card).innerHTML = '';
      try {
        let id = picked && picked.value;
        if (file) { id = 'upload'; await send(file, p => say(`Copying the file… ${p}%`)); }
        say('Opening and checking the backup…');
        await post('check', {id, password: pw});
        const s = await settle();
        say('');
        confirmRestore($('.fb-ready', card), s.staged);
      } catch (e) { say(e.message, true); }
      btn.disabled = false;
    });
    const undo = $('.fb-undo', card);
    if (undo) undo.addEventListener('click', () => {
      if (confirm('Go back to how this computer was before the last restore? Anything recorded since then is lost.')) go(true);
    });
  }

  function send(file, progress) {
    return new Promise((ok, bad) => {
      const x = new XMLHttpRequest();
      x.open('POST', '/api/fullbackup/upload');
      x.setRequestHeader('Content-Type', 'application/octet-stream');
      x.upload.onprogress = (e) => { if (e.lengthComputable) progress(Math.round(e.loaded / e.total * 100)); };
      x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch (e) { /* not JSON */ }
        if (x.status === 200) ok(j); else bad(new Error(j.detail || 'The file could not be copied')); };
      x.onerror = () => bad(new Error('The file could not be copied'));
      x.send(file);
    });
  }

  function confirmRestore(box, m) {
    box.innerHTML = `<div class="fb-found"><h3>Backup from ${esc(when(m.created))}</h3>
      <p>Made on ${esc(m.computer || 'another computer')}. Cameras: ${esc((m.cameras || []).join(', ') || 'none')}.</p>
      ${historyList(m.history)}
      ${(m.left_out || []).length ? `<p class="warn-text">⚠ Not in this backup: ${esc(m.left_out.join(', '))}.</p>` : ''}
      <p>Restoring replaces the settings and history on this computer. Camera videos already here stay. You can undo it for 14 days.
        Afterwards, sign in with the password from the backup.</p>
      <div class="toolbar"><button class="primary fb-go">Restore and restart</button><button class="fb-cancel">Cancel</button></div></div>`;
    $('.fb-go', box).addEventListener('click', () => go(false));
    $('.fb-cancel', box).addEventListener('click', async () => { box.innerHTML = ''; try { await post('cancel'); } catch (e) { /* tidied at the next start */ } });
    box.scrollIntoView({block: 'nearest', behavior: 'smooth'});
  }

  async function go(undo) {
    let r;
    try { r = await post('restore', {undo}); } catch (e) { toast(e.message); return; }
    const o = document.createElement('div');
    o.className = 'fb-wait'; o.setAttribute('role', 'alertdialog');
    o.innerHTML = '<div class="card"><h2>Restoring…</h2><p class="fb-wait-msg">A.S.D Home Security is restarting. This takes about a minute.</p></div>';
    document.body.appendChild(o);
    const byHand = 'To finish, restart A.S.D Home Security on the computer: on Windows, Start menu > Restart A.S.D Home Security. Then reload this page.';
    if (!r.restarting) { $('.fb-wait-msg', o).textContent = byHand; return; }
    await sleep(6000);
    for (let i = 0; i < 80; i++) {
      try { if ((await fetch('/login', {cache: 'no-store'})).ok && i > 1) { location.href = '/'; return; } } catch (e) { /* still restarting */ }
      await sleep(2500);
    }
    $('.fb-wait-msg', o).textContent = 'This is taking longer than it should. ' + byHand;
  }

  // ---------- what the last restore did ----------
  function resultCard(d) {
    const r = d.restored;
    if (!r) return null;
    const c = document.createElement('div'); c.className = 'card wide fb-result';
    c.innerHTML = `<h2>${!r.ok ? "The restore didn't work" : r.undo ? 'The last restore was undone' : 'Backup restored'}</h2>
      ${!r.ok ? `<p class="warn-text">${esc(r.error || '')}. Everything was put back as it was.</p>`
        : r.undo ? '<p>This computer is back to how it was before.</p>'
        : `<p>Everything from ${esc(when(r.from.created))} is back.</p>${historyList(r.from.history)}
           ${(r.notes || []).length ? `<p><b>Different on this computer:</b></p><ul class="fb-list">${r.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
           <p>If this came from another computer, keep that one turned off, so the two don't both control your lights and sensors.</p>
           <p class="muted">Phones and TVs may need this computer's new address. If you've moved house, change your postcode under Your area.</p>`}
      <button class="fb-seen">OK</button>`;
    $('.fb-seen', c).addEventListener('click', async () => { c.remove(); try { await post('seen'); } catch (e) { /* shown again next time */ } });
    return c;
  }

  async function redraw(card) {
    if (!card.isConnected) return;
    const pane = card.parentElement, d = await api('/api/fullbackup');
    makeCard($('#fb-make', pane), d); restoreCard($('#fb-restore', pane), d);
  }

  window.fullBackupCards = async function () {
    const d = await api('/api/fullbackup');
    const a = document.createElement('div'); a.className = 'card'; a.id = 'fb-make';
    const b = document.createElement('div'); b.className = 'card'; b.id = 'fb-restore';
    makeCard(a, d); restoreCard(b, d);
    return [resultCard(d), a, b].filter(Boolean);
  };
})();
