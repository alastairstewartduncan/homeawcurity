'use strict';
// Appearance (dark, light or follow the device), nicer toasts, and a light tap you can feel
// on buttons inside the Android app. The theme itself is applied early by theme.js.

(function () {
  const app = window.HomeCamera;

  // ---------- toasts: one at a time, tap to dismiss (or to open, when given onTap) ----------
  // An alert toast opens its recording when tapped; any toast can be swiped sideways to dismiss.
  window.toast = function (text, onTap) {
    document.querySelectorAll('.toast').forEach(t => t.remove());
    const t = document.createElement('div');
    t.className = 'toast'; t.setAttribute('role', 'status'); t.textContent = text;
    const close = () => { t.classList.add('leaving'); setTimeout(() => t.remove(), 220); };
    if (onTap) {
      t.classList.add('tappable'); t.setAttribute('role', 'button'); t.tabIndex = 0;
      t.addEventListener('click', () => { t.remove(); onTap(); });
      t.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); t.click(); } });
    } else {
      t.addEventListener('click', close);
    }
    let x0 = null, dx = 0;
    t.addEventListener('touchstart', (e) => { x0 = e.touches[0].clientX; dx = 0; t.style.transition = 'none'; }, {passive: true});
    t.addEventListener('touchmove', (e) => {
      if (x0 === null) return;
      dx = e.touches[0].clientX - x0;
      t.style.transform = `translateX(${dx}px)`; t.style.opacity = String(Math.max(0.2, 1 - Math.abs(dx) / 260));
    }, {passive: true});
    t.addEventListener('touchend', (e) => {
      x0 = null; t.style.transition = '';
      if (Math.abs(dx) > 80) { e.preventDefault(); t.style.transform = `translateX(${dx > 0 ? 120 : -120}%)`; t.style.opacity = '0'; setTimeout(() => t.remove(), 200); }
      else { t.style.transform = ''; t.style.opacity = ''; }
    });
    document.body.appendChild(t);
    setTimeout(close, onTap ? 8000 : Math.min(8000, 3000 + text.length * 40));
  };

  // ---------- haptics (Android app only) ----------
  if (app && app.haptic) {
    document.addEventListener('click', e => {
      const b = e.target.closest('button, .chip, label.switch');
      if (!b || b.disabled) return;
      try { app.haptic(b.classList.contains('primary') ? 'confirm' : 'tap'); } catch (_) {}
    }, true);
  }

  // ---------- Settings > Appearance ----------
  window.appearanceCard = function () {
    const card = document.createElement('div'); card.className = 'card';
    const cur = window.asdTheme ? window.asdTheme.get() : 'auto';
    const dev = app ? 'phone' : 'device';
    card.innerHTML = `<h2>Appearance</h2>
      <div class="seg theme-seg" role="radiogroup" aria-label="Appearance">
        <button data-t="auto" role="radio">Match ${dev}</button><button data-t="light" role="radio">Light</button><button data-t="dark" role="radio">Dark</button>
      </div>
      <p class="muted small" style="margin-bottom:0">Match ${dev} goes light or dark with your ${app ? 'phone' : 'computer'}'s own setting.
        Only changes this ${app ? 'phone' : 'browser'}.</p>`;
    const mark = t => card.querySelectorAll('.theme-seg button').forEach(b => {
      b.classList.toggle('active', b.dataset.t === t); b.setAttribute('aria-checked', b.dataset.t === t);
    });
    mark(cur);
    card.querySelectorAll('.theme-seg button').forEach(b => b.addEventListener('click', () => {
      window.asdTheme.set(b.dataset.t); mark(b.dataset.t);
    }));
    return card;
  };
})();
