// Phone tidy-ups: a More tab that holds the less-used pages, and a full-screen viewer that you
// swipe sideways to go from camera to camera (also on PCs, with the arrow keys).
(function () {
  const phone = () => matchMedia('(max-width: 760px)').matches;
  const ICON = (p) => `<svg viewBox="0 0 24 24" aria-hidden="true">${p}</svg>`;

  // ---------- More ----------
  // Phones show Home, Today, Activity, People and More (mobile.js names them). More opens a sheet with the rest.
  const MORE = [
    {tab: 'smart', label: 'Smart alerts', text: 'Faces, cars, parcels and lines'},
    {tab: 'stats', label: 'Stats', text: 'Busiest times, visitors and reports'},
    {tab: 'weather', label: 'Weather', text: 'Garden temperature, rain and sunshine'},
    {tab: 'doors', label: 'Sensors', text: 'Room temperatures, doors and windows'},
    {tab: 'ai', label: 'AI', text: 'Smart helpers and the AI model'},
    {tab: 'perf', label: 'Server', text: 'How the PC is coping'},
    {tab: 'settings', label: 'Settings', text: 'Cameras, alerts, updates and look'},
  ];
  window.MORE_TABS = MORE.map(m => m.tab);
  const nav = document.querySelector('nav');
  const moreBtn = document.createElement('button');
  moreBtn.dataset.tab = 'more';
  moreBtn.className = 'phone-only';
  moreBtn.setAttribute('aria-haspopup', 'dialog');
  moreBtn.innerHTML = ICON('<circle cx="5.5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="18.5" cy="12" r="1.6"/>') + '<span>More</span>';
  nav.appendChild(moreBtn);

  let sheet = null;
  function openMore() {
    if (sheet) { closeMore(); return; }
    sheet = document.createElement('div');
    sheet.className = 'more-sheet';
    sheet.innerHTML = `<div class="ms-back"></div>
      <div class="ms-panel" role="dialog" aria-label="More">
        <div class="ms-grab" aria-hidden="true"></div>
        <div class="ms-grid">${MORE.map(m => {
          const src = nav.querySelector(`button[data-tab="${m.tab}"] svg`);
          return `<button class="ms-item" data-tab="${m.tab}">${src ? src.outerHTML : ''}
            <span><b>${m.label}</b><small>${m.text}</small></span></button>`;
        }).join('')}</div>
        <button class="ms-signout">${ICON('<path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4"/><path d="M10 16l-4-4 4-4M6 12h10"/>')}<span>Sign out</span></button>
      </div>`;
    const settingsBtn = nav.querySelector('button[data-tab="settings"]');
    if (settingsBtn && settingsBtn.classList.contains('has-news')) sheet.querySelector('.ms-item[data-tab="settings"]').classList.add('has-news');
    const cur = document.querySelector('main > section:not(.hidden)');
    const curTab = cur ? cur.id.replace('tab-', '') : '';
    sheet.querySelectorAll('.ms-item').forEach(b => {
      b.classList.toggle('active', b.dataset.tab === curTab);
      b.addEventListener('click', () => { closeMore(); showTab(b.dataset.tab); window.scrollPageTop && window.scrollPageTop(); });
    });
    sheet.querySelector('.ms-back').addEventListener('click', closeMore);
    sheet.querySelector('.ms-signout').addEventListener('click', () => { closeMore(); document.getElementById('logout').click(); });
    // Drag the sheet down to close it.
    const panel = sheet.querySelector('.ms-panel');
    let y0 = null, dy = 0;
    panel.addEventListener('touchstart', e => { y0 = e.touches[0].clientY; dy = 0; }, {passive: true});
    panel.addEventListener('touchmove', e => {
      if (y0 == null) return;
      dy = Math.max(0, e.touches[0].clientY - y0);
      panel.style.transform = dy ? `translateY(${dy}px)` : '';
    }, {passive: true});
    panel.addEventListener('touchend', () => {
      if (dy > 70) closeMore(); else panel.style.transform = '';
      y0 = null;
    });
    document.body.appendChild(sheet);
    moreBtn.classList.add('open');
    requestAnimationFrame(() => sheet && sheet.classList.add('in'));
  }
  function closeMore() {
    if (!sheet) return;
    const s = sheet; sheet = null;
    moreBtn.classList.remove('open');
    s.classList.remove('in');
    setTimeout(() => s.remove(), 200);
  }
  moreBtn.addEventListener('click', openMore);
  matchMedia('(max-width: 760px)').addEventListener('change', closeMore);

  // ---------- full-screen camera viewer ----------
  let sv = null;   // {el, track, slides, idx, auto}

  function cameraSlides() {
    return Array.from(document.querySelectorAll('#live > .cam')).filter(c => !c.classList.contains('hidden')).map(c => {
      const name = (c.querySelector('.name') || {}).textContent || 'Camera';
      if (c.dataset.cam) return {key: c.dataset.cam, name, live: `/api/cameras/${encodeURIComponent(c.dataset.cam)}/live.mjpg`};
      const img = c.querySelector('img');
      return {key: 'ring:' + (c.dataset.ring || ''), name, still: img ? (img.dataset.src || img.src) : '', ring: true};
    });
  }

  function pauseTab(on) {
    // The Live tab's own pictures stop while the viewer is open, so each camera streams only once.
    document.querySelectorAll('#live .cam:not(.ring-tile) img').forEach(img => {
      if (!img.dataset.src) return;
      if (on) img.removeAttribute('src');
      else if (!document.getElementById('tab-live').classList.contains('hidden') && !(window.gridActive && window.gridActive())) {
        img.src = img.dataset.src + '?t=' + Date.now();
      }
    });
  }

  function openViewer(key, auto) {
    const slides = cameraSlides();
    if (!slides.length) return;
    closeViewer(true);
    let idx = Math.max(0, slides.findIndex(s => s.key === key));
    const el = document.createElement('div');
    el.className = 'swipe-view';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', 'Cameras, full screen');
    el.innerHTML = `
      <div class="sv-track">${slides.map(s => `<div class="sv-slide${s.ring ? ' ring' : ''}">
          <img alt="${esc(s.name)}"${s.still ? ` src="${esc(s.still)}"` : ''}>
          <div class="sv-msg hidden">Connecting…</div></div>`).join('')}</div>
      <div class="sv-top">
        <div class="sv-name"><b></b><small></small></div>
        <button class="sv-close" aria-label="Close" title="Close (Esc)">${ICON('<path d="M6 6l12 12M18 6L6 18"/>')}</button>
      </div>
      ${slides.length > 1 ? `<button class="sv-prev" aria-label="Previous camera">${ICON('<path d="M15 5l-7 7 7 7"/>')}</button>
      <button class="sv-next" aria-label="Next camera">${ICON('<path d="M9 5l7 7-7 7"/>')}</button>
      <div class="sv-dots">${slides.map(() => '<i></i>').join('')}</div>
      <div class="sv-hint">Swipe for your other cameras</div>` : ''}`;
    document.body.appendChild(el);
    const track = el.querySelector('.sv-track');
    sv = {el, track, slides, idx: -1, auto: !!auto};
    pauseTab(true);

    el.querySelectorAll('.sv-slide img').forEach((img, i) => {
      const msg = img.nextElementSibling;
      img.addEventListener('error', () => {
        if (!img.getAttribute('src')) return;
        msg.textContent = slides[i].ring ? 'No picture yet' : "Can't reach the camera. Trying again…";
        msg.classList.remove('hidden');
        if (!slides[i].ring) setTimeout(() => { if (sv && sv.idx === i) img.src = slides[i].live + '?t=' + Date.now(); }, 3000);
      });
      img.addEventListener('load', () => msg.classList.add('hidden'));
    });
    el.querySelector('.sv-close').addEventListener('click', () => closeViewer());
    const go = (d) => goTo(sv.idx + d, true);
    if (slides.length > 1) {
      el.querySelector('.sv-prev').addEventListener('click', () => go(-1));
      el.querySelector('.sv-next').addEventListener('click', () => go(1));
      el.querySelectorAll('.sv-dots i').forEach((d, i) => d.addEventListener('click', () => goTo(i, true)));
      setTimeout(() => { const h = el.querySelector('.sv-hint'); if (h) h.classList.add('gone'); }, 2600);
    }
    // Tap the picture to show or hide the name and buttons.
    track.addEventListener('click', () => el.classList.toggle('bare'));
    let t = null;
    track.addEventListener('scroll', () => {
      clearTimeout(t);
      t = setTimeout(() => { if (sv) setActive(Math.round(track.scrollLeft / Math.max(1, track.clientWidth))); }, 90);
    }, {passive: true});
    goTo(idx, false);
    setActive(idx);

    // Full screen proper where the browser allows it (it needs a tap, so not when the phone was turned).
    if (!auto) {
      const fs = el.requestFullscreen || el.webkitRequestFullscreen;
      if (fs) { try { const p = fs.call(el); if (p && p.catch) p.catch(() => {}); } catch (e) { /* not allowed */ } }
    }
  }

  function goTo(i, smooth) {
    if (!sv) return;
    i = Math.max(0, Math.min(sv.slides.length - 1, i));
    sv.track.scrollTo({left: i * sv.track.clientWidth, behavior: smooth ? 'smooth' : 'auto'});
    if (!smooth) setActive(i);
  }

  function setActive(i) {
    if (!sv || i === sv.idx || i < 0 || i >= sv.slides.length) return;
    sv.idx = i;
    const s = sv.slides[i];
    sv.el.querySelectorAll('.sv-slide img').forEach((img, n) => {
      const sl = sv.slides[n];
      if (sl.ring) return;   // a still picture: nothing to stream
      if (n === i) {
        img.src = sl.live + '?t=' + Date.now();
        const msg = img.nextElementSibling; msg.textContent = 'Connecting…'; msg.classList.remove('hidden');
      } else img.removeAttribute('src');
    });
    sv.el.querySelector('.sv-name b').textContent = s.name;
    sv.el.querySelector('.sv-name small').textContent = sv.slides.length > 1 ? `${i + 1} of ${sv.slides.length}${s.ring ? ' · latest picture' : ''}` : (s.ring ? 'Latest picture' : 'Live');
    sv.el.querySelectorAll('.sv-dots i').forEach((d, n) => d.classList.toggle('on', n === i));
    const p = sv.el.querySelector('.sv-prev'), nx = sv.el.querySelector('.sv-next');
    if (p) p.disabled = i === 0;
    if (nx) nx.disabled = i === sv.slides.length - 1;
  }

  function closeViewer(quiet) {
    if (!sv) return;
    const el = sv.el; sv = null;
    el.querySelectorAll('img').forEach(img => img.removeAttribute('src'));
    el.remove();
    const fsEl = document.fullscreenElement || document.webkitFullscreenElement;
    if (fsEl === el) (document.exitFullscreen || document.webkitExitFullscreen || (() => {})).call(document);
    if (!quiet) pauseTab(false);
  }

  window.openCamViewer = (key) => openViewer(key, false);
  window.closeCamViewer = () => closeViewer();

  const onFs = () => {
    if (sv && !sv.auto && !(document.fullscreenElement || document.webkitFullscreenElement)) closeViewer();
  };
  // Leaving full screen (the phone's Back gesture or Esc) closes the viewer too. Only listen once
  // it really is full screen, as some browsers refuse and send the event straight away.
  document.addEventListener('fullscreenchange', () => { if (sv && (document.fullscreenElement === sv.el)) sv.wasFull = true; else if (sv && sv.wasFull) onFs(); });
  document.addEventListener('webkitfullscreenchange', () => { if (sv && (document.webkitFullscreenElement === sv.el)) sv.wasFull = true; else if (sv && sv.wasFull) onFs(); });
  window.addEventListener('resize', () => { if (sv && sv.idx >= 0) sv.track.scrollLeft = sv.idx * sv.track.clientWidth; });
  document.addEventListener('keydown', (e) => {
    if (sheet && e.key === 'Escape') { closeMore(); return; }
    if (!sv) return;
    if (e.key === 'Escape') closeViewer();
    else if (e.key === 'ArrowRight') goTo(sv.idx + 1, true);
    else if (e.key === 'ArrowLeft') goTo(sv.idx - 1, true);
  });

  // A doorbell's picture on the Live tab opens the viewer too.
  const live = document.getElementById('live');
  if (live) live.addEventListener('click', (e) => {
    const img = e.target.closest('.ring-tile .ring-pic img');
    if (!img) return;
    const tile = img.closest('.ring-tile');
    openViewer('ring:' + (tile.dataset.ring || ''), false);
  });

  // Turning the phone on its side while on the Live tab goes full screen; turning it back closes it.
  const sideways = matchMedia('(orientation: landscape) and (max-height: 540px) and (pointer: coarse)');
  const onTurn = () => {
    const onLive = !document.getElementById('tab-live').classList.contains('hidden');
    const busy = !document.getElementById('player').classList.contains('hidden') || (window.gridActive && window.gridActive());
    if (sideways.matches && !sv && onLive && !busy) {
      // The camera that was most in view.
      let best = null, bestH = 0;
      document.querySelectorAll('#live > .cam').forEach(c => {
        const r = c.getBoundingClientRect();
        const h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
        if (h > bestH) { bestH = h; best = c; }
      });
      openViewer(best ? (best.dataset.cam || 'ring:' + (best.dataset.ring || '')) : null, true);
    } else if (!sideways.matches && sv && sv.auto) closeViewer();
  };
  if (sideways.addEventListener) sideways.addEventListener('change', onTurn);

  // Android Back closes the sheet or the viewer first.
  const back = window.appBack;
  window.appBack = function () {
    if (sheet) { closeMore(); return true; }
    if (sv) { closeViewer(); return true; }
    return back ? back() : false;
  };
})();
