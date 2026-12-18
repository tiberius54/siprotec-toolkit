// Fault viewer tab: zoomable waveforms, two cursors, binary timeline, phasors.
// All numbers come from /api/viewer (core.fault_analysis); this file only
// draws them, picks samples at the cursors and rotates angles for display.
(() => {
"use strict";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const fmt = (v, d) => v == null || !isFinite(v) ? "–" : (Math.abs(v) >= 1000 ? v.toFixed(0) : Math.abs(v) >= 100 ? v.toFixed(d ?? 1) : Math.abs(v) >= 1 ? v.toFixed(d ?? 2) : v.toFixed(d ?? 3));
const deg = a => (((a * 180 / Math.PI) + 540) % 360) - 180;
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const L = 210, R = 14;          // plot margins in CSS px, shared by every canvas
const STRIP = 150, ROW = 17;    // analog strip height, binary row height

let J = null;                   // /api/viewer result
const S = {view: [0, 1], c1: null, c2: null, primary: true, rms: false, sel: new Set(), ref: null};

function phaseColor(label, i) {
  const m = / ?(?:phs )?([ABC])$/.exec(label);
  if (m) return css({A: "--s1", B: "--s2", C: "--s3"}[m[1]]);
  return ["#7a5195", "#5e6070", "#2f4b7c", "#a05195"][i % 4];
}
function scale(ch) { return S.primary ? ch.to_primary : ch.to_secondary; }
function valueAt(ch, k) {
  if (!ch.ok) return null;
  if (S.rms) { const re = ch.re[k], im = ch.im[k]; return re == null ? null : Math.hypot(re, im) * scale(ch); }
  const y = ch.y[k]; return y == null ? null : y * scale(ch);
}
function phasorAt(ch, k) {
  if (!ch.ok || ch.re[k] == null) return null;
  return {re: ch.re[k] * scale(ch), im: ch.im[k] * scale(ch)};
}
function idxAt(t) { // nearest sample to time t (ms)
  const a = J.t_ms; let lo = 0, hi = a.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (a[m] < t) lo = m; else hi = m; }
  return Math.abs(a[lo] - t) <= Math.abs(a[hi] - t) ? lo : hi;
}
function niceTicks(a, b, n) {
  const span = b - a; if (!(span > 0)) return [];
  const raw = span / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 5, 10].map(m => m * mag).find(s => span / s <= n) || raw;
  const out = []; for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

// ---------- load ----------
$("#vGo").onclick = async () => {
  const files = [...$("#vFiles").files];
  if (!files.length) return window.showError("Choose the record's .cfg and .dat files.");
  const busy = $("#vBusy");
  const read = f => new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok({name: f.name, b64: r.result.split(",")[1]}); r.onerror = bad; r.readAsDataURL(f); });
  window.showError(""); busy.style.display = "inline";
  try {
    const res = await fetch("/api/viewer", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({files: await Promise.all(files.map(read))})});
    const j = await res.json(); if (!res.ok) throw new Error(j.error || res.statusText);
    J = j; start();
  } catch (e) { window.showError(String(e.message || e)); }
  finally { busy.style.display = "none"; }
};

