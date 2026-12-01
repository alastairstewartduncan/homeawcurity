'use strict';
// Phone touch: pull down to refresh, and swiping an alert row (right for useful, left to hide).
// Uses $, $$, api, toast, showTab and refreshStatus from app.js.
(function () {
  const coarse = matchMedia('(pointer: coarse)');
  const buzz = (kind) => {
    if (window.HomeCamera && window.HomeCamera.haptic) { try { window.HomeCamera.haptic(kind || 'tick'); } catch (e) {} }
    else if (navigator.vibrate) { try { navigator.vibrate(10); } catch (e) {} }
  };

  // ---------- pull to refresh ----------
  // On phones only <main> scrolls (see pinTabBar in app.js), so a pull starts when it is at the top.
  // Not on the live picture, a recording or a photo: those are dragged to steer, pan or zoom.
  const NO_PULL = '.stage, video, canvas, .video-wrap, .overlay-tools, input, textarea, select, [data-no-pull], ' +
    '.presence-quick, .swipe-row, .tl-track, .tl-scrub';
  const PULL_AT = 70;    // how far to pull (after resistance) before letting go refreshes
  let ind = null;

  function indicator() {
    if (ind) return ind;
    ind = document.createElement('div');
    ind.className = 'ptr'; ind.setAttribute('aria-hidden', 'true');
    ind.innerHTML = '<svg viewBox="0 0 24 24"><path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v4.5h-4.5"/></svg>';
    document.body.appendChild(ind);
    return ind;
  }

  function currentTab() {
    const s = $$('main > section').find(x => !x.classList.contains('hidden'));
    return s ? s.id.replace(/^tab-/, '') : 'live';
  }

  let refreshing = false;
  window.refreshCurrentTab = async function () {
    if (refreshing) return;
    refreshing = true;
    const i = indicator();
    i.classList.add('spin', 'shown'); i.style.transform = '';
    const started = Date.now();
    try {
      showTab(currentTab());
      if (typeof refreshStatus === 'function') await refreshStatus();
    } catch (e) { /* the page shows its own "can't reach the PC" bar */ }
    // Long enough to see that something happened.
    await new Promise(r => setTimeout(r, Math.max(0, 650 - (Date.now() - started))));
    i.classList.remove('spin', 'shown');
    refreshing = false;
  };

  (function pull() {
    const main = $('main');
    if (!main) return;
    let y0 = null, x0 = 0, dist = 0, active = false, armed = false;
    const reset = () => { y0 = null; dist = 0; active = false; armed = false; };
    main.addEventListener('touchstart', (e) => {
      reset();
      if (!coarse.matches || refreshing || e.touches.length !== 1) return;
      if (main.scrollTop > 0 || window.scrollY > 0) return;
      if (e.target.closest && e.target.closest(NO_PULL)) return;
      if (!$('#player').classList.contains('hidden') || !$('#photo-view').classList.contains('hidden')) return;
      y0 = e.touches[0].clientY; x0 = e.touches[0].clientX;
    }, {passive: true});
    main.addEventListener('touchmove', (e) => {
      if (y0 === null) return;
      const dy = e.touches[0].clientY - y0, dx = e.touches[0].clientX - x0;
      if (!active) {
        // Wait to see which way the finger is going: sideways or upwards is not a pull.
        if (Math.abs(dy) < 8 && Math.abs(dx) < 8) return;
        if (dy <= 0 || Math.abs(dx) > dy || main.scrollTop > 0) { reset(); return; }
        active = true;
      }
      e.preventDefault();
      dist = Math.min(120, Math.max(0, dy) * 0.5);   // resistance
      const i = indicator();
      i.classList.add('shown');
      i.style.transform = `translate(-50%, ${dist}px) rotate(${dist * 3}deg)`;
      i.style.opacity = Math.min(1, dist / PULL_AT);
      const now = dist >= PULL_AT;
      if (now !== armed) { armed = now; i.classList.toggle('armed', armed); if (armed) buzz('tick'); }
    }, {passive: false});
    const end = () => {
      if (!active) { reset(); return; }
      const go = armed;
      const i = indicator();
      i.classList.remove('armed'); i.style.opacity = '';
      reset();
      if (go) window.refreshCurrentTab();
      else { i.classList.remove('shown'); i.style.transform = ''; }
    };
    main.addEventListener('touchend', end);
    main.addEventListener('touchcancel', end);
  })();

  // ---------- swipe a row ----------
  // el: the row. opts.right / opts.left: {label, cls, run(), away}. "away" slides the row out
  // (it is being removed); otherwise it springs back. Mouse users keep the row's buttons.
  window.makeSwipeable = function (el, opts) {
    if (!el || el.closest('.swipe-wrap')) return;
    const wrap = document.createElement('div');
    wrap.className = 'swipe-wrap';
    el.parentNode.insertBefore(wrap, el);
    const under = document.createElement('div');
    under.className = 'swipe-under'; under.setAttribute('aria-hidden', 'true');
    under.innerHTML = `<span class="su-right ${opts.right ? opts.right.cls || '' : ''}">${opts.right ? opts.right.label : ''}</span>
      <span class="su-left ${opts.left ? opts.left.cls || '' : ''}">${opts.left ? opts.left.label : ''}</span>`;
    wrap.appendChild(under);
    wrap.appendChild(el);
    el.classList.add('swipe-row');

    let x0 = null, y0 = 0, dx = 0, sideways = null, armed = false;
    const limit = () => Math.max(90, Math.min(160, el.offsetWidth * 0.33));
    el.addEventListener('touchstart', (e) => {
      if (e.touches.length !== 1 || (e.target.closest && e.target.closest('input, select, textarea'))) return;
      x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; sideways = null; armed = false;
      el.style.transition = 'none';
    }, {passive: true});
    el.addEventListener('touchmove', (e) => {
      if (x0 === null) return;
      const mx = e.touches[0].clientX - x0, my = e.touches[0].clientY - y0;
      if (sideways === null) {
        if (Math.abs(mx) < 10 && Math.abs(my) < 10) return;
        sideways = Math.abs(mx) > Math.abs(my) * 1.3;
      }
      if (!sideways) { x0 = null; return; }
      e.preventDefault();
      const side = mx > 0 ? opts.right : opts.left;
      dx = side ? mx : mx / 5;     // a side with nothing on it only gives a little
      el.style.transform = `translateX(${dx}px)`;
      wrap.classList.toggle('to-right', dx > 0);
      wrap.classList.toggle('to-left', dx < 0);
      const now = !!side && Math.abs(dx) >= limit();
      if (now !== armed) { armed = now; wrap.classList.toggle('armed', armed); if (armed) buzz('tick'); }
    }, {passive: false});
    const end = () => {
      if (x0 === null && !armed) { el.style.transform = ''; return; }
      x0 = null;
      el.style.transition = '';
      const side = armed ? (dx > 0 ? opts.right : opts.left) : null;
      wrap.classList.remove('armed');
      if (side && side.away) {
        el.style.transform = `translateX(${dx > 0 ? '' : '-'}110%)`;
        wrap.style.height = wrap.offsetHeight + 'px';
        setTimeout(() => { wrap.classList.add('gone'); }, 180);
        side.run(wrap);
      } else {
        el.style.transform = '';
        if (side) side.run(wrap);
      }
      setTimeout(() => wrap.classList.remove('to-right', 'to-left'), 250);
    };
    el.addEventListener('touchend', end);
    el.addEventListener('touchcancel', end);
    return wrap;
  };

  // A row swiped away, brought back by Undo.
  window.unswipe = function (wrap) {
    if (!wrap) return;
    wrap.classList.remove('gone');
    wrap.style.height = '';
    const row = wrap.querySelector('.swipe-row');
    if (row) row.style.transform = '';
  };
})();
