'use strict';
// The AI tab: AI sources (provider + model), skills, agents, AI drafting and the activity list.
// Uses $, $$, api, esc and toast from app.js.

let aiData = null;

function el(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function busy(btn, text) { const old = btn.textContent; btn.disabled = true; btn.textContent = text; return () => { btn.disabled = false; btn.textContent = old; }; }
function fmtWhen(iso) {
  const d = new Date(iso); if (isNaN(d)) return iso || '';
  const today = new Date().toDateString() === d.toDateString();
  return d.toLocaleString([], today ? {hourCycle: 'h23', hour: '2-digit', minute: '2-digit'} : {day: 'numeric', month: 'short', hourCycle: 'h23', hour: '2-digit', minute: '2-digit'});
}

async function loadAi() {
  const wrap = $('#ai'); if (!wrap) return;
  try { aiData = await api('/api/ai'); } catch (e) { wrap.innerHTML = `<div class="card">${esc(e.message)}</div>`; return; }
  wrap.innerHTML = '';
  wrap.append(localCard(), createCard(), agentsCard(), skillsCard(), sourcesCard(), await recordingsCard(), activityCard());
}
window.loadAi = loadAi;

function sourceName(id) {
  if (!id) { const d = aiData.sources.find(s => s.id === aiData.default_source) || aiData.sources[0]; return d ? `Default (${d.name})` : 'Default'; }
  const s = aiData.sources.find(x => x.id === id); return s ? s.name : 'Default';
}
function needSource() {
  if (aiData.sources.length) return false;
  toast('Add an AI source first, under AI sources below.');
  const s = $('#ai-sources'); if (s) s.scrollIntoView({behavior: 'smooth'});
  return true;
}

// ---------- local AI model (Ollama on this PC) ----------
function gb(bytes) { return (bytes / 1e9).toFixed(1) + ' GB'; }
function localCard() {
  const card = el(`<div class="card wide" id="ai-local"><h2>Local AI model</h2>
    <p class="muted" style="margin-top:0">Runs an AI model on this PC with Ollama. Nothing is sent to the internet and there's no API key or bill.
      Qwen3-VL 8B is suggested: it understands pictures as well as questions.</p>
    <div class="local-body muted small">Checking this PC…</div></div>`);
  const body = $('.local-body', card);
  let st = null, timer = null;

  async function refresh() {
    try { st = await api('/api/ai/local'); } catch (e) { body.textContent = e.message; return; }
    draw();
    clearTimeout(timer);
    if (st.pull.running) timer = setTimeout(refresh, 1500);
  }
  function modelInfo(id) { return st.models.find(m => m.id === id); }
  function draw() {
    const s = st.settings, sel = s.model;
    const custom = !modelInfo(sel);
    const gpu = st.gpu ? `Graphics card: ${esc(st.gpu.name)} (${st.gpu.vram_gb} GB).` : '';
    const p = st.pull;
    const pct = p.total ? Math.round(100 * p.done / p.total) : 0;
    body.className = 'local-body';
    body.innerHTML = `
      <div class="small" style="margin-bottom:8px">${st.running
        ? `<span style="color:#22c55e">●</span> Ollama ${esc(st.version)} is running on this PC.`
        : `<span style="color:#ef4444">●</span> ${esc(st.error)} <a href="${esc(st.download_url)}" target="_blank" rel="noopener">Get Ollama</a>`}
        ${gpu ? ' ' + gpu : ''}</div>
      <div class="grid-form">
        <label>Model<select name="lmodel">
          ${st.models.map(m => `<option value="${esc(m.id)}" ${m.id === sel ? 'selected' : ''}>${esc(m.name)}${m.id === st.suggested ? ' (best for this PC)' : ''} · ${m.size_gb} GB download</option>`).join('')}
          <option value="__other" ${custom ? 'selected' : ''}>Another Ollama model…</option></select></label>
        <label class="lother" ${custom ? '' : 'hidden'}>Model name<input name="lcustom" value="${custom ? esc(sel) : ''}" placeholder="for example llama3.2-vision"></label>
      </div>
      <p class="muted small lnote" style="margin:4px 0 8px"></p>
      ${st.advice ? `<p class="small" style="margin:0 0 8px;color:var(--warn,#d97706)">⚠ ${esc(st.advice)}</p>` : ''}
      <div class="small" style="margin-bottom:8px">${st.model_ready ? '✓ This model is downloaded and ready.'
        : st.running ? 'This model isn\'t downloaded yet.' : ''}</div>
      ${p.running || p.error || (p.finished && p.model) ? `<div class="small" style="margin-bottom:8px">
        ${p.running ? `Downloading ${esc(p.model)}: ${esc(p.status)} ${p.total ? `${gb(p.done)} of ${gb(p.total)} (${pct}%)` : ''}
          <div style="height:6px;background:var(--line,#ccc3);border-radius:3px;margin-top:4px"><div style="height:6px;width:${pct}%;background:var(--accent,#3b82f6);border-radius:3px"></div></div>`
        : p.error ? `Download of ${esc(p.model)} failed: ${esc(p.error)}` : `${esc(p.model)} downloaded.`}</div>` : ''}
      <label class="inline"><input type="checkbox" name="lenabled" ${st.enabled ? 'checked' : ''}> Use the local model for the app's AI
        (agents, recording descriptions, digest)</label>
      <label class="inline"><input type="checkbox" name="lassist" ${s.assistant ? 'checked' : ''} ${st.enabled ? '' : 'disabled'}>
        Use it for Ask AI: a security agent that looks up anything in the app (recordings, settings, stats) to answer</label>
      <label class="inline"><input type="checkbox" name="lrec" ${st.enabled ? '' : 'disabled'}> Describe each new recording with it</label>
      <details style="margin-top:8px"><summary class="small muted">Advanced</summary>
        <label class="small">Ollama address<input name="lurl" value="${esc(s.base_url)}" placeholder="http://localhost:11434"></label></details>
      <div class="toolbar">
        <button class="primary lpull" ${!st.running || p.running ? 'disabled' : ''}>${st.model_ready ? 'Download again' : 'Download model'}</button>
        <button class="ltest" ${st.model_ready ? '' : 'disabled'}>Try it</button>
        <span class="small muted lresult"></span></div>`;
    const note = () => {
      const m = modelInfo($('[name=lmodel]', body).value);
      $('.lnote', body).innerHTML = m ? `${esc(m.note)} Runs best with ${m.vram_gb} GB of graphics memory; slower without. <a href="${esc(m.link)}" target="_blank" rel="noopener">Model page</a>` : '';
    };
    note();
    const chosen = () => { const v = $('[name=lmodel]', body).value; return v === '__other' ? $('[name=lcustom]', body).value.trim() : v; };
    $('[name=lmodel]', body).addEventListener('change', () => {
      $('.lother', body).hidden = $('[name=lmodel]', body).value !== '__other'; note();
      if (chosen()) save({model: chosen()});
    });
    $('[name=lcustom]', body).addEventListener('change', () => { if (chosen()) save({model: chosen()}); });
    $('[name=lurl]', body).addEventListener('change', (e) => save({base_url: e.target.value}));
    $('[name=lenabled]', body).addEventListener('change', (e) => save({enabled: e.target.checked, model: chosen() || undefined}));
    $('[name=lassist]', body).addEventListener('change', (e) => save({assistant: e.target.checked}));
    api('/api/ai/recordings').then(r => {
      const box = $('[name=lrec]', body); if (!box) return;
      box.checked = !!(st.enabled && r.settings.summaries && (r.settings.source === 'local-ai' || (!r.settings.source && aiData.default_source === 'local-ai')));
      box.addEventListener('change', async () => {
        try { await api('/api/ai/recordings', {method: 'PUT', body: JSON.stringify(Object.assign({}, r.settings,
          {summaries: box.checked, source: box.checked ? 'local-ai' : r.settings.source, model: box.checked ? '' : r.settings.model}))});
          toast('Saved'); } catch (e) { toast('Could not save: ' + e.message); }
      });
    }).catch(() => {});
    $('.lpull', body).addEventListener('click', async () => {
      const m = chosen(); if (!m) { toast('Choose a model first.'); return; }
      try { await api('/api/ai/local', {method: 'PUT', body: JSON.stringify({model: m})});
        await api('/api/ai/local/pull', {method: 'POST', body: JSON.stringify({model: m})}); } catch (e) { toast(e.message); }
      refresh();
    });
    $('.ltest', body).addEventListener('click', async (ev) => {
      const done = busy(ev.target, 'Thinking… (the first answer loads the model, which can take a minute)');
      try { const r = await api('/api/ai/local/test', {method: 'POST', body: '{}'});
        $('.lresult', body).textContent = `"${r.reply}" in ${r.seconds}s from ${r.model}`; }
      catch (e) { $('.lresult', body).textContent = e.message; }
      done();
    });
  }
  async function save(change) {
    try { await api('/api/ai/local', {method: 'PUT', body: JSON.stringify(change)}); toast('Saved');
      if ('enabled' in change) { aiData = await api('/api/ai'); loadAi(); return; }
    } catch (e) { toast('Could not save: ' + e.message); }
    refresh();
  }
  refresh();
  return card;
}

// ---------- create with AI ----------
function createCard() {
  const card = el(`<div class="card wide ai-hero">
    <h2>Create an agent with AI</h2>
    <p class="muted" style="margin-top:0">Describe in your own words what you'd like watched and when you want to hear about it.
      AI writes the agent (and any new skills it needs). You can check and change everything before saving.</p>
    <textarea rows="3" class="desc" placeholder="For example: Tell me when a parcel is left on the doorstep or someone tries the car door at night. Don't bother me about people walking past."></textarea>
    <div class="toolbar"><button class="primary go">Create with AI</button>
      <button class="blank">Or start from blank</button>
      <span class="muted small">${aiData.sources.length ? 'Uses ' + esc(sourceName('')) : 'Add an AI source below first.'}</span></div>
  </div>`);
  $('.go', card).addEventListener('click', async (ev) => {
    if (needSource()) return;
    const desc = $('.desc', card).value.trim();
    if (desc.length < 3) { toast('Describe what you want first.'); return; }
    const done = busy(ev.target, 'Writing your agent…');
    try {
      const d = await api('/api/ai/draft', {method: 'POST', body: JSON.stringify({kind: 'agent', description: desc})});
      openAgentEditor(d.agent, d.new_skills);
    } catch (e) { toast('AI could not write it: ' + e.message); }
    done();
  });
  $('.blank', card).addEventListener('click', () => openAgentEditor(null, []));
  return card;
}

// ---------- agents ----------
const ALERTS = {ai_decides: 'AI decides when to alert me', always: 'Alert me every time', never: 'Never alert, just keep notes'};

function agentsCard() {
  const card = el(`<div class="card wide" id="ai-agents"><h2>Agents</h2>
    <p class="muted" style="margin-top:0">Each agent looks at the camera picture when something happens, uses its skills, and
      sends a phone alert when it decides you should know.</p><div class="ai-list"></div><div class="editor-slot"></div></div>`);
  const list = $('.ai-list', card);
  if (!aiData.agents.length) list.append(el('<div class="muted">No agents yet. Create one above.</div>'));
  for (const a of aiData.agents) {
    const trig = a.triggers.map(t => t === 'schedule' ? `every ${a.every_minutes} min` : (aiData.triggers[t] || t).toLowerCase()).join(', ');
    const row = el(`<div class="ai-row">
      <label class="switch" title="On or off"><input type="checkbox" ${a.enabled ? 'checked' : ''}><span></span></label>
      <div class="ai-row-main"><b>${esc(a.name)}</b>
        <div class="muted small">When ${esc(trig)} · ${esc(ALERTS[a.alert])} · ${esc(sourceName(a.source))}${a.model ? ' · ' + esc(a.model) : ''}</div>
        <div class="small">${esc(a.goal).slice(0, 220)}</div></div>
      <div class="ai-row-tools"><button class="test">Test now</button><button class="edit">Edit</button></div>
    </div>`);
    $('input', row).addEventListener('change', async (e) => {
      try { await api('/api/ai/agents', {method: 'POST', body: JSON.stringify({...a, enabled: e.target.checked})});
        a.enabled = e.target.checked; toast(`${a.name} ${a.enabled ? 'on' : 'off'}`); }
      catch (err) { toast('Could not save: ' + err.message); e.target.checked = !e.target.checked; }
    });
    $('.edit', row).addEventListener('click', () => openAgentEditor(a, []));
    $('.test', row).addEventListener('click', (ev) => testAgent(a, ev.target, row));
    list.append(row);
  }
  return card;
}

async function testAgent(a, btn, after) {
  if (needSource()) return;
  const done = busy(btn, 'Looking…');
  try {
    const r = await api(`/api/ai/agents/${a.id}/test`, {method: 'POST', body: '{}'});
    const box = runView(r, true);
    const old = after.nextElementSibling; if (old && old.classList.contains('run')) old.remove();
    after.after(box);
    if (window.refreshAiActivity) window.refreshAiActivity();
  } catch (e) { toast('Test failed: ' + e.message); }
  done();
}

function runView(r, isTest) {
  const pic = r.picture && r.id ? `<img class="run-pic" src="/api/ai/runs/${r.id}/picture.jpg" alt="" loading="lazy">` : '';
  const badge = r.error ? '<span class="pill off">Problem</span>' :
    r.alert ? `<span class="pill rec">${isTest ? 'Would alert' : 'Alerted'}</span>` : '<span class="pill">No alert</span>';
  return el(`<div class="run">${pic}<div class="run-body">
    <div class="small muted">${esc(fmtWhen(r.time))} · ${esc(r.agent_name)} · ${esc(r.camera_name || r.camera)}${r.model ? ' · ' + esc(r.model) : ''}${r.seconds ? ` · ${r.seconds}s` : ''}</div>
    <div>${badge} ${r.message && r.alert ? '<b>' + esc(r.message) + '</b>' : ''}</div>
    <div class="small">${esc(r.error || r.summary || '')}</div>
    ${r.alert_skipped ? `<div class="small muted">${esc(r.alert_skipped)}</div>` : ''}</div></div>`);
}

function openAgentEditor(a, newSkills) {
  if (!a) a = {id: '', name: '', enabled: true, goal: '', skills: [], cameras: [], triggers: ['person'],
    every_minutes: 30, source: '', model: '', alert: 'ai_decides', cooldown_minutes: 5, memory: true};
  newSkills = newSkills || [];
  const slot = $('#ai-agents .editor-slot');
  const srcOpts = `<option value="">${esc(sourceName(''))}</option>` +
    aiData.sources.map(s => `<option value="${esc(s.id)}" ${s.id === a.source ? 'selected' : ''}>${esc(s.name)}</option>`).join('');
  const f = el(`<div class="ai-editor">
    <h3>${a.id ? 'Edit agent' : 'New agent'}</h3>
    <label class="lbl">Name<input name="name" value="${esc(a.name)}" maxlength="60"></label>
    <label class="lbl">What should it watch for, and when should it tell you?
      <textarea name="goal" rows="4">${esc(a.goal)}</textarea></label>
    <div class="lbl">Skills it uses
      <div class="checks skills">${aiData.skills.map(s => `<label title="${esc(s.description)}"><input type="checkbox" value="${esc(s.id)}" ${a.skills.includes(s.id) ? 'checked' : ''}> ${esc(s.name)}</label>`).join('')}
      ${newSkills.map((s, i) => `<label class="new" title="${esc(s.description)}"><input type="checkbox" data-new="${i}" checked> ${esc(s.name)} <span class="pill ok">new</span></label>`).join('')}</div></div>
    <div class="lbl">Run when
      <div class="checks trig">${Object.entries(aiData.triggers).map(([k, v]) => `<label><input type="checkbox" value="${k}" ${a.triggers.includes(k) ? 'checked' : ''}> ${esc(v)}</label>`).join('')}
        <label>every <input name="every_minutes" type="number" min="1" max="1440" value="${a.every_minutes}" class="num"> minutes</label></div></div>
    <div class="lbl">Cameras <span class="muted small">(none ticked means all)</span>
      <div class="checks cams">${aiData.cameras.map(c => `<label><input type="checkbox" value="${esc(c.id)}" ${a.cameras.includes(c.id) ? 'checked' : ''}> ${esc(c.name)}</label>`).join('') || '<span class="muted small">No cameras yet</span>'}</div></div>
    <div class="grid-form">
      <label>AI source<select name="source">${srcOpts}</select></label>
      <label>Model <span class="muted small">(blank uses the source's)</span><input name="model" value="${esc(a.model)}" list="agent-models" placeholder="Source default"></label>
      <label>Alerts<select name="alert">${Object.entries(ALERTS).map(([k, v]) => `<option value="${k}" ${a.alert === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
      <label>Quiet time between alerts (min)<input name="cooldown_minutes" type="number" min="0" max="1440" value="${a.cooldown_minutes}"></label>
    </div>
    <datalist id="agent-models"></datalist>
    <label class="inline"><input type="checkbox" name="memory" ${a.memory ? 'checked' : ''}> Remember its last few observations, so it can notice changes</label>
    <label class="inline"><input type="checkbox" name="enabled" ${a.enabled ? 'checked' : ''}> Agent is on</label>
    <details class="ai-help"><summary>Change it with AI</summary>
      <textarea rows="2" class="change" placeholder="For example: only alert me between 10pm and 6am"></textarea>
      <button class="redo">Update with AI</button></details>
    <div class="toolbar"><button class="primary save">Save agent</button>
      ${a.id ? '<button class="danger del">Delete</button>' : ''}<button class="cancel">Cancel</button></div>
  </div>`);
  slot.innerHTML = ''; slot.append(f);
  f.scrollIntoView({behavior: 'smooth', block: 'start'});
  const v = (n) => $(`[name=${n}]`, f);
  const ticked = (sel) => $$(`${sel} input[type=checkbox]:checked`, f).filter(i => !i.dataset.new).map(i => i.value);

  v('model').addEventListener('focus', async () => {
    const dl = $('#agent-models', f); if (dl.childElementCount || !aiData.sources.length) return;
    const sid = v('source').value || aiData.default_source;
    const s = aiData.sources.find(x => x.id === sid) || aiData.sources[0];
    try { const r = await api('/api/ai/sources/models', {method: 'POST', body: JSON.stringify(s)});
      dl.innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join(''); } catch (e) { /* typing still works */ }
  });
  v('source').addEventListener('change', () => { $('#agent-models', f).innerHTML = ''; });

  function current() {
    return {id: a.id, name: v('name').value, goal: v('goal').value, skills: ticked('.skills'),
      triggers: ticked('.trig'), every_minutes: v('every_minutes').value, cameras: ticked('.cams'),
      source: v('source').value, model: v('model').value, alert: v('alert').value,
      cooldown_minutes: v('cooldown_minutes').value, memory: v('memory').checked, enabled: v('enabled').checked};
  }

  $('.redo', f).addEventListener('click', async (ev) => {
    if (needSource()) return;
    const change = $('.change', f).value.trim(); if (!change) { toast('Say what to change.'); return; }
    const done = busy(ev.target, 'Updating…');
    try {
      const d = await api('/api/ai/draft', {method: 'POST', body: JSON.stringify({kind: 'agent', description: change, current: current()})});
      done(); openAgentEditor(d.agent, d.new_skills); return;
    } catch (e) { toast('AI could not change it: ' + e.message); }
    done();
  });
  $('.cancel', f).addEventListener('click', () => { slot.innerHTML = ''; });
  const del = $('.del', f);
  if (del) del.addEventListener('click', async () => {
    if (!confirm(`Delete the agent "${a.name}"?`)) return;
    await api('/api/ai/agents/' + a.id, {method: 'DELETE'}); toast('Agent deleted'); loadAi();
  });
  $('.save', f).addEventListener('click', async (ev) => {
    const body = current();
    if (!body.name.trim()) { toast('Give the agent a name.'); return; }
    if (!body.triggers.length) { toast('Choose when the agent should run.'); return; }
    const done = busy(ev.target, 'Saving…');
    try {
      // Save any new skills the AI suggested and that are still ticked.
      for (const i of $$('.skills input[data-new]:checked', f)) {
        const sk = await api('/api/ai/skills', {method: 'POST', body: JSON.stringify(newSkills[+i.dataset.new])});
        body.skills.push(sk.id);
      }
      await api('/api/ai/agents', {method: 'POST', body: JSON.stringify(body)});
      toast('Agent saved'); loadAi();
    } catch (e) { toast('Could not save: ' + e.message); done(); }
  });
}

// ---------- skills ----------
function skillsCard() {
  const card = el(`<div class="card" id="ai-skills"><h2>Skills</h2>
    <p class="muted" style="margin-top:0">Reusable know-how your agents can share, written in plain words.</p>
    <div class="ai-list"></div><div class="toolbar"><button class="add">+ New skill</button></div><div class="editor-slot"></div></div>`);
  const list = $('.ai-list', card);
  for (const s of aiData.skills) {
    const used = aiData.agents.filter(a => a.skills.includes(s.id)).length;
    const row = el(`<div class="ai-row"><div class="ai-row-main"><b>${esc(s.name)}</b>
      <div class="small muted">${esc(s.description)}${used ? ` · used by ${used} agent${used > 1 ? 's' : ''}` : ''}</div></div>
      <div class="ai-row-tools"><button class="edit">Edit</button></div></div>`);
    $('.edit', row).addEventListener('click', () => openSkillEditor(card, s));
    list.append(row);
  }
  $('.add', card).addEventListener('click', () => openSkillEditor(card, null));
  return card;
}

function openSkillEditor(card, s) {
  s = s || {id: '', name: '', description: '', instructions: ''};
  const slot = $('.editor-slot', card);
  const f = el(`<div class="ai-editor"><h3>${s.id ? 'Edit skill' : 'New skill'}</h3>
    <details class="ai-help" ${s.id ? '' : 'open'}><summary>${s.id ? 'Change it with AI' : 'Write it with AI'}</summary>
      <textarea rows="2" class="desc" placeholder="${s.id ? 'What should change?' : 'For example: recognise our two cats and say which one it is'}"></textarea>
      <button class="draft">${s.id ? 'Update with AI' : 'Write with AI'}</button></details>
    <label class="lbl">Name<input name="name" value="${esc(s.name)}" maxlength="60"></label>
    <label class="lbl">Short description<input name="description" value="${esc(s.description)}" maxlength="300"></label>
    <label class="lbl">Instructions for the AI<textarea name="instructions" rows="6">${esc(s.instructions)}</textarea></label>
    <div class="toolbar"><button class="primary save">Save skill</button>
      ${s.id ? '<button class="danger del">Delete</button>' : ''}<button class="cancel">Cancel</button></div></div>`);
  slot.innerHTML = ''; slot.append(f);
  const v = (n) => $(`[name=${n}]`, f);
  $('.draft', f).addEventListener('click', async (ev) => {
    if (needSource()) return;
    const desc = $('.desc', f).value.trim(); if (!desc) { toast('Describe the skill first.'); return; }
    const done = busy(ev.target, 'Writing…');
    try {
      const cur = s.id ? {name: v('name').value, description: v('description').value, instructions: v('instructions').value} : null;
      const d = await api('/api/ai/draft', {method: 'POST', body: JSON.stringify({kind: 'skill', description: desc, current: cur})});
      v('name').value = d.skill.name; v('description').value = d.skill.description; v('instructions').value = d.skill.instructions;
      toast('Draft ready. Check it, then save.');
    } catch (e) { toast('AI could not write it: ' + e.message); }
    done();
  });
  $('.cancel', f).addEventListener('click', () => { slot.innerHTML = ''; });
  const del = $('.del', f);
  if (del) del.addEventListener('click', async () => {
    if (!confirm(`Delete the skill "${s.name}"? Agents using it will stop using it.`)) return;
    await api('/api/ai/skills/' + s.id, {method: 'DELETE'}); toast('Skill deleted'); loadAi();
  });
  $('.save', f).addEventListener('click', async () => {
    try {
      await api('/api/ai/skills', {method: 'POST', body: JSON.stringify({id: s.id, name: v('name').value,
        description: v('description').value, instructions: v('instructions').value})});
      toast('Skill saved'); loadAi();
    } catch (e) { toast('Could not save: ' + e.message); }
  });
}

// ---------- AI sources ----------
function kindOf(k) { return aiData.kinds[k] || {label: k, model: ''}; }
function modelText(s) {
  const k = kindOf(s.kind);
  return s.model || k.model || (k.auto ? 'model chosen automatically' : 'no model chosen');
}

function sourcesCard() {
  const card = el(`<div class="card" id="ai-sources"><h2>AI sources</h2>
    <p class="muted" style="margin-top:0">Choose which AI does the thinking: Claude, ChatGPT, Gemini, a free service, a model
      running on your own PC with Ollama or LM Studio, or any service that works like OpenAI. Pick a model that can look at
      pictures. API keys stay on this PC and are never shown again.</p>
    <div class="ai-list"></div><div class="toolbar"><button class="add">+ Add AI source</button></div>
    <div class="ai-ask-row"></div>
    <div class="ai-free"></div>
    <div class="editor-slot"></div></div>`);
  const list = $('.ai-list', card);
  for (const s of aiData.sources) {
    const isDef = s.id === aiData.default_source;
    const k = kindOf(s.kind);
    const backup = s.backup ? aiData.sources.find(x => x.id === s.backup) : null;
    const row = el(`<div class="ai-row"><div class="ai-row-main"><b>${esc(s.name)}</b> ${isDef ? '<span class="pill ok">default</span>' : ''}
      ${k.free && !s.paid ? '<span class="pill">free plan</span>' : ''}
      <div class="small muted">${esc(k.label)} · ${esc(modelText(s))}
      ${s.has_key ? ' · key ' + esc(s.key_hint || 'saved') : ''}${backup ? ' · backup: ' + esc(backup.name) : ''}
      ${k.retired ? `<div class="warn-text">${esc(k.retired)}</div>` : ''}
      ${k.vision === false ? ' · <span class="warn-text">words only, can\'t look at pictures</span>' : ''}</div></div>
      <div class="ai-row-tools"><button class="edit">Edit</button></div></div>`);
    $('.edit', row).addEventListener('click', () => openSourceEditor(card, s));
    list.append(row);
  }
  if (!aiData.sources.length) list.append(el('<div class="muted">No AI source yet. Add one to start using agents, or try a free one below.</div>'));
  $('.add', card).addEventListener('click', () => openSourceEditor(card, null));

  // Which source answers Ask AI (in the top bar). Until now only the model on this PC could.
  const cloud = aiData.sources.filter(x => x.kind !== 'ollama' || x.id !== 'local-ai');
  if (cloud.length) {
    const askRow = $('.ai-ask-row', card);
    askRow.innerHTML = `<label class="ai-ask">Ask AI (top bar) uses
      <select name="ask_source"><option value="">Local AI on this PC${aiData.sources.some(x => x.id === 'local-ai') ? '' : ' (off)'}</option>
      ${cloud.map(x => `<option value="${esc(x.id)}" ${x.id === aiData.ask_source ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
      <span class="muted small">A cloud service answers in seconds; the model on this PC is private but slow without a graphics card.</span>`;
    $('select', askRow).addEventListener('change', async (e) => {
      try { await api('/api/ai/ask-source', {method: 'POST', body: JSON.stringify({source: e.target.value})});
        aiData.ask_source = e.target.value; toast('Ask AI will use ' + e.target.selectedOptions[0].textContent); }
      catch (err) { toast('Could not save: ' + err.message); }
    });
  }

  // Free services: one tap to start adding one, with where to get its key and what it does with your data.
  const free = Object.entries(aiData.kinds).filter(([k, v]) => v.free);
  const have = new Set(aiData.sources.map(x => x.kind));
  const fbox = $('.ai-free', card);
  fbox.innerHTML = `<details class="ai-free-box" ${aiData.sources.length ? '' : 'open'}><summary><b>Free AI services</b>
      <span class="muted small">no card needed, just a free key</span></summary>
    <p class="muted small">These cost nothing on their free plan, within a daily limit. <b>Free plans may use what you send,
      including camera pictures, to improve their AI</b>, and people there may read it. Each one says below what it does.
      Give a source a backup (in Edit) so another one takes over when the free allowance runs out.</p>
    <div class="ai-free-grid">${free.map(([k, v]) => `<div class="ai-free-tile">
      <div class="ai-free-h"><b>${esc(v.label)}</b>${have.has(k) ? ' <span class="pill ok">added</span>' : ''}
        ${v.vision === false ? ' <span class="pill">words only</span>' : ' <span class="pill">sees pictures</span>'}</div>
      <div class="small">${esc(v.blurb)}</div>
      <div class="small muted">${esc(v.limits)}</div>
      <div class="small muted"><b>Your data:</b> ${esc(v.privacy)}</div>
      <div class="toolbar"><a class="btn" href="${esc(v.key_url)}" target="_blank" rel="noopener">Get a free key ↗</a>
        <button class="addfree" data-kind="${esc(k)}">${have.has(k) ? 'Add another' : 'Add'}</button></div></div>`).join('')}</div></details>`;
  fbox.querySelectorAll('.addfree').forEach(b => b.addEventListener('click', () =>
    openSourceEditor(card, null, b.dataset.kind)));
  return card;
}

function openSourceEditor(card, s, presetKind) {
  const isNew = !s;
  s = s || {id: '', name: '', kind: presetKind || 'anthropic', base_url: '', model: '', has_key: false, paid: false, backup: ''};
  const slot = $('.editor-slot', card);
  const others = aiData.sources.filter(x => x.id !== s.id);
  const f = el(`<div class="ai-editor"><h3>${isNew ? 'Add AI source' : 'Edit AI source'}</h3>
    <div class="grid-form">
      <label>Type<select name="kind">${Object.entries(aiData.kinds).filter(([k, v]) => !v.retired || k === s.kind).map(([k, v]) => `<option value="${k}" ${k === s.kind ? 'selected' : ''}>${esc(v.label)}${v.free ? ' (free plan)' : ''}</option>`).join('')}</select></label>
      <label>Name<input name="name" value="${esc(s.name)}" maxlength="60"></label>
      <label>Address<input name="base_url" value="${esc(s.base_url)}"></label>
      <label>API key<input name="api_key" type="password" autocomplete="new-password"></label>
      <label>Model<input name="model" value="${esc(s.model)}" list="src-models"></label>
      <label>Backup<select name="backup"><option value="">None</option>
        ${others.map(x => `<option value="${esc(x.id)}" ${x.id === s.backup ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
    </div>
    <div class="ai-kind-info small"></div>
    <datalist id="src-models"></datalist>
    <label class="inline paid-row"><input type="checkbox" name="paid" ${s.paid ? 'checked' : ''}> I pay for this service (count what it costs in AI usage and cost)</label>
    <label class="inline"><input type="checkbox" name="make_default" ${isNew || s.id === aiData.default_source ? 'checked' : ''}> Use as the default for agents and AI writing</label>
    <pre class="find-log hidden"></pre>
    <div class="toolbar"><button class="primary save">Save</button><button class="models">Load models</button><button class="try">Test</button>
      ${isNew ? '' : '<button class="danger del">Remove</button>'}<button class="cancel">Cancel</button></div></div>`);
  slot.innerHTML = ''; slot.append(f);
  f.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  const v = (n) => $(`[name=${n}]`, f);
  const out = $('.find-log', f);
  function hints() {
    const k = kindOf(v('kind').value);
    v('base_url').placeholder = k.base_url;
    v('model').placeholder = k.model || (k.auto ? 'Automatic (picks a free model)' : 'model name');
    v('api_key').placeholder = s.has_key && v('kind').value === s.kind ? `Unchanged (${s.key_hint || 'saved'})` : (k.needs_key ? 'Paste your API key' : 'Not needed usually');
    if (!v('name').value || Object.values(aiData.kinds).some(x => x.label === v('name').value)) v('name').value = k.label;
    $('.paid-row', f).classList.toggle('hidden', !k.free);
    const info = $('.ai-kind-info', f);
    info.innerHTML = k.free ? `<div class="ai-free-note">${esc(k.blurb)} ${esc(k.limits)}
      <br><b>Your data:</b> ${esc(k.privacy)}
      <br><a href="${esc(k.key_url)}" target="_blank" rel="noopener">Get a free key ↗</a>
      ${k.auto ? ' · Leave Model blank and the app picks a suitable free model itself.' : ''}</div>` : '';
  }
  v('kind').addEventListener('change', () => { $('#src-models', f).innerHTML = ''; hints(); });
  hints();
  const body = () => ({id: s.id, kind: v('kind').value, name: v('name').value, base_url: v('base_url').value,
    api_key: v('api_key').value, model: v('model').value, make_default: v('make_default').checked,
    paid: v('paid').checked, backup: v('backup').value});
  $('.models', f).addEventListener('click', async (ev) => {
    const done = busy(ev.target, 'Loading…');
    try {
      const r = await api('/api/ai/sources/models', {method: 'POST', body: JSON.stringify(body())});
      $('#src-models', f).innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join('');
      out.classList.remove('hidden');
      out.textContent = r.models.length ? `${r.models.length} models found. Click the Model box to pick one:\n` + r.models.slice(0, 40).join('\n') : 'No models found.';
    } catch (e) { out.classList.remove('hidden'); out.textContent = e.message; }
    done();
  });
  $('.try', f).addEventListener('click', async (ev) => {
    const done = busy(ev.target, 'Testing…');
    out.classList.remove('hidden'); out.textContent = 'Asking the AI to reply…';
    try { const r = await api('/api/ai/sources/test', {method: 'POST', body: JSON.stringify(body())});
      out.textContent = `It works. ${r.replaced ? `${r.replaced} has been retired by the service, so it used ${r.model} instead. Clear the Model box (or pick ${r.model}) and Save. ` : ''}${r.model && !r.replaced ? (r.auto ? 'It chose the model ' : 'Model ') + r.model + '. ' : ''}The AI replied: "${r.reply}"`; }
    catch (e) { out.textContent = e.message; }
    done();
  });
  $('.cancel', f).addEventListener('click', () => { slot.innerHTML = ''; });
  const del = $('.del', f);
  if (del) del.addEventListener('click', async () => {
    if (!confirm(`Remove ${s.name}? Its API key is deleted from this PC.`)) return;
    await api('/api/ai/sources/' + s.id, {method: 'DELETE'}); toast('AI source removed'); loadAi();
  });
  $('.save', f).addEventListener('click', async () => {
    try { await api('/api/ai/sources', {method: 'POST', body: JSON.stringify(body())}); toast('AI source saved'); loadAi(); }
    catch (e) { toast('Could not save: ' + e.message); }
  });
}

// ---------- activity ----------
function activityCard() {
  const card = el(`<div class="card wide" id="ai-activity"><h2>What the agents saw</h2>
    <div class="toolbar"><select class="who"><option value="">All agents</option>
      ${aiData.agents.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('')}</select>
      <button class="refresh">Refresh</button></div><div class="runs"></div></div>`);
  const runs = $('.runs', card);
  async function load() {
    try {
      const items = await api('/api/ai/activity?limit=60' + ($('.who', card).value ? '&agent=' + encodeURIComponent($('.who', card).value) : ''));
      runs.innerHTML = '';
      if (!items.length) runs.append(el('<div class="muted">Nothing yet. Agents add an entry each time they look.</div>'));
      for (const r of items) runs.append(runView({...r, picture: r.has_picture}, r.trigger === 'manual'));
    } catch (e) { runs.textContent = e.message; }
  }
  $('.refresh', card).addEventListener('click', load);
  $('.who', card).addEventListener('change', load);
  load();
  window.refreshAiActivity = load;
  return card;
}

// ---------- recordings: descriptions and morning digest ----------
async function recordingsCard() {
  let r; try { r = await api('/api/ai/recordings'); } catch (e) { return el(`<div class="card">${esc(e.message)}</div>`); }
  const s = r.settings;
  const card = el(`<div class="card" id="ai-recordings"><h2>Recordings and morning digest</h2>
    <label class="inline"><input type="checkbox" name="summaries" ${s.summaries ? 'checked' : ''}> Describe each new recording in one line</label>
    <p class="muted small" style="margin:4px 0 10px 26px">The description shows under each clip and lets you ask questions about your recordings.
      Each recording is one AI request.</p>
    <label class="inline"><input type="checkbox" name="digest" ${s.digest ? 'checked' : ''}> Send a morning digest at
      <input type="time" name="digest_time" value="${esc(s.digest_time)}" class="num" style="width:auto"></label>
    <p class="muted small" style="margin:4px 0 10px 26px">For example "2 deliveries, 1 unknown person", sent to your phone with the best clip.</p>
    <div class="grid-form rec-src">
      <label>AI source<select name="source"><option value="">${esc(sourceName(''))}</option>
        ${aiData.sources.map(x => `<option value="${esc(x.id)}" ${x.id === s.source ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
      <label>Model<input name="model" value="${esc(s.model)}" placeholder="Source default"></label>
    </div>
    <div class="toolbar"><button class="primary save">Save</button>
      <button class="backfill">Describe the last day's recordings</button>
      <button class="digest-now">Make a digest now</button></div>
    <div class="small muted pending">${r.pending ? r.pending + ' recordings waiting to be described.' : ''}</div>
    <div class="digests"></div></div>`);
  const v = (n) => $(`[name=${n}]`, card);
  const digests = $('.digests', card);
  function showDigests(list) {
    digests.innerHTML = '';
    for (const d of list.slice(0, 5)) {
      const [head, ...rest] = (d.text || '').split('\n');
      digests.append(el(`<div class="run"><div class="run-body"><div class="small muted">${esc(fmtWhen(d.time))} · ${d.count} recordings</div>
        <b>${esc(head)}</b><div class="small">${esc(rest.join(' '))}</div>
        ${d.undescribed ? `<div class="small muted">${d.undescribed} recordings had no AI description yet.</div>` : ''}</div></div>`));
    }
  }
  showDigests(r.digests);
  $('.save', card).addEventListener('click', async () => {
    try {
      await api('/api/ai/recordings', {method: 'PUT', body: JSON.stringify({summaries: v('summaries').checked,
        digest: v('digest').checked, digest_time: v('digest_time').value, source: v('source').value, model: v('model').value})});
      toast('Saved');
    } catch (e) { toast('Could not save: ' + e.message); }
  });
  $('.backfill', card).addEventListener('click', async (ev) => {
    if (needSource()) return;
    const done = busy(ev.target, 'Queuing…');
    try { const q = await api('/api/ai/recordings/describe', {method: 'POST', body: JSON.stringify({days: 1})});
      $('.pending', card).textContent = q.queued ? `${q.queued} recordings are being described in the background.` : 'Every recording from the last day already has a description.'; }
    catch (e) { toast(e.message); }
    done();
  });
  $('.digest-now', card).addEventListener('click', async (ev) => {
    if (needSource()) return;
    const done = busy(ev.target, 'Writing digest…');
    try { await api('/api/ai/digest', {method: 'POST', body: '{}'}); showDigests((await api('/api/ai/recordings')).digests); }
    catch (e) { toast('Digest failed: ' + e.message); }
    done();
  });
  return card;
}

// ---------- ask your recordings (Recordings tab) ----------
function clipDay(id) { const d = id.split('_').slice(-2)[0]; return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`; }

async function goToClip(id) {
  currentDay = clipDay(id);
  await loadDays();
  openClip(id);
}

function buildAsk() {
  const wrap = $('#ask'); if (!wrap) return;
  wrap.className = 'ask';
  wrap.innerHTML = `<form class="ask-form"><input name="q" placeholder="Ask your recordings, e.g. when did the postman come?" autocomplete="off">
    <select name="days" title="How far back to look"><option value="1">Today and last night</option><option value="7" selected>Last 7 days</option><option value="30">Last 30 days</option></select>
    <button class="primary">Ask</button></form><div class="ask-result hidden"></div>`;
  const form = $('form', wrap); const out = $('.ask-result', wrap);
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const q = form.q.value.trim(); if (!q) return;
    const btn = $('button', form); const done = busy(btn, 'Looking…');
    out.classList.remove('hidden'); out.innerHTML = '<div class="muted">Reading through your recordings…</div>';
    try {
      const r = await api('/api/ai/ask', {method: 'POST', body: JSON.stringify({question: q, days: form.days.value})});
      out.innerHTML = `<div class="ask-answer">${esc(r.answer)}</div>
        ${r.undescribed ? `<div class="small muted">${r.undescribed} of ${r.searched} recordings have no AI description yet, so the answer may miss them.
          Turn on descriptions in the AI tab.</div>` : ''}
        <div class="clips ask-clips"></div><button class="link close-ask">Close</button>`;
      const list = $('.ask-clips', out);
      for (const c of r.clips) {
        const t = new Date(c.start);
        const b = el(`<button class="clip"><div class="thumb" style="background-image:url('/api/clips/${c.id}/thumb?w=480')"></div>
          <div class="meta"><span>${esc(t.toLocaleString([], {weekday: 'short', hourCycle: 'h23', hour: '2-digit', minute: '2-digit'}))} · ${esc(camName(c.camera))}</span></div>
          ${c.summary ? `<div class="ai-summary">${esc(c.summary)}</div>` : ''}</button>`);
        b.addEventListener('click', () => goToClip(c.id));
        list.append(b);
      }
      $('.close-ask', out).addEventListener('click', () => out.classList.add('hidden'));
    } catch (e) { out.innerHTML = `<div class="muted">${esc(e.message)}</div>`; }
    done();
  });
}
buildAsk();

window.describeClip = async function () {
  const btn = $('#describe'); if (!playing) return;
  const id = playing; const done = busy(btn, 'Describing…');
  try {
    const r = await api('/api/ai/recordings/describe', {method: 'POST', body: JSON.stringify({clip: id})});
    const c = clipList.find(x => x.id === id); if (c) { c.summary = r.summary; c.tags = r.tags; }
    if (playing === id) { $('#player-title').textContent += ' · ' + r.summary; btn.classList.add('hidden'); }
  } catch (e) { toast('Could not describe: ' + e.message); }
  done();
};
$('#describe').addEventListener('click', window.describeClip);