function start() {
  const t = J.t_ms;
  S.view = [t[0], t[t.length - 1]];
  S.c1 = idxAt(Math.min(20, t[t.length - 1])); S.c2 = idxAt(0);
  S.sel = new Set(J.channels.filter(c => c.ok && !c.health.length).map(c => c.name));
  const firstV = J.sets.find(s => s.kind === "V"), firstI = J.sets.find(s => s.kind === "I");
  S.ref = (firstV || firstI)?.channels[0] || J.channels.find(c => c.ok)?.name || null;
  const h = J.header || {};
  $("#vOut").innerHTML = `
  <div class="card"><div class="kv">
    <div><b>Fault number</b>${esc(h["Fault number"] || "–")}</div>
    <div><b>Station / device</b>${esc(J.station)} · ${esc(J.device)}</div>
    <div><b>Start</b>${esc(J.start)}</div>
    <div><b>Trigger</b>${esc(h["Trigger name"] || "–")}</div>
    <div><b>Sampling</b>${fmt(J.rate_hz, 0)} Hz · ${fmt(J.line_hz, 0)} Hz · ${J.samples} samples${J.step > 1 ? ` (every ${J.step}th shown)` : ""}</div>
    <div><b>Binaries</b>${J.binaries.length} of ${J.digitals} change or are on</div></div></div>
  <div class="card vw">
    <div class="vbar">
      <div class="seg" id="vPS"><button data-v="1" class="on">Primary</button><button data-v="0">Secondary</button></div>
      <div class="seg" id="vMode"><button data-v="0" class="on">Instantaneous</button><button data-v="1">RMS (fundamental)</button></div>
      <div class="seg" id="vWin"><button data-w="-50,150">−50 to +150 ms</button><button data-w="-200,400">−200 to +400 ms</button><button data-w="all" class="on">Whole record</button></div>
      <span class="vcur" id="vCur"></span>
    </div>
    <p class="vhelp">Wheel to zoom, drag to pan, double-click to reset. Click sets cursor 1, Shift+click or right-click sets cursor 2. Left/Right arrows step cursor 1 by one sample.</p>
    <div class="vgrid">
      <div class="vpick" id="vPick"></div>
      <div class="vplots" id="vPlots" tabindex="0"></div>
    </div>
  </div>
  <div class="card"><h3>Values at the cursors</h3><div id="vRead"></div></div>
  <div class="card"><div class="row" style="justify-content:space-between;align-items:flex-end;margin-bottom:8px"><h3 style="margin:0">Phasors at cursor 1</h3>
    <label class="f" style="flex:0 1 320px;min-width:220px">Angle reference (0°)<select id="vRef"></select></label></div>
    <div class="vph" id="vPh"></div><div id="vSeq"></div></div>`;
  buildPicker(); buildRef(); wireBar(); layout();
}

// ---------- controls ----------
function buildPicker() {
  const groups = {};
  J.channels.forEach(c => (groups[c.group] = groups[c.group] || []).push(c));
  $("#vPick").innerHTML = Object.entries(groups).map(([g, cs]) => `<div class="pg"><label class="pgh"><input type="checkbox" data-g="${esc(g)}"> ${esc(g)}</label>` +
    cs.map(c => `<label class="pc${c.ok ? "" : " bad"}" title="${esc(c.name)}${c.health.length ? " – " + esc(c.health.join(", ").replaceAll("_", " ")) : ""}"><input type="checkbox" data-c="${esc(c.name)}"${S.sel.has(c.name) ? " checked" : ""}${c.ok ? "" : " disabled"}> ${esc(c.label)}${c.health.length ? ' <span class="tag warning">check</span>' : ""}</label>`).join("") + `</div>`).join("");
  const sync = () => document.querySelectorAll("#vPick [data-g]").forEach(gb => {
    const boxes = [...document.querySelectorAll(`#vPick [data-c]`)].filter(b => J.channels.find(c => c.name === b.dataset.c).group === gb.dataset.g && !b.disabled);
    gb.checked = boxes.length && boxes.every(b => b.checked); gb.indeterminate = !gb.checked && boxes.some(b => b.checked);
  });
  $("#vPick").onchange = e => {
    const b = e.target;
    if (b.dataset.c) b.checked ? S.sel.add(b.dataset.c) : S.sel.delete(b.dataset.c);
    if (b.dataset.g) J.channels.filter(c => c.group === b.dataset.g && c.ok).forEach(c => {
      b.checked ? S.sel.add(c.name) : S.sel.delete(c.name);
      document.querySelector(`#vPick [data-c="${CSS.escape(c.name)}"]`).checked = b.checked;
    });
    sync(); layout();
  };
  sync();
}
function buildRef() {
  $("#vRef").innerHTML = J.channels.filter(c => c.ok).map(c => `<option${c.name === S.ref ? " selected" : ""}>${esc(c.name)}</option>`).join("");
  $("#vRef").onchange = e => { S.ref = e.target.value; readouts(); };
}
function wireBar() {
  const seg = (id, fn) => $(id).onclick = e => { const b = e.target.closest("button"); if (!b) return;
    $(id).querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); fn(b); };
  seg("#vPS", b => { S.primary = b.dataset.v === "1"; redraw(); });
  seg("#vMode", b => { S.rms = b.dataset.v === "1"; redraw(); });
  seg("#vWin", b => { const t = J.t_ms;
    S.view = b.dataset.w === "all" ? [t[0], t[t.length - 1]] : b.dataset.w.split(",").map(Number).map(v => Math.min(Math.max(v, t[0]), t[t.length - 1]));
    redraw(); });
}

