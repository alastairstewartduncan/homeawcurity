'use strict';
// Settings > Smart home > Ask Alexa: questions like "Alexa, who came today?" answered out loud,
// through a Voice Monkey Flow that opens a link to this app (alexa.py).
// Uses $, $$, api, esc, toast from app.js.
(function () {
  let S = null;
  let base = null;   // which address the links use

  const el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };

  function linkFor(q) {
    const b = (S.bases || []).find(x => x.id === base) || (S.bases || [])[0];
    if (!b || !S.path) return '';
    return b.url + S.path + (q ? '?q=' + encodeURIComponent(q).replace(/%20/g, '+') : '');
  }

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); toast('Link copied, ready to paste into Voice Monkey'); }
    catch (e) { window.prompt('Copy this link', text); }
  }

  function render(card) {
    const on = S.enabled;
    if (!base || !(S.bases || []).some(b => b.id === base)) base = ((S.bases || [])[0] || {}).id || null;
    const site = (S.bases || []).find(b => b.id === 'website');
    card.innerHTML = `<h2>Ask Alexa</h2>
      <p class="muted small">Ask your Echo things like "Alexa, who came today?" or "Alexa, how cold is the garden?" and hear the
        answer. Alexa starts a Voice Monkey Flow, which opens a link to this PC and reads out what it says back.
        The link has its own secret key instead of your password.</p>
      <label class="check"><input type="checkbox" name="enabled"> Answer questions from Alexa</label>
      <div class="al-body ${on ? '' : 'hidden'}">
        <label class="check"><input type="checkbox" name="website"> Answer through the weather website's port too</label>
        <p class="muted small al-sub">Voice Monkey runs on the internet, so it needs an address that reaches this PC.</p>
        <label class="check"><input type="checkbox" name="ai" ${S.ai_available ? '' : 'disabled'}> Word answers with the local AI model</label>
        <p class="muted small al-sub">${S.ai_available ? 'Friendlier, but slower.' : 'Turn on a local AI model in the AI tab first.'}</p>
        ${S.website && site && !S.website_on ? `<p class="warn-box small">The weather website is switched off, so Voice Monkey can't reach the PC
          through it yet. Turn it on in Weather › Weather website, or use your own address.</p>` : ''}
        ${S.website && !site ? `<p class="warn-box small">The weather website has no internet address yet. Set one in Weather › Weather website.</p>` : ''}

        <h3>Try a question</h3>
        <form class="al-try toolbar" autocomplete="off">
          <input name="q" type="text" maxlength="300" placeholder="Who came today?" aria-label="Question">
          ${S.speakers && S.speakers.length ? `<select name="speaker" aria-label="Say it on" title="Also say the answer on this Echo">
            <option value="">Just show it</option>${S.speakers.map(s => `<option value="${esc(s.id)}">Say it on ${esc(s.name)}</option>`).join('')}
          </select>` : ''}
          <button class="primary" type="submit">Ask</button>
        </form>
        <p class="al-answer hidden" aria-live="polite"></p>

        <h3>Links for Voice Monkey</h3>
        ${(S.bases || []).length > 1 ? `<label>Links point to <select name="base">${S.bases.map(b =>
          `<option value="${esc(b.id)}">${esc(b.name)}</option>`).join('')}</select></label>` : ''}
        <div class="al-list"></div>
        <p class="muted small">Your own question works too: put it after <b>?q=</b> with + between the words.
          Add <b>&amp;format=text</b> for plain words instead of JSON.</p>
        <details class="al-how"><summary>How to set it up in Voice Monkey and Alexa</summary>
          <ol class="small">
            <li>Voice Monkey's <b>Web Request</b> step needs its Hobby or Ultimate plan.</li>
            <li>In Voice Monkey, open <b>Flows</b> and press <b>Create Flow</b>. Call it after the question, e.g. "Who came today".</li>
            <li>Add a <b>Web Request</b> step after Start: method <b>GET</b>, paste the question's link above as the URL,
              and turn on <b>Wait for response</b>.</li>
            <li>Add a <b>Speech</b> step after it with the text <code>{WEB_RESPONSE.2.json.speech}</code>
              (2 is the Web Request step's number: use the one Voice Monkey shows). Pick the Echo to speak on.</li>
            <li>Save, then press <b>Trigger</b> to hear it. Click the Start step and note its <b>Request Ref</b> (4 digits).</li>
            <li>In the Alexa app, make a <b>Routine</b>: When <b>you say</b> the phrase shown above, then
              <b>Add action › Custom</b>: <code>ask voice monkey to start flow 1234</code> (with your Request Ref).</li>
          </ol>
          <p class="muted small">Answers come from this PC alone: the visits it logged, the Sonoff's temperature,
            the door sensors and so on. Voice Monkey and Amazon only see the question and the words of the answer.</p>
        </details>
        <div class="toolbar"><button type="button" class="al-newkey" title="The old links stop working straight away">Make a new key</button></div>
        <div class="al-recent"></div>
      </div>`;
    const f = (n) => $(`[name="${n}"]`, card);
    f('enabled').checked = on;
    if (on) {
      f('website').checked = S.website;
      f('ai').checked = S.ai && S.ai_available;
      if (f('base')) f('base').value = base;
    }
    const list = $('.al-list', card);
    if (list) {
      for (const it of S.questions) {
        const link = linkFor(it.q);
        const row = el(`<div class="al-q">
          <div><b>"${esc(it.phrase)}"</b><div class="muted small">${esc(it.what)}</div></div>
          <code class="al-link" title="${esc(link)}">${esc(link)}</code>
          <button type="button" class="al-copy">Copy link</button></div>`);
        $('.al-copy', row).addEventListener('click', () => copy(link));
        list.appendChild(row);
      }
    }
    const recent = $('.al-recent', card);
    if (recent && S.recent && S.recent.length) {
      recent.innerHTML = '<h3>Recently asked</h3>' + S.recent.slice(0, 8).map(r =>
        `<div class="al-rec"><span class="muted small">${esc(r.t.slice(5, 16).replace('T', ' '))}${r.via === 'try' ? ' (tried here)' : ''}</span>
          <b>${esc(r.q)}</b><span>${esc(r.speech)}</span></div>`).join('');
    }
  }

  async function save(card, body) {
    try { S = await api('/api/alexa', {method: 'PUT', body: JSON.stringify(body)}); render(card); toast('Saved'); }
    catch (e) { toast('Could not save: ' + e.message); }
  }

  window.alexaCard = async function () {
    const card = el('<div class="card al-card"></div>');
    try { S = await api('/api/alexa'); } catch (e) { return null; }
    render(card);
    card.addEventListener('change', (ev) => {
      const n = ev.target.name;
      if (n === 'enabled' || n === 'website' || n === 'ai') save(card, {[n]: ev.target.checked});
      else if (n === 'base') { base = ev.target.value; render(card); }
    });
    card.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const form = ev.target, out = $('.al-answer', card);
      const q = $('[name="q"]', form).value.trim();
      const speaker = $('[name="speaker"]', form) ? $('[name="speaker"]', form).value : '';
      out.classList.remove('hidden'); out.textContent = 'Working it out…';
      try {
        const r = await api('/api/alexa/try', {method: 'POST', body: JSON.stringify({q, speaker})});
        out.textContent = '🔊 ' + r.speech + (r.say_error ? `  (Couldn't say it on the Echo: ${r.say_error})` : r.said ? '  (Sent to the Echo)' : '');
      } catch (e) { out.textContent = 'Could not ask: ' + e.message; }
    });
    card.addEventListener('click', async (ev) => {
      if (!ev.target.closest('.al-newkey')) return;
      try { S = await api('/api/alexa/new-key', {method: 'POST'}); render(card); toast('New key made. Paste the new links into Voice Monkey.'); }
      catch (e) { toast('Could not make a new key: ' + e.message); }
    });
    return card;
  };
})();
