'use strict';
// Welcome tour: a few cards, each pointing at where a newer feature lives. Shows once on each
// phone or browser (after signing in), and again from Settings > Updates and look.
// Uses $, $$, esc and showTab from app.js.
(function () {
  const KEY = 'asd-tour';
  const VERSION = '1';   // raise this to show the tour again after adding a big feature
  const phone = () => matchMedia('(max-width: 760px)').matches;
  const I = {
    hello: '<path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/>',
    live: '<rect x="3" y="6" width="13" height="12" rx="2.5"/><path d="M16 10.5 21 8v8l-5-2.5"/>',
    door: '<rect x="6" y="3" width="12" height="18" rx="1.5"/><circle cx="14.5" cy="12" r="1"/>',
    ask: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4A1.5 1.5 0 0 1 4 14.5z"/><path d="M8.5 8.5h7M8.5 11.5h4.5"/>',
    seen: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c.8-3.8 3.6-6 7-6s6.2 2.2 7 6"/>',
    alert: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20a2 2 0 0 0 4 0"/>',
    car: '<path d="M5 16V11.5L7 7h10l2 4.5V16M4 16h16v2.5H4zM5 11.5h14"/>',
    stats: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
  };

  // Each step: what it is, where to find it, and what to highlight (the first one showing).
  const STEPS = [
    {icon: 'hello', title: 'Welcome to A.S.D Home Security',
      text: "Here's a quick look at the newer features. It takes under a minute.",
      where: 'You can see this again any time from Settings, Updates and look.'},
    {icon: 'live', title: 'Your cameras', target: ['.cam-drop', 'nav [data-tab="live"]'],
      text: "The first screen is just your cameras. Controls and settings under each picture opens everything for that camera. Today has what's happened, with a number when there's something to check."},
    {icon: 'door', title: 'Rooms, doors and windows', target: ['nav [data-tab="doors"]', '#doors-strip', 'nav [data-tab="more"]'],
      text: "Small wireless sensors show how warm each room is. Give each door and window sensor a name too and you'll see at a glance what's open, get an alert with a photo if one opens while everyone's out, and a \"Post's arrived\" alert from the letterbox.",
      where: () => phone() ? 'Tap More, then Sensors.' : 'In the Sensors tab. You can try it with pretend sensors before yours arrive.'},
    {icon: 'ask', title: 'Ask about anything', target: ['.ask-btn'],
      text: 'Ask things like "Was anyone at the door yesterday?" or "When did the post come?" and get the recordings back. A summary of the day arrives at 9pm.'},
    {icon: 'seen', title: "Who's been", target: ['nav [data-tab="seen"]'],
      text: 'Every person and number plate seen, with search. When it asks "Is this Sam?", one tap teaches it to recognise family and friends, so only strangers set off alerts.'},
    {icon: 'alert', title: 'Smarter alerts', target: ['nav [data-tab="smart"]'],
      text: "Give an alert a thumbs up or down and it learns which ones matter to you. When everyone's away, Smart protection can respond by itself, for example turning the lights on.",
      where: 'Choose what it does in Settings, Smart protection.'},
    {icon: 'car', title: 'Car tax and MOT',
      text: "When a car stops on your drive and its number plate is read, you can see its make, tax and MOT. Open the recording and press Car.",
      where: 'Turn it on in Settings, Car tax and MOT.'},
    {icon: 'stats', title: 'Stats and reports', target: ['nav [data-tab="stats"]', 'nav [data-tab="more"]'],
      text: 'Busiest times, hot spots and system health, with a weekly report on Mondays and a monthly security report you can download as a PDF.',
      where: () => phone() ? "Tap More, then Stats." : 'In the Stats tab.'},
    {icon: 'settings', title: 'Settings, light and dark', target: ['nav [data-tab="settings"]', 'nav [data-tab="more"]'],
      text: 'Settings has a search box now, and the options most people never need are tucked under Advanced. The app goes light or dark with your phone, or pick one in Updates and look.'},
  ];

  let el = null, i = 0, onKey = null, onResize = null;

  function visible(sel) {
    const t = document.querySelector(sel);
    if (!t) return null;
    const r = t.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && t.offsetParent !== null ? t : null;
  }

  function open(from) {
    close(true);
    i = from || 0;
    el = document.createElement('div');
    el.className = 'tour';
    el.setAttribute('role', 'dialog'); el.setAttribute('aria-modal', 'true'); el.setAttribute('aria-label', 'Welcome tour');
    el.innerHTML = '<div class="tour-shade"></div><div class="tour-spot hidden"></div><div class="tour-card"></div>';
    document.body.appendChild(el);
    onKey = (e) => {
      if (e.key === 'Escape') close();
      else if (e.key === 'ArrowRight') go(1);
      else if (e.key === 'ArrowLeft') go(-1);
    };
    onResize = () => draw();
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', onResize);
    draw();
  }

  function go(d) {
    const n = i + d;
    if (n < 0) return;
    if (n >= STEPS.length) { close(); return; }
    i = n; draw();
  }

  function draw() {
    if (!el) return;
    const s = STEPS[i];
    const card = el.querySelector('.tour-card'), spot = el.querySelector('.tour-spot');
    const where = typeof s.where === 'function' ? s.where() : s.where;
    const last = i === STEPS.length - 1;
    card.innerHTML = `<button type="button" class="tour-skip">${last ? 'Close' : 'Skip'}</button>
      <div class="tour-icon"><svg viewBox="0 0 24 24" aria-hidden="true">${I[s.icon]}</svg></div>
      <h2>${esc(s.title)}</h2><p>${esc(s.text)}</p>${where ? `<p class="tour-where">${esc(where)}</p>` : ''}
      <div class="tour-foot"><span class="tour-dots" aria-label="Step ${i + 1} of ${STEPS.length}">${STEPS.map((_, k) => `<i class="${k === i ? 'on' : ''}"></i>`).join('')}</span>
        ${i ? '<button type="button" class="tour-back">Back</button>' : ''}
        <button type="button" class="primary tour-next">${last ? 'Done' : i ? 'Next' : "Let's go"}</button></div>`;
    card.querySelector('.tour-skip').onclick = () => close();
    card.querySelector('.tour-next').onclick = () => go(1);
    const back = card.querySelector('.tour-back'); if (back) back.onclick = () => go(-1);
    card.querySelector('.tour-next').focus({preventScroll: true});

    const target = (s.target || []).map(visible).find(Boolean);
    el.classList.toggle('has-spot', !!target);
    spot.classList.toggle('hidden', !target);
    card.classList.remove('center', 'low');
    card.style.left = card.style.top = '';
    if (!target) { card.classList.add('center'); return; }
    const r = target.getBoundingClientRect(), pad = 6;
    Object.assign(spot.style, {left: (r.left - pad) + 'px', top: (r.top - pad) + 'px',
      width: (r.width + pad * 2) + 'px', height: (r.height + pad * 2) + 'px'});
    const vw = window.innerWidth, vh = window.innerHeight;
    if (phone()) {
      // Bottom of the screen, unless the highlight is down there (and not in the tab bar).
      const mid = r.top + r.height / 2;
      card.classList.toggle('low', mid > vh * 0.45 && r.top < vh - 110);
      return;
    }
    const cw = card.offsetWidth, ch = card.offsetHeight, gap = 14;
    let top = r.bottom + gap;
    if (top + ch > vh - 8) top = Math.max(8, r.top - gap - ch);
    let left = Math.min(Math.max(8, r.left + r.width / 2 - cw / 2), vw - cw - 8);
    // A menu down the side: put the card beside it instead.
    if (r.height > 200 || (r.left < 300 && r.top > 100)) { left = Math.min(r.right + gap, vw - cw - 8); top = Math.min(Math.max(8, r.top), vh - ch - 8); }
    card.style.left = left + 'px'; card.style.top = top + 'px';
  }

  function close(quiet) {
    if (!el) return;
    el.remove(); el = null;
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('resize', onResize);
    if (!quiet) { try { localStorage.setItem(KEY, VERSION); } catch (e) { /* private window */ } }
  }

  window.startTour = () => { showTab('live'); if (window.scrollPageTop) window.scrollPageTop(); setTimeout(() => open(0), 50); };
  window.tourOpen = () => !!el;

  // Settings > Updates and look.
  window.tourCard = function () {
    const card = document.createElement('div'); card.className = 'card';
    card.innerHTML = `<h2>Welcome tour</h2>
      <p class="muted small">A quick look at the newer features and where to find them.</p>
      <button type="button" class="tour-again">Show the tour</button>`;
    card.querySelector('.tour-again').onclick = () => window.startTour();
    return card;
  };

  // Once per device, after signing in, when nothing else is open.
  function seen() { try { return localStorage.getItem(KEY) === VERSION; } catch (e) { return true; } }
  function maybeShow(tries) {
    if (seen() || el) return;
    const busy = /#(clip|summary|report|smart|ask|stats)/.test(location.hash) ||
      !$('#player').classList.contains('hidden') || !$('#photo-view').classList.contains('hidden') ||
      $('#tab-live').classList.contains('hidden') || !$('#live .cam, #live .ring-tile, #live > *');
    if (busy) { if (tries < 10) setTimeout(() => maybeShow(tries + 1), 3000); return; }
    open(0);
  }
  // Not the page's load event: a live picture keeps loading for ever, so that may never come.
  setTimeout(() => maybeShow(0), 2500);
})();