// ---------- plots ----------
function strips() { // one strip per channel group and unit, in record order
  const out = [], by = {};
  J.channels.filter(c => S.sel.has(c.name)).forEach(c => {
    const k = c.group + "|" + c.unit;
    if (!by[k]) { by[k] = {title: c.group, unit: c.unit, chans: []}; out.push(by[k]); }
    by[k].chans.push(c);
  });
  return out;
}
function canvas(h) {
  const c = document.createElement("canvas"); c.style.height = h + "px"; c.dataset.h = h; return c;
}
function layout() {
  const host = $("#vPlots"); host.innerHTML = "";
  strips().forEach(s => { const c = canvas(STRIP); c._strip = s; host.appendChild(c); });
  if (J.binaries.length) { const b = canvas(J.binaries.length * ROW + 6); b._bin = true; host.appendChild(b); }
  const ax = canvas(24); ax._axis = true; host.appendChild(ax);
  host.querySelectorAll("canvas").forEach(wire);
  host.onkeydown = e => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault(); S.c1 = Math.min(Math.max(0, S.c1 + (e.key === "ArrowRight" ? 1 : -1)), J.t_ms.length - 1); redraw();
  };
  redraw();
}
function geom(cv) {
  const w = cv.clientWidth, h = +cv.dataset.h, dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
  const [a, b] = S.view; const x = t => L + (t - a) / (b - a) * (w - L - R);
  return {ctx, w, h, x};
}
function redraw() {
  if (!J) return;
  document.querySelectorAll("#vPlots canvas").forEach(cv => cv._axis ? drawAxis(cv) : cv._bin ? drawBin(cv) : drawStrip(cv));
  readouts();
}
function grid(g, top, bottom) {
  const {ctx, x} = g;
  ctx.strokeStyle = "#eef0f3"; ctx.lineWidth = 1;
  niceTicks(S.view[0], S.view[1], 10).forEach(v => { ctx.beginPath(); ctx.moveTo(x(v), top); ctx.lineTo(x(v), bottom); ctx.stroke(); });
  if (S.view[0] < 0 && S.view[1] > 0) { ctx.strokeStyle = css("--ink"); ctx.setLineDash([4, 3]); ctx.beginPath(); ctx.moveTo(x(0), top); ctx.lineTo(x(0), bottom); ctx.stroke(); ctx.setLineDash([]); }
}
function cursors(g, top, bottom) {
  const {ctx, x, w} = g;
  [[S.c2, css("--petrol"), [5, 3]], [S.c1, css("--ink"), []]].forEach(([k, col, dash]) => {
    if (k == null) return; const px = x(J.t_ms[k]); if (px < L || px > w - R) return;
    ctx.strokeStyle = col; ctx.lineWidth = 1.2; ctx.setLineDash(dash); ctx.beginPath(); ctx.moveTo(px, top); ctx.lineTo(px, bottom); ctx.stroke(); ctx.setLineDash([]);
  });
}
function visibleRange() {
  const t = J.t_ms; let i0 = idxAt(S.view[0]), i1 = idxAt(S.view[1]);
  return [Math.max(0, i0 - 1), Math.min(t.length - 1, i1 + 1)];
}
function drawStrip(cv) {
  const g = geom(cv), {ctx, w, h, x} = g, s = cv._strip, T = 8, B = 6, t = J.t_ms;
  const [i0, i1] = visibleRange();
  let lo = Infinity, hi = -Infinity;
  s.chans.forEach(c => { for (let k = i0; k <= i1; k++) { const v = valueAt(c, k); if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; } } });
  if (!isFinite(lo)) { lo = -1; hi = 1; }
  if (S.rms) { lo = 0; hi = hi > 0 ? hi * 1.08 : 1; } else { const m = Math.max(Math.abs(lo), Math.abs(hi), 1e-9) * 1.08; lo = -m; hi = m; }
  const y = v => T + (1 - (v - lo) / (hi - lo)) * (h - T - B);
  grid(g, T, h - B);
  ctx.strokeStyle = "#d9dbe0"; ctx.beginPath(); ctx.moveTo(L, y(0)); ctx.lineTo(w - R, y(0)); ctx.stroke();
  ctx.fillStyle = css("--muted"); ctx.font = "11px Segoe UI, Arial, sans-serif"; ctx.textAlign = "right";
  niceTicks(lo, hi, 4).forEach(v => ctx.fillText(fmt(v), L - 6, y(v) + 4));
  ctx.textAlign = "left"; ctx.fillStyle = css("--ink"); ctx.font = "600 12px Segoe UI, Arial, sans-serif";
  wrapTitle(ctx, s.title, 8, 18, L - 60);
  ctx.font = "11px Segoe UI, Arial, sans-serif"; ctx.fillStyle = css("--muted");
  ctx.fillText(`${s.unit}${S.rms ? " RMS" : ""}${S.primary ? "" : " sec."}`, 8, h - 40);
  // legend
  let lx = 8; const ly = h - 18;
  s.chans.forEach((c, i) => { ctx.fillStyle = phaseColor(c.label, i); ctx.fillRect(lx, ly - 4, 10, 3); ctx.fillStyle = css("--text");
    const lab = c.label.replace(/^phs /, ""); ctx.fillText(lab, lx + 13, ly); lx += 20 + ctx.measureText(lab).width; });
  ctx.save(); ctx.beginPath(); ctx.rect(L, 0, w - L - R, h); ctx.clip();
  const px = w - L - R, n = i1 - i0;
  s.chans.forEach((c, ci) => {
    ctx.strokeStyle = phaseColor(c.label, ci); ctx.lineWidth = 1.3; ctx.beginPath(); let pen = false;
    if (n > px * 2) { // min/max envelope per pixel column
      let col = -1, mn = 0, mx = 0, have = false;
      const flush = () => { if (!have) return; const X = L + col + .5; ctx.moveTo(X, y(mx)); ctx.lineTo(X, y(mn)); };
      for (let k = i0; k <= i1; k++) { const v = valueAt(c, k); const cc = Math.floor(x(t[k]) - L);
        if (cc !== col) { flush(); col = cc; have = false; }
        if (v == null) continue; if (!have) { mn = mx = v; have = true; } else { if (v < mn) mn = v; if (v > mx) mx = v; } }
      flush();
    } else {
      for (let k = i0; k <= i1; k++) { const v = valueAt(c, k); if (v == null) { pen = false; continue; }
        pen ? ctx.lineTo(x(t[k]), y(v)) : ctx.moveTo(x(t[k]), y(v)); pen = true; }
    }
    ctx.stroke();
  });
  ctx.restore();
  ctx.strokeStyle = "#d9dbe0"; ctx.strokeRect(L + .5, T + .5, w - L - R - 1, h - T - B - 1);
  cursors(g, T, h - B);
}
function wrapTitle(ctx, text, x0, y0, maxW) {
  const parts = text.split(":"); let line = "", y = y0;
  parts.forEach((p, i) => { const tryL = line ? line + ":" + p : p;
    if (ctx.measureText(tryL).width > maxW && line) { ctx.fillText(line + ":", x0, y); y += 15; line = p; } else line = tryL; });
  if (line) ctx.fillText(line, x0, y);
}
function drawBin(cv) {
  const g = geom(cv), {ctx, w, h, x} = g;
  grid(g, 0, h);
  ctx.font = "11px Segoe UI, Arial, sans-serif"; ctx.textAlign = "right";
  J.binaries.forEach((b, r) => {
    const y = 3 + r * ROW;
    if (r % 2) { ctx.fillStyle = "#f7f8f9"; ctx.fillRect(L, y, w - L - R, ROW); }
    ctx.fillStyle = css("--text");
    let lab = b.channel.split(":").slice(-3).join(":");
    while (ctx.measureText(lab).width > L - 12 && lab.length > 4) lab = "…" + lab.slice(2);
    ctx.fillText(lab, L - 6, y + 12);
    ctx.fillStyle = /operate|trip/i.test(b.channel) ? css("--bad") : /pickup/i.test(b.channel) ? css("--warn") : css("--petrol");
    b.on.forEach(([a, e]) => { const x0 = Math.max(L, x(a)), x1 = Math.min(w - R, x(e)); if (x1 > x0) ctx.fillRect(x0, y + 3, Math.max(1, x1 - x0), ROW - 6); });
  });
  cursors(g, 0, h);
}
function drawAxis(cv) {
  const g = geom(cv), {ctx, x} = g;
  ctx.fillStyle = css("--muted"); ctx.font = "11px Segoe UI, Arial, sans-serif"; ctx.textAlign = "center";
  niceTicks(S.view[0], S.view[1], 10).forEach(v => ctx.fillText(v + " ms", x(v), 14));
  ctx.textAlign = "left"; ctx.fillText("time from trigger", 8, 14);
}

