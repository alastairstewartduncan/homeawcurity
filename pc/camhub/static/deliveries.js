'use strict';
// Deliveries card in the Smart tab: when parcels usually come (learnt on the PC from the parcel
// watch), the chance of one today, any parcel waiting now, and the "left out too long" alert
// settings. Needs app.js (api, esc, toast, showTab) and smart.js (loadSmart).
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const when = (iso) => new Date(iso).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  const mins = (m) => m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ' ' + (m % 60) + ' min' : ''}`;

  window.deliveriesCard = function () {
    const card = h(`<div class="card wide smart-card deliveries-card"><h2>Deliveries</h2>
      <div class="dl-body"><p class="muted">Loading…</p></div></div>`);
    fill(card);
    return card;
  };

  async function fill(card) {
    const body = card.querySelector('.dl-body');
    let d;
    try { d = await api('/api/deliveries'); } catch (e) { body.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
    const p = d.patterns || {};
    const s = d.settings;
    let html = `<p style="margin-top:0">${esc(p.text || '')}</p>`;
    if (!p.learning && p.today && p.today.text) html += `<p class="dl-today"><b>Today:</b> ${esc(p.today.text)}</p>`;
    for (const w of d.waiting || []) {
      html += `<div class="dl-waiting">📦 <b>A parcel is waiting</b> at ${esc(w.camera_name)}${w.minutes != null ? `, for ${mins(w.minutes)}` : ''}.
        ${w.picture ? `<img class="parcel-pic" src="${esc(w.picture)}" alt="The parcel">` : ''}</div>`;
    }
    if (!p.learning && p.hours) {
      const max = Math.max(1, ...p.hours);
      const from = Math.min(7, ...p.hours.map((n, i) => n ? i : 24));
      const to = Math.max(20, ...p.hours.map((n, i) => n ? i : 0));
      let bars = '';
      for (let i = from; i <= to; i++) {
        const n = p.hours[i];
        bars += `<div class="dl-bar${i === p.peak_hour ? ' peak' : ''}" title="${String(i).padStart(2, '0')}:00 to ${String(i + 1).padStart(2, '0')}:00: ${n} parcel${n === 1 ? '' : 's'}">
          <i style="height:${Math.round(100 * n / max)}%"></i><span>${i % 3 === 0 ? String(i).padStart(2, '0') : ''}</span></div>`;
      }
      html += `<h3>Time of day</h3><div class="dl-hours" role="img" aria-label="Parcels by hour of the day">${bars}</div>`;
      html += `<h3>Day of the week</h3><div class="dl-days">${DAYS.map((name, i) => {
        const c = Math.round(100 * (p.weekday_chance[i] || 0));
        return `<div class="dl-day" title="A parcel came on ${c}% of ${name}s"><span>${name}</span><b>${c}%</b><i style="width:${c}%"></i></div>`;
      }).join('')}</div>`;
    }
    if ((d.recent || []).length) {
      html += `<h3>Recent parcels</h3><div class="dl-recent">${d.recent.slice(0, 6).map(r => {
        const wait = r.taken ? Math.round((new Date(r.taken) - new Date(r.arrived)) / 60000) : null;
        return `<div>${esc(when(r.arrived))} · ${esc(r.camera_name || '')} <span class="muted">${r.taken
          ? `taken in after ${mins(Math.max(0, wait))}${r.taken_by ? ' by ' + esc(r.taken_by) : ''}` : 'not taken in yet'}</span></div>`;
      }).join('')}</div>`;
    }
    html += `<h3>Left out too long</h3>
      <label class="check"><input type="checkbox" class="dl-left"> Tell me if a parcel is left on the doorstep for too long</label>
      <div class="field"><label>After</label><select class="dl-mins">
        <option value="0">Work it out (now ${mins(d.left_minutes)})</option><option value="15">15 minutes</option><option value="30">30 minutes</option>
        <option value="45">45 minutes</option><option value="60">1 hour</option><option value="90">1½ hours</option>
        <option value="120">2 hours</option><option value="180">3 hours</option><option value="240">4 hours</option></select>
        <div class="hint">Worked out from how long parcels usually wait here before they're taken in.</div></div>
      <label class="check"><input type="checkbox" class="dl-eve"> Remind me if one is still there at <input type="time" class="dl-time"></label>
      <p class="muted small">Needs Parcel watch on (a doorstep drawn above). Parcels are learnt from as they come, on this PC.</p>`;
    body.innerHTML = html;
    const q = (c) => body.querySelector(c);
    q('.dl-left').checked = s.left_alert;
    const sel = q('.dl-mins');
    if (![...sel.options].some(o => o.value === String(s.left_minutes))) sel.add(new Option(mins(s.left_minutes), s.left_minutes));
    sel.value = String(s.left_minutes);
    q('.dl-eve').checked = s.evening_reminder;
    q('.dl-time').value = s.evening_time;
    const save = async () => {
      try {
        await api('/api/deliveries/settings', {method: 'PUT', body: JSON.stringify({
          left_alert: q('.dl-left').checked, left_minutes: parseInt(sel.value, 10) || 0,
          evening_reminder: q('.dl-eve').checked, evening_time: q('.dl-time').value || s.evening_time})});
        toast('Saved');
      } catch (e) { toast('Could not save: ' + e.message); }
    };
    for (const c of ['.dl-left', '.dl-mins', '.dl-eve', '.dl-time']) q(c).addEventListener('change', save);
  }

  // A "parcel left out" notification opens the Smart tab at this card.
  async function openDeliveries() {
    if (!/smart=deliveries/.test(location.hash) || typeof showTab !== 'function') return;
    showTab('smart');
    if (window.loadSmart) await window.loadSmart();
    const c = document.querySelector('.deliveries-card'); if (c) c.scrollIntoView({behavior: 'smooth'});
  }
  window.addEventListener('load', openDeliveries);
  window.addEventListener('hashchange', openDeliveries);
})();
