'use strict';
// Better recognition (Smart tab): the "Was it right?" review screen, photo sets per person,
// the night spotlight, the AI second opinion and levels tuned on your answers.
// Uses api, esc, toast and goToClipFromLive from app.js; smart.js calls these.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const qa = (s, el) => [...el.querySelectorAll(s)];
  const pic = (name) => `/api/smart/pics/${encodeURIComponent(name)}`;
  const when = (iso) => {
    const d = new Date(iso); if (isNaN(d)) return iso || '';
    const today = new Date().toDateString() === d.toDateString();
    return d.toLocaleString('en-GB', today ? {hour: '2-digit', minute: '2-digit'} : {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
  };

  // ---------- "Was it right?": a quick check of the people it saw this week ----------
  // Each answer teaches recognition and tunes its matching levels to your camera.
  window.reviewCard = function (data, rerender) {
    const card = h(`<div class="card wide smart-card review-card">
      <div class="act-head"><h2>Was it right?</h2><span class="muted small rv-count"></span></div>
      <p class="muted" style="margin-top:0">The people it saw this week. Say if it got each one right: every answer teaches
        it, and tunes it to your camera, your light and your family.</p>
      <p class="muted small rv-hint hidden">Swipe right if it was right, left if it was wrong.</p>
      <div class="rv-list"><p class="muted">Loading…</p></div>
      <div class="rv-more hidden"><button class="rv-load">Show more</button></div></div>`);
    const list = q('.rv-list', card);
    if (matchMedia('(pointer: coarse)').matches && window.makeSwipeable) q('.rv-hint', card).classList.remove('hidden');

    let people = data.people || [];
    const count = (n) => { q('.rv-count', card).textContent = n ? `${n} to check` : ''; };

    function row(it) {
      const guess = it.known ? `It said <b>${esc(it.name)}</b>${it.by === 'body' ? ' (from their build and clothes)' : ''}`
        : `It said <b>someone it doesn't know</b>${it.name && !/^Person \d+$/.test(it.name) ? ` (${esc(it.name)})` : ''}`;
      const r = h(`<div class="rv-row">
        ${it.pic ? `<img class="zoomable" src="${pic(it.pic)}" alt="" loading="lazy">` : '<span class="noimg"></span>'}
        <div class="rv-body">
          <div>${guess}</div>
          <div class="muted small">${esc(when(it.time))} · ${esc(it.camera_name || it.camera || '')}${it.face ? '' : ' · no face seen'}</div>
          <div class="rv-btns">
            <button class="primary rv-right">✓ Right</button>
            <select class="rv-wrong" aria-label="Wrong: who was it?"><option value="">✗ Wrong, it was…</option>
              ${people.filter(p => !(it.known && ('p:' + p.id) === it.group)).map(p => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}
              ${it.known ? '<option value="__stranger">Someone we don\'t know</option>' : ''}
              <option value="__new">Someone new…</option></select>
            <button class="rv-notp" title="There was nobody there: a shadow, a hedge, a cover">Not a person</button>
            ${it.clip ? '<button class="rv-watch">Watch</button>' : ''}
          </div></div></div>`);
      const answer = async (body) => {
        r.classList.add('rv-done');
        try {
          const res = await api(`/api/smart/review/${encodeURIComponent(it.id)}`, {method: 'POST', body: JSON.stringify(body)});
          toast(res.said || 'Thanks!');
          people = res.people || people;
          count(res.waiting);
          r.remove();
          if (!q('.rv-row', list)) load();
        } catch (e) { r.classList.remove('rv-done'); toast(e.message); }
      };
      q('.rv-right', r).addEventListener('click', () => answer({answer: 'right'}));
      q('.rv-notp', r).addEventListener('click', () => answer({answer: 'not_person'}));
      q('.rv-wrong', r).addEventListener('change', (ev) => {
        const v = ev.target.value; if (!v) return;
        if (v === '__new') {
          const name = prompt('Their name'); if (!name) { ev.target.value = ''; return; }
          answer({answer: 'wrong', name});
        } else if (v === '__stranger') answer({answer: 'wrong'});
        else answer({answer: 'wrong', id: v});
      });
      const w = q('.rv-watch', r);
      if (w) w.addEventListener('click', () => goToClipFromLive(it.clip));
      return r;
    }

    let shown = 0;
    async function load() {
      try {
        const res = await api('/api/smart/review');
        people = res.people || people;
        count(res.waiting);
        list.innerHTML = '';
        if (!res.items.length) {
          list.innerHTML = `<p class="muted">${data.settings.log && data.settings.log.people
            ? 'All checked. New people it sees will appear here.'
            : 'Turn on the Who\'s been log (people) to check who it saw here.'}</p>`;
          return;
        }
        shown = 0;
        const items = res.items;
        const more = () => {
          for (const it of items.slice(shown, shown + 8)) {
            const r = row(it);
            list.appendChild(r);
            if (window.makeSwipeable) {
              window.makeSwipeable(r, {
                right: {label: '✓ Right', cls: 'good', run: () => q('.rv-right', r).click()},
                left: {label: '✗ Wrong', cls: 'hide', run: (wrap) => { if (window.unswipe) window.unswipe(wrap); wrong(r); }},
              });
            }
          }
          shown += 8;
          q('.rv-more', card).classList.toggle('hidden', shown >= items.length);
        };
        const wrong = (r) => { const sel = q('.rv-wrong', r); sel.focus(); if (sel.showPicker) { try { sel.showPicker(); } catch (e) { /* ignore */ } } };
        q('.rv-load', card).onclick = more;
        more();
      } catch (e) { list.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    }
    load();
    return card;
  };

  // ---------- tuned on your answers ----------
  window.tuningBox = function (data, send) {
    const t = data.tuning || {answers: {}, face: {}, body: {}, cameras: {}};
    const n = (t.answers.face || 0) + (t.answers.body || 0) + (t.answers.person || 0);
    const move = (o) => !o ? 'as set' : `${o > 0 ? 'a little stricter' : 'a little more relaxed'} (${o > 0 ? '+' : ''}${o.toFixed(2)})`;
    const cams = Object.values(t.cameras || {}).filter(c => c.extra_sure > 0 || c.spots);
    const box = h(`<div class="tune-box">
      <label class="check"><input type="checkbox" class="t-on" ${t.on !== false ? 'checked' : ''}>
        Tune matching to my camera, using my answers</label>
      <p class="muted small">${n ? `Tuned on ${n} answer${n === 1 ? '' : 's'}. Faces: ${t.face.needs ? `needs ${t.face.needs} more answers` : move(t.face.offset)}.
        Build and clothes: ${t.body.needs ? `needs ${t.body.needs} more answers` : move(t.body.offset)}.`
        : 'Answer "Was it right?" and "Is this ...?" and it tunes itself to your camera.'}
        ${cams.map(c => ` ${esc(c.name)}: ${c.spots ? `${c.spots} spot${c.spots === 1 ? '' : 's'} with no one there` : ''}${c.extra_sure > 0 ? `${c.spots ? ', ' : ''}needs to be a little surer it's a person` : ''}.`).join('')}</p>
      ${n ? '<button class="link t-reset">Start again from the usual levels</button>' : ''}</div>`);
    q('.t-on', box).addEventListener('change', async (ev) => {
      try { await send('/api/smart/settings', 'PUT', {faces: {tuned: ev.target.checked}}); toast('Saved'); } catch (e) { toast(e.message); }
    });
    const r = q('.t-reset', box);
    if (r) r.addEventListener('click', async () => {
      if (!confirm('Forget what it learnt from your answers about matching levels? Saved faces stay.')) return;
      try { await api('/api/smart/tuning', {method: 'DELETE'}); toast('Back to the usual levels'); if (window.loadSmart) window.loadSmart(); } catch (e) { toast(e.message); }
    });
    return box;
  };

  // ---------- photo sets: what each person's photos cover ----------
  window.photoSetBits = function (p, data, rerender) {
    const c = p.coverage || {missing: []};
    const cams = Object.entries(data.cameras || {});
    const wrap = h(`<div class="photo-set">
      <span class="muted small">${c.total ? `${c.day} by day, ${c.night} at night, ${c.side} from the side.` : ''}
        ${c.missing && c.missing.length ? `<span class="ps-tip">${esc(c.tip)}</span>` : '✓ Good set'}</span>
      ${cams.length ? `<button class="ps-live" title="Takes their face from the camera now: stand in front of it">📷 From camera</button>
        ${cams.length > 1 ? `<select class="ps-cam" aria-label="Camera">${cams.map(([id, cam]) => `<option value="${esc(id)}">${esc(cam.name)}</option>`).join('')}</select>` : ''}` : ''}</div>`);
    const b = q('.ps-live', wrap);
    if (b) b.addEventListener('click', async () => {
      const cam = q('.ps-cam', wrap) ? q('.ps-cam', wrap).value : cams[0][0];
      b.disabled = true; b.textContent = 'Looking…';
      try {
        await api(`/api/smart/people/${encodeURIComponent(p.id)}/live`, {method: 'POST', body: JSON.stringify({camera: cam})});
        toast(`Added a face of ${p.name} from the camera`); rerender();
      } catch (e) { toast(e.message); b.disabled = false; b.textContent = '📷 From camera'; }
    });
    return wrap;
  };
  window.faceMark = (x) => `${x.night === true ? '<i class="fm" title="At night">☾</i>' : ''}${x.angle && x.angle !== 'front' ? '<i class="fm side" title="From the side">◐</i>' : ''}`;

  // ---------- spotlight at night, and the AI's second opinion ----------
  window.extrasCard = function (data, send) {
    const sp = data.settings.spotlight || {};
    const so = data.settings.second_opinion || {};
    const lights = data.light_devices || [];
    const sources = data.ai_sources || [];
    const card = h(`<div class="card wide smart-card extras-card">
      <h2>Clearer looks at people</h2>
      <h3>Light at night</h3>
      <p class="muted" style="margin-top:0">At night faces come out flat and grey. When someone it doesn't know comes close,
        a light goes on for a short while and the next look takes the full 5MP picture in that light. Once per visit.</p>
      <div class="smart-opts">
        <label class="check"><input type="checkbox" class="sp-on" ${sp.enabled ? 'checked' : ''}> Light up people it doesn't know at night</label>
        <label class="check">Use <select class="sp-how"><option value="camera">the camera's own light</option>
          <option value="link" ${lights.length ? '' : 'disabled'}>a light from Smart home</option></select></label>
        <select class="sp-dev ${sp.how === 'link' ? '' : 'hidden'}" aria-label="Which light">${lights.map(l => `<option value="${esc(l.id)}">${esc(l.name)}</option>`).join('') || '<option value="">No lights in Smart home</option>'}</select>
        <label class="check">for <select class="sp-secs">${[15, 30, 60, 120].map(s => `<option value="${s}">${s} seconds</option>`).join('')}</select></label>
        <button class="sp-test">Try it</button>
      </div>
      <p class="muted small sp-last">${data.spotlight_result ? `Last time: ${esc(data.spotlight_result.said)}` : ''}</p>
      <h3>AI second opinion</h3>
      <p class="muted" style="margin-top:0">When it isn't sure who someone is, or doesn't know them, the close-up goes to your AI
        model, with two of the named person's own photos. It says if it looks like the same person, and what they look like,
        carry and are doing. Shown with "Is this ...?" and in Recent smart alerts. It never decides who someone is on its own.
        With a local AI model, nothing leaves this PC; with an online one, those pictures are sent to it.</p>
      <div class="smart-opts">
        <label class="check"><input type="checkbox" class="so-on" ${so.enabled ? 'checked' : ''} ${sources.length ? '' : 'disabled'}> Ask the AI for a second opinion</label>
        ${sources.length ? `<label class="check">AI <select class="so-src"><option value="">Default</option>${sources.map(s => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select></label>`
          : '<span class="muted small">Add an AI source first (AI tab › AI sources).</span>'}
      </div></div>`);
    q('.sp-how', card).value = sp.how || 'camera';
    q('.sp-secs', card).value = String(sp.seconds || 30);
    if (sp.device) q('.sp-dev', card).value = sp.device;
    if (q('.so-src', card)) q('.so-src', card).value = so.source || '';
    const save = async () => {
      const how = q('.sp-how', card).value;
      q('.sp-dev', card).classList.toggle('hidden', how !== 'link');
      try {
        await send('/api/smart/settings', 'PUT', {
          spotlight: {enabled: q('.sp-on', card).checked, how, device: q('.sp-dev', card).value, seconds: +q('.sp-secs', card).value},
          second_opinion: {enabled: q('.so-on', card).checked, source: q('.so-src', card) ? q('.so-src', card).value : ''}});
        toast('Saved');
      } catch (e) { toast('Could not save: ' + e.message); }
    };
    qa('.sp-on, .sp-how, .sp-dev, .sp-secs, .so-on, .so-src', card).forEach(i => i.addEventListener('change', save));
    q('.sp-test', card).addEventListener('click', async (ev) => {
      const b = ev.target; b.disabled = true; b.textContent = 'Trying…';
      try {
        await save();
        const r = await api('/api/smart/spotlight/test', {method: 'POST', body: '{}'});
        q('.sp-last', card).textContent = `It worked: ${r.said}`;
      } catch (e) { q('.sp-last', card).textContent = `Didn't work: ${e.message}`; }
      b.disabled = false; b.textContent = 'Try it';
    });
    return card;
  };

  // The AI's view on an "Is this ...?" question.
  window.aiOpinion = function (it) {
    const a = it.ai; if (!a) return '';
    const said = a.same === 'yes' ? `looks like ${esc(it.person_name)}` : a.same === 'no' ? `doesn't look like ${esc(it.person_name)}` : 'can\'t tell';
    return `<div class="ai-note small">AI: ${said}${a.description ? `. ${esc(a.description)}` : ''}</div>`;
  };
})();
