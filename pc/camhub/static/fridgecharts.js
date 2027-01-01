/* Charts for the Beer Fridge and Room Climate apps: plain SVG, a shared tooltip, nothing from outside.
   FC.line(el, opts)    lines (and low-high bands) over time, crosshair tooltip
   FC.bars(el, opts)    bars with a hover tooltip per bar
   FC.heat(el, opts)    a grid of cells (door openings by weekday and hour, the drink matrix)
   FC.gauge(...)        an arc gauge (SVG string)
   FC.spark(...)        a small line (SVG string)
   FC.strip(el, opts)   on/off blocks along a time line (compressor runs) */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const tip = () => document.getElementById('tip');
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function showTip(html, x, y) {
    const t = tip();
    if (!t) return;
    t.innerHTML = html;
    t.classList.add('on');
    const r = t.getBoundingClientRect();
    let left = x + 14, top = y - r.height - 12;
    if (left + r.width > window.innerWidth - 8) left = x - r.width - 14;
    if (top < 8) top = y + 16;
    t.style.left = Math.max(8, left) + 'px';
    t.style.top = top + 'px';
  }
  function hideTip() { const t = tip(); if (t) t.classList.remove('on'); }

  function niceTicks(lo, hi, n) {
    if (!isFinite(lo) || !isFinite(hi)) return [];
    if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
    const raw = (hi - lo) / n;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6));
    return out;
  }

  function size(el, h) {
    const w = Math.max(240, el.clientWidth || el.parentNode.clientWidth || 600);
    return { w, h: h || Math.round(Math.min(300, Math.max(170, w * 0.38))) };
  }

  /* opts: {series:[{name, color, points:[[t,v]], band:[[t,lo,hi]], dash}], x0, x1, fmtX(t), fmtTip(t),
     unit, dp (decimals in the tooltip, 1), h, zero, marks:[[t0,t1]] (shaded spans), refBand:[lo,hi,label], yMin, yMax} */
  function line(el, o) {
    const { w, h } = size(el, o.h);
    const pad = { l: 38, r: 12, t: 12, b: 26 };
    let lo = Infinity, hi = -Infinity, x0 = o.x0, x1 = o.x1;
    o.series.forEach(s => {
      (s.points || []).forEach(p => { if (p[1] != null) { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); } });
      (s.band || []).forEach(p => { if (p[1] != null) { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[2]); } });
    });
    if (o.refBand) { lo = Math.min(lo, o.refBand[0]); hi = Math.max(hi, o.refBand[1]); }
    if (o.yMin != null) lo = Math.min(lo, o.yMin);
    if (o.yMax != null) hi = Math.max(hi, o.yMax);
    if (!isFinite(lo)) { el.innerHTML = '<div class="empty">No readings for this yet.</div>'; return; }
    const span = Math.max(1, hi - lo);
    lo -= span * 0.08; hi += span * 0.08;
    if (x0 == null || x1 == null) {
      x0 = Infinity; x1 = -Infinity;
      o.series.forEach(s => (s.points || []).forEach(p => { x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]); }));
    }
    if (x1 <= x0) x1 = x0 + 1;
    const X = t => pad.l + (t - x0) / (x1 - x0) * (w - pad.l - pad.r);
    const Y = v => pad.t + (hi - v) / (hi - lo) * (h - pad.t - pad.b);
    let svg = `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" class="chart" role="img" aria-label="${esc(o.label || 'Chart')}">`;
    const ticks = niceTicks(lo, hi, 4);
    ticks.forEach(v => {
      svg += `<line x1="${pad.l}" x2="${w - pad.r}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/>` +
        `<text x="${pad.l - 6}" y="${Y(v) + 4}" class="ax" text-anchor="end">${+v.toFixed(1)}${o.unit || ''}</text>`;
    });
    if (o.refBand) {
      svg += `<rect x="${pad.l}" width="${w - pad.l - pad.r}" y="${Y(o.refBand[1])}" height="${Math.max(0, Y(o.refBand[0]) - Y(o.refBand[1]))}" class="refband"/>` +
        `<text x="${w - pad.r - 4}" y="${Y(o.refBand[1]) + 12}" class="ax ref" text-anchor="end">${esc(o.refBand[2] || '')}</text>`;
    }
    (o.marks || []).forEach(m => {
      const a = X(Math.max(x0, m[0])), b = X(Math.min(x1, m[1]));
      if (b > a) svg += `<rect x="${a}" width="${Math.max(1, b - a)}" y="${h - pad.b - 6}" height="5" rx="2" class="runmark"/>`;
    });
    // x labels
    const xt = o.xTicks || autoXTicks(x0, x1, w);
    xt.forEach(t => { svg += `<text x="${X(t)}" y="${h - 8}" class="ax" text-anchor="middle">${esc((o.fmtX || defX)(t, x1 - x0))}</text>`; });
    o.series.forEach(s => {
      if (s.band && s.band.length) {
        const up = s.band.filter(p => p[1] != null).map(p => `${X(p[0]).toFixed(1)},${Y(p[2]).toFixed(1)}`);
        const dn = s.band.filter(p => p[1] != null).reverse().map(p => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`);
        if (up.length) svg += `<polygon points="${up.concat(dn).join(' ')}" fill="${s.color}" opacity=".18"/>`;
      }
    });
    o.series.forEach(s => {
      const segs = [];
      let cur = [];
      let prev = null;
      const gap = o.gap || Infinity;
      (s.points || []).forEach(p => {
        if (p[1] == null || (prev && p[0] - prev[0] > gap)) { if (cur.length) segs.push(cur); cur = []; }
        if (p[1] != null) cur.push(p);
        prev = p;
      });
      if (cur.length) segs.push(cur);
      segs.forEach(sg => {
        svg += `<path d="${sg.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join('')}" class="ln draw" stroke="${s.color}"${s.dash ? ' stroke-dasharray="5 4"' : ''}/>`;
        if (sg.length === 1) svg += `<circle cx="${X(sg[0][0])}" cy="${Y(sg[0][1])}" r="4" fill="${s.color}"/>`;
      });
      const last = (s.points || []).filter(p => p[1] != null).slice(-1)[0];
      if (last && o.dots !== false) svg += `<circle cx="${X(last[0])}" cy="${Y(last[1])}" r="4.5" fill="${s.color}" class="ring"/>`;
    });
    svg += `<line class="cross" x1="0" x2="0" y1="${pad.t}" y2="${h - pad.b}" style="display:none"/>`;
    svg += `<rect class="hit" x="${pad.l}" y="0" width="${w - pad.l - pad.r}" height="${h}" fill="transparent"/></svg>`;
    el.innerHTML = svg;
    const root = el.querySelector('svg');
    const cross = root.querySelector('.cross');
    const move = ev => {
      const r = root.getBoundingClientRect();
      const cx = (ev.touches ? ev.touches[0].clientX : ev.clientX);
      const t = x0 + ((cx - r.left) * (w / r.width) - pad.l) / (w - pad.l - pad.r) * (x1 - x0);
      let rows = '', best = null;
      o.series.forEach(s => {
        let near = null, bd = Infinity;
        (s.points || []).forEach(p => { const d = Math.abs(p[0] - t); if (d < bd && p[1] != null) { bd = d; near = p; } });
        if (!near) return;
        if (!best || Math.abs(near[0] - t) < Math.abs(best - t)) best = near[0];
        const bp = (s.band || []).find(b => b[0] === near[0]);
        rows += `<div><i style="background:${s.color}"></i>${esc(s.name)} <b>${near[1].toFixed(o.dp == null ? 1 : o.dp)}${o.unit || ''}</b>` +
          (bp && bp[1] != null ? ` <span class="muted">${bp[1].toFixed(1)} to ${bp[2].toFixed(1)}</span>` : '') + '</div>';
      });
      if (best == null) return;
      cross.style.display = '';
      cross.setAttribute('x1', X(best)); cross.setAttribute('x2', X(best));
      const extra = o.tipExtra ? o.tipExtra(best) : '';
      showTip(`<div class="tt">${esc((o.fmtTip || defTip)(best))}</div>${rows}${extra}`, cx, (ev.touches ? ev.touches[0].clientY : ev.clientY));
    };
    root.addEventListener('mousemove', move);
    root.addEventListener('touchmove', move, { passive: true });
    root.addEventListener('mouseleave', () => { cross.style.display = 'none'; hideTip(); });
    root.addEventListener('touchend', () => { setTimeout(() => { cross.style.display = 'none'; hideTip(); }, 1500); });
  }

  function autoXTicks(x0, x1, w) {
    const n = Math.max(2, Math.min(7, Math.floor(w / 90)));
    const span = x1 - x0;
    const out = [];
    if (span <= 2 * 86400) {
      const step = [3600, 7200, 10800, 21600].find(s => span / s <= n) || 21600;
      for (let t = Math.ceil(x0 / step) * step; t <= x1; t += step) out.push(t);
    } else {
      const day = 86400;
      const step = [1, 2, 7, 14, 30.5, 61, 91.5].map(d => d * day).find(s => span / s <= n) || 91.5 * day;
      for (let t = x0; t <= x1; t += step) out.push(t);
    }
    return out;
  }
  function defX(t, span) {
    const d = new Date(t * 1000);
    if (span <= 2 * 86400) return d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
    if (span <= 40 * 86400) return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
    return d.toLocaleDateString('en-GB', { month: 'short' });
  }
  function defTip(t) {
    return new Date(t * 1000).toLocaleString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  }

  /* opts: {data:[[label, value, tipText?]], color, h, fmt(v), highlight: index, labelEvery} */
  function bars(el, o) {
    const { w, h } = size(el, o.h || 150);
    const pad = { l: 30, r: 6, t: 10, b: 22 };
    const data = o.data || [];
    if (!data.length) { el.innerHTML = '<div class="empty">Nothing yet.</div>'; return; }
    const max = Math.max(1, ...data.map(d => d[1] || 0));
    const top = niceTicks(0, max, 3).filter(v => o.fractions || Number.isInteger(v));
    const hiV = Math.max(max, top[top.length - 1] || max);
    const bw = (w - pad.l - pad.r) / data.length;
    const gap = Math.min(2, bw * 0.2);
    const Y = v => pad.t + (1 - v / hiV) * (h - pad.t - pad.b);
    let svg = `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" class="chart" role="img" aria-label="${esc(o.label || 'Bar chart')}">`;
    top.forEach(v => { svg += `<line x1="${pad.l}" x2="${w - pad.r}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/><text x="${pad.l - 5}" y="${Y(v) + 4}" class="ax" text-anchor="end">${(o.fmtAxis || (x => x))(v)}</text>`; });
    const every = o.labelEvery || Math.ceil(data.length / Math.max(1, Math.floor(w / 46)));
    data.forEach((d, i) => {
      const x = pad.l + i * bw + gap / 2, bh = Math.max(d[1] ? 2 : 0, (h - pad.t - pad.b) - (Y(d[1] || 0) - pad.t));
      const col = typeof o.color === 'function' ? o.color(d, i) : (o.highlight === i ? (o.hiColor || '#ffcf4a') : (o.color || '#2e9ad0'));
      const r = Math.min(4, (bw - gap) / 2);
      if (bh > 0) svg += `<path d="${barPath(x, h - pad.b - bh, bw - gap, bh, r)}" fill="${col}" class="bar grow" style="animation-delay:${Math.min(0.6, i * 0.01)}s"/>`;
      svg += `<rect class="bhit" data-i="${i}" x="${pad.l + i * bw}" y="${pad.t}" width="${bw}" height="${h - pad.t - pad.b}" fill="transparent"/>`;
      if (i % every === 0) svg += `<text x="${x + (bw - gap) / 2}" y="${h - 7}" class="ax" text-anchor="middle">${esc(d[3] != null ? d[3] : d[0])}</text>`;
    });
    svg += '</svg>';
    el.innerHTML = svg;
    el.querySelectorAll('.bhit').forEach(r => {
      const show = ev => {
        const d = data[+r.dataset.i];
        const p = ev.touches ? ev.touches[0] : ev;
        showTip(d[2] || `<div class="tt">${esc(d[0])}</div><b>${(o.fmt || (x => x))(d[1] || 0)}</b>`, p.clientX, p.clientY);
      };
      r.addEventListener('mousemove', show);
      r.addEventListener('touchstart', show, { passive: true });
      r.addEventListener('mouseleave', hideTip);
    });
  }
  function barPath(x, y, w, h, r) {
    r = Math.max(0, Math.min(r, h, w / 2));
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }

  /* opts: {rows:[label], cols:[label], values:[[v]], color(v, max) -> css, tip(r, c, v) -> html, colEvery, cell} */
  function heat(el, o) {
    const rows = o.rows, cols = o.cols;
    const max = Math.max(1, ...o.values.flat().filter(v => v != null));
    const every = o.colEvery || 1;
    let html = `<div class="heat" style="--cols:${cols.length}"><div class="hcorner"></div>`;
    cols.forEach((c, j) => { html += `<div class="hcol">${j % every === 0 ? esc(c) : ''}</div>`; });
    rows.forEach((r, i) => {
      html += `<div class="hrow">${esc(r)}</div>`;
      cols.forEach((c, j) => {
        const v = o.values[i][j];
        html += `<div class="hcell${o.mark && o.mark(i, j) ? ' mark' : ''}" data-i="${i}" data-j="${j}" style="background:${o.color(v, max, i, j)}">${o.cell ? o.cell(v, i, j) : ''}</div>`;
      });
    });
    html += '</div>';
    el.innerHTML = html;
    el.querySelectorAll('.hcell').forEach(c => {
      const show = ev => { const p = ev.touches ? ev.touches[0] : ev; showTip(o.tip(+c.dataset.i, +c.dataset.j, o.values[+c.dataset.i][+c.dataset.j]), p.clientX, p.clientY); };
      c.addEventListener('mousemove', show);
      c.addEventListener('touchstart', show, { passive: true });
      c.addEventListener('mouseleave', hideTip);
    });
  }

  /* An arc gauge: value in [lo, hi]; optional coloured zone [zlo, zhi]. Returns SVG text. */
  function gauge(v, lo, hi, opt) {
    opt = opt || {};
    const W = opt.size || 220, cx = W / 2, cy = W / 2, R = W / 2 - 16, a0 = -220, a1 = 40;
    const ang = x => a0 + (Math.max(lo, Math.min(hi, x)) - lo) / (hi - lo) * (a1 - a0);
    const pt = (a, r) => [cx + r * Math.cos(a * Math.PI / 180), cy + r * Math.sin(a * Math.PI / 180)];
    const arc = (b0, b1, r) => { const p0 = pt(b0, r), p1 = pt(b1, r); return `M${p0[0]},${p0[1]}A${r},${r} 0 ${b1 - b0 > 180 ? 1 : 0} 1 ${p1[0]},${p1[1]}`; };
    let s = `<svg viewBox="0 0 ${W} ${W * 0.86}" class="gauge" role="img" aria-label="${esc(opt.label || '')}">`;
    s += `<defs><linearGradient id="${opt.id || 'g'}" x1="0" x2="1"><stop offset="0" stop-color="${opt.c0 || '#2e9ad0'}"/><stop offset="1" stop-color="${opt.c1 || '#ffcf4a'}"/></linearGradient></defs>`;
    s += `<path d="${arc(a0, a1, R)}" class="gtrack" stroke-width="${opt.thick || 14}"/>`;
    if (opt.zone) s += `<path d="${arc(ang(opt.zone[0]), ang(opt.zone[1]), R + (opt.thick || 14) / 2 + 5)}" class="gzone"/>`;
    if (v != null) s += `<path d="${arc(a0, ang(v), R)}" stroke="url(#${opt.id || 'g'})" stroke-width="${opt.thick || 14}" class="gval"/>`;
    (opt.ticks || []).forEach(t => { const p = pt(ang(t), R - 20); s += `<text x="${p[0]}" y="${p[1] + 4}" class="ax" text-anchor="middle">${t}</text>`; });
    if (v != null && opt.needle) {
      const p = pt(ang(v), R - 6);
      s += `<line x1="${cx}" y1="${cy}" x2="${p[0]}" y2="${p[1]}" class="needle"/><circle cx="${cx}" cy="${cy}" r="7" class="hub"/>`;
    }
    s += `<text x="${cx}" y="${cy + (opt.needle ? 44 : 10)}" class="gnum" text-anchor="middle">${v == null ? '–' : esc(opt.text != null ? opt.text : v)}</text>`;
    if (opt.sub) s += `<text x="${cx}" y="${cy + (opt.needle ? 64 : 32)}" class="gsub" text-anchor="middle">${esc(opt.sub)}</text>`;
    return s + '</svg>';
  }

  function spark(points, color, w, h, lo, hi) {
    w = w || 160; h = h || 40;
    const pts = (points || []).filter(p => p[1] != null);
    if (pts.length < 2) return `<svg viewBox="0 0 ${w} ${h}" class="spark"></svg>`;
    const x0 = pts[0][0], x1 = pts[pts.length - 1][0];
    let a = lo != null ? lo : Math.min(...pts.map(p => p[1])), b = hi != null ? hi : Math.max(...pts.map(p => p[1]));
    if (b - a < 0.5) { a -= 0.25; b += 0.25; }
    const X = t => 2 + (t - x0) / Math.max(1, x1 - x0) * (w - 4), Y = v => 3 + (b - v) / (b - a) * (h - 6);
    const d = pts.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join('');
    return `<svg viewBox="0 0 ${w} ${h}" class="spark" preserveAspectRatio="none"><path d="${d}L${X(x1)} ${h}L${X(x0)} ${h}Z" fill="${color}" opacity=".15"/><path d="${d}" stroke="${color}" class="ln"/></svg>`;
  }

  /* On/off blocks: opts {x0, x1, spans:[[t0, t1, tipHtml, cls]], h, fmtX} */
  function strip(el, o) {
    const { w } = size(el, 60);
    const h = o.h || 56, pad = { l: 8, r: 8 };
    const X = t => pad.l + (t - o.x0) / (o.x1 - o.x0) * (w - pad.l - pad.r);
    let s = `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" class="chart"><rect x="${pad.l}" y="8" width="${w - pad.l - pad.r}" height="${h - 30}" rx="6" class="striptrack"/>`;
    o.spans.forEach((sp, i) => {
      const a = X(Math.max(o.x0, sp[0])), b = X(Math.min(o.x1, sp[1]));
      s += `<rect data-i="${i}" x="${a}" y="8" width="${Math.max(1.5, b - a)}" height="${h - 30}" rx="2" class="stripon ${sp[3] || ''}"/>`;
    });
    autoXTicks(o.x0, o.x1, w).forEach(t => { s += `<text x="${X(t)}" y="${h - 6}" class="ax" text-anchor="middle">${esc(defX(t, o.x1 - o.x0))}</text>`; });
    el.innerHTML = s + '</svg>';
    el.querySelectorAll('.stripon').forEach(r => {
      const show = ev => { const p = ev.touches ? ev.touches[0] : ev; showTip(o.spans[+r.dataset.i][2], p.clientX, p.clientY); };
      r.addEventListener('mousemove', show);
      r.addEventListener('touchstart', show, { passive: true });
      r.addEventListener('mouseleave', hideTip);
    });
  }

  window.FC = { line, bars, heat, gauge, spark, strip, showTip, hideTip, esc };
})();