// ---------- mouse ----------
function wire(cv) {
  let drag = null;
  const tAt = ev => { const r = cv.getBoundingClientRect(); const [a, b] = S.view; return a + (ev.clientX - r.left - L) / (r.width - L - R) * (b - a); };
  const clamp = () => { const t = J.t_ms, full = t[t.length - 1] - t[0]; let [a, b] = S.view; const span = Math.min(b - a, full);
    if (a < t[0]) { a = t[0]; b = a + span; } if (b > t[t.length - 1]) { b = t[t.length - 1]; a = b - span; } S.view = [a, b];
    document.querySelectorAll("#vWin button").forEach(x => x.classList.remove("on")); };
  cv.addEventListener("wheel", ev => { ev.preventDefault(); const t0 = tAt(ev), f = ev.deltaY > 0 ? 1.25 : 0.8;
    const [a, b] = S.view; const minSpan = 3 * (J.t_ms[1] - J.t_ms[0]) || 1;
    if ((b - a) * f < minSpan) return; S.view = [t0 - (t0 - a) * f, t0 + (b - t0) * f]; clamp(); redraw(); }, {passive: false});
  cv.addEventListener("mousedown", ev => { if (ev.button !== 0) return; drag = {x: ev.clientX, view: S.view.slice(), moved: false}; });
  window.addEventListener("mousemove", ev => { if (!drag) return; const dx = ev.clientX - drag.x; if (Math.abs(dx) > 3) drag.moved = true; if (!drag.moved) return;
    const r = cv.getBoundingClientRect(), [a, b] = drag.view, dt = dx / (r.width - L - R) * (b - a); S.view = [a - dt, b - dt]; clamp(); redraw(); });
  window.addEventListener("mouseup", ev => { if (!drag) return; const d = drag; drag = null;
    if (!d.moved && ev.target === cv) { const r = cv.getBoundingClientRect(); if (ev.clientX - r.left < L) return;
      const k = idxAt(tAt(ev)); if (ev.shiftKey) S.c2 = k; else S.c1 = k; $("#vPlots").focus(); redraw(); } });
  cv.addEventListener("contextmenu", ev => { ev.preventDefault(); S.c2 = idxAt(tAt(ev)); redraw(); });
  cv.addEventListener("dblclick", () => { const t = J.t_ms; S.view = [t[0], t[t.length - 1]]; redraw(); });
}

