'use strict';
// Settings > What's new: release notes for every version, newest first, from /api/releasenotes.
// A dot on the Settings tab marks notes you haven't looked at yet, and after an update a toast
// offers to show what changed. Uses $, $$, api, esc, store and toast from app.js.
(function () {
  const SEEN = 'asd-notes-seen';        // newest version whose notes were opened
  const RAN = 'asd-notes-ran';          // version running last time the app was opened
  const KIND = {new: 'New', better: 'Better', fix: 'Fixed'};
  const SHOW = 6;                       // releases shown before "Show older"
  let data = null, loading = null;

  const vkey = (v) => /^\d+(\.\d+)+$/.test(v || '') ? v.split('.').map(Number) : [Infinity];
  function newer(a, b) {   // is version a newer than b?
    const x = vkey(a), y = vkey(b);
    for (let i = 0; i < Math.max(x.length, y.length); i++) {
      const p = x[i] || 0, q = y[i] || 0;
      if (p !== q) return p > q;
    }
    return false;
  }
  function load() {
    if (data) return Promise.resolve(data);
    if (!loading) loading = api('/api/releasenotes').then(d => (data = d)).finally(() => { loading = null; });
    return loading;
  }
  const newest = () => (data && data.releases.length ? data.releases[0].version : '');
  // Never opened What's new before: only the newest release counts as new.
  function seen() {
    const s = store(SEEN);
    if (s) return s;
    return data && data.releases[1] ? data.releases[1].version : '';
  }
  const isNew = (v) => newer(v, seen()) || (vkey(v)[0] === Infinity && v !== seen());

  function dayText(d) {
    if (!d) return '';
    const dt = new Date(d + 'T12:00:00');
    return isNaN(dt) ? d : dt.toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  }

  // ---------- the dot on the Settings tab and the What's new section button ----------
  function markDots() {
    const on = !!data && data.releases.some(r => isNew(r.version));
    $$('nav button[data-tab="settings"], nav button[data-tab="more"], .ms-item[data-tab="settings"], #settings-nav button[data-sec="news"]').forEach(b => b.classList.toggle('has-news', on));
  }
  window.markNotesSeen = function () {
    if (!data || !newest()) return;
    if (newer(newest(), store(SEEN) || '') || !store(SEEN)) store(SEEN, newest());
    markDots();
  };

  // ---------- the card ----------
  function noteHtml(n) {
    return `<li class="rn-note" data-kind="${esc(n.kind)}">
      <span class="rn-kind rn-k-${esc(n.kind)}">${esc(KIND[n.kind] || n.kind)}</span>
      <div class="rn-body"><b class="rn-title">${esc(n.title)}</b>
        ${n.text ? `<p>${esc(n.text)}</p>` : ''}
        ${n.where ? `<p class="rn-where muted small">Where: ${esc(n.where)}</p>` : ''}</div></li>`;
  }

  function draw(card, st) {
    const q = st.q.trim().toLowerCase();
    const releases = data.releases.map(r => ({...r, notes: r.notes.filter(n =>
      (st.kind === 'all' || n.kind === st.kind) &&
      (!q || (n.title + ' ' + n.text + ' ' + n.where + ' ' + r.version).toLowerCase().includes(q)))}))
      .filter(r => r.notes.length);
    const filtering = q || st.kind !== 'all';
    const shown = filtering || st.all ? releases : releases.slice(0, SHOW);
    const list = $('.rn-list', card);
    list.innerHTML = shown.map(r => {
      const fresh = isNew(r.version);
      const here = r.version === data.current;
      return `<section class="rn-release${fresh ? ' fresh' : ''}">
        <h3><span class="rn-ver">${/^\d/.test(r.version) ? 'Version ' : ''}${esc(r.version)}</span>
          <span class="muted small">${esc(dayText(r.date))}</span>
          ${here ? '<span class="pill rn-here">On this PC</span>' : ''}
          ${fresh ? '<span class="rn-new">New to you</span>' : ''}</h3>
        <ul>${r.notes.map(noteHtml).join('')}</ul></section>`;
    }).join('') || `<p class="muted">Nothing matches "${esc(st.q.trim())}".</p>`;
    const more = $('.rn-more', card);
    more.classList.toggle('hidden', filtering || st.all || releases.length <= SHOW);
    more.textContent = `Show ${releases.length - SHOW} older versions`;
  }

  window.releaseNotesCard = async function () {
    const card = document.createElement('div');
    card.className = 'card wide rn-card';
    card.dataset.findTitleOnly = '1';   // Settings search matches its title, not every note
    try { await load(); } catch (e) {
      card.innerHTML = `<h2>Release notes</h2><p class="muted">Not available: ${esc(e.message)}</p>`;
      return card;
    }
    const total = data.releases.reduce((a, r) => a + r.notes.length, 0);
    card.innerHTML = `<h2>Release notes</h2>
      <p class="muted" style="margin-top:0">What each version of A.S.D Home Security added or fixed, newest first.
        ${total} changes so far. You're on <b>${esc(data.current)}</b>.</p>
      <div class="rn-tools">
        <div class="rn-kinds" role="group" aria-label="Show">
          <button type="button" class="chip active" data-kind="all">All</button>
          <button type="button" class="chip" data-kind="new">New</button>
          <button type="button" class="chip" data-kind="better">Better</button>
          <button type="button" class="chip" data-kind="fix">Fixed</button>
        </div>
        <input type="search" class="rn-q" placeholder="Search the notes" aria-label="Search the release notes" autocomplete="off">
      </div>
      <div class="rn-list"></div>
      <button type="button" class="rn-more hidden"></button>`;
    const st = {kind: 'all', q: '', all: false};
    $$('.rn-kinds .chip', card).forEach(b => b.addEventListener('click', () => {
      st.kind = b.dataset.kind;
      $$('.rn-kinds .chip', card).forEach(x => x.classList.toggle('active', x === b));
      draw(card, st);
    }));
    let t = null;
    $('.rn-q', card).addEventListener('input', (e) => {
      clearTimeout(t); t = setTimeout(() => { st.q = e.target.value; draw(card, st); }, 120);
    });
    $('.rn-more', card).addEventListener('click', () => { st.all = true; draw(card, st); });
    draw(card, st);
    return card;
  };

  // Opens Settings at What's new.
  window.openReleaseNotes = function () {
    store('settings-section', 'news');
    settingsSection = 'news';   // app.js keeps the open section here
    if (window.clearSettingsSearch) window.clearSettingsSearch();
    showTab('settings');
    // Once Settings is built, bring the section (and its button on a phone) into view.
    loadSettings().then(() => showSettingsSection('news', true)).catch(() => {});
  };

  // ---------- on start: the dot, and a toast after an update ----------
  async function start() {
    try { await load(); } catch (e) { return; }
    markDots();
    const ran = store(RAN), now = data.current;
    if (now && now !== 'dev') {
      if (ran && ran !== now && newer(now, ran) && data.releases.some(r => isNew(r.version))) {
        toast(`Updated to ${now}. Tap to see what's new.`, window.openReleaseNotes);
      }
      store(RAN, now);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(start, 1500));
  else setTimeout(start, 1500);
})();
