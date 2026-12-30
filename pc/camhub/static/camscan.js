// Settings > Cameras > Scan my network: lists the cameras on the home network, ready to add.
// scanBox(onAdd) gives the panel; onAdd(found) opens the form for the one that was picked.
window.scanBox = function scanBox(onAdd) {
  const box = document.createElement('div'); box.className = 'cam-scan';
  box.innerHTML = `<div class="cam-scan-head"><div><b>Find cameras on my network</b>
      <div class="muted small">Looks for cameras on the same network as this PC. Takes about half a minute.</div></div>
      <button type="button" class="primary scan-go">Scan my network</button></div>
    <div class="scan-bar hidden" role="progressbar" aria-label="Scan progress" aria-valuemin="0" aria-valuemax="100"><i></i></div>
    <div class="scan-list"></div><p class="muted small scan-note" aria-live="polite"></p>`;
  const go = $('.scan-go', box), bar = $('.scan-bar', box), list = $('.scan-list', box), note = $('.scan-note', box);

  function row(f) {
    const el = document.createElement('div'); el.className = 'scan-row';
    const title = f.added || f.name || f.model || 'Camera';
    const more = [f.ip, f.added || title === f.model ? '' : f.model].filter(Boolean).join(' · ');
    const noVideo = !f.added && !f.rtsp_port;
    el.innerHTML = `<div class="scan-what"><b>${esc(title)}</b><div class="muted small">${esc(more)}</div>
      ${noVideo ? `<div class="small">Its video isn't open to other apps yet. Turn on RTSP in the camera's own app,
        then scan again.</div>` : ''}</div>`;
    if (f.added) el.insertAdjacentHTML('beforeend', '<span class="pill ok">Already added</span>');
    else if (!noVideo) {
      const b = document.createElement('button'); b.type = 'button'; b.textContent = 'Add';
      b.setAttribute('aria-label', `Add ${title} at ${f.ip}`);
      b.addEventListener('click', () => onAdd(f));
      el.appendChild(b);
    }
    return el;
  }

  function show(s) {
    go.disabled = s.running;
    go.textContent = s.running ? 'Scanning…' : s.finished ? 'Scan again' : 'Scan my network';
    bar.classList.toggle('hidden', !s.running);
    bar.setAttribute('aria-valuenow', s.progress);
    $('i', bar).style.width = s.progress + '%';
    list.replaceChildren(...s.found.map(row));
    if (s.running) { note.textContent = s.networks.length ? `Looking at ${s.networks.join(', ')}` : 'Starting…'; return; }
    if (!s.finished) { note.textContent = ''; return; }
    const fresh = s.found.filter(f => !f.added).length;
    note.textContent = (s.error ? s.error + ' ' : fresh ? `${fresh} new ${fresh === 1 ? 'camera' : 'cameras'} found. ` : 'No new cameras found. ')
      + 'Doorbells and battery cameras that only work through their maker\'s app (Ring, most Eufy and Blink) don\'t show up here.';
  }

  async function follow(first) {
    let s = first;
    for (;;) {
      show(s);
      if (!s.running) return;
      await new Promise(r => setTimeout(r, 700));
      if (!box.isConnected) return;      // moved to another page; the scan carries on
      s = await api('/api/cameras/scan');
    }
  }
  const failed = (e) => {
    go.disabled = false; go.textContent = 'Scan my network'; bar.classList.add('hidden');
    note.textContent = e.message;
  };
  go.addEventListener('click', () => {
    go.disabled = true;
    api('/api/cameras/scan', {method: 'POST'}).then(follow).catch(failed);
  });
  // The last scan's list, or one still going.
  api('/api/cameras/scan').then(s => { if (s.running || s.finished) setTimeout(() => follow(s).catch(failed)); }).catch(() => {});
  return box;
};
