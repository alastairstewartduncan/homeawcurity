'use strict';
// Tidier Settings: a search box that looks through every section at once, and the options most
// people never touch tucked under "Advanced" at the bottom of each section (and "More options"
// inside the motion cards). app.js calls window.tidySettings each time it builds Settings.
// Uses $, $$ and esc from app.js.
(function () {
  const ADV_KEY = 'asd-adv-open';

  // Cards that only some people need. Matched against the start of the card's title.
  const ADVANCED = [
    'Sharper night pictures', 'Health alerts', "What's normal", 'Fewer false alarms',
    'Night summary', 'Day timelapse', 'Find by description',
  ];
  // Inside "Motion: <camera>": the fine-tuning numbers. The switch and sensitivity stay in view.
  const ADVANCED_MOTION = ['min_area_percent', 'person_confidence', 'pre_seconds', 'post_seconds', 'max_clip_minutes'];

  // Other words people might type for a card, so "dark mode" finds Appearance.
  const WORDS = {
    'Appearance': 'theme dark light mode colour color night look match phone',
    'Updates': 'version upgrade install new download',
    'About': 'version build',
    'Cameras': 'ip address login password add camera rtsp onvif find stream',
    'Motion': 'sensitivity detection record recording zones ignore areas person people pre post clip length',
    'Privacy': 'mask cover hide blank neighbour',
    'Storage': 'disk space delete keep days retention full free',
    'Shrink older recordings': 'disk space smaller compress size save shrink quality keep star',
    'Back up everything': 'full backup export settings history temperature password usb onedrive google drive',
    'Restore a backup': 'import reinstall new computer move pc raspberry pi linux undo',
    'Off-site backup': 'copy nas drive folder network',
    'Away from home': 'remote internet outside port https pair phone router',
    'Home and away': 'presence location geofence phone',
    'Automatic response': 'away lights alexa switch',
    'Ring doorbell': 'door bell ring',
    'Your area': 'postcode crime police burglary weather met office warning wind frost flood sunrise sunset dusk dawn',
    'Car tax and MOT': 'vehicle dvla dvsa plate number tax mot recall recalls safety',
    'Cars and vans': 'vehicle dvla dvsa plate number tax mot recall van company companies house business trader',
    'Company check (vans)': 'van company companies house business trader builder plumber writing name waste carrier licence license register rubbish clearance skip fly tipping cbdu environment agency',
    'Tapo features': 'spotlight light siren alarm privacy night vision colour infrared led volume talk speaker restart tp-link c320ws',
    'Smart home': 'sonoff alexa voice monkey switch lights garden',
    'Ask Alexa': 'alexa echo voice monkey speak question answer who came garden temperature',
    'Show on TV': 'tv television cast chromecast',
    'Watch on TV': 'tv television cast chromecast',
    'TV app': 'tv television samsung frame tizen link code weather beer fridge',
    'Release notes': "what's new whats changes changelog new features version history",
  };

  const advOpen = () => { try { return localStorage.getItem(ADV_KEY) === '1'; } catch (e) { return false; } };
  const setAdvOpen = (v) => { try { localStorage.setItem(ADV_KEY, v ? '1' : '0'); } catch (e) { /* private window */ } };
  const titleOf = (card) => { const h = card.querySelector(':scope > h2'); return h ? h.textContent.trim() : ''; };
  const norm = (t) => (t || '').toLowerCase().replace(/[’']/g, "'").replace(/\s+/g, ' ');

  // ---------- the search box (made once, kept across rebuilds) ----------
  let box = null, input = null, empty = null, query = '', before = null;
  function searchBox() {
    if (box) return box;
    box = document.createElement('div');
    box.className = 'settings-find';
    box.innerHTML = `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg>
      <input type="search" placeholder="Search settings" aria-label="Search settings" autocomplete="off" enterkeyhint="search">
      <button type="button" class="find-clear hidden" aria-label="Clear search" title="Clear"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>`;
    input = box.querySelector('input');
    let t = null;
    input.addEventListener('input', () => { clearTimeout(t); t = setTimeout(() => find(input.value), 120); });
    input.addEventListener('keydown', (e) => { if (e.key === 'Escape') { clear(); input.blur(); } });
    box.querySelector('.find-clear').addEventListener('click', () => { clear(); input.focus(); });
    return box;
  }
  function clear() { input.value = ''; find(''); }
  window.clearSettingsSearch = () => { if (input && input.value) clear(); };

  // ---------- Advanced groups ----------
  function tuckAdvanced(pane) {
    const cards = $$(':scope > .card', pane).filter(c => ADVANCED.some(a => titleOf(c).startsWith(a)));
    if (!cards.length) return;
    const d = document.createElement('details');
    d.className = 'adv-group';
    d.open = advOpen();
    const names = cards.map(c => titleOf(c).replace(/:.*$/, ''));
    const uniq = names.filter((n, i) => names.indexOf(n) === i);
    d.innerHTML = `<summary><span class="adv-title">Advanced</span>
      <span class="muted small adv-list">${esc(uniq.join(', '))}</span></summary><div class="settings adv-cards"></div>`;
    const inner = d.querySelector('.adv-cards');
    cards.forEach(c => inner.appendChild(c));
    d.addEventListener('toggle', () => { if (!query) setAdvOpen(d.open); });
    pane.appendChild(d);
  }

  function tuckMotion(card) {
    if (card.querySelector('.adv-fields')) return;
    const fields = ADVANCED_MOTION
      .map(k => $$(':scope > .field', card).find(f => { const i = f.querySelector('input'); return i && i.id.endsWith('-' + k); }))
      .filter(Boolean);
    if (!fields.length) return;
    const d = document.createElement('details');
    d.className = 'adv-fields';
    d.innerHTML = '<summary>More options</summary>';
    fields[0].before(d);
    fields.forEach(f => d.appendChild(f));
  }

  window.tuckMotion = tuckMotion;

  // ---------- searching ----------
  function words(card) {
    if (!card.dataset.findWords) {
      const t = titleOf(card);
      const key = Object.keys(WORDS).find(k => t.startsWith(k));
      card.dataset.findWords = key ? WORDS[key] : ' ';
    }
    // Release notes would match almost any word, so only their title and other names count.
    if (card.dataset.findTitleOnly) return norm(titleOf(card) + ' ' + card.dataset.findWords);
    const extra = $$('input[placeholder], input[aria-label], button[title]', card)
      .map(el => (el.placeholder || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.title || '')).join(' ');
    return norm(card.textContent + ' ' + card.dataset.findWords + ' ' + extra);
  }

  function find(q) {
    const wrap = $('#settings'); if (!wrap) return;
    q = norm(q).trim();
    const was = query; query = q;
    if (box) box.querySelector('.find-clear').classList.toggle('hidden', !q);
    const shell = wrap.closest('.settings-shell');
    if (!q) {
      if (was) { endSearch(wrap); window.showSettingsSection(before || 'cameras'); }
      return;
    }
    if (!was) {
      const act = $('#settings-nav button.active');
      before = act ? act.dataset.sec : before;
      $$('details', wrap).forEach(d => { d.dataset.findOpen = d.open ? '1' : '0'; });
    }
    shell.classList.add('searching');
    const terms = q.split(' ');
    let total = 0;
    for (const pane of $$('.settings-pane', wrap)) {
      let hits = 0, best = false;
      for (const card of $$('.card', pane)) {
        if (card.parentElement.closest('.card')) continue;   // a card inside a card is searched with it
        const text = words(card);
        const ok = terms.every(w => text.includes(w));
        card.classList.toggle('find-miss', !ok);
        if (ok) hits++;
        // A match in a card's title or its other names ("dark mode" for Appearance) puts its section first.
        if (ok && terms.every(w => norm(titleOf(card) + ' ' + card.dataset.findWords).includes(w))) best = true;
        // Open "More options" when the match is inside it.
        $$('details.adv-fields', card).forEach(d => { d.open = ok && terms.every(w => norm(d.textContent).includes(w)) ? true : d.dataset.findOpen === '1'; });
      }
      $$('details.adv-group', pane).forEach(d => {
        const any = $$('.card', d).some(c => !c.classList.contains('find-miss'));
        d.classList.toggle('find-miss', !any);
        d.open = any || d.dataset.findOpen === '1';
      });
      pane.classList.toggle('hidden', !hits);
      pane.classList.toggle('find-top', best);
      total += hits;
    }
    $$('#settings-nav button').forEach(b => { b.classList.remove('active'); b.setAttribute('aria-selected', 'false'); });
    if (!empty) { empty = document.createElement('div'); empty.className = 'card wide muted find-empty'; }
    if (total) empty.remove();
    else {
      empty.textContent = `No settings match "${input.value.trim()}". Try a shorter word, such as "alert" or "disk".`;
      wrap.prepend(empty);
    }
  }

  function endSearch(wrap) {
    query = '';
    if (input) input.value = '';
    if (box) box.querySelector('.find-clear').classList.add('hidden');
    wrap.closest('.settings-shell').classList.remove('searching');
    $$('.find-miss', wrap).forEach(el => el.classList.remove('find-miss'));
    $$('.find-top', wrap).forEach(el => el.classList.remove('find-top'));
    $$('details[data-find-open]', wrap).forEach(d => { d.open = d.dataset.findOpen === '1'; delete d.dataset.findOpen; });
    if (empty) empty.remove();
  }

  // ---------- called by app.js after each build ----------
  window.tidySettings = function (wrap) {
    const nav = $('#settings-nav');
    const shell = wrap.closest('.settings-shell');
    // The search box and the section menu share the side column on a PC.
    let side = $('.settings-side', shell);
    if (!side) {
      side = document.createElement('div'); side.className = 'settings-side';
      nav.before(side); side.appendChild(nav);
    }
    if (!side.contains(searchBox())) side.prepend(box);
    for (const pane of $$('.settings-pane', wrap)) tuckAdvanced(pane);
    $$('.card', wrap).forEach(c => { if (c.querySelector('.save-motion')) tuckMotion(c); });
    // Picking a section from the menu ends a search.
    $$('button', nav).forEach(b => b.addEventListener('click', () => { if (query) endSearch(wrap); }, true));
    if (query) { const q = input.value; query = ''; find(q); }
  };
})();
