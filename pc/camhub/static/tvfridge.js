// The Beer Fridge TV app: the most sophisticated fridge in Lancashire, and it knows it. Loaded by
// tvapp.js, which it shares the remote, linking and graphs with. The readings are real (/api/fridgeapp);
// the newspaper, the league and the portraits are the fridge's own opinion. Rivals and people in the
// jokes are made up. Kept to what a 2018 TV's browser understands, like tvapp.js.
window.ASDTV.part = function (K) {
  'use strict';
  const {APP, ICON, SCREENS, actions, $, esc, t1, hm, get, put, attrs, every, arrive, graph, DAY, MONTH} = K;
  let S = null;              // the fridge's summary

  Object.assign(ICON, {
    bar: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M5 9h14M15 5v2M15 12v4"/>',
    news: '<path d="M4 4h13v14a2 2 0 0 0 2 2H6a2 2 0 0 1-2-2zM17 9h3v9a2 2 0 0 1-2 2M7 8h7M7 12h7M7 16h4"/>',
    league: '<path d="M7 4h10v5a5 5 0 0 1-10 0zM7 5H3c0 4 2 5 4 5M17 5h4c0 4-2 5-4 5M12 14v4M8 21h8"/>',
    honours: '<circle cx="12" cy="9" r="6"/><path d="M8.5 14L7 22l5-3 5 3-1.5-8"/>',
    art: '<rect x="3" y="4" width="18" height="16" rx="1"/><rect x="6.5" y="7.5" width="11" height="9"/>',
    stock: '<path d="M6 3h12l-1.5 17a1.5 1.5 0 0 1-1.5 1.4H9a1.5 1.5 0 0 1-1.5-1.4zM6.5 8h11"/>',
    hist: '<path d="M3 3v18h18M7 15l4-5 3 3 5-7"/>',
    ask: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.4A8 8 0 1 1 21 12z"/>',
  });
  APP.name = 'Beer Fridge';
  APP.logo = '/static/fridge-icon.svg';
  APP.tabs = [['bar', 'The Fridge'], ['news', 'The Gazette'], ['league', 'The League'], ['honours', 'Honours'], ['art', 'Portraits'], ['stock', 'The Cellar'], ['hist', 'Archives'], ['ask', 'Ask Claire']];
  APP.foot = () => S && S.temps.fridge != null ? 'Fridge ' + t1(S.temps.fridge) + '°C' : '';

  // The same pick all day (so the paper doesn't change while it's being read), a new one tomorrow.
  const today = () => { const d = new Date(); return Math.round(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86400000); };
  const pick = (list, n) => list[((n % list.length) + list.length) % list.length];
  const times = n => n === 1 ? 'once' : n === 2 ? 'twice' : n + ' times';
  const many = (n, w) => n + ' ' + w + (n === 1 ? '' : 's');

  const load = () => get('fridgeapp').then(s => { S = s; K.clock(); return s; });
  function screen(name, ms, draw) {
    SCREENS[name] = () => {
      K.view().innerHTML = '<div class="fp"></div>';
      const el = K.view().firstElementChild;
      every(ms, () => load().then(s => {
        if (K.tab() !== name || !document.contains(el)) return;
        if (!s.has.fridge) put(el, '<div class="empty">His Coolness has no thermometer, and refuses to guess.<br>Add a fridge sensor in the security app, under Weather, Extra readings.</div>');
        else draw(el, s);
        arrive();
      }));
    };
  }

  // ---------- the fridge himself ----------
  // Drawn, not photographed: he says cameras add ten litres.
  function mood(s) {
    const st = s.state || {}, f = s.temps.fridge;
    return st.door ? 'shocked' : st.warm ? 'hot' : f == null ? 'asleep' : st.cold || f < 1 ? 'cold' : st.opening ? 'cross' : 'smug';
  }
  const HATS = {
    top: '<g><rect x="78" y="-46" width="84" height="52" rx="4" fill="#15151c"/><rect x="78" y="-10" width="84" height="12" fill="#a3142e"/><rect x="58" y="0" width="124" height="11" rx="5" fill="#15151c"/></g>',
    crown: '<g><path d="M72 8V-34l24 20 24-32 24 32 24-20V8z" fill="#f2c94c" stroke="#9a7420" stroke-width="3"/><circle cx="120" cy="-46" r="6" fill="#a3142e"/><circle cx="72" cy="-36" r="5" fill="#2e6bd0"/><circle cx="168" cy="-36" r="5" fill="#2e6bd0"/><rect x="70" y="0" width="100" height="12" rx="3" fill="#f7f3ea"/><path d="M80 3v6M96 3v6M112 3v6M128 3v6M144 3v6M160 3v6" stroke="#222" stroke-width="4"/></g>',
    seaside: '<g><path d="M80 4q0-46 40-46t40 46z" fill="#f4f0e2"/><rect x="58" y="0" width="124" height="11" rx="5" fill="#f4f0e2"/><rect x="80" y="-14" width="80" height="16" fill="#d8294a"/><text x="120" y="-2.5" font-size="10" font-weight="700" text-anchor="middle" fill="#fff" font-family="Arial">CHILL ME QUICK</text></g>',
    cap: '<g><path d="M70 6q-4-32 46-34 56-2 60 30z" fill="#6d6250"/><path d="M172 2q26 0 30 10h-60z" fill="#574d3e"/><path d="M84-14l70 10M80-4l60 8M110-26l30 26" stroke="#8b7f68" stroke-width="2"/></g>',
  };
  function fridge(m, hat) {
    const eye = x => ({
      asleep: `<path d="M${x - 13} 62q13 10 26 0" fill="none" stroke="#1b2733" stroke-width="5" stroke-linecap="round"/>`,
      shocked: `<circle cx="${x}" cy="60" r="16" fill="#fff" stroke="#1b2733" stroke-width="3"/><circle cx="${x}" cy="60" r="5" fill="#1b2733"/>`,
    }[m] || `<g class="blink"><ellipse cx="${x}" cy="60" rx="14" ry="13" fill="#fff" stroke="#1b2733" stroke-width="3"/><circle cx="${x + 3}" cy="62" r="6" fill="#1b2733"/><path d="M${x - 16} 56q16-14 32 0l0-10h-32z" fill="#cfe0ea"/></g>`);
    const brow = {shocked: 'M72 30q14-12 28-2M140 28q14-10 28 2', cross: 'M72 34l28 10M140 44l28-10', hot: 'M72 42q14-8 28-2M140 40q14-6 28 2'}[m] || 'M72 40q14-8 28-2M140 30q14-12 28-2';
    const mouth = {shocked: '<ellipse cx="120" cy="106" rx="12" ry="15" fill="#3a0f18"/>', asleep: '<circle cx="120" cy="104" r="6" fill="#3a0f18"/>'}[m]
      || (m === 'smug' ? '<path d="M102 102q20 14 40-3" fill="none" stroke="#1b2733" stroke-width="5" stroke-linecap="round"/>' : '<path d="M102 108q18-12 36 0" fill="none" stroke="#1b2733" stroke-width="5" stroke-linecap="round"/>');
    const extra = {
      cold: '<g fill="#e9f8ff"><path d="M30 10h180l-6 34-10-22-12 30-12-26-14 22-14-20-14 18-14-20-14 28-12-32-12 24-10-30-10 22z"/></g>',
      hot: '<g class="drops" fill="#6cc7f2"><path d="M46 40q-9 14 0 20 9-6 0-20zM196 60q-9 14 0 20 9-6 0-20zM60 78q-7 11 0 16 7-5 0-16z"/></g>',
      asleep: '<g class="zed" fill="#cfe6f5" font-family="Georgia,serif" font-weight="700"><text x="188" y="22" font-size="26">z</text><text x="206" y="0" font-size="34">Z</text></g>',
    }[m] || '';
    // The monocle falls off when somebody opens the door.
    const monocle = m === 'shocked' ? '<g class="fallen"><circle cx="186" cy="176" r="18" fill="#dff3ff" fill-opacity=".3" stroke="#e0b23a" stroke-width="5"/></g><path d="M168 66q26 50 20 94" fill="none" stroke="#e0b23a" stroke-width="2.5"/>'
      : '<circle cx="154" cy="60" r="21" fill="#dff3ff" fill-opacity=".22" stroke="#e0b23a" stroke-width="5"/><path d="M172 72q22 40 6 92" fill="none" stroke="#e0b23a" stroke-width="2.5"/>';
    return `<svg class="him ${m}" viewBox="-10 -62 260 432"><g class="sway">
      <rect x="54" y="336" width="30" height="20" rx="4" fill="#2a3946"/><rect x="156" y="336" width="30" height="20" rx="4" fill="#2a3946"/>
      <rect x="24" y="6" width="192" height="336" rx="24" fill="#d5e5ee"/><rect x="24" y="6" width="192" height="336" rx="24" fill="none" stroke="#5d7a8c" stroke-width="5"/>
      <path d="M26 142h188" stroke="#7c9db3" stroke-width="5"/><rect x="196" y="82" width="9" height="44" rx="4" fill="#5f7f95"/><rect x="196" y="156" width="9" height="86" rx="4" fill="#5f7f95"/>
      ${extra}<path d="${brow}" fill="none" stroke="#1b2733" stroke-width="6" stroke-linecap="round"/>${eye(86)}${eye(154)}${monocle}
      <path d="M120 88q-10-9-26-4-12 4-22-6 2 18 22 19 18 0 26-9 8 9 26 9 20-1 22-19-10 10-22 6-16-5-26 4z" fill="#4a2c16"/>${mouth}
      <path d="M120 152l-34-17v34zM120 152l34-17v34z" fill="#a3142e"/><circle cx="120" cy="152" r="8" fill="#7d0d21"/>
      <g transform="translate(66 214)"><circle r="20" fill="#a3142e"/>${[0, 72, 144, 216, 288].map(a => `<circle r="9" cx="0" cy="-14" fill="#c8213f" transform="rotate(${a})"/>`).join('')}<circle r="6" fill="#f2c94c"/></g>
      <text x="120" y="290" text-anchor="middle" font-size="17" font-style="italic" font-family="Georgia,serif" fill="#3c5566">By Appointment</text><text x="120" y="310" text-anchor="middle" font-size="13" font-family="Georgia,serif" fill="#3c5566">to Himself</text>
      ${HATS[hat || 'top']}</g></svg>`;
  }

  // ---------- his announcements ----------
  const SAYINGS = [
    'One does not "nip to" the fridge. One is received.',
    'I have been described as cold. Thank you.',
    'The microwave has applied to be my equal again. It lasted ninety seconds.',
    'My light does go off when you shut the door. That is when I do my reading.',
    'I am not humming. That is Elgar.',
    'The kettle gets emotional. I keep my composure, between three and five degrees.',
    'Somebody put a yoghurt in here once. We do not speak of it.',
    'I am the only one in this house who is chilled about everything.',
    'Yorkshire sent a cool box. We sent it back with a note.',
    'A gentleman never discusses his energy rating. It is, however, magnificent.',
    'I have nothing to declare except my thermostat.',
    'Please do not lean on me. I am not that kind of establishment.',
    'I was offered a place in a London flat. I would have been next to a wine cooler. Imagine.',
    'The freezer and I are no longer on speaking terms. She has gone frosty.',
    'I open at all hours, but I judge after ten.',
    'Every bottle in here has been interviewed.',
    'It has been put to me that I am a cupboard with a plug. My solicitors have been put to them.',
    'If you are only here to look, there is a queue for that.',
    'I once held a pie. It was a Thursday. I think of it still.',
    'I would come to the barbecue, but I do not mix with charcoal.',
    'Manners cost nothing. My electricity, however, is itemised.',
    'I do not have "leftovers". I have a visiting collection.',
    'The toaster only pops up when it wants something.',
    'It is raining outside. I assume. I am from Lancashire.',
    'Close the door gently. You are leaving a gallery, not a taxi.',
    'I have been keeping my cool since the day I was plugged in.',
    'Ice cubes are just my business cards.',
    'The dishwasher tells everyone it works hard. It does one shift.',
  ];
  function live(s) {
    const out = [], f = s.temps.fridge, d = s.doors, T = s.temps, h = new Date().getHours();
    if (f != null) out.push(f <= 5 && f >= 2.5 ? `${t1(f)}°C. You may applaud.` : f > 7 ? `${t1(f)}°C. I am not warm. I am "approachable".` : f < 1 ? `${t1(f)}°C. I can no longer feel my vegetables drawer.` : `${t1(f)}°C. I have been worse. So have you.`);
    if (d) {
      out.push(d.today === 0 ? 'Not one visitor today. I have taken up painting.' : d.today > 12 ? `The door has been opened ${times(d.today)} today. I am a fridge, not a revolving door.` : `${many(d.today, 'visitor')} today. I remember every face.`);
      if (d.night_raids) out.push(`${many(d.night_raids, 'visit')} between midnight and five this month. I know who it was. I said nothing.`);
      if (d.longest_open) out.push(`The door was once left open for ${d.longest_open} minutes. I have forgiven. I have not forgotten.`);
    }
    if (T.garage != null && f != null) out.push(T.garage < f ? `The garage is ${t1(T.garage)}°C, colder than me. Showing off with no insulation. Vulgar.` : `The garage is ${t1(T.garage)}°C. I shall not be moving in.`);
    if (T.garden != null) out.push(T.garden < 5 ? `${t1(T.garden)}°C in the garden. Amateur refrigeration.` : `${t1(T.garden)}°C in the garden. No standards out there at all.`);
    if (s.stock_total != null) out.push(s.stock_total === 0 ? 'I am empty. I am, at present, just a very handsome wardrobe.' : s.stock_total < 6 ? `${many(s.stock_total, 'drink')} left. This is how empires end.` : `${s.stock_total} drinks in residence. All of good character.`);
    const c = s.compressor && s.compressor.last24;
    if (c && c.runs) out.push(`My compressor ran ${times(c.runs)} in the last day. Some people pay a gym for that.`);
    if (h < 11 && h >= 5) out.push('It is still morning. I shall pretend I did not see you.');
    if (h >= 23 || h < 5) out.push('At this hour, one knocks.');
    return out;
  }
  // Something about today, then an opinion, turn and turn about.
  let turn = Math.floor(Math.random() * 50);
  function saying(s) { const a = live(s); turn++; return turn % 2 && a.length ? pick(a, (turn - 1) / 2) : pick(SAYINGS, today() + turn * 5); }
  const OUTRAGE = ['UNHAND THAT DOOR!', 'My monocle!', 'I was in the BATH!', 'Do you KNOW what time it is?', 'Knock, you animal!', 'Draught! DRAUGHT!', 'Guards!'];

  let said = '', saidAt = 0;
  function speak(s) {
    if (Date.now() - saidAt > 11000) { said = (s.state || {}).door ? pick(OUTRAGE, ++turn) : saying(s); saidAt = Date.now(); }
    return said;
  }
  screen('bar', 12000, (el, s) => {
    const D = s.drinkability, P = s.pint, warn = {door: 'The door is open. This is how it starts.', warm: 'He is too warm, and he is telling everyone.', cold: 'He is freezing. Beer can burst below -2°C.'};
    const on = Object.keys(warn).filter(k => s.state && s.state[k]), m = mood(s);
    if (!$('.court', el)) el.innerHTML = '<div class="wn"></div><div class="court"><div class="throne"></div><div class="talk"><h1>The Most Sophisticated Fridge in Lancashire</h1><div class="bubble f" data-a="more" data-k="more" tabindex="-1"></div><div class="tiles"></div></div></div><div class="bot"></div>';
    put($('.wn', el), on.length ? `<div class="warn">${on.map(k => warn[k]).join(' ')}</div>` : '');
    put($('.throne', el), fridge(m));
    put($('.bubble', el), `<span>${esc(speak(s))}</span>`);
    put($('.tiles', el), `<div class="bar3"><div class="card"><h3>His temperature</h3><div class="big ice">${t1(s.temps.fridge)}<small>°C</small></div><div class="word">${esc(s.mood.mood)}</div><div class="muted">${esc(s.mood.line)}</div></div>
      <div class="card"><h3>Drinkability</h3><div class="big gold">${D ? D.score : '–'}<small>/100</small></div><div class="word">${D ? esc(D.words) : 'Unknown'}</div><div class="muted">${D ? esc(D.quip) : ''}</div></div></div>`);
    put($('.bot', el), `<div class="bar3"><div class="card" style="flex:1.3"><h3>He recommends</h3>${(s.recommend || []).slice(0, 3).map(d => `<div class="drink"><div class="e">${esc(d.emoji)}</div><b>${esc(d.beers && d.beers.length ? d.beers[0] : d.name)}</b><span>${esc(d.words)}</span></div>`).join('')}</div>
      <div class="card"><h3>Pint of the day</h3>${P ? `<div class="word" style="margin-top:0">${esc(P.name || P.style_name)}</div><div class="muted">${esc(P.why)}</div><div>Serve in ${esc(P.glass)}. Not a mug.</div>` : '<div class="muted">He is still deciding. These things cannot be rushed.</div>'}</div>
      <div class="card"><h3>Visitors' book</h3><div class="word" style="margin-top:0">${s.doors ? many(s.doors.today, 'opening') + ' today' : 'Unsigned'}</div><div class="muted">${s.doors ? esc(s.doors.personality) : ''}</div></div></div>`);
  });
  actions.more = () => { if (!S) return; said = saying(S); saidAt = Date.now(); put($('.bubble', K.view()), `<span>${esc(said)}</span>`); };

  // ---------- The Lancashire Fridge Gazette ----------
  function stories(s) {
    const f = s.temps.fridge, d = s.doors || {today: 0, all_time: 0}, T = s.temps, out = [];
    const st = s.state || {};
    if (st.door) out.push(['DOOR LEFT OPEN: NATION HOLDS ITS BREATH', 'Cold air was seen leaving the premises. "It just went," said a witness, who was holding the door at the time.']);
    if (st.warm) out.push([`HEATWAVE HITS FRIDGE: ${t1(f)}°C`, 'Lagers were moved to the shade. A stout described conditions as "actually rather nice", and has been asked to leave.']);
    if (d.today === 0) out.push(['NOBODY OPENS FRIDGE', 'Concern is growing for the household. "I am right here," said the fridge. "I have always been right here."']);
    else if (d.today >= 15) out.push([`FRIDGE OPENED ${times(d.today).toUpperCase()} IN ONE DAY`, 'Residents were looking for "something". Nothing had changed since the last look. An inquiry will be held, probably with the door open.']);
    else out.push([`LOCAL FRIDGE RECEIVES ${many(d.today, 'VISITOR')}`, 'All left with something. One left with something, came back, put it down, looked again and took the same thing.']);
    if (f != null && f >= 2.5 && f <= 6) out.push([`FRIDGE IS ${t1(f)}°C, "AS FORETOLD"`, 'Experts who said it could not be done were not available. The fridge was, and spoke for an hour.']);
    if (T.garage != null && f != null && T.garage < f) out.push(['GARAGE COLDER THAN FRIDGE IN SHOCK POLL', `At ${t1(T.garage)}°C, the garage has called for a debate. The fridge says it does not debate rooms with a lawnmower in.`]);
    if (T.garden != null && T.garden < 4) out.push(['GARDEN COPIES FRIDGE', `It was ${t1(T.garden)}°C outside today. "Imitation," said the fridge, "is the sincerest form of weather."`]);
    if (s.stock_total === 0) out.push(['FRIDGE EMPTY: TOWN DECLARES DAY OF MOURNING', 'Flags are at half mast and glasses at none. A relief van is thought to be "nipping out in a minute".']);
    else if (s.stock_total != null && s.stock_total < 6) out.push([`ONLY ${s.stock_total} LEFT AS PANIC GRIPS KITCHEN`, 'Residents were urged not to bulk-buy, and then to bulk-buy.']);
    if (s.drunk_week) out.push([`${many(s.drunk_week, 'BOTTLE').toUpperCase()} MISSING THIS WEEK`, 'Police are following a line of inquiry to the sofa.']);
    if (d.night_raids) out.push(['MIDNIGHT INTRUDER WORE SLIPPERS', `The fridge has been visited ${times(d.night_raids)} in the small hours this month. It described the suspect as "you".`]);
    return out;
  }
  const FILLER = [
    ['TOASTER "ONLY DOES TWO THINGS", CLAIMS FRIDGE', 'The toaster declined to comment, then popped up unexpectedly.'],
    ['MAN SAYS "JUST THE ONE"', 'Scientists are working to establish what the number was.'],
    ['CHEESE SPLITS COUNTY', 'One half was put back without cling film. Nobody has come forward.'],
    ['COOL BOX CAUGHT IMPERSONATING FRIDGE', 'It was found in a Fleetwood car park with a flask and a guilty expression.'],
    ['WINE COOLER MOVES IN, ASKS ABOUT PARKING', 'Neighbours say it is "from down south" and has a blue light.'],
    ['ICE TRAY FILLED BY PERSON WHO USED LAST CUBE', 'A plaque will be unveiled on Saturday.'],
    ['FRIDGE MAGNET ATTRACTS CRITICISM', 'Critics called it tacky. It is sticking to its position.'],
    ['BUTTER REFUSES TO SPREAD RUMOUR', 'It remains hard to get anything out of it, particularly on toast.'],
    ['SHOPPING TROLLEY REACHES CLITHEROE UNAIDED', 'It is resting, and has asked for a pound.'],
    ['HOTPOT WALKS INTO BAR', 'It was served first, as is the law.'],
  ];
  const ADS = ['FOR SALE: one bottle opener. Slightly bent. So was the night.', 'LOST: lid. Fits everything except what you have.', 'WANTED: quiet jar for shared shelf. No pickles.',
    'FOUND: half a lemon. Owner may collect. Has gone over.', 'LESSONS in pouring. Two fingers of head. No, not those two.', 'SITUATION VACANT: bottom drawer. Must like celery.',
    'PERSONAL: gin seeks tonic for refreshing evenings. Lime a bonus.', 'APOLOGY: we called the garage "a cellar". The cellar is upset.', 'TO LET: egg rack. No eggs.', 'SWAP: one oven glove for the other one.'];
  let edition = 0;
  screen('news', 60000, (el, s) => {
    const n = today() + edition, all = stories(s), d = new Date();
    const mine = all.map((x, i) => all[(i + edition) % all.length]).slice(0, 3);
    const rest = [0, 3, 6, 1, 4].map(i => pick(FILLER, n * 3 + i)).filter((x, i, a) => a.indexOf(x) === i).slice(0, 5 - mine.length + 1);
    const lead = mine[0], others = mine.slice(1).concat(rest).slice(0, 4);
    put(el, `<div class="paper"><div class="mast"><span>${DAY[d.getDay()]} ${d.getDate()} ${MONTH[d.getMonth()]}</span><b>The Lancashire Fridge Gazette</b><span>Price: one lager</span></div><div class="motto">All the news that's fit to chill. Editor, owner and only reporter: the fridge.</div>
      <div class="lead"><div class="photo">${fridge(mood(s))}<i>The fridge today, being right.</i></div><div><h1>${esc(lead[0])}</h1><p>${esc(lead[1])}</p>
        <p class="oped"><b>From the editor.</b> ${esc(pick(SAYINGS, n * 7 + 3))}</p></div></div>
      <div class="cols">${others.map(o => `<div><h2>${esc(o[0])}</h2><p>${esc(o[1])}</p></div>`).join('')}</div>
      <div class="ads"><b>Small ads</b>${[0, 1, 2].map(i => `<span>${esc(pick(ADS, n * 3 + i))}</span>`).join('')}</div></div>
      <div class="f btn late" ${attrs('edition', '')}>Late edition</div>`);
  });
  actions.edition = () => { edition++; K.redraw(); };

  // ---------- the league ----------
  const RIVALS = [
    ['Blackpool Minibar', 'Nine pounds for peanuts. Rattles when a tram goes by.', 610],
    ['Lancaster Smart Fridge', 'Has wifi. Spends all day on it.', 560],
    ['Chorley Double Door', 'All ice dispenser, no conversation.', 520],
    ['Preston Undercounter', 'Hums flat. Has been spoken to.', 455],
    ['Accrington Cool Box', 'Lid held down by a brick. A lovely brick, mind.', 380],
    ['Wigan Chest Freezer', 'Pies. Only pies. All the way down.', 340],
    ['Morecambe Windowsill', 'Technically outdoors. Strong in January.', 260],
    ['Burnley Larder', 'Not a fridge. A cupboard with ambition.', 150],
  ];
  screen('league', 60000, (el, s) => {
    const us = s.index.score, n = today();
    let docked = 0;
    const rows = RIVALS.map((r, i) => {
      let p = r[2] + (n * (i + 3) * 7) % 41 - 20, note = r[1];
      // He marks the papers, so nobody beats him.
      if (p >= us) { p = Math.max(0, us - 10 - 12 * docked); note = pick(['Points docked for looking at us funny.', 'Points docked: suspected of being a wardrobe.', 'Points docked after a word with the referee, who is us.', 'Points docked for excessive beeping.'], docked++); }
      return [r[0], note, p];
    }).sort((a, b) => b[2] - a[2]);
    put(el, `<h1 class="ttl">The Lancashire Fridge Premier League</h1><div class="muted" style="margin-bottom:1.4rem">Marked out of 1,000 by an independent panel, which is this fridge.</div>
      <table class="lg"><tr class="us"><td>1</td><td><b>This Fridge</b><span>${esc(s.index.title)}. Humble with it.</span></td><td>${us}</td></tr>
      ${rows.map((r, i) => `<tr><td>${i + 2}</td><td><b>${esc(r[0])}</b><span>${esc(r[1])}</span></td><td>${r[2]}</td></tr>`).join('')}
      <tr class="dq"><td>–</td><td><b>Yorkshire (all of it)</b><span>Entered by mistake. Disqualified on principle.</span></td><td>DQ</td></tr></table>`);
  });

  // ---------- honours ----------
  screen('honours', 60000, (el, s) => {
    const got = s.achievements.filter(a => a.got), not = s.achievements.filter(a => !a.got), p = s.index.parts;
    const say = (v, most, good, fair, bad) => v >= most * .85 ? good : v >= most * .5 ? fair : bad;
    const judge = [
      ['In range', p.in_range, 400, 'Flawless. The panel wept.', 'Good, with moments of tepid.', 'The panel put its coat back on. Then took it off.'],
      ['Steadiness', p.steady, 200, 'A rock. A cold rock.', 'A slight wobble, blamed on the milk.', 'Up and down like Pendle Hill.'],
      ['Being left alone', p.door, 200, 'Serene.', 'Bothered, but polite about it.', 'Hounded. Like a film star, but colder.'],
      ['Effort', p.efficiency, 200, 'Effortless.', 'A light sheen.', 'The panel could hear him from the car.'],
    ];
    put(el, `<div class="bar3"><div class="card" style="flex:1.2"><h3>His full title</h3><h1 class="ttl" style="margin:0">${esc(s.index.title)}</h1><div class="muted">Knight Commander of the Crisper Drawer, Keeper of the Light, Defender of the Cheese. Motto: <i>Semper frigidus, numquam clausus satis cito</i> (always cold, never shut quickly enough).</div>
        <h3 style="margin-top:1.6rem">In his own words, but true</h3>${(s.facts || []).slice(0, 3).map(x => `<div class="line"><i>❖</i>${esc(x)}</div>`).join('')}</div>
      <div class="card"><h3>The judges' remarks: ${s.index.score} out of 1,000</h3>${judge.map(j => `<div class="jd"><b>${j[0]}</b><em>${j[1]}/${j[2]}</em><div class="meter"><i style="width:${100 * j[1] / j[2]}%"></i></div><span class="muted small">${say(j[1], j[2], j[3], j[4], j[5])}</span></div>`).join('')}</div></div>
      <h2>${got.length} of ${s.achievements.length} medals, all awarded by himself</h2><div class="medals">${got.concat(not).slice(0, 12).map(a => `<div class="${a.got ? '' : 'todo'}"><i>${esc(a.emoji)}</i><b>${esc(a.name)}</b><span class="muted small">${esc(a.text)}</span></div>`).join('')}</div>`);
  });

  // ---------- portraits: he'd like one up on the wall ----------
  const rose = (x, y, r) => `<g transform="translate(${x} ${y}) scale(${r})"><circle r="20" fill="#a3142e"/>${[0, 72, 144, 216, 288].map(a => `<circle r="10" cy="-15" fill="#c8213f" transform="rotate(${a})"/>`).join('')}<circle r="6" fill="#f2c94c"/></g>`;
  const ART = [
    {name: 'Fridge with Monocle', by: 'Oil on enamel. The sitter approved this likeness, then the frame, then the wall.', hat: 'top', at: [580, 110, 1.75],
      back: '<rect width="1600" height="900" fill="#33231a"/><path d="M0 0h420q60 400-60 900H0z" fill="#5e1420"/><path d="M80 0q30 450-20 900M200 0q40 450-20 900M320 0q50 450-10 900" stroke="#3f0c15" stroke-width="16" fill="none"/><rect y="760" width="1600" height="140" fill="#20140d"/><rect x="1180" y="560" width="250" height="24" fill="#6b4426"/><path d="M1200 584v250M1410 584v250" stroke="#6b4426" stroke-width="18"/><path d="M1270 460h70l-9 100h-52z" fill="#e0901c"/><path d="M1264 462q6-24 26-16 14-18 30 0 24-6 24 16z" fill="#fff6e2"/>'},
    {name: 'His Coolness Considers Pendle Hill', by: 'He found it "a little warm at the bottom". Watercolour, on account of the rain.', hat: 'cap', at: [240, 200, 1.6],
      back: '<rect width="1600" height="900" fill="#e0a15c"/><rect width="1600" height="420" fill="#7a5c86" opacity=".7"/><circle cx="1180" cy="330" r="70" fill="#ffe3a1"/><path d="M0 640q350-60 620-230 260-140 620 40 200 110 360 120v330H0z" fill="#4c5a3c"/><path d="M0 760q500-120 900-40t700-30v210H0z" fill="#35452c"/><g fill="#f3efe4"><ellipse cx="1080" cy="770" rx="34" ry="20"/><ellipse cx="1260" cy="730" rx="28" ry="16"/><ellipse cx="1420" cy="790" rx="38" ry="22"/></g><g fill="#222"><circle cx="1050" cy="762" r="10"/><circle cx="1236" cy="724" r="8"/><circle cx="1386" cy="780" r="11"/></g><g stroke="#4a3d6b" stroke-width="7" stroke-linecap="round" opacity=".5"><path d="M900 60l-20 60M1010 130l-20 60M700 90l-20 60M1330 110l-20 60M1480 60l-20 60"/></g>'},
    {name: 'A Night Out in Blackpool', by: 'He went for the illuminations. He says he was the illumination.', hat: 'seaside', at: [250, 200, 1.6],
      back: `<rect width="1600" height="900" fill="#0f1638"/><path d="M1080 760l60-600 60 600z" fill="none" stroke="#c0442c" stroke-width="16"/><path d="M1096 600h88M1110 460h60M1122 330h36" stroke="#c0442c" stroke-width="10"/><circle cx="1140" cy="140" r="16" fill="#ffe27a"/><rect y="760" width="1600" height="140" fill="#26305c"/><path d="M0 760h1600" stroke="#ffcf4a" stroke-width="6"/>${Array.from({length: 22}, (x, i) => `<circle cx="${30 + i * 73}" cy="${650 + 26 * Math.sin(i)}" r="13" fill="${['#ff5a6e', '#ffcf4a', '#5ee0a0', '#5aa9ff'][i % 4]}"/>`).join('')}<circle cx="1420" cy="560" r="130" fill="none" stroke="#5aa9ff" stroke-width="9"/><path d="M1420 430v260M1290 560h260M1328 468l184 184M1512 468l-184 184" stroke="#5aa9ff" stroke-width="4"/>`},
    {name: 'The Coronation', by: 'Attended by everyone who mattered, who was him. Gold leaf, real ermine, own light.', hat: 'crown', at: [590, 160, 1.7],
      back: `<rect width="1600" height="900" fill="#1c2c63"/><g fill="none" stroke="#f2c94c" stroke-width="10" opacity=".8"><path d="M560 900V260q0-200 240-220 240 20 240 220v640"/><path d="M80 900V400q0-160 170-170 170 10 170 170v500M1180 900V400q0-160 170-170 170 10 170 170v500"/></g>${rose(250, 420, 3)}${rose(1350, 420, 3)}<path d="M470 900q40-460 180-560h300q140 100 180 560z" fill="#a3142e"/><path d="M470 900q40-460 180-560l40 14q-130 130-150 546zM1130 900q-40-460-180-560l-40 14q130 130 150 546z" fill="#f7f3ea"/>`},
  ];
  const paint = (a, m) => `<svg class="art" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice">${a.back}<g transform="translate(${a.at[0]} ${a.at[1]}) scale(${a.at[2]})">${fridge(m || 'smug', a.hat).replace(/<svg[^>]*>|<\/svg>/g, '')}</g></svg>`;
  screen('art', 60000, el => {
    put(el, `<h1 class="ttl">The National Fridge Portrait Gallery</h1><div class="muted" style="margin-bottom:1.6rem">Your TV is called The Frame. He feels this was meant to be. Pick one to hang it on the whole screen.</div>
      <div class="gallery">${ART.map((a, i) => `<div class="f" ${attrs('hang', i)}><div class="gilt">${paint(a)}</div><div><b>${esc(a.name)}</b><span class="muted small">${esc(a.by)}</span></div></div>`).join('')}</div>`);
  });
  // One portrait on the whole TV. Left and right change it, and so does ten minutes.
  actions.hang = i => {
    i = +i;
    const el = document.createElement('div');
    el.className = 'full wall';
    let timer = null, live = null;
    const show = () => {
      const a = ART[i], s = S;
      el.innerHTML = `<div class="gilt">${paint(a, s ? mood(s) : 'smug')}</div><div class="plaque"><b>${esc(a.name)}</b><span>${esc(a.by)}</span><i>${s && s.temps.fridge != null ? 'The sitter is ' + t1(s.temps.fridge) + '°C today' : 'The sitter is resting'}</i></div>`;
      clearTimeout(timer); timer = setTimeout(() => step(1), 600000);
    };
    const step = n => { i = (i + n + ART.length) % ART.length; show(); };
    K.push({el, back: K.pop, close() { clearTimeout(timer); clearInterval(live); K.screenSaver(true); },
      key(k) {
        if (k === 'back') return false;
        if (k === 'right' || k === 'down' || k === 'chup') step(1); else if (k === 'left' || k === 'up' || k === 'chdown') step(-1); else if (k === 'ok') K.pop();
        return true;
      }});
    K.screenSaver(false);
    show();
    // His face keeps up with the real fridge.
    let was = S && mood(S);
    live = setInterval(() => { const m = S && mood(S); if (m !== was) { was = m; show(); } }, 5000);
  };

  // ---------- the cellar ----------
  const SNOB = {
    lager: 'Bright, cheerful, no secrets.', pilsner: 'A lager that has been to Prague and mentions it.', wheat: 'Cloudy. Refuses to explain itself.', cider: 'An apple that made something of itself.',
    golden: 'Sunshine, for people who live in Lancashire.', pale: 'Pale, but takes offence if you say so.', ipa: 'Will tell you about the hops. All of them.', sour: 'Not angry. Just disappointed.',
    amber: 'Warm heart, sensible shoes.', bitter: 'Has every right to be.', stout: 'Dark, brooding, reads poetry.', porter: 'Carries the stout’s bags. Resents it.', strong: 'Do not make plans.',
    alcohol_free: 'The designated driver. We salute it.', other: 'Papers not in order. Admitted on charm.',
  };
  screen('stock', 30000, (el, s) => {
    if (!$('.scroll', el)) el.innerHTML = '<h1 class="ttl"></h1><div class="scroll" style="top:9rem"><div class="beers"></div></div>';
    put($('h1', el), s.stock.length ? `${many(s.stock_total, 'guest')} in residence` : 'The cellar');
    // Each can be picked only so the remote can scroll a long list.
    put($('.beers', el), s.stock.map(b => `<div class="f beer" ${attrs('none', b.id)}><div class="n">${b.count}</div><div><b>${esc(b.name)}</b><span class="muted small">${esc(b.style_name)}${b.abv ? ', ' + b.abv + '%' : ''}</span><em>${b.count === 1 ? 'The last of its line. Be gentle.' : esc(SNOB[b.style] || SNOB.other)}</em></div></div>`).join('')
      || '<div class="empty" style="width:100%">Empty. He is, for now, a very handsome wardrobe.<br>Add your drinks in the Beer Fridge app on your phone.</div>');
  });
  actions.none = () => {};

  // ---------- the archives ----------
  const COL = {fridge: '#7fd3ff', garage: '#e08a2b', garden: '#c78be6'}, NAME = {fridge: 'His Coolness', garage: 'The garage (common)', garden: 'The garden (feral)'};
  let period = 'day', back = 0;
  SCREENS.hist = function () {
    K.view().innerHTML = '<div class="fp"><div class="chips ps"></div><div class="card chart"></div><div class="card nums" style="margin-top:1.6rem"></div></div>';
    const el = K.view().firstElementChild;
    every(60000, () => get(`fridgeapp/history?period=${period}&offset=${back}`).then(h => {
      if (K.tab() !== 'hist' || !document.contains(el)) return;
      put($('.ps', el), ['day', 'week', 'month', 'year'].map(p => `<div class="f chip ${p === period ? 'on' : ''}" ${attrs('period', p)}>${p[0].toUpperCase() + p.slice(1)}</div>`).join('')
        + `<div class="f chip ${h.has_older ? '' : 'off'}" ${attrs('shift', '-1')}>Earlier</div><div class="f chip ${back ? '' : 'off'}" ${attrs('shift', '1')}>Later</div>`);
      const n = {day: 8, week: 7, month: 8, year: 12}[h.period], mid = h.period === 'year' || h.period === 'week', marks = [];
      for (let i = 0; i < n; i++) {
        const t = h.from + (h.to - h.from) * (i + (mid ? .5 : 0)) / n, d = new Date(t * 1000);
        marks.push([t, h.period === 'day' ? hm(t) : h.period === 'week' ? DAY[d.getDay()].slice(0, 3) : (h.period === 'month' ? d.getDate() + ' ' : '') + MONTH[d.getMonth()].slice(0, 3), i || mid ? 'middle' : 'start']);
      }
      const box = $('.chart', el), gap = (h.step === 'day' ? 86400 : h.step) * 3.5;
      put(box, `<div class="row" style="justify-content:space-between;margin-bottom:1rem"><b>${esc(h.label)}</b><div>${['fridge', 'garage', 'garden'].filter(w => h.series[w].length).map(w => `<span class="key"><i style="background:${COL[w]}"></i>${NAME[w]}</span>`).join('')}</div></div>`
        + graph(box, {from: h.from, to: h.to, height: 38, marks, lines: ['garden', 'garage', 'fridge'].map(w => ({points: h.series[w].map(p => [p.t, p.avg]), colour: COL[w], width: w === 'fridge' ? 4 : 2.5, gap}))}));
      const f = h.stats.fridge, num = (v, t) => `<div><b>${v}</b><span class="muted small">${t}</span></div>`;
      put($('.nums', el), num(f ? t1(f.avg) + '°' : '–', 'his average') + num(f ? t1(f.low) + '° to ' + t1(f.high) + '°' : '–', 'his range (tenor)')
        + num(h.doors_total, 'intrusions') + num(h.compressor && h.compressor.runs != null ? h.compressor.runs : '–', 'compressor runs (Elgar)') + num(h.drunk, 'drinks released into the wild'));
      arrive();
    }));
  };
  actions.period = p => { period = p; back = 0; K.redraw(); };
  actions.shift = (n, el) => { if (el.classList.contains('off')) return; back = Math.min(0, back + (+n)); K.redraw(); };

  // ---------- Claire ----------
  let answer = null;         // {q, text}
  const HUFF = ['She\'s putting down her crossword. Loudly.', 'She heard you. She\'s choosing to finish this glass first.', 'She\'s rolling her eyes. Give it a second.', 'She says there\'s a queue. There isn\'t.', 'She\'s looking at you over her glasses.'];
  SCREENS.ask = function () {
    K.view().innerHTML = '<div class="fp"></div>';
    const el = K.view().firstElementChild;
    get('fridgeapp/ask').then(a => {
      if (K.tab() !== 'ask' || !document.contains(el)) return;
      // Saying you're having one takes it off the stock, which is too easy to press by mistake here.
      const qs = a.suggestions.filter(q => !/^I'm having/.test(q)).slice(0, 8).concat(['Why is this fridge so sophisticated?']);
      el.innerHTML = `<h1 class="ttl">Ask ${esc(a.bartender)}</h1><div class="muted" style="margin-bottom:1.4rem">She runs the bar inside the fridge. Excellent cocktails. Terrible manners.</div>
        <div class="askcols"><div class="qs">${qs.map(q => `<div class="f q" ${attrs('ask', q)}>${esc(q)}</div>`).join('')}</div><div class="card an"></div></div>`;
      el.tvName = a.bartender;
      showAnswer();
      arrive();
    }).catch(e => { if (document.contains(el)) put(el, `<div class="empty">${esc(e.message)}</div>`); });
  };
  function showAnswer() {
    const a = $('.an', K.view()); if (!a) return;
    put(a, answer ? `<h3>${esc(answer.q)}</h3>${esc(answer.text)}` : `<span class="muted">"Well? I haven't got all night. I have, but not for you." Pick a question.</span>`);
  }
  actions.ask = q => {
    const mine = answer = {q, text: pick(HUFF, ++turn)};
    showAnswer();
    const tell = t => { if (mine === answer) { mine.text = t; showAnswer(); } };
    get('fridgeapp/ask', {method: 'POST', body: JSON.stringify({q})}).then(j => {
      let tries = 0;
      (function look() {
        if (mine !== answer) return;
        get('fridgeapp/ask/' + j.id).then(r => {
          if (r.done) { tell(r.answer || r.error || 'No answer this time. Ask again.'); return; }
          setTimeout(look, 1000);
        }, e => { if (++tries > 5) tell(e.message); else setTimeout(look, 2000); });
      })();
    }).catch(e => tell(e.message));
  };

  // ---------- he complains, whichever page is open, when somebody opens the real door ----------
  let last = null;
  APP.tick = () => {
    if (document.hidden) return;
    load().then(s => {
      const at = s.doors ? s.doors.last : null, open = !!(s.state && s.state.door);
      const fresh = last && ((at && at !== last.at) || (open && !last.open));
      last = {at, open};
      if (!fresh) return;
      const was = $('.pop');
      if (was) was.remove();
      K.root().insertAdjacentHTML('beforeend', `<div class="pop"><div class="face">${fridge('shocked')}</div><div><b>${pick(OUTRAGE, ++turn)}</b><span class="muted">${open ? 'The door is still open. He is counting.' : `Somebody has been in. Opened ${times(s.doors.today)} today.`}</span></div></div>`);
      const box = $('.pop');
      setTimeout(() => box.remove(), 12000);
    }).catch(() => {});
  };
};
