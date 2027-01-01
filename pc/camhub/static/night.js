'use strict';
// Settings > Cameras: "Sharper night pictures" for each camera (nightmode.py).
// Uses helpers from app.js ($, api, esc, toast).

function shutterText(us) {
  if (!us) return '?';
  const d = Math.round(1e6 / us);
  return `1/${d} s`;
}

window.nightCard = async function (c) {
  const card = document.createElement('div'); card.className = 'card';
  let n;
  try { n = await api(`/api/cameras/${c.id}/night`); } catch (e) { return null; }
  const draw = () => {
    const now = n.camera_now, day = n.day;
    let state;
    if (!n.supported) state = `<p class="warn-text">${esc(n.why_not)}</p>`;
    else if (n.applied) state = `<p><span class="pill ok">Night settings on</span> The camera's slowest shutter is now
        ${esc(shutterText(now && now.MaxExposureTime))}${n.trying ? `, for another ${Math.ceil(n.trying / 60)} min as a try` : ''}.</p>`;
    else state = `<p><span class="pill off">Camera's own settings are on</span>${now && now.MaxExposureTime ?
        ` Slowest shutter ${esc(shutterText(now.MaxExposureTime))}.` : ''}
        ${n.night_vision === true ? ' Its night vision is on now.' : n.night_vision === false ? ' It\'s showing colour (daytime).' : ''}</p>`;
    card.innerHTML = `<h2>Sharper night pictures: ${esc(c.name)}</h2>
      <p class="muted" style="margin-top:0">At night the camera keeps its shutter open longer to gather light, so
        anyone walking past is a blur. This tells it to use a faster shutter at night and puts its own
        settings back by day. Faces and number plates come out sharper; the picture is a little darker and grainier.</p>
      ${state}
      ${n.error ? `<p class="warn-text">${esc(n.error)}</p>` : ''}
      <div class="field"><label for="nt-on-${c.id}">Use sharper night settings</label>
        <input type="checkbox" class="nt-on" id="nt-on-${c.id}" ${n.enabled ? 'checked' : ''} ${n.supported ? '' : 'disabled'}></div>
      <div class="field"><label for="nt-sh-${c.id}">Slowest shutter at night</label>
        <select class="nt-sh" id="nt-sh-${c.id}">${n.shutters.map(s =>
          `<option value="${s.value}">${esc(s.label)}${s.value === 10000 ? ' (recommended)' : s.value === 20000 ? ' (brighter, a little blur)' : s.value <= 5000 ? ' (sharpest, darker)' : ''}</option>`).join('')}</select>
        <div class="hint">Faster is sharper but darker. Try 1/100 s first; if night pictures look too dark, use 1/50 s.</div></div>
      <div class="field"><label for="nt-ct-${c.id}">More contrast at night</label>
        <select class="nt-ct" id="nt-ct-${c.id}">${(n.contrasts || []).map(s =>
          `<option value="${s.value}">${esc(s.label)}</option>`).join('')}</select>
        <div class="hint">Night vision pictures are often grey and hazy, especially in mist or rain. More contrast
          on the camera makes people and edges stand out, in recordings too.</div></div>
      <div class="field"><label for="nt-cl-${c.id}">Clear up grey night pictures here</label>
        <input type="checkbox" class="nt-cl" id="nt-cl-${c.id}" ${n.clearer !== false ? 'checked' : ''}>
        <div class="hint">Brings out detail in the live picture and alert photos when the camera is in black and
          white. Works even when the night settings above are off.</div></div>
      <div class="field"><label for="nt-when-${c.id}">When it's night</label>
        <select class="nt-when" id="nt-when-${c.id}">
          <option value="auto">When the camera's night vision is on (automatic)</option>
          <option value="sun">From dusk to dawn (worked out from your postcode)</option>
          <option value="times">Between set times</option></select>
        <div class="hint nt-sun ${n.when === 'sun' ? '' : 'hidden'}">${n.sun && n.sun.dusk
          ? `Tonight: dusk ${esc(n.sun.dusk)}, dawn ${esc(n.sun.dawn)}. Changes a little every day.`
          : 'Set your postcode in Settings &gt; Your area first. Until then the camera\'s night vision decides.'}</div></div>
      <div class="field nt-times ${n.when === 'times' ? '' : 'hidden'}"><label>From and to</label>
        <span><input type="time" class="nt-from" value="${esc(n.from)}"> to <input type="time" class="nt-to" value="${esc(n.to)}"></span></div>
      ${now && now.Contrast != null ? `<p class="hint">Camera picture now: brightness ${esc(Math.round(now.Brightness ?? 0))},
        contrast ${esc(Math.round(now.Contrast))}, colour ${esc(Math.round(now.ColorSaturation ?? 0))},
        sharpness ${esc(Math.round(now.Sharpness ?? 0))} (normal is 50).</p>` : ''}
      ${n.picture_flat ? `<p class="warn-text">The camera's contrast, colour and sharpness are all at 0, which makes the
        picture flat grey. Press Reset picture to put them back to normal.</p>` : ''}
      <div class="toolbar">
        <button class="nt-try" ${n.supported ? '' : 'disabled'}>Try for 5 minutes</button>
        ${n.applied ? `<button class="nt-back" ${n.supported ? '' : 'disabled'}>Put the camera's own settings back</button>` : ''}
        <button class="nt-reset" ${n.supported ? '' : 'disabled'}>Reset picture to normal</button>
        <button class="primary nt-save">Save</button></div>
      ${day && day.MaxExposureTime ? `<p class="hint">Camera's own settings (put back by day): slowest shutter
        ${esc(shutterText(day.MaxExposureTime))}, ${esc(String(day.Priority || 'auto').replace('LowNoise', 'low noise first').replace('FrameRate', 'frame rate first'))}.</p>` : ''}
      <p class="hint">Trying it in daylight shows no difference, because the camera already uses a fast shutter by day.
        ${c.tapo ? 'The spotlight and night vision mode are under "Tapo features" above.'
          : 'The camera\'s white spotlight can\'t be switched by other programs, so it stays under the camera\'s own control.'}</p>`;
    $('.nt-sh', card).value = String(n.shutter);
    $('.nt-when', card).value = n.when;
    if ($('.nt-ct', card)) $('.nt-ct', card).value = String(n.contrast ?? 75);
    $('.nt-when', card).addEventListener('change', () => {
      $('.nt-times', card).classList.toggle('hidden', $('.nt-when', card).value !== 'times');
      $('.nt-sun', card).classList.toggle('hidden', $('.nt-when', card).value !== 'sun');
    });
    $('.nt-save', card).addEventListener('click', async () => {
      try {
        n = await api(`/api/cameras/${c.id}/night`, {method: 'PUT', body: JSON.stringify({
          enabled: $('.nt-on', card).checked, shutter: Number($('.nt-sh', card).value),
          when: $('.nt-when', card).value, contrast: Number($('.nt-ct', card).value),
          clearer: $('.nt-cl', card).checked, from: $('.nt-from', card).value, to: $('.nt-to', card).value})});
        toast('Night picture settings saved');
        draw();
      } catch (e) { toast('Could not save: ' + e.message); }
    });
    $('.nt-try', card).addEventListener('click', async (ev) => {
      ev.target.disabled = true;
      try { n = await api(`/api/cameras/${c.id}/night/try`, {method: 'POST'}); toast('Night settings on for 5 minutes'); }
      catch (e) { toast(e.message); }
      draw();
    });
    $('.nt-reset', card).addEventListener('click', async (ev) => {
      ev.target.disabled = true;
      try { n = await api(`/api/cameras/${c.id}/night/reset-picture`, {method: 'POST'}); toast('Picture settings back to normal'); }
      catch (e) { toast(e.message); }
      draw();
    });
    if ($('.nt-back', card)) $('.nt-back', card).addEventListener('click', async (ev) => {
      ev.target.disabled = true;
      try { n = await api(`/api/cameras/${c.id}/night/revert`, {method: 'POST'}); toast("Camera's own settings are back"); }
      catch (e) { toast(e.message); }
      draw();
    });
  };
  draw();
  return card;
};