// ---------- readouts ----------
function readouts() {
  const t = J.t_ms, k1 = S.c1, k2 = S.c2;
  $("#vCur").innerHTML = `<b>C1</b> ${fmt(t[k1], 2)} ms · <b style="color:var(--petrol-dark)">C2</b> ${fmt(t[k2], 2)} ms · <b>Δt</b> ${fmt(t[k1] - t[k2], 2)} ms`;
  const ref = J.channels.find(c => c.name === S.ref), rp = ref && phasorAt(ref, k1);
  const rAng = rp ? Math.atan2(rp.im, rp.re) : null;
  const angle = p => p && rAng != null && Math.hypot(p.re, p.im) > 0 ? deg(Math.atan2(p.im, p.re) - rAng) : null;
  const rows = J.channels.filter(c => S.sel.has(c.name));
  $("#vRead").innerHTML = rows.length ? `<table><tr><th>Channel</th><th>Unit</th><th style="text-align:right">C1</th><th style="text-align:right">C2</th><th style="text-align:right">C1 − C2</th><th style="text-align:right">RMS at C1</th><th style="text-align:right">Angle at C1</th></tr>` +
    rows.map(c => { const a = valueAt(c, k1), b = valueAt(c, k2), p = phasorAt(c, k1);
      return `<tr><td>${esc(c.name)}</td><td>${esc(c.unit)}</td><td class="num">${fmt(a)}</td><td class="num">${fmt(b)}</td><td class="num">${a != null && b != null ? fmt(a - b) : "–"}</td><td class="num">${p ? fmt(Math.hypot(p.re, p.im)) : "–"}</td><td class="num">${angle(p) != null ? fmt(angle(p), 1) + "°" : "–"}</td></tr>`; }).join("") +
    `</table><p class="vhelp" style="margin:8px 0 0">${S.rms ? "C1 and C2 show fundamental RMS." : "C1 and C2 show instantaneous samples."} RMS and angle use the one-cycle window ending at C1; angles are relative to ${esc(S.ref || "–")}.</p>`
    : `<div class="empty">Pick channels on the left.</div>`;
  phasors(k1, angle, rAng);
}
function phasors(k, angle, rAng) {
  const rot = p => { if (!p || rAng == null) return p; const m = Math.hypot(p.re, p.im), a = Math.atan2(p.im, p.re) - rAng; return {re: m * Math.cos(a), im: m * Math.sin(a)}; };
  const diag = (kind, title) => {
    const sets = J.sets.filter(s => s.kind === kind); if (!sets.length) return "";
    const vecs = [];
    sets.forEach((s, si) => s.channels.forEach((n, i) => { const c = J.channels.find(x => x.name === n), p = rot(phasorAt(c, k));
      if (p) vecs.push({p, si, col: phaseColor(c.label, i), dash: si ? "5 3" : "", name: n, unit: c.unit}); }));
    // each group is scaled to its own largest phasor, so a 50 A side and a 2 kA side both stay readable
    const W = 300, C = W / 2, Rr = C - 26, mxs = sets.map((_, si) => Math.max(1e-12, ...vecs.filter(v => v.si === si).map(v => Math.hypot(v.p.re, v.p.im))));
    let svg = `<svg viewBox="0 0 ${W} ${W}" role="img" aria-label="${esc(title)} phasor diagram"><circle cx="${C}" cy="${C}" r="${Rr}" fill="none" stroke="#d9dbe0"/><circle cx="${C}" cy="${C}" r="${Rr / 2}" fill="none" stroke="#eef0f3"/>
      <line x1="${C - Rr}" x2="${C + Rr}" y1="${C}" y2="${C}" stroke="#eef0f3"/><line y1="${C - Rr}" y2="${C + Rr}" x1="${C}" x2="${C}" stroke="#eef0f3"/>
      <text x="${C + Rr + 4}" y="${C + 4}" font-size="10" fill="#5e6070">0°</text><text x="${C - 10}" y="${C - Rr - 6}" font-size="10" fill="#5e6070">90°</text>`;
    vecs.forEach(v => { const mx = mxs[v.si], ex = C + v.p.re / mx * Rr, ey = C - v.p.im / mx * Rr, a = Math.atan2(ey - C, ex - C), hl = 8;
      svg += `<line x1="${C}" y1="${C}" x2="${ex}" y2="${ey}" stroke="${v.col}" stroke-width="2" stroke-dasharray="${v.dash}"/><path d="M${ex} ${ey} L${ex - hl * Math.cos(a - .4)} ${ey - hl * Math.sin(a - .4)} L${ex - hl * Math.cos(a + .4)} ${ey - hl * Math.sin(a + .4)}Z" fill="${v.col}"/>`; });
    svg += `</svg>`;
    const leg = vecs.map(v => `<div><i style="border-top:2px ${v.dash ? "dashed" : "solid"} ${v.col}"></i>${esc(v.name)} <span class="num">${fmt(Math.hypot(v.p.re, v.p.im))} ${esc(v.unit)} ∠ ${fmt(deg(Math.atan2(v.p.im, v.p.re)), 1)}°</span></div>`).join("");
    const note = sets.length > 1 ? `<div class="vhelp" style="margin:4px 0 0">Each group is drawn to its own scale.</div>` : "";
    return `<div class="vpd"><b>${esc(title)}</b>${svg}<div class="vleg">${leg}</div>${note}</div>`;
  };
  $("#vPh").innerHTML = (diag("I", "Currents") + diag("V", "Voltages")) || `<div class="empty">No three-phase groups (…:I A/B/C or …:V A/B/C) in this record.</div>`;
  if (!J.sets.length) { $("#vSeq").innerHTML = ""; return; }
  $("#vSeq").innerHTML = `<table style="margin-top:12px"><tr><th>Group</th><th style="text-align:right">Zero (X0)</th><th style="text-align:right">Positive (X1)</th><th style="text-align:right">Negative (X2)</th><th style="text-align:right">X2 / X1</th><th style="text-align:right">X0 / X1</th></tr>` +
    J.sets.map(s => { const c = J.channels.find(x => x.name === s.channels[0]), f = scale(c);
      const z = [0, 1, 2].map(i => s["re" + i][k] == null ? null : {re: s["re" + i][k] * f, im: s["im" + i][k] * f});
      const m = z.map(p => p ? Math.hypot(p.re, p.im) : null);
      const cell = (p, mm) => p ? `${fmt(mm)} ${esc(c.unit)} ∠ ${angle(p) != null ? fmt(angle(p), 1) : "–"}°` : "–";
      const pct = (a, b) => a != null && b ? fmt(100 * a / b, 1) + " %" : "–";
      return `<tr><td>${esc(s.group)} (${s.kind})</td><td class="num">${cell(z[0], m[0])}</td><td class="num">${cell(z[1], m[1])}</td><td class="num">${cell(z[2], m[2])}</td><td class="num">${pct(m[2], m[1])}</td><td class="num">${pct(m[0], m[1])}</td></tr>`; }).join("") + `</table>`;
}

window.addEventListener("resize", () => redraw());
// tabs hide the section while the page loads; draw once it is shown
document.querySelector('nav button[data-tab="viewer"]')?.addEventListener("click", () => setTimeout(redraw, 0));
})();
