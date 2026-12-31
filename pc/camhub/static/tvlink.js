// Settings > Away from home and TV > TV app: link a TV with the code it shows, see and remove linked TVs,
// and get the Samsung TV app files (tvapps.py).
(() => {
  'use strict';
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  const INSTALLER = 'https://github.com/Jellyfin2Samsung/Samsung-Jellyfin-Installer/releases/latest';
  const when = t => new Date(t * 1000).toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});

  window.tvAppsCard = async function () {
    let d = await api('/api/tvapps');
    const card = document.createElement('div');
    card.className = 'card tvapps';
    card.innerHTML = `<h2>TV app</h2>
      <p class="muted" style="margin-top:0">Three apps made for a TV remote: Home Security, Weather and the Beer Fridge.</p>
      <form class="toolbar tvcode"><input name="code" inputmode="numeric" autocomplete="off" maxlength="7" placeholder="Code on the TV" aria-label="The code on the TV" style="width:11em;padding:8px 12px;border:1px solid var(--line);border-radius:10px;background:var(--panel-2)">
        <button class="primary">Link TV</button></form>
      <div class="tvs"></div>
      <h3>In the TV's web browser</h3>
      <p>Nothing to install. Open one of these on the TV and type its code above:</p>
      <p><code class="a1"></code><br><code class="a2"></code><br><code class="a3"></code></p>
      <details><summary>As an app on a Samsung TV</summary>
        <p class="muted">Samsung only lets a home-made app on after the TV is told to accept it, so this takes about 20 minutes, once. If this TV already has another home-made app, such as A.S.D. Sounds DJ, skip steps 2 and 3. After that the apps update along with this PC.</p>
        <ol style="padding-left:1.3em">
          <li>On this PC, save the app files you want: <a href="/api/tvapps/home.wgt" download>Home Security</a>, <a href="/api/tvapps/weather.wgt" download>Weather</a> and <a href="/api/tvapps/fridge.wgt" download>Beer Fridge</a>.</li>
          <li>On the TV, open <b>Apps</b> and type <b>12345</b> on the remote (on a remote without numbers, press the 123 button first). Turn <b>Developer mode</b> on and enter this PC's address, <code class="ip"></code>.</li>
          <li>Unplug the TV for 15 seconds, then turn it back on. Leave Developer mode on: turning it off removes the apps.</li>
          <li>On this PC, get <a href="${INSTALLER}" target="_blank" rel="noopener">Apps2Samsung</a>, a free, open source installer that isn't made by Samsung or by us. Choose your TV and <b>Custom WGT</b>, pick each file and install it. TVs from 2023 on, and some older ones that have been updated, also need you to sign in with a Samsung account.</li>
          <li>Open each app on the TV and type its code above.</li>
        </ol></details>`;
    const q = s => card.querySelector(s);
    const base = d.address || location.origin;
    q('.a1').textContent = base + '/tv/home';
    q('.a2').textContent = base + '/tv/weather';
    q('.a3').textContent = base + '/tv/fridge';
    q('.ip').textContent = base.replace(/^https?:\/\//, '').replace(/:\d+$/, '');
    const draw = () => {
      q('.tvs').innerHTML = d.tvs.map(t => `<div class="toolbar" style="justify-content:space-between"><span><b>${esc(t.name)}</b> <span class="muted">linked ${when(t.added)}, last used ${when(t.seen)}</span></span>
        <button data-id="${esc(t.id)}">Remove</button></div>`).join('') || '<p class="muted">No TV is linked yet.</p>';
    };
    q('form').addEventListener('submit', async ev => {
      ev.preventDefault();
      const input = q('input');
      if (input.value.replace(/\D/g, '').length !== 6) { toast('Type the six numbers shown on the TV'); return; }
      try {
        const tv = await api('/api/tvapps/link', {method: 'POST', body: JSON.stringify({code: input.value})});
        input.value = '';
        toast(`${tv.name} is linked. The TV carries on by itself.`);
        d = await api('/api/tvapps');
        draw();
      } catch (e) { toast(e.message); }
    });
    q('.tvs').addEventListener('click', async ev => {
      const b = ev.target.closest('button'); if (!b) return;
      try { await api('/api/tvapps/' + b.dataset.id, {method: 'DELETE'}); d = await api('/api/tvapps'); draw(); toast('TV removed'); }
      catch (e) { toast(e.message); }
    });
    draw();
    return card;
  };
})();
