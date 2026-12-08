// Settings > AI usage and cost (ai_usage.py): tokens every AI feature used and what they cost.
// Prices are kept in dollars (as the AI services bill) and shown in pounds or dollars.
// Uses $, api, esc and toast from app.js.
(function () {
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const q = (sel, el) => el.querySelector(sel);
  const KIND = {anthropic: 'Anthropic', openai: 'OpenAI', gemini: 'Google Gemini', ollama: 'This PC (Ollama)',
                groq: 'Groq', openrouter: 'OpenRouter', mistral: 'Mistral', cerebras: 'Cerebras',
                github: 'GitHub Models', zai: 'Z.ai', openai_compatible: 'Other service'};

  function tok(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(n >= 1e4 ? 0 : 1) + 'k';
    return String(n);
  }

  function money(usd, s) {
    const gbp = s.currency !== 'USD';
    const v = (Number(usd) || 0) * (gbp ? (s.gbp_rate || 0.79) : 1);
    const sym = gbp ? '£' : '$';
    if (v === 0) return sym + '0';
    if (v < 0.01) return sym + v.toFixed(4);
    if (v < 10) return sym + v.toFixed(2);
    return sym + v.toFixed(v < 1000 ? 2 : 0);
  }

  function whereOf(m) {
    if (m.local) return 'On this PC (free)';
    if (m.free) return (KIND[m.kind] || m.kind) + ' (free plan)';
    return KIND[m.kind] || m.kind;
  }

  function tile(label, p, s, extra = '') {
    return `<div class="au-tile"><div class="au-label">${esc(label)}</div>
      <div class="au-cost">${money(p.cost, s)}${p.unpriced ? '<sup title="Some answers came from a model with no price set">*</sup>' : ''}</div>
      <div class="au-sub">${tok(p.in + p.out)} tokens · ${p.calls} ${p.calls === 1 ? 'answer' : 'answers'}</div>${extra}</div>`;
  }

  function chart(daily, s) {
    const useCost = daily.some(d => d.cost > 0);
    const val = (d) => useCost ? d.cost : d.in + d.out;
    const max = Math.max(...daily.map(val), 0);
    if (!max) return '<p class="muted small">No AI answers in the last 30 days.</p>';
    const bars = daily.map(d => {
      const pct = Math.max(val(d) ? 3 : 0, Math.round(val(d) / max * 100));
      const day = new Date(d.day + 'T12:00:00').toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'});
      const tip = `${day}: ${money(d.cost, s)}, ${tok(d.in)} in + ${tok(d.out)} out tokens, ${d.calls} answers`;
      return `<div class="au-bar" title="${esc(tip)}" aria-label="${esc(tip)}"><span style="height:${pct}%"></span></div>`;
    }).join('');
    const first = new Date(daily[0].day + 'T12:00:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short'});
    return `<div class="au-chart-h small muted">${useCost ? 'Cost' : 'Tokens'} each day, last 30 days</div>
      <div class="au-chart" role="img" aria-label="${useCost ? 'Cost' : 'Tokens'} each day for the last 30 days">${bars}</div>
      <div class="au-axis small muted"><span>${esc(first)}</span><span>Today</span></div>`;
  }

  function table(rows, first, s) {
    if (!rows.length) return '<p class="muted small">Nothing yet this month.</p>';
    const body = rows.map(r => `<tr><td>${first(r)}</td><td class="num au-n">${r.calls}</td>
      <td class="num">${tok(r.in)}</td><td class="num">${tok(r.out)}</td>
      <td class="num">${r.local || !r.cloud ? 'Free' : (r.unpriced && !r.cost ? '<span class="muted">No price</span>' : money(r.cost, s))}</td></tr>`).join('');
    return `<div class="au-table-wrap"><table class="au-table"><thead><tr><th></th><th class="num au-n">Answers</th>
      <th class="num">Tokens in</th><th class="num">Tokens out</th><th class="num">Cost</th></tr></thead><tbody>${body}</tbody></table></div>`;
  }

  function pricesHtml(d) {
    const s = d.settings;
    const rows = d.known_models.map(m => {
      const p = s.prices[m.model] || m.price;
      if (m.local && !s.prices[m.model]) {
        return `<tr><td>${esc(m.model)}<div class="muted small">${esc(whereOf(m))}</div></td><td colspan="2" class="muted">Free, runs on your PC</td></tr>`;
      }
      if (m.free && !s.prices[m.model]) {
        return `<tr><td>${esc(m.model)}<div class="muted small">${esc(whereOf(m))}</div></td><td colspan="2" class="muted">Free plan. If you pay for it, untick “free plan” for this source in the AI tab.</td></tr>`;
      }
      return `<tr data-model="${esc(m.model)}"><td>${esc(m.model)}<div class="muted small">${esc(whereOf(m))}${m.custom ? ' · your price' : ''}</div></td>
        <td><input type="number" class="au-pin" min="0" step="0.01" value="${p ? p[0] : ''}" placeholder="?" aria-label="Input price for ${esc(m.model)}"></td>
        <td><input type="number" class="au-pout" min="0" step="0.01" value="${p ? p[1] : ''}" placeholder="?" aria-label="Output price for ${esc(m.model)}"></td></tr>`;
    }).join('');
    return `<details class="au-prices"><summary>Prices and budget</summary>
      <p class="muted small">US dollars per million tokens, as the AI services charge. These are filled in for well-known
      models; check your provider's price page and change them if they differ. Leave a model blank if you don't know.</p>
      ${rows ? `<div class="au-table-wrap"><table class="au-table"><thead><tr><th>Model</th><th>Input $</th><th>Output $</th></tr></thead><tbody>${rows}</tbody></table></div>`
             : `<p class="muted small">Models appear here once they've answered something.</p>`}
      <label>Pounds per dollar <input type="number" class="au-rate" min="0.01" max="10" step="0.01" value="${s.gbp_rate}"></label>
      <label>Monthly budget (${s.currency === 'USD' ? '$' : '£'}, 0 for none)
        <input type="number" class="au-budget" min="0" step="1" value="${budgetShown(s)}"></label>
      <p class="muted small">Costs are worked out on this PC from the tokens each answer used. Your provider's bill is the final word.</p>
    </details>`;
  }

  // The budget is stored in dollars; the box shows it in the chosen currency.
  function budgetShown(s) {
    const b = Number(s.monthly_budget) || 0;
    return s.currency === 'USD' ? b : Math.round(b * (s.gbp_rate || 0.79) * 100) / 100;
  }

  // Requests made today on each free plan, since free plans have a daily limit.
  function freeToday(d) {
    const f = Object.entries(d.free_today || {});
    if (!f.length) return '';
    return `<p class="small au-free">Free plans today: ${f.map(([k, n]) => `<b>${esc(KIND[k] || k)}</b> ${n} ${n === 1 ? 'request' : 'requests'}`).join(' · ')}.
      Each has a daily limit; see the AI tab. Free plans may use what you send to improve their AI.</p>`;
  }

  function render(card, d) {
    const s = d.settings, P = d.periods;
    const budget = Number(s.monthly_budget) || 0;
    let budgetBar = '';
    if (budget > 0) {
      const pct = Math.min(100, Math.round(P.month.cost / budget * 100));
      const over = P.month.cost > budget, near = !over && d.forecast > budget;
      budgetBar = `<div class="au-budget-bar ${over ? 'over' : near ? 'near' : ''}" title="${pct}% of your monthly budget">
        <span style="width:${pct}%"></span></div><div class="au-sub">${pct}% of ${money(budget, s)} budget${near ? ', may go over' : ''}${over ? ', over budget' : ''}</div>`;
    }
    const est = P.all.est ? `<p class="muted small">~ ${P.all.est} ${P.all.est === 1 ? "answer didn't" : "answers didn't"} say how many tokens they used, so those are estimated from the length of the text.</p>` : '';
    const unpriced = P.month.unpriced ? `<p class="muted small">* Some answers this month came from a model with no price set. Add it under Prices and budget.</p>` : '';
    card.innerHTML = `<div class="au-head"><h2>AI usage and cost</h2>
        <div class="seg au-cur" role="group" aria-label="Currency">
          <button type="button" data-cur="GBP" class="${s.currency !== 'USD' ? 'active' : ''}">£</button>
          <button type="button" data-cur="USD" class="${s.currency === 'USD' ? 'active' : ''}">$</button></div></div>
      <p class="muted small">Tokens are the pieces of text (and pictures) the AI reads and writes. Cloud services charge for them;
      a model on your own PC is free, and so are services used on their free plan (Gemini, Groq and others).</p>
      ${freeToday(d)}
      <div class="au-tiles">
        ${tile('Today', P.today, s)}
        ${tile('Last 7 days', P.week, s)}
        ${tile('This month', P.month, s, (P.month.cost > 0 ? `<div class="au-sub">On track for ${money(d.forecast, s)}</div>` : '') + budgetBar)}
        ${tile('Last month', P.last_month, s)}
        ${tile('All time', P.all, s)}
      </div>
      ${chart(d.daily, s)}
      <h3>This month by model</h3>
      ${table(d.models, r => `${esc(r.model)}<div class="muted small">${esc(whereOf(r))}</div>`, s)}
      <h3>This month by feature</h3>
      ${table(d.features, r => esc(r.feature), s)}
      ${unpriced}${est}
      ${pricesHtml(d)}`;

    card._d = d;
    card.querySelectorAll('.au-cur button').forEach(b => b.addEventListener('click', () => save(card, {currency: b.dataset.cur})));
  }

  function listen(card) {
    let timer = null;
    card.addEventListener('change', (ev) => {
      if (!ev.target.matches('.au-prices input')) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        const s = card._d.settings;
        const prices = {};
        card.querySelectorAll('tr[data-model]').forEach(tr => {
          const a = q('.au-pin', tr).value, b = q('.au-pout', tr).value;
          if (a !== '' && b !== '') prices[tr.dataset.model] = [Number(a), Number(b)];
        });
        const rate = Number(q('.au-rate', card).value) || s.gbp_rate;
        let budgetVal = Number(q('.au-budget', card).value) || 0;
        if (s.currency !== 'USD') budgetVal = budgetVal / rate;
        save(card, {prices, gbp_rate: rate, monthly_budget: Math.round(budgetVal * 10000) / 10000}, true);
      }, 600);
    });
  }

  async function save(card, body, quiet) {
    try {
      const d = await api('/api/ai/usage/settings', {method: 'POST', body: JSON.stringify(body)});
      const open = !!card.querySelector('.au-prices[open]');
      render(card, d);
      if (open) card.querySelector('.au-prices').open = true;
      if (quiet) toast('Saved');
    } catch (e) { toast(e.message); }
  }

  window.aiUsageCard = async function () {
    const card = h('<div class="card wide au-card" id="ai-usage"></div>');
    let d;
    try { d = await api('/api/ai/usage'); } catch (e) {
      card.innerHTML = '<h2>AI usage and cost</h2><p class="muted">Not available until the PC app is updated.</p>';
      return card;
    }
    render(card, d);
    listen(card);
    return card;
  };
})();
