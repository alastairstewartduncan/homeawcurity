'use strict';
// The Live tab is just the cameras. Under each picture is one drop-down with everything for that
// camera: its buttons, steering, the day's timeline, and the same settings cards as in Settings.
// Also the order the cameras are shown in, which the PC keeps so every phone and screen agrees.
// Loaded before app.js, so its helpers ($, api, esc, toast...) are only used once things are built.
(function () {
  const SVG = (p) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${p}</svg>`;
  const ICON = {
    snap: '<rect x="3" y="6" width="18" height="14" rx="2.5"/><circle cx="12" cy="13" r="3.5"/><path d="M8.5 6l1.5-2.5h4L15.5 6"/>',
    listen: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
    talk: '<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/>',
    full: '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    up: '<path d="M5 15l7-7 7 7"/>', down: '<path d="M5 9l7 7 7-7"/>',
  };

  // What can be opened under a camera: [key, name, makes the card (null if this camera hasn't got it)].
  const SECTIONS = [
    ['motion', 'Movement and areas to ignore', async (c) => {
      const s = await api(`/api/cameras/${c.id}/settings`);
      const card = settingsCard(c, s.motion);
      if (window.tuckMotion) window.tuckMotion(card);
      return card;
    }],
    ['tapo', 'Night vision, spotlight and siren settings', (c) => window.tapoCard(c)],
    ['night', 'Sharper night pictures', (c) => window.nightCard(c)],
    ['privacy', 'Privacy areas', (c) => window.privacyCard(c)],
    ['address', 'Name, address and password', async (c) => {
      const cam = (await api('/api/cameras')).find(x => x.id === c.id);
      if (!cam) return null;
      const card = document.createElement('div'); card.className = 'card';
      card.appendChild(cameraForm(cam));
      return card;
    }],
  ];
  const RING = [['ring', 'Ring doorbell settings', () => window.ringCard()]];

  const openPanels = new Set();      // stay open when the cameras are redrawn
  let openSection = null;            // {key, sec}

  function shut(d) { d.open = false; d.querySelector('.cs-body').innerHTML = ''; }
  function shutOthers(keep) { document.querySelectorAll('#live .cam-set').forEach(d => { if (d !== keep) shut(d); }); }
  // Settings is about to draw its own copy of these cards, which share field ids.
  window.closeCamSettings = function () { openSection = null; shutOthers(null); };

  async function fill(d, make, key) {
    const body = d.querySelector('.cs-body');
    const run = (d.dataset.run = String(Number(d.dataset.run || 0) + 1));
    body.innerHTML = '<p class="muted">Loading…</p>';
    // One copy of each card on the page: empty the Settings tab, which is redrawn when it's opened.
    $('#settings').innerHTML = '';
    let card = null, problem = '';
    try { card = await make(liveCamera(key) || {id: key}); } catch (e) { problem = e.message; }
    if (!d.open || d.dataset.run !== run) return;
    body.innerHTML = '';
    if (card) { body.appendChild(card); setupAutoSave(body); }
    else body.innerHTML = `<p class="muted">${problem ? 'Couldn\'t load this: ' + esc(problem) : 'This camera doesn\'t have these settings.'}</p>`;
  }

  // el is a camera (or Ring doorbell) on the Live tab, key its id.
  window.setupCamPanel = function (el, key, ring) {
    const drop = $('.cam-drop', el), panel = $('.cam-panel', el), name = () => $('.name', el).textContent;
    panel.id = 'cam-panel-' + key; drop.setAttribute('aria-controls', panel.id);
    drop.setAttribute('aria-label', `Controls and settings for ${name()}`);

    const toggle = (on) => {
      if (on) openPanels.add(key); else openPanels.delete(key);
      panel.classList.toggle('hidden', !on);
      el.classList.toggle('panel-open', on);
      drop.setAttribute('aria-expanded', String(on));
      if (on) { if (el.redrawTimeline) el.redrawTimeline(); return; }
      // "Back to live" is in the drop-down, so closing it goes back to live too.
      if (el.timelineLive) el.timelineLive();
      $$('.cam-set', panel).forEach(shut);
      if (openSection && openSection.key === key) openSection = null;
    };
    drop.addEventListener('click', () => toggle(panel.classList.contains('hidden')));

    if (!ring) {
      const quick = document.createElement('div');
      quick.className = 'cam-quick'; quick.setAttribute('role', 'toolbar'); quick.setAttribute('aria-label', 'Camera buttons');
      quick.innerHTML = `<button data-q="snap">${SVG(ICON.snap)}<span>Snapshot</span></button>
        <button data-q="listen" aria-pressed="false">${SVG(ICON.listen)}<span>Listen</span></button>
        <button data-q="talk" class="hidden">${SVG(ICON.talk)}<span>Hold to talk</span></button>
        <button data-q="full">${SVG(ICON.full)}<span>Full screen</span></button>`;
      panel.prepend(quick);
      const btn = (q) => $(`[data-q="${q}"]`, quick), listen = $('.overlay-tools .listen', el);
      btn('snap').addEventListener('click', () => { $('.overlay-tools .snap', el).click(); toast('Picture saved'); });
      btn('full').addEventListener('click', () => $('.overlay-tools .full', el).click());
      btn('listen').addEventListener('click', () => listen.click());
      holdButton(btn('talk'), () => el.talkStart && el.talkStart(), () => el.talkStop && el.talkStop());
      new MutationObserver(() => {
        const on = listen.getAttribute('aria-pressed') === 'true';
        btn('listen').setAttribute('aria-pressed', String(on));
        $('span', btn('listen')).textContent = on ? 'Listening' : 'Listen';
      }).observe(listen, {attributes: true, attributeFilter: ['aria-pressed']});
    }

    const sets = document.createElement('div'); sets.className = 'cam-sets';
    for (const [sec, title, make] of ring ? RING : SECTIONS) {
      const d = document.createElement('details'); d.className = 'cam-set'; d.dataset.sec = sec;
      d.innerHTML = `<summary>${esc(title)}</summary><div class="cs-body"></div>`;
      d.addEventListener('toggle', () => {
        if (!d.open) { d.querySelector('.cs-body').innerHTML = ''; if (openSection && openSection.key === key && openSection.sec === sec) openSection = null; return; }
        openSection = {key, sec};
        shutOthers(d);
        fill(d, make, key);
      });
      sets.appendChild(d);
    }
    panel.appendChild(sets);
    const more = document.createElement('div'); more.className = 'cam-more';
    more.innerHTML = `${ring ? '' : '<button class="link cm-smart">Parcels, lines and smart alerts</button>'}
      <button class="link cm-order">Change camera order</button>`;
    if (!ring) $('.cm-smart', more).addEventListener('click', () => { showTab('smart'); window.scrollPageTop(); });
    $('.cm-order', more).addEventListener('click', () => window.openCamOrder());
    panel.appendChild(more);

    el.openSettings = (sec) => {
      toggle(true);
      const d = $(`.cam-set[data-sec="${sec}"]`, panel);
      if (d) { d.open = true; d.scrollIntoView({behavior: 'smooth', block: 'start'}); }
    };
    // Redrawn while it was open (after saving the address, say): open it again.
    if (openPanels.has(key)) {
      const again = openSection && openSection.key === key ? openSection.sec : null;
      toggle(true);
      if (again) $(`.cam-set[data-sec="${again}"]`, panel).open = true;
    }
  };

  window.updateCamPanel = function (el, c) {
    const talk = $('.cam-quick [data-q="talk"]', el), tapo = $('.cam-set[data-sec="tapo"]', el);
    if (talk) talk.classList.toggle('hidden', !c.talk);
    if (tapo) tapo.classList.toggle('hidden', !c.tapo);
    $$('.cm-order', el).forEach(b => b.classList.toggle('hidden', allCams().length < 2));
  };

  // ---------- the order of the cameras ----------
  const keyOf = (el) => el.dataset.cam || el.dataset.key || '';
  window.orderLive = function () {
    const wrap = $('#live');
    const have = $$(':scope > .cam', wrap), ids = allCams().map(c => c.id);
    const at = (el) => { const i = ids.indexOf(keyOf(el)); return i < 0 ? ids.length : i; };
    const want = have.slice().sort((a, b) => at(a) - at(b));
    if (want.some((el, i) => el !== have[i])) want.forEach(el => wrap.appendChild(el));
  };

  let sheet = null, saving = Promise.resolve();
  function closeOrder() { if (sheet) { sheet.remove(); sheet = null; } }
  window.openCamOrder = function () {
    closeOrder();
    sheet = document.createElement('div');
    sheet.className = 'cam-order';
    sheet.innerHTML = `<div class="co-back"></div><div class="co-panel" role="dialog" aria-modal="true" aria-label="Camera order">
      <h2>Camera order</h2><p class="muted">The top one is shown first, on every phone and screen.</p>
      <ol></ol><button class="primary co-done">Done</button></div>`;
    const list = $('ol', sheet);
    const draw = (focus) => {
      const cams = allCams();
      list.innerHTML = cams.map((c, i) => `<li data-id="${esc(c.id)}"><b>${esc(c.name)}</b>
        <button class="icon-btn" data-d="-1" aria-label="Move ${esc(c.name)} up" ${i ? '' : 'disabled'}>${SVG(ICON.up)}</button>
        <button class="icon-btn" data-d="1" aria-label="Move ${esc(c.name)} down" ${i < cams.length - 1 ? '' : 'disabled'}>${SVG(ICON.down)}</button></li>`).join('');
      if (focus) {
        const bs = $$('button', $$('li', list).find(li => li.dataset.id === focus.id));
        (bs.find(b => b.dataset.d === focus.d && !b.disabled) || bs.find(b => !b.disabled)).focus();
      }
    };
    list.addEventListener('click', (ev) => {
      const b = ev.target.closest('button'); if (!b) return;
      const id = b.closest('li').dataset.id, ids = allCams().map(c => c.id), i = ids.indexOf(id), j = i + Number(b.dataset.d);
      if (j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      status.camera_order = ids;
      draw({id, d: b.dataset.d}); window.orderLive();
      if (window.refreshGrid) window.refreshGrid();
      // One at a time, so quick taps can't be saved in the wrong order.
      saving = saving.then(() => api('/api/cameras/order', {method: 'PUT', body: JSON.stringify({order: ids})}))
        .catch(e => { toast('Couldn\'t save the order: ' + e.message); return refreshStatus().then(() => { if (sheet) draw(); }); });
    });
    $('.co-back', sheet).addEventListener('click', closeOrder);
    $('.co-done', sheet).addEventListener('click', closeOrder);
    draw();
    document.body.appendChild(sheet);
    $('.co-done', sheet).focus({preventScroll: true});
  };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeOrder(); });
  // Android's Back closes it first. The other files add theirs once they've loaded, so wait for them.
  document.addEventListener('DOMContentLoaded', () => {
    const back = window.appBack;
    window.appBack = () => { if (sheet) { closeOrder(); return true; } return back ? back() : false; };
  });
})();
