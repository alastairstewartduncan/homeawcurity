'use strict';
// The security assistant: ask about what the cameras saw and get the recordings back, the
// evening summary, today's event stories and their settings. Opens from the Ask button in the
// top bar, or "#ask" ("#ask=evening" from the evening summary notification).
// Uses $, api, esc, toast, showTab and goToClipFromLive from app.js. Everything is worked out
// on the PC (assistant.py, stories.py).
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (s, el) => el.querySelector(s);
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4h0A1.5 1.5 0 0 1 4 14.5z"/><path d="M8.5 8.5h7M8.5 11.5h4.5"/></svg>';
  let data = null, wrap = null, busy = false, steps = [];
  let chat = [];
  try { chat = JSON.parse(sessionStorage.getItem('asd-chat') || '[]'); } catch (e) { chat = []; }
  const keep = () => { try { sessionStorage.setItem('asd-chat', JSON.stringify(chat.slice(-30))); } catch (e) { /* private window */ } };

  // The section and the Ask button in the top bar.
  const section = h('<section id="tab-assistant" class="hidden"><div class="assistant" id="assistant"></div></section>');
  $('main').appendChild(section);
  const btn = h(`<button class="tv-btn ghost ask-btn" title="Ask AI about anything in the app" aria-label="Ask AI">${ICON}<span>Ask AI</span></button>`);
  $('.header-right').prepend(btn);
  btn.addEventListener('click', () => open());

  function open(focus) {
    showTab('assistant');
    if (window.scrollPageTop) window.scrollPageTop();
    load(focus);
  }
  window.loadAssistant = load;

  function picture(it) {
    if (it.picture) return it.picture;
    if (it.clip) return `/api/clips/${encodeURIComponent(it.clip)}/thumb?w=320`;
    return null;
  }

  function itemCard(it) {
    const pic = picture(it);
    const card = h(`<button class="as-item${it.clip ? '' : ' no-clip'}" type="button">
      ${pic ? `<img src="${esc(pic)}" alt="" loading="lazy">` : '<span class="as-nopic">' + ICON + '</span>'}
      <span class="as-item-text"><b>${esc(it.title || '')}</b>
        <small>${esc([it.when, it.camera_name].filter(Boolean).join(' · '))}${it.why ? ` · <em>${esc(it.why)}</em>` : ''}</small></span>
    </button>`);
    const img = q('img', card);
    if (img) img.addEventListener('error', () => { img.replaceWith(h('<span class="as-nopic">' + ICON + '</span>')); });
    if (it.clip) card.addEventListener('click', () => goToClipFromLive(it.clip));
    else card.disabled = true;
    return card;
  }

  function renderChat() {
    const list = q('.as-chat', wrap);
    list.innerHTML = '';
    if (!chat.length) {
      const ag = data && data.agent && data.agent.on;
      list.appendChild(h(ag ? `<div class="as-hello">
        <p><b>Ask AI about anything in the app.</b></p>
        <p class="muted">What happened, what's in a recording, people and cars, the settings, how something works,
          PC health and more. For example "What was the man at the door at 2pm carrying?", "Why didn't I get an
          alert last night?" or "How full is the disk?". The AI runs on your PC (${esc(data.agent.model)}), so
          nothing leaves the house.</p></div>` : `<div class="as-hello">
        <p><b>Ask about anything the cameras saw.</b></p>
        <p class="muted">For example "Who came to the door today?", "Show me the van from Tuesday" or
          "When did Sarah last come?". It's all worked out on this PC.</p>
        <p class="muted">Turn on the local AI model on the AI tab and tick "Use it for Ask AI" to ask about anything
          in the app, including what happens in a recording.</p></div>`));
    }
    for (const m of chat) {
      if (m.who === 'me') { list.appendChild(h(`<div class="as-msg me">${esc(m.text)}</div>`)); continue; }
      const msg = h(`<div class="as-msg bot">${String(m.text || '').split(/\n{2,}/).map(p => `<p>${esc(p)}</p>`).join('')}</div>`);
      if (m.steps && m.steps.length) {
        const d = h(`<details class="as-steps"><summary>How I found this${m.seconds ? ` (${Math.round(m.seconds)}s)` : ''}</summary></details>`);
        m.steps.forEach(s => d.appendChild(h(`<p>${esc(s)}</p>`)));
        msg.appendChild(d);
      }
      if (m.items && m.items.length) {
        const items = h('<div class="as-items"></div>');
        m.items.slice(0, 12).forEach(it => items.appendChild(itemCard(it)));
        if (m.items.length > 12) items.appendChild(h(`<p class="muted as-more">and ${m.items.length - 12} more</p>`));
        msg.appendChild(items);
      }
      list.appendChild(msg);
    }
    if (busy) {
      list.appendChild(h('<div class="as-msg bot as-typing"><span></span><span></span><span></span></div>'));
      if (steps.length) {
        const s = h('<div class="as-live-steps"></div>');
        steps.forEach((t, i) => s.appendChild(h(`<p class="${i === steps.length - 1 ? 'now' : 'done'}">${esc(t)}</p>`)));
        list.appendChild(s);
      }
    }
    const last = chat[chat.length - 1];
    const sugg = q('.as-suggest', wrap);
    sugg.innerHTML = '';
    ((last && last.suggestions) || (data && data.suggestions) || []).forEach(s => {
      const b = h(`<button class="chip" type="button">${esc(s)}</button>`);
      b.addEventListener('click', () => ask(s));
      sugg.appendChild(b);
    });
    list.scrollTop = list.scrollHeight;
  }

  async function ask(text) {
    text = String(text || '').trim();
    if (!text || busy) return;
    chat.push({who: 'me', text});
    busy = true; renderChat();
    try {
      if (data && data.agent && data.agent.on) await askAgent(text);
      else {
        const r = await api('/api/assistant/ask', {method: 'POST', body: JSON.stringify({q: text})});
        chat.push({who: 'bot', text: r.answer, items: r.items || [], suggestions: r.suggestions});
      }
    } catch (e) {
      chat.push({who: 'bot', text: "Sorry, that didn't work: " + e.message});
    }
    busy = false; steps = []; keep(); renderChat();
  }

  // The AI agent works through the question on the PC; show what it's doing until it answers.
  async function askAgent(text) {
    const history = chat.slice(0, -1).slice(-6).map(m => ({who: m.who, text: m.text}));
    let j = await api('/api/assistant/agent', {method: 'POST', body: JSON.stringify({q: text, history})});
    const started = Date.now();
    while (!j.done) {
      await new Promise(r => setTimeout(r, 1200));
      try { j = await api('/api/assistant/agent/' + encodeURIComponent(j.id)); }
      catch (e) { if (Date.now() - started > 6 * 60000) throw e; continue; }
      const now = (j.steps || []).map(s => s.text);
      if (now.join('|') !== steps.join('|')) { steps = now; renderChat(); }
    }
    chat.push({who: 'bot', text: j.answer, items: j.items || [], suggestions: j.suggestions,
      steps: (j.steps || []).filter(s => s.tool).map(s => s.text), seconds: j.seconds});
  }

  function eveningCard() {
    const ev = data.evening;
    const card = h(`<div class="card as-evening" id="as-evening">
      <h2>Evening summary</h2>
      <div class="as-ev-body"></div>
      <div class="row as-ev-tools"><button class="as-ev-now" type="button">Today so far</button></div>
    </div>`);
    const body = q('.as-ev-body', card);
    const show = (s, note) => {
      body.innerHTML = '';
      if (!s) { body.appendChild(h(`<p class="muted">The first one comes this evening at ${esc(data.settings.evening.time)}.</p>`)); return; }
      body.appendChild(h(`<p class="as-ev-title"><b>${esc(s.title)}</b>${note ? ` <span class="pill">${esc(note)}</span>` : ''}</p>`));
      (s.lines && s.lines.length ? s.lines : [s.text]).forEach(l => body.appendChild(h(`<p class="as-ev-line">${esc(l)}</p>`)));
      if (s.look && s.look.length) {
        body.appendChild(h('<p class="as-ev-look"><b>Worth a look</b></p>'));
        const items = h('<div class="as-items"></div>');
        s.look.forEach(it => items.appendChild(itemCard(it)));
        body.appendChild(items);
      }
    };
    const label = ev ? (ev.date === new Date().toISOString().slice(0, 10) ? 'Tonight' : fmtDay(ev.date)) : '';
    show(ev, label);
    q('.as-ev-now', card).addEventListener('click', async (e) => {
      e.target.disabled = true;
      try { show(await api('/api/assistant/evening/now', {method: 'POST'}), 'So far today'); }
      catch (err) { toast('Could not make it: ' + err.message); }
      e.target.disabled = false;
    });
    return card;
  }

  function storiesCard() {
    const card = h(`<div class="card as-stories"><h2>Latest stories</h2>
      <p class="muted as-sub">Alerts that belong together, told as one. Your phone gets one notification for each.</p></div>`);
    if (!data.stories.length) {
      card.appendChild(h('<p class="muted">None yet. The next visit will be the first.</p>'));
      return card;
    }
    const items = h('<div class="as-items"></div>');
    data.stories.slice(0, 12).forEach(s => items.appendChild(itemCard({
      title: s.title + (s.open ? ' (still going)' : ''), when: s.when, camera_name: (s.facts && s.facts.cameras || []).join(', '),
      clip: s.clip, picture: s.picture})));
    card.appendChild(items);
    return card;
  }

  function settingsCard() {
    const st = data.settings;
    const card = h(`<div class="card as-settings"><h2>Settings</h2>
      <label class="check"><input type="checkbox" name="stories"> Put alerts that belong together into one story</label>
      <label>A story ends after this long with nothing new
        <select name="gap"><option value="60">1 minute</option><option value="120">2 minutes</option>
          <option value="300">5 minutes</option><option value="600">10 minutes</option></select></label>
      <label class="check"><input type="checkbox" name="evening"> Send an evening summary to the phone</label>
      <label>At <input type="time" name="time" step="60"></label>
    </div>`);
    const f = (n) => q(`[name="${n}"]`, card);
    f('stories').checked = !!st.stories.enabled;
    const gap = f('gap');
    if (![...gap.options].some(o => +o.value === st.stories.gap_seconds)) gap.appendChild(h(`<option value="${st.stories.gap_seconds}">${Math.round(st.stories.gap_seconds / 60 * 10) / 10} minutes</option>`));
    gap.value = String(st.stories.gap_seconds);
    f('evening').checked = !!st.evening.enabled;
    f('time').value = st.evening.time;
    const save = async () => {
      try {
        data.settings = await api('/api/assistant/settings', {method: 'PUT', body: JSON.stringify({
          stories: {enabled: f('stories').checked, gap_seconds: +gap.value},
          evening: {enabled: f('evening').checked, time: f('time').value || st.evening.time}})});
        toast('Saved');
      } catch (e) { toast('Could not save: ' + e.message); }
    };
    card.addEventListener('change', save);
    return card;
  }

  async function load(focus) {
    wrap = $('#assistant');
    try { data = await api('/api/assistant'); } catch (e) { wrap.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
    wrap.innerHTML = '';
    const chatCard = h(`<div class="card as-chat-card">
      <h2>${data.agent && data.agent.on ? 'Ask AI' : 'Ask'}</h2>
      <div class="as-chat" aria-live="polite"></div>
      <div class="as-suggest"></div>
      <form class="as-form" autocomplete="off">
        <input name="q" type="text" maxlength="500" placeholder="${data.agent && data.agent.on ? 'Ask anything about your home or the app' : 'Who came to the door today?'}" aria-label="Your question" enterkeyhint="send">
        <button class="primary" type="submit" aria-label="Ask"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12l16-8-6 16-2.5-6.5z"/></svg></button>
      </form>
      ${chat.length ? '<button class="link as-clear" type="button">Clear chat</button>' : ''}
    </div>`);
    const side = h('<div class="as-side"></div>');
    side.appendChild(eveningCard());
    side.appendChild(storiesCard());
    side.appendChild(settingsCard());
    wrap.appendChild(chatCard);
    wrap.appendChild(side);
    q('.as-form', chatCard).addEventListener('submit', (e) => {
      e.preventDefault();
      const input = q('input', e.target);
      const text = input.value; input.value = '';
      ask(text);
    });
    const clear = q('.as-clear', chatCard);
    if (clear) clear.addEventListener('click', () => { chat = []; keep(); clear.remove(); renderChat(); });
    renderChat();
    if (focus === 'evening') {
      const ev = $('#as-evening');
      if (ev) setTimeout(() => ev.scrollIntoView({block: 'start', behavior: 'smooth'}), 50);
    }
  }

  // "#ask" or "#ask=evening" (the evening summary notification): open it.
  function fromHash() {
    const m = location.hash.match(/^#ask(?:=(\w+))?/);
    if (m) open(m[1]);
  }
  window.addEventListener('hashchange', fromHash);
  fromHash();
})();
