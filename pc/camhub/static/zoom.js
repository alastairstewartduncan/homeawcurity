'use strict';
// Zoom and pan for recordings and photos: pinch with two fingers (phone) or scroll the mouse
// wheel (PC) to zoom in where you point, drag to look around, and double-tap or double-click to
// go back to the whole picture (or, when not zoomed, to zoom in on that spot).
//
//   const z = makeZoomable(stage, media, {onChange(scale) {}});
//   z.reset(); z.scale(); z.zoomed();
//
// stage: the box that clips the picture; media: the <img> or <video> inside it, filling it with
// object-fit: contain. The picture can't be dragged off the screen: once it is wider (or
// taller) than the stage it always covers it, and while smaller it stays in the middle.
window.makeZoomable = function (stage, media, opts = {}) {
  const MAX = 8;
  let z = 1, ox = 0, oy = 0;
  const pts = new Map();
  let pinch = null, moved = false, lastTap = null;

  // Where the picture really is inside the element (object-fit: contain leaves bars).
  function content() {
    const W = media.clientWidth, H = media.clientHeight;
    const nw = media.naturalWidth || media.videoWidth, nh = media.naturalHeight || media.videoHeight;
    if (!nw || !nh || !W || !H) return {x: 0, y: 0, w: W, h: H};
    const s = Math.min(W / nw, H / nh);
    const w = nw * s, h = nh * s;
    return {x: (W - w) / 2, y: (H - h) / 2, w, h};
  }
  function clamp() {
    const W = stage.clientWidth, H = stage.clientHeight, c = content();
    const fit = (o, size, start, view) => size * z <= view
      ? (view - size * z) / 2 - start * z
      : Math.min(-start * z, Math.max(view - (start + size) * z, o));
    ox = fit(ox, c.w, c.x, W);
    oy = fit(oy, c.h, c.y, H);
  }
  function apply() {
    z = Math.max(1, Math.min(MAX, z));
    if (z <= 1.001) { z = 1; ox = 0; oy = 0; } else clamp();
    media.style.transformOrigin = '0 0';
    media.style.transform = z === 1 ? '' : `translate(${ox}px, ${oy}px) scale(${z})`;
    stage.classList.toggle('zoomed', z > 1);
    if (opts.onChange) opts.onChange(z);
  }
  function zoomAt(nz, cx, cy) {         // keep the point under (cx, cy) where it is
    nz = Math.max(1, Math.min(MAX, nz));
    ox = cx - (cx - ox) * nz / z; oy = cy - (cy - oy) * nz / z; z = nz; apply();
  }
  const local = (x, y) => { const r = stage.getBoundingClientRect(); return [x - r.left, y - r.top]; };
  const onExcluded = (ev) => opts.ignore && ev.target.closest && ev.target.closest(opts.ignore);
  // The video's own controls sit along the bottom: leave those alone while not zoomed.
  const onControls = (ev) => media.tagName === 'VIDEO' && media.controls && z === 1 &&
    ev.clientY > media.getBoundingClientRect().bottom - 64;

  stage.addEventListener('wheel', (ev) => {
    if (onExcluded(ev)) return;
    ev.preventDefault();
    zoomAt(z * (ev.deltaY < 0 ? 1.2 : 1 / 1.2), ...local(ev.clientX, ev.clientY));
  }, {passive: false});

  function toggleAt(x, y) {
    if (z > 1) { z = 1; apply(); } else zoomAt(2.5, ...local(x, y));
  }
  stage.addEventListener('dblclick', (ev) => {
    if (onExcluded(ev) || onControls(ev)) return;
    ev.preventDefault();
    toggleAt(ev.clientX, ev.clientY);
  });

  stage.addEventListener('pointerdown', (ev) => {
    if (onExcluded(ev) || onControls(ev)) return;
    if (ev.pointerType === 'mouse' && ev.button) return;
    pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
    moved = false;
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      pinch = {d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, z};
    }
    // Hold on to the fingers while zooming or looking around, so nothing else reacts.
    if (pts.size === 2 || z > 1) { try { stage.setPointerCapture(ev.pointerId); } catch (e) { /* gone */ } }
  });
  stage.addEventListener('pointermove', (ev) => {
    const p = pts.get(ev.pointerId);
    if (!p) return;
    if (Math.hypot(ev.clientX - p[0], ev.clientY - p[1]) > 2) moved = true;
    if (pts.size >= 2 && pinch) {
      pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
      const [a, b] = [...pts.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      const [cx, cy] = local((a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
      zoomAt(pinch.z * d / pinch.d, cx, cy);
      return;
    }
    if (z > 1 && pts.size === 1) {
      ox += ev.clientX - p[0]; oy += ev.clientY - p[1]; apply();
      ev.preventDefault();
    }
    pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
  });
  const end = (ev) => {
    if (!pts.has(ev.pointerId)) return;
    const wasPinch = pts.size >= 2;
    pts.delete(ev.pointerId);
    if (pts.size < 2) pinch = null;
    // Double-tap on a touch screen (a mouse uses dblclick above).
    if (ev.type === 'pointerup' && ev.pointerType !== 'mouse' && !wasPinch && !moved && !pts.size) {
      const now = Date.now();
      if (lastTap && now - lastTap.t < 320 && Math.hypot(ev.clientX - lastTap.x, ev.clientY - lastTap.y) < 30) {
        lastTap = null;
        toggleAt(ev.clientX, ev.clientY);
      } else lastTap = {t: now, x: ev.clientX, y: ev.clientY};
    }
  };
  stage.addEventListener('pointerup', end);
  stage.addEventListener('pointercancel', end);
  window.addEventListener('resize', apply);
  media.addEventListener('load', apply);
  media.addEventListener('loadedmetadata', apply);

  return {
    reset() { z = 1; apply(); },
    scale: () => z,
    zoomed: () => z > 1,
    // Two fingers or more are down: a pinch, not a swipe.
    busy: () => pts.size > 1 || !!pinch,
    zoomIn() { zoomAt(z * 1.5, stage.clientWidth / 2, stage.clientHeight / 2); },
    zoomOut() { zoomAt(z / 1.5, stage.clientWidth / 2, stage.clientHeight / 2); },
  };
};
