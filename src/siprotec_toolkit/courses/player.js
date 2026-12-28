'use strict';
(() => {
const C = JSON.parse(document.getElementById('course').textContent);
const $ = s => document.querySelector(s);
const main = $('#main'), nav = $('#nav');
const KEY = 'course:' + C.id;
const lessons = new Map(C.lessons.map(l => [l.id, l]));

/* ---------- small helpers ---------- */
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === 'html') n.innerHTML = v;                 // only ever md() output
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) n.append(k);
  return n;
}
const esc = s => s.replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
function inline(s) {
  return esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}
function md(s) {
  return s.split(/\n{2,}/).map(p => {
    if (p.startsWith('## ')) return '<h2>' + inline(p.slice(3)) + '</h2>';
    if (/^- /.test(p)) return '<ul>' + p.split(/\n/).map(x => '<li>' + inline(x.replace(/^- /, '')) + '</li>').join('') + '</ul>';
    return '<p>' + inline(p) + '</p>';
  }).join('');
}
const p = (s, cls) => el('div', {html: md(s), class: cls});
const plain = s => s.replace(/[`*]|^## |^- /gm, '');
const button = (text, onclick, cls) => el('button', {type: 'button', onclick, class: cls}, text);
const fmt = (x, d = 2) => x.toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const internal = b => b.mark !== 'public' ? el('span', {class: 'tag internal'}, 'Internal') : null;
// Options are shown in a fixed mixed order, so the right one is not always in the author's place.
function order(id, n) {
  let h = 7; for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  const a = [...Array(n).keys()];
  for (let i = n - 1; i > 0; i--) { h = (h * 1103515245 + 12345) >>> 0; const j = (h >>> 8) % (i + 1); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

/* ---------- progress ---------- */
const walks = new Map((C.walkthroughs || []).map(w => [w.id, w])), cases = new Map((C.cases || []).map(c => [c.id, c]));
const blank = () => ({done: {}, notes: {}, quiz: [], cards: {}, steps: {}, cases: {}});
let saved = true;
function clean(x) {
  const s = blank();
  if (!x || typeof x !== 'object') return s;
  for (const id of Object.keys(x.done || {})) if (lessons.has(id) && x.done[id] === true) s.done[id] = true;
  for (const [k, v] of Object.entries(x.notes || {})) if (typeof v === 'string') s.notes[k] = v.slice(0, 20000);
  for (const [k, v] of Object.entries(x.cards || {})) if (v === true) s.cards[k] = true;
  for (const w of walks.values()) for (const c of w.chapters) for (const t of c.steps) { const k = w.id + ':' + t.n; if (x.steps && x.steps[k] === true) s.steps[k] = true; }
  for (const id of cases.keys()) if (x.cases && x.cases[id] === true) s.cases[id] = true;
  if (Array.isArray(x.quiz)) s.quiz = x.quiz.filter(q => q && Number.isFinite(q.score) && Number.isFinite(q.of) && typeof q.at === 'string').slice(-50);
  return s;
}
let S = blank();
try { S = clean(JSON.parse(localStorage.getItem(KEY))); } catch { saved = false; }
function save() {
  try { localStorage.setItem(KEY, JSON.stringify(S)); saved = true; } catch { saved = false; }
  drawNav();
}
const pct = () => lessons.size ? Math.round(100 * Object.keys(S.done).length / lessons.size) : 0;

const count = w => { const all = w.chapters.flatMap(c => c.steps); return [all.filter(t => S.steps[w.id + ':' + t.n]).length, all.length]; };

/* ---------- navigation ---------- */
function link(hash, text, done) {
  const here = location.hash.slice(1);
  return el('a', {href: '#' + hash, 'aria-current': here === hash || (hash.startsWith('w/') && here.startsWith(hash + '/')) || (!location.hash && hash === 'start') ? 'page' : null},
    text, done && el('span', {class: 'tick', 'aria-label': 'done'}, '✓'));
}
function drawNav() {
  nav.replaceChildren(link('start', 'Start'), el('h2', {}, 'Lessons'),
    ...C.outline.map((l, i) => l.id ? link('l/' + l.id, `${i + 1}. ${l.title}`, S.done[l.id])
      : el('div', {class: 'off'}, `${i + 1}. ${l.title}`, el('span', {class: 'soon'}, 'soon'))),
    el('h2', {}, 'Practice'),
    ...[...walks.values()].map(w => { const [d, n] = count(w); return link('w/' + w.id, w.title, n && d === n); }), ...[...cases.values()].map(c => link('c/' + c.id, 'Case: ' + c.title, S.cases[c.id])),
    ...(C.quiz || []).length ? [link('quiz', 'Quiz')] : [], ...(C.cards || []).length ? [link('cards', 'Flashcards')] : [],
    el('h2', {}, 'Reference'), link('ref', 'Glossary and sources'), link('progress', 'My progress'),
    el('div', {class: 'prog'}, el('div', {class: 'bar'}, el('i', {style: `width:${pct()}%`})),
      `${Object.keys(S.done).length} of ${lessons.size} available lessons. `, saved ? 'Saved in this browser.' : 'Not saved: this browser blocks storage. Export before you close.'));
}

/* ---------- blocks ---------- */
function choice(q, onanswer) {
  const box = el('div', {class: 'opts'}), why = el('div', {class: 'why', 'aria-live': 'polite'});
  const reveal = picked => {
    for (const b of box.children) {
      b.disabled = true;
      if (+b.dataset.i === q.answer) b.classList.add('right'); else if (+b.dataset.i === picked) b.classList.add('wrong');
    }
    const ok = picked === q.answer;
    why.replaceChildren(el('strong', {class: picked == null ? '' : ok ? 'ok' : 'no'}, picked == null ? 'Answer: ' + q.options[q.answer] : ok ? 'Correct.' : 'Not quite. The answer is: ' + q.options[q.answer]), p(q.why));
    if (onanswer && picked != null) onanswer(ok);
  };
  for (const i of order(q.q, q.options.length)) box.append(el('button', {type: 'button', 'data-i': i, onclick: () => reveal(i)}, q.options[i]));
  return {box, why, reveal};
}
const show = {
  text: b => p(b.md),
  note: b => el('div', {class: 'card note'}, el('h3', {}, 'Instructor note' + (b.minutes ? ` · ${b.minutes} min` : '')), p(b.md)),
  figure: b => el('figure', {}, b.data ? el('button', {type: 'button', class: 'pic', 'aria-label': 'Enlarge: ' + b.alt, onclick: e => zoom(b, e.currentTarget)}, el('img', {src: b.data, alt: b.alt}))
    : el('div', {class: 'pending'}, 'Picture pending: ' + b.alt), el('figcaption', {}, b.caption + ' ', internal(b))),
  example: b => el('div', {class: 'card ex'}, el('h3', {}, 'Worked example: ' + b.title), el('ol', {}, b.steps.map(s => el('li', {html: inline(s)}))), el('div', {class: 'res', html: inline(b.result)})),
  table: b => { const num = b.head.map((_, i) => b.rows.every(r => /^[\d.,]+( Hz| %)?$/.test(r[i])));
    return el('div', {class: 'scroll', tabindex: 0, role: 'region', 'aria-label': b.caption || b.label || 'Table'}, el('table', {}, b.caption && el('caption', {}, b.caption), el('thead', {}, el('tr', {}, b.head.map((h, i) => el('th', {scope: 'col', class: num[i] && 'n'}, h)))),
      el('tbody', {}, b.rows.map(r => el('tr', {}, r.map((c, i) => b.plain ? el('td', {}, c) : el('td', {class: num[i] && 'n', html: inline(c)}))))))); },
  check: b => { const c = choice(b); return el('div', {class: 'card'}, el('h3', {}, 'Check yourself'), p(b.q), c.box,
    document.body.classList.contains('present') && button('Show answer', e => { c.reveal(null); e.target.remove(); }), c.why); },
  rule: b => el('div', {class: 'card'}, el('div', {class: 'row between'}, el('h3', {}, b.title), internal(b)), p(b.text), (b.table || []).length > 1 && show.table({head: b.table[0], rows: b.table.slice(1), label: b.title}), el('p', {class: 'cite'}, 'Source: ' + b.cite)),
  takeaway: b => { const id = 't-' + b.id; return el('div', {class: 'card'}, el('h3', {}, el('label', {for: id}, b.title || 'Your takeaway')), p(b.prompt),
    el('textarea', {id, oninput: e => { S.notes[b.id] = e.target.value; save(); }}, S.notes[b.id] || '')); },
  lab: b => ({'port-load': portLab, 'test-mode': testLab})[b.id]()
};
function block(b) {
  const n = show[b.type](b);
  if (['text', 'example', 'table', 'check'].includes(b.type) && b.mark !== 'public') n.prepend(internal(b));
  return n;
}

/* ---------- lab: load one port ---------- */
function portLab() {
  const {golden, link: LINK, limit: LIMIT} = C.labs, box = el('section', {class: 'card lab', 'aria-label': 'Lab: load one port'});
  if (!Labs.selfCheck(golden, LINK, LIMIT)) { box.append(el('h3', {}, 'Lab: load one port'), 'This lab is switched off because its formula no longer matches the toolkit. Rebuild the course.'); return box; }
  const RATES = [[4000, 1], [4000, 2], [4800, 1], [4800, 2], [12800, 8], [14400, 6], [15360, 8]];
  const tasks = [
    {name: 'Task 1', ask: 'A 9-2 LE stream: 8 channels at 4,800 Hz, one sample per frame. How many fit on this port?', r: 2, ch: 8, id: 10},
    {name: 'Task 2', ask: 'Same stream, but two samples per frame. How many now?', r: 3, ch: 8, id: 10},
    {name: 'Task 3', ask: 'One flexible stream: 12 channels, 4,800 Hz, one sample per frame, a 15-character stream name. How many?', r: 2, ch: 12, id: 15},
    {name: 'Free play', r: 2, ch: 8, id: 10}];
  let t = 0, open = false, guess = null, v;
  const rate = () => Labs.svMbps(RATES[v.r][0], RATES[v.r][1], v.ch, v.id, v.vlan, v.prp);
  function pick(i) { t = i; open = !tasks[i].ask; guess = null; v = {r: tasks[i].r, ch: tasks[i].ch, id: tasks[i].id, vlan: true, prp: true, n: 1}; draw(); }
  function draw() {
    const T = tasks[t];
    box.replaceChildren(el('h3', {}, 'Lab: load one port'), el('p', {class: 'meta'}, `One ${LINK} Mbit/s port. Keep sampled values within ${LIMIT * 100} %.`),
      el('div', {class: 'tabs'}, tasks.map((x, i) => el('button', {type: 'button', 'aria-pressed': String(i === t), onclick: () => pick(i)}, x.name))));
    if (!open) {
      const inp = el('input', {type: 'number', min: 0, max: 99, id: 'guess', inputmode: 'numeric'}), msg = el('p', {class: 'no', 'aria-live': 'polite'});
      const go = () => { if (inp.value === '' || !Number.isInteger(+inp.value) || +inp.value < 0) { msg.textContent = 'Type a whole number first.'; return; } guess = +inp.value; open = true; draw(); };
      inp.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
      box.append(p(T.ask), el('label', {for: 'guess'}, 'My prediction (streams)'), inp, el('div', {class: 'row', style: 'margin-top:12px'}, button('Reveal', go, 'primary')), msg);
      return;
    }
    const out = el('div', {'aria-live': 'polite'});
    if (guess != null) {
      const m = rate(), fit = Labs.streamsPerLink(m, LINK, LIMIT); v.n = fit;
      box.append(el('p', {}, el('strong', {class: guess === fit ? 'ok' : 'no'}, guess === fit ? `Correct: ${fit} streams.` : `You said ${guess}. The answer is ${fit}.`),
        ` ${LINK * LIMIT} ÷ ${fmt(m)} = ${fmt(LINK * LIMIT / m)}, rounded down.`));
      guess = null;
    }
    const range = (label, key, min, max) => { const o = el('output', {}, String(v[key])), id = 'r-' + key;
      return [el('label', {for: id}, label + ': ', o), el('input', {type: 'range', id, min, max, value: v[key], oninput: e => { v[key] = +e.target.value; o.textContent = v[key]; res(); }})]; };
    const tick = (label, key) => el('label', {class: 'chk'}, el('input', {type: 'checkbox', checked: v[key], onchange: e => { v[key] = e.target.checked; res(); }}), label);
    const sel = el('select', {id: 'r-rate', onchange: e => { v.r = +e.target.value; res(); }}, RATES.map((r, i) => el('option', {value: i, selected: i === v.r}, `${r[0].toLocaleString('en-US')} Hz, ${r[1]} per frame`)));
    function res() {
      const m = rate(), all = m * v.n, share = all / LINK, over = share > LIMIT + 1e-9;
      out.replaceChildren(el('div', {class: 'meter' + (over ? ' over' : ''), role: 'img', 'aria-label': `${fmt(share * 100, 1)} % of the port used, limit ${LIMIT * 100} %`},
        el('i', {style: `width:${Math.min(100, share * 100)}%`}), el('b', {style: `left:${LIMIT * 100}%`}), el('span', {style: `left:${LIMIT * 100}%`}, `${LIMIT * 100} % limit`)),
        el('div', {class: 'big' + (over ? ' no' : '')}, `${fmt(all, 1)} Mbit/s of ${LINK}`),
        el('p', {}, over ? (share > 1 ? 'The port cannot carry this. Frames will be lost.' : 'Over the limit. Too little room is left for GOOSE bursts, time sync and testing.') : `Within the limit. ${Labs.streamsPerLink(m, LINK, LIMIT) - v.n} more of these would still fit.`),
        el('dl', {class: 'dl'}, el('dt', {}, 'Bytes per frame'), el('dd', {}, String(Labs.svFrameBytes(v.ch, RATES[v.r][1], v.id, v.vlan, v.prp))),
          el('dt', {}, 'Frames per second'), el('dd', {}, (RATES[v.r][0] / RATES[v.r][1]).toLocaleString('en-US')), el('dt', {}, 'Mbit/s per stream'), el('dd', {}, fmt(m))));
    }
    box.append(...range('Streams on the port', 'n', 0, 20), out, el('label', {for: 'r-rate'}, 'Sampling rate and samples per frame'), sel,
      ...range('Channels per stream', 'ch', 1, 32), ...range('Characters in the stream name', 'id', 1, 34), tick('VLAN tag', 'vlan'), tick('PRP trailer', 'prp'));
    res();
  }
  pick(0);
  return box;
}

/* ---------- lab: test mode and simulation ---------- */
function testLab() {
  const box = el('section', {class: 'card lab', 'aria-label': 'Lab: which message counts?'});
  if (!Labs.testCheck(C.labs.test, C.labs.sv)) { box.append(el('h3', {}, 'Lab: which message counts?'), 'This lab is switched off because its rules no longer match the toolkit. Rebuild the course.'); return box; }
  const OUT = ['The breaker contact operates', 'The relay acts, but the contact stays open', 'The relay does not act'];
  const outcome = r => r.contact ? 0 : r.acts ? 1 : 2;
  const tasks = [
    {name: 'Task 1', ask: 'The relay is On and simulation is off. A test set sends a simulated trip, and no real trip is present.', v: {beh: 'on', sim: false, real: 'none', simulated: 'false'}},
    {name: 'Task 2', ask: 'Someone turned simulation on but forgot Test mode. The test set sends a simulated trip without the test flag.', v: {beh: 'on', sim: true, real: 'none', simulated: 'false'}},
    {name: 'Task 3', ask: 'The relay is in Test/relay blocked and simulation is on. The simulated trip carries the test flag.', v: {beh: 'test/blocked', sim: true, real: 'none', simulated: 'true'}},
    {name: 'Free play', v: {beh: 'on', sim: false, real: 'false', simulated: 'none'}}];
  const flag = x => x === 'none' ? null : x === 'true';
  let t = 0, open = false, guess = null, v;
  const result = () => Labs.receive(v.beh, v.sim, flag(v.real), flag(v.simulated));
  function pick(i) { t = i; open = !tasks[i].ask; guess = null; v = {mu: 'on', ...tasks[i].v}; draw(); }
  function why(r) {
    if (!r.source) return v.simulated !== 'none' ? 'Simulation is off, so the simulated copy is ignored, and there is no real message.' : 'No trip message reaches the relay.';
    const copy = r.source === 'simulated' ? 'Simulation is on, so the relay takes the simulated copy.' : v.simulated === 'none' ? 'The relay takes the real message.' : 'Simulation is off, so the simulated copy is ignored and the relay takes the real message.';
    return copy + (r.data === 'not processed' ? ' It is off, so it processes nothing.' : r.data === 'invalid' ? ' The message carries the test flag but the relay is not in Test, so the data counts as invalid.' : r.contact ? ' The data is valid and nothing blocks the output.' : ' The data is valid, but the relay outputs are blocked.');
  }
  function draw() {
    const T = tasks[t];
    box.replaceChildren(el('h3', {}, 'Lab: which message counts?'), el('p', {class: 'meta'}, 'A trip message reaches the relay by GOOSE. What does the relay do?'),
      el('div', {class: 'tabs'}, tasks.map((x, i) => el('button', {type: 'button', 'aria-pressed': String(i === t), onclick: () => pick(i)}, x.name))));
    if (!open) { box.append(p(T.ask), el('p', {class: 'meta'}, 'Your prediction:'), el('div', {class: 'opts'}, OUT.map((o, i) => button(o, () => { guess = i; open = true; draw(); })))); return; }
    if (guess != null) { const want = outcome(result()); box.append(el('p', {}, el('strong', {class: guess === want ? 'ok' : 'no'}, guess === want ? 'Correct. ' : `Not quite. ${OUT[want]}. `), why(result()))); guess = null; }
    const out = el('div', {'aria-live': 'polite'});
    const pickOne = (label, key, opts) => { const id = 's-' + key; return [el('label', {for: id}, label), el('select', {id, onchange: e => { v[key] = e.target.value; res(); }}, opts.map(([x, n]) => el('option', {value: x, selected: v[key] === x}, n)))]; };
    const modes = [['on', 'On'], ['on-blocked', 'On, outputs blocked'], ['test', 'Test'], ['test/blocked', 'Test/relay blocked'], ['off', 'Off']];
    const copy = [['none', 'Not on the network'], ['false', 'Trip, test flag off'], ['true', 'Trip, test flag on']];
    function res() {
      const r = result(), k = outcome(r), sv = Labs.svUsed(v.beh, v.mu);
      out.replaceChildren(el('div', {class: 'big' + (k === 0 ? ' no' : '')}, OUT[k]), el('p', {}, why(r)),
        el('dl', {class: 'dl'}, el('dt', {}, 'Copy used'), el('dd', {}, r.source || 'none'), el('dt', {}, 'Data counts as'), el('dd', {}, r.data || 'nothing received'), el('dt', {}, 'Relay sends with'), el('dd', {}, r.sends),
          el('dt', {}, 'Sampled values'), el('dd', {class: sv ? 'ok' : 'no'}, sv ? 'used' : 'not used')));
    }
    box.append(out, ...pickOne('Relay mode', 'beh', modes),
      el('label', {class: 'chk'}, el('input', {type: 'checkbox', checked: v.sim, onchange: e => { v.sim = e.target.checked; res(); }}), 'Simulation on in the relay'),
      ...pickOne('Real trip message', 'real', copy), ...pickOne('Simulated trip message', 'simulated', copy), ...pickOne('Merging unit mode (for sampled values)', 'mu', modes),
      el('p', {class: 'meta', style: 'margin-top:12px'}, 'In a SIPROTEC 5, setting 91.151 also decides whether outputs operate in Test.'));
    res();
  }
  pick(0);
  return box;
}

/* ---------- pages ---------- */
const page = (cls, ...k) => el('div', {class: 'page ' + (cls || '')}, ...k);
function start() {
  const next = C.lessons.find(l => !S.done[l.id]) || C.lessons[0];
  return page('', el('h1', {}, C.title), p(C.summary, 'lead'), el('div', {class: 'row acts'}, el('a', {href: '#l/' + next.id}, button(pct() ? 'Continue' : 'Start the first lesson', null, 'primary'))),
    el('h2', {}, 'After this course you can'), el('ul', {}, C.goals.map(g => el('li', {}, g))),
    el('h2', {}, 'Who it is for'), p(C.audience), C.prerequisites && el('ul', {}, C.prerequisites.map(g => el('li', {}, g))),
    el('h2', {}, 'Lessons'), el('ol', {}, C.outline.map(o => el('li', {}, o.id ? el('a', {href: '#l/' + o.id}, o.title) : o.title, el('span', {class: 'meta'}, o.id ? ` · ${lessons.get(o.id).minutes} min` : ' · in preparation')))));
}
function lesson(id) {
  const l = lessons.get(id); if (!l) return start();
  const n = C.outline.findIndex(o => o.id === id), ids = [...lessons.keys()], i = ids.indexOf(id);
  const done = () => { if (S.done[id]) delete S.done[id]; else S.done[id] = true; save(); route(false); };
  return page(l.blocks.some(b => b.type === 'lab') ? 'lab2' : '',
    el('div', {}, el('p', {class: 'meta'}, `Lesson ${n + 1} of ${C.outline.length} · ${l.minutes} min`), el('h1', {}, l.title), p(l.summary, 'lead'),
      el('div', {class: 'card'}, el('h3', {}, 'You will be able to'), el('ul', {}, l.goals.map(g => el('li', {}, g))))),
    ...l.blocks.map(b => { const x = block(b); if (b.type !== 'lab') x.classList.add('step'); return x; }),
    el('div', {class: 'row between acts'}, i > 0 ? el('a', {href: '#l/' + ids[i - 1]}, 'Previous lesson') : el('span'),
      button(S.done[id] ? 'Completed. Mark as not done' : 'Mark lesson complete', done, S.done[id] ? '' : 'primary'), i + 1 < ids.length ? el('a', {href: '#l/' + ids[i + 1]}, 'Next lesson') : cases.size ? el('a', {href: '#c/' + [...cases.keys()][0]}, 'Go to the case') : (C.quiz || []).length ? el('a', {href: '#quiz'}, 'Go to the quiz') : el('span')));
}
function walk(id, k) {
  const w = walks.get(id); if (!w) return start();
  const intro = [el('h1', {}, w.title), p(w.summary, 'lead')], state = c => c.steps.filter(t => S.steps[w.id + ':' + t.n]).length;
  if (!w.chapters.length) return page('', ...intro, el('div', {class: 'pending'}, 'The step log was not available when this page was built.'));
  const c = w.chapters[k];
  if (!c) { const [d, n] = count(w); return page('', ...intro, el('p', {class: 'meta'}, `${d} of ${n} steps done`),
    el('ol', {class: 'chapters'}, w.chapters.map((x, i) => el('li', {}, el('a', {href: `#w/${id}/${i + 1}`}, x.title), el('span', {class: 'meta'}, ` · steps ${x.steps[0].n} to ${x.steps[x.steps.length - 1].n} · ${state(x)} of ${x.steps.length} done`))))); }
  const note = el('p', {class: 'meta', 'aria-live': 'polite'}), left = () => { note.textContent = `${state(c)} of ${c.steps.length} steps done in this chapter`; }; left();
  const nextTo = (i, text) => w.chapters[i] ? el('a', {href: `#w/${id}/${i + 1}`}, text + ': ' + w.chapters[i].title) : el('span');
  return page('wide', el('p', {class: 'meta'}, el('a', {href: '#w/' + id}, w.title), ` · chapter ${k + 1} of ${w.chapters.length}`), el('h1', {}, c.title), note,
    ...c.steps.map(t => { const key = w.id + ':' + t.n; return el('section', {class: 'card step'}, el('div', {class: 'row between'}, el('h2', {class: 'flat'}, `${t.n}. ${t.action}`),
      el('label', {class: 'chk'}, el('input', {type: 'checkbox', checked: S.steps[key], onchange: e => { if (e.target.checked) S.steps[key] = true; else delete S.steps[key]; save(); left(); }}), 'Done')),
      t.path && el('p', {class: 'path'}, t.path), t.why && el('p', {}, el('strong', {}, 'Why: '), t.why),
      t.changes.length > 0 && show.table(t.changes.some(x => x[1]) ? {head: ['Setting', 'Before', 'Set to'], rows: t.changes, plain: true} : {head: ['Setting', 'Set to'], rows: t.changes.map(x => [x[0], x[2]]), plain: true}),
      t.data ? el('button', {type: 'button', class: 'pic', 'aria-label': 'Enlarge the picture of step ' + t.n, onclick: e => zoom({data: t.data, alt: t.action}, e.currentTarget)}, el('img', {src: t.data, alt: 'DIGSI after step ' + t.n + ': ' + t.action})) : el('div', {class: 'pending'}, 'Picture pending: needs the bench session'),
      t.notes && el('p', {class: 'tip'}, t.notes), t.refs.length > 0 && el('p', {class: 'cite'}, 'Manual: ' + t.refs.join('; '))); }),
    el('div', {class: 'row between acts'}, nextTo(k - 1, 'Previous'), nextTo(k + 1, 'Next')));
}
function casePage(id) {
  const c = cases.get(id); if (!c) return start();
  const after = el('div', {hidden: true}); let left = c.questions.length;
  const ask = c.questions.map((q, i) => { const ch = choice(q, () => { if (--left === 0) { S.cases[id] = true; save(); after.hidden = false; } else ask[i + 1].hidden = false; });
    return el('div', {class: 'card step', hidden: i > 0}, el('h3', {}, `Question ${i + 1} of ${c.questions.length}`), p(q.q), ch.box, ch.why); });
  after.append(...c.after.map(b => { const x = block(b); x.classList.add('step'); return x; }));
  return page('wide', el('p', {class: 'meta'}, `Case · ${c.minutes} min`), el('h1', {}, c.title), p(c.summary, 'lead'), ...c.evidence.map(b => { const x = block(b); x.classList.add('step'); return x; }),
    el('h2', {}, 'Commit to an answer'), ...ask, after);
}
function quiz() {
  const Q = C.quiz || [], per = {}; let left = Q.length, score = 0;
  const end = el('div', {'aria-live': 'polite'});
  const best = S.quiz.length ? Math.max(...S.quiz.map(q => q.of ? q.score / q.of : 0)) : null;
  return page('', el('h1', {}, 'Quiz'), p(`${Q.length} questions. Each answer is explained as soon as you choose, and only your first choice counts.`, 'lead'), best != null && el('p', {class: 'meta'}, `Best so far: ${Math.round(best * 100)} %`),
    ...Q.map((q, i) => { const c = choice(q, ok => {
      const s = per[q.lesson] = per[q.lesson] || [0, 0]; s[1]++; if (ok) { s[0]++; score++; }
      if (--left === 0) { S.quiz.push({score, of: Q.length, at: new Date().toISOString()}); save();
        end.replaceChildren(el('div', {class: 'card'}, el('h2', {style: 'margin-top:0'}, `Score: ${score} of ${Q.length}`), el('ul', {}, Object.entries(per).map(([k, s]) => el('li', {}, el('a', {href: '#l/' + k}, lessons.get(k).title), `: ${s[0]} of ${s[1]}`))), button('Try again', () => route(), 'primary'))); end.scrollIntoView({block: 'center'}); }
      });
      return el('div', {class: 'card step'}, el('h3', {}, `Question ${i + 1}`), p(q.q), c.box, c.why); }), end);
}
function cards() {
  const all = C.cards || [], box = el('div'); let deck = all.filter(c => !S.cards[c.id]);
  if (!deck.length) deck = [...all];
  function draw() {
    const c = deck[0]; let back = false;
    if (!c) { box.replaceChildren(el('div', {class: 'card flash'}, 'All cards known.'), button('Start over', () => { S.cards = {}; save(); deck = [...all]; draw(); })); return; }
    const face = el('div', {class: 'card flash', 'aria-live': 'polite'}, c.front), acts = el('div', {class: 'row'});
    const flip = () => { back = true; face.replaceChildren(p(c.back)); acts.replaceChildren(button('I knew it', () => { S.cards[c.id] = true; save(); deck.shift(); draw(); }, 'primary'), button('Show again later', () => { deck.push(deck.shift()); draw(); })); };
    acts.append(button('Turn over', flip, 'primary')); box.replaceChildren(el('p', {class: 'meta'}, `${deck.length} to go`), face, acts);
  }
  draw(); return page('', el('h1', {}, 'Flashcards'), p('Say the answer aloud, then turn the card over.', 'lead'), box);
}
function ref() {
  const src = [...new Set([...C.lessons.flatMap(l => l.blocks), ...[...cases.values()].flatMap(c => [...c.evidence, ...c.after])].filter(b => b.type === 'rule').map(b => b.cite))];
  return page('', el('h1', {}, 'Glossary and sources'), ...(C.glossary || []).map(g => el('div', {}, el('h3', {}, g.term), p(g.text))), el('h2', {}, 'Sources'), el('ul', {}, src.map(s => el('li', {}, s))));
}
function progress() {
  const file = el('input', {type: 'file', accept: '.json', id: 'rest', onchange: async e => {
    try { const x = JSON.parse(await e.target.files[0].text()); if (x.course !== C.id) throw 0; S = clean(x.progress); save(); route(false); }
    catch { msg.textContent = 'That file is not a progress export of this course. Nothing was changed.'; } }}), msg = el('p', {class: 'no', 'aria-live': 'polite'});
  const exp = () => { const u = URL.createObjectURL(new Blob([JSON.stringify({course: C.id, exported: new Date().toISOString(), progress: S}, null, 1)], {type: 'application/json'}));
    el('a', {href: u, download: C.id + '-progress.json'}).click(); setTimeout(() => URL.revokeObjectURL(u), 1000); };
  return page('', el('h1', {}, 'My progress'), p('Everything stays in this browser. Nothing is sent anywhere.', 'lead'), el('ul', {}, C.lessons.map(l => el('li', {}, `${l.title}: ${S.done[l.id] ? 'complete' : 'open'}`)), [...walks.values()].map(w => el('li', {}, `${w.title}: ${count(w).join(' of ')} steps`)), [...cases.values()].map(c => el('li', {}, `Case, ${c.title}: ${S.cases[c.id] ? 'complete' : 'open'}`))),
    el('h2', {}, 'Quiz results'), S.quiz.length ? el('ul', {}, S.quiz.map(q => el('li', {}, `${q.at.slice(0, 10)}: ${q.score} of ${q.of}`))) : el('p', {}, 'No attempts yet.'),
    el('h2', {}, 'Move to another computer'), el('div', {class: 'row'}, button('Export progress', exp, 'primary'), el('label', {for: 'rest'}, 'Restore from a file:'), file), msg,
    el('h2', {}, 'Start again'), button('Clear my progress', e => { if (e.target.dataset.sure) { S = blank(); save(); route(); } else { e.target.dataset.sure = 1; e.target.textContent = 'Press again to clear lessons, notes and scores'; } }));
}
function find(q) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean), hits = [];
  const add = (hash, title, text) => { const low = (title + ' ' + text).toLowerCase(); if (words.every(w => low.includes(w))) { const at = Math.max(0, text.toLowerCase().indexOf(words[0]) - 50); hits.push(el('div', {class: 'card'}, el('a', {href: '#' + hash}, title), el('p', {class: 'meta'}, plain(text).slice(at, at + 180)))); } };
  for (const l of C.lessons) add('l/' + l.id, l.title, [l.summary, ...l.blocks.filter(b => b.type !== 'note').flatMap(b => [b.md, b.title, b.text, b.caption, b.q, b.why, ...(b.steps || [])])].filter(Boolean).join(' '));
  for (const w of walks.values()) w.chapters.forEach((c, i) => c.steps.forEach(t => add(`w/${w.id}/${i + 1}`, `${w.title}: ${t.n}. ${t.action}`, [t.path, t.why, t.notes, ...t.changes.map(x => x.join(' '))].join(' '))));
  for (const g of C.glossary || []) add('ref', g.term, g.text);
  return page('', el('h1', {}, 'Search'), el('p', {class: 'lead'}, `${hits.length} result${hits.length === 1 ? '' : 's'} for “${q}”`), ...hits);
}

/* ---------- presenter, zoom, theme, routing ---------- */
let at = -1, began = 0, tickId = 0;
function step(d) {
  const all = [...main.querySelectorAll('.step')].filter(x => x.offsetParent); if (!all.length) return;
  all.forEach(x => x.classList.remove('at')); at = Math.max(0, Math.min(all.length - 1, at + d)); all[at].classList.add('at'); all[at].scrollIntoView({block: 'center'});
}
$('#present').addEventListener('click', e => {
  const on = document.body.classList.toggle('present'); e.currentTarget.setAttribute('aria-pressed', on); $('#clock').hidden = !on; clearInterval(tickId);
  if (on) { began = Date.now(); const draw = () => { const s = Math.floor((Date.now() - began) / 1000); $('#clock').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }; draw(); tickId = setInterval(draw, 1000); }
  route(false);
});
let back = null;
function zoom(b, from) { back = from; const z = $('#zoom'); z.querySelector('img').src = b.data; z.querySelector('img').alt = b.alt; z.hidden = false; z.querySelector('button').focus(); }
function unzoom() { $('#zoom').hidden = true; if (back) back.focus(); }
$('#zoom').addEventListener('click', unzoom);
document.addEventListener('keydown', e => {
  if (!$('#zoom').hidden) { if (e.key === 'Escape') unzoom(); if (e.key === 'Tab') e.preventDefault(); return; }
  if (document.body.classList.contains('present') && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && ['ArrowRight', 'ArrowLeft', 'PageDown', 'PageUp'].includes(e.key)) { e.preventDefault(); step(/Right|Down/.test(e.key) ? 1 : -1); }
});
const dark = d => { document.documentElement.dataset.theme = d ? 'dark' : 'light'; $('#theme').textContent = d ? 'Light' : 'Dark'; };
let isDark = matchMedia('(prefers-color-scheme:dark)').matches;
try { const t = localStorage.getItem('course-theme'); if (t) isDark = t === 'dark'; } catch {}
dark(isDark);
$('#theme').addEventListener('click', () => { isDark = !isDark; dark(isDark); try { localStorage.setItem('course-theme', isDark ? 'dark' : 'light'); } catch {} });
$('#menu').addEventListener('click', e => e.currentTarget.setAttribute('aria-expanded', nav.classList.toggle('open')));
$('#search').addEventListener('input', e => { const q = e.target.value.trim(); if (q) put(find(q)); else route(false); });
$('#skip').addEventListener('click', e => { e.preventDefault(); main.focus(); });
const EDITION = {mine: 'My edition', team: 'Team edition: internal use', customer: ''};
function put(n) {
  n.append(el('div', {class: 'foot'}, `${EDITION[C.edition] ? EDITION[C.edition] + '. ' : ''}Built ${C.built}. Training material only: follow your site procedures and the current device manuals.`));
  if (n.classList.contains('lab2')) n.lastChild.style.gridColumn = '1';
  main.replaceChildren(n); at = -1;
}
function route(top = true) {
  const h = decodeURIComponent(location.hash.slice(1));
  const q = h.split('/');
  put(q[0] === 'l' ? lesson(q[1]) : q[0] === 'w' ? walk(q[1], q[2] ? q[2] - 1 : -1) : q[0] === 'c' ? casePage(q[1]) : ({quiz, cards, ref, progress}[h] || start)());
  drawNav();
  if (top) { $('#search').value = ''; nav.classList.remove('open'); $('#menu').setAttribute('aria-expanded', 'false'); scrollTo({top: 0, behavior: 'instant'}); main.focus({preventScroll: true}); }
}
addEventListener('hashchange', () => route());
document.title = C.title; $('#ctitle').textContent = C.title;
$('#edition').textContent = EDITION[C.edition]; $('#edition').hidden = !EDITION[C.edition];
route();
})();
