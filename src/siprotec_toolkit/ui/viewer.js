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
function scale(ch) { return ch.derived ? 1 : S.primary ? ch.to_primary : ch.to_secondary; }
function valueAt(ch, k) {
  if (!ch.ok) return null;
  if (ch.derived) return (S.rms && ch.yr ? ch.yr[k] : ch.y[k]) ?? null;
  if (S.rms) { const re = ch.re[k], im = ch.im[k]; return re == null ? null : Math.hypot(re, im) * scale(ch); }
  const y = ch.y[k]; return y == null ? null : y * scale(ch);
}
function phasorAt(ch, k) {
  if (!ch.ok || ch.derived || ch.re[k] == null) return null;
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
    openViewer(j);
    const tf = $("#vTeax").files[0];
    if (tf) {
      const r2 = await fetch("/api/viewer/teax", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({rec: J.rec, file: await read(tf)})});
      const t = await r2.json(); if (!r2.ok) throw new Error("TEA-X: " + (t.error || r2.statusText));
      J.teax = t; showTeax();
    }
  } catch (e) { window.showError(String(e.message || e)); }
  finally { busy.style.display = "none"; }
};

function openViewer(j) {
  J = j; J.overlays = []; J.calcs = [];
  J.harmonics.forEach(h => J.channels.push({name: h.group + ":" + h.label, group: h.group, label: h.label, unit: "%", ok: true, derived: true, health: [], y: h.y, re: [], im: []}));
  start();
}
window.viewerOpen = async (path, body) => { // used by the history table
  window.showError("");
  try { openViewer(await post(path, body)); document.querySelector("#viewer h2").scrollIntoView({behavior: "smooth"}); }
  catch (e) { window.showError(String(e.message || e)); }
};
async function post(path, body) {
  const res = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const j = await res.json(); if (!res.ok) throw new Error(j.error || res.statusText); return j;
}
const readFile = f => new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok({name: f.name, b64: r.result.split(",")[1]}); r.onerror = bad; r.readAsDataURL(f); });

function start() {
  const t = J.t_ms;
  S.view = [t[0], t[t.length - 1]];
  S.c1 = idxAt(Math.min(20, t[t.length - 1])); S.c2 = idxAt(0);
  S.sel = new Set(J.channels.filter(c => c.ok && !c.derived && !c.health.length).map(c => c.name));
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
  <div class="card" id="vSum"></div>
  <div class="card vw">
    <div class="vbar">
      <div class="seg" id="vPS"><button data-v="1" class="on">Primary</button><button data-v="0">Secondary</button></div>
      <div class="seg" id="vMode"><button data-v="0" class="on">Instantaneous</button><button data-v="1">RMS (fundamental)</button></div>
      <div class="seg" id="vWin"><button data-w="-50,150">−50 to +150 ms</button><button data-w="-200,400">−200 to +400 ms</button><button data-w="all" class="on">Whole record</button></div>
      <span class="vcur" id="vCur"></span>
      <span class="vview"><button class="btn ghost" id="vViewSave" style="padding:3px 10px">Save view</button> <button class="btn ghost" id="vViewForget" style="padding:3px 10px">Forget view</button> <span class="vhelp" id="vViewMsg" style="margin:0"></span></span>
    </div>
    <p class="vhelp">Wheel to zoom, drag to pan, double-click to reset. Click sets cursor 1, Shift+click or right-click sets cursor 2. Left/Right arrows step cursor 1 by one sample.</p>
    <div class="vgrid">
      <div class="vpick" id="vPick"></div>
      <div class="vplots" id="vPlots" tabindex="0"></div>
    </div>
  </div>
  <div class="card"><h3>Compare and calculate</h3>
    <div class="row">
      <label class="f">Compare with another record (.cfg and .dat)<input type="file" id="vOvFiles" multiple accept=".cfg,.dat,.hdr,.CFG,.DAT,.HDR"></label>
      <label class="f" style="flex:0 1 230px;min-width:200px">Line up by<select id="vOvMode"><option value="trigger">Trigger (both at 0 ms)</option><option value="absolute">Time stamps (same event, synced clocks)</option></select></label>
      <label class="f" style="flex:0 1 140px;min-width:120px">Extra shift, ms<input type="text" id="vOvOff" value="0"></label>
      <button class="btn" id="vOvGo">Add</button>
    </div>
    <div id="vOvList" style="margin-top:8px"></div>
    <div class="row" style="margin-top:16px">
      <label class="f" style="flex:0 1 200px;min-width:160px">Name<input type="text" id="vCalcName" placeholder="e.g. 3I0 LV"></label>
      <label class="f" style="flex:0 1 100px;min-width:80px">Unit<input type="text" id="vCalcUnit" placeholder="A"></label>
      <label class="f">Formula<input type="text" id="vCalcF" list="vCalcNames" placeholder="[CT XFMR:I A] + [CT XFMR:I B] + [CT XFMR:I C]"></label>
      <button class="btn" id="vCalcGo">Add</button>
    </div>
    <datalist id="vCalcNames"></datalist>
    <p class="vhelp" style="margin:6px 0 0">Channels in [brackets], primary values. + − × ÷ ^ and abs, sqrt, min, max, rms (fundamental), h2, h5 (harmonic RMS), deriv (per ms). Example: 100 * h2([CT XFMR:I A]) / rms([CT XFMR:I A]).</p>
    <div id="vCalcList" style="margin-top:8px"></div>
  </div>
  <div class="card"><h3>Report and export</h3>
    <div class="row">
      <label class="f">Report title<input type="text" id="vRepTitle" placeholder="Fault report – device name"></label>
      <label class="f">Names to hide (station, device, others; comma separated)<input type="text" id="vRepScrub" placeholder="leave empty to keep the names"></label>
    </div>
    <div class="row" style="margin-top:8px">
      <label class="f">Your notes for the report<textarea id="vRepNotes" rows="2" style="width:100%;font:inherit"></textarea></label>
    </div>
    <div class="row" style="margin-top:8px;align-items:center;gap:14px">
      <label style="display:flex;gap:6px;align-items:center"><input type="checkbox" id="vRepWin" checked> Use the time window on screen and cursor 1 for the phasors</label>
      <button class="btn" id="vRepGo">Fault report</button>
      <button class="btn ghost" id="vCsvGo">Export CSV</button>
      <button class="btn ghost" id="vCtrGo">Export COMTRADE</button>
      <span class="busy" id="vRepBusy">Building…</span>
    </div>
    <p class="vhelp" style="margin:6px 0 0">The report is one HTML file with every plot inside it: open it in a browser and print to PDF. Exports hold the channels shown on the left (recorded channels only) and the time window on screen; COMTRADE exports are new files, the source record is not changed. Names to hide also replace the station and device in a COMTRADE export.</p>
  </div>
  <div class="card"><h3>Values at the cursors</h3><div id="vRead"></div></div>
  <div class="card"><div class="row" style="justify-content:space-between;align-items:flex-end;margin-bottom:8px"><h3 style="margin:0">Phasors at cursor 1</h3>
    <label class="f" style="flex:0 1 320px;min-width:220px">Angle reference (0°)<select id="vRef"></select></label></div>
    <div class="vph" id="vPh"></div><div id="vSeq"></div></div>
  <div class="card"><div class="row" style="justify-content:space-between;align-items:flex-end;margin-bottom:8px"><h3 style="margin:0">Harmonics at cursor 1</h3>
    <label class="f" style="flex:0 1 320px;min-width:220px">Channel<select id="vSpCh"></select></label></div><div id="vSp"></div>
    <p class="vhelp" style="margin:8px 0 0">2nd and 5th harmonic over time are in the channel list on the left, under each current group. The window is the shortest whole number of cycles that is a whole number of samples, so harmonics don't pick up leakage from the fundamental.</p></div>
  <div class="card" id="v87card" style="display:none"><h3>Transformer differential (87T), recomputed from the phase currents</h3><div id="v87form"></div><div id="v87out"></div></div>
  <div class="card" id="vSetCard" style="display:none"><h3>Settings of the functions in this record</h3><div id="vSet"></div></div>`;
  buildPicker(); buildRef(); wireBar(); layout(); showSummary(); buildSpectrum(); build87(); wireCompare(); wireReport(); wireViews();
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
    const g = c.base || c.group, k = g + "|" + c.unit;
    if (!by[k]) { by[k] = {title: g, unit: c.unit, chans: []}; out.push(by[k]); }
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
  const rmsAxis = S.rms && s.chans.every(c => !c.derived || c.yr || lo >= 0);
  if (rmsAxis) { lo = 0; hi = hi > 0 ? hi * 1.08 : 1; } else { const m = Math.max(Math.abs(lo), Math.abs(hi), 1e-9) * 1.08; lo = -m; hi = m; }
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
  s.chans.filter(c => !c.tag).forEach((c, i) => { ctx.fillStyle = phaseColor(c.label, i); ctx.fillRect(lx, ly - 4, 10, 3); ctx.fillStyle = css("--text");
    const lab = c.label.replace(/^phs /, ""); ctx.fillText(lab, lx + 13, ly); lx += 20 + ctx.measureText(lab).width; });
  const tags = [...new Set(s.chans.filter(c => c.tag).map(c => c.tag))];
  if (tags.length) { ctx.fillStyle = css("--muted"); ctx.fillText(`dashed: ${tags.join(", ")}`, 8, ly + 14); }
  ctx.save(); ctx.beginPath(); ctx.rect(L, 0, w - L - R, h); ctx.clip();
  const px = w - L - R, n = i1 - i0;
  s.chans.forEach((c, ci) => {
    ctx.strokeStyle = phaseColor(c.label, ci); ctx.lineWidth = 1.3; ctx.setLineDash(c.tag ? [5, 3] : []); ctx.beginPath(); let pen = false;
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
    ctx.stroke(); ctx.setLineDash([]);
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
    let lab = (b.tag ? b.tag + " · " : "") + b.channel.replace(/^.* · /, "").split(":").slice(-3).join(":");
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
  spectrumSoon(); draw87();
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

// ---------- compare and calculate ----------
const TAGS = ["B", "C", "D", "E", "F"];
function wireCompare() {
  $("#vCalcNames").innerHTML = J.channels.filter(c => c.ok && !c.derived).map(c => `<option value="[${esc(c.name)}]">`).join("");
  $("#vOvGo").onclick = async () => {
    const files = [...$("#vOvFiles").files]; if (!files.length) return window.showError("Choose the .cfg and .dat of the record to compare.");
    addOverlay({files: await Promise.all(files.map(readFile))});
  };
  $("#vCalcGo").onclick = addCalc;
  $("#vCalcF").addEventListener("keydown", e => { if (e.key === "Enter") addCalc(); });
  listOverlays(); listCalcs();
}
window.viewerCompare = body => addOverlay(body); // used by the history table
async function addOverlay(src) {
  if (!J) return window.showError("Open a record first.");
  const tag = TAGS.find(t => !J.overlays.some(o => o.tag === t)); if (!tag) return window.showError("Five records at most; remove one first.");
  window.showError("");
  try {
    const o = await post("/api/viewer/overlay", {rec: J.rec, tag, mode: $("#vOvMode").value, offset_ms: parseFloat($("#vOvOff").value) || 0, ...src});
    J.overlays.push(o);
    const baseOf = n => n.replace(/^.* · /, "").replace(/:[^:]*$/, "");
    o.channels.forEach(c => { J.channels.push({...c, ok: true, derived: true, tag, base: baseOf(c.name), health: [], re: [], im: []});
      const orig = c.name.replace(/^.* · /, ""); if (S.sel.has(orig)) S.sel.add(c.name); });
    o.binaries.forEach(b => J.binaries.push({...b, tag}));
    buildPicker(); listOverlays(); layout();
  } catch (e) { window.showError(String(e.message || e)); }
}
function listOverlays() {
  $("#vOvList").innerHTML = J.overlays.map(o => `<div class="row" style="align-items:center;gap:10px;margin-top:4px"><span class="tag on">${esc(o.tag)}</span> <b>${esc(o.name)}</b>
    <span class="vhelp" style="margin:0">${o.mode === "absolute" ? "by time stamps" : "by trigger"}, its trigger at ${fmt(o.offset_ms, 1)} ms · ${fmt(o.rate_hz, 0)} Hz · ${esc(o.sentence)}</span>
    <button class="btn ghost" data-rmov="${esc(o.tag)}" style="padding:3px 10px">Remove</button></div>`).join("");
  $("#vOvList").onclick = e => { const t = e.target.closest("[data-rmov]")?.dataset.rmov; if (!t) return;
    J.overlays = J.overlays.filter(o => o.tag !== t); J.channels = J.channels.filter(c => c.tag !== t); J.binaries = J.binaries.filter(b => b.tag !== t);
    [...S.sel].forEach(n => { if (!J.channels.some(c => c.name === n)) S.sel.delete(n); });
    buildPicker(); listOverlays(); layout(); };
}
async function addCalc() {
  if (!J) return;
  const formula = $("#vCalcF").value.trim(); if (!formula) return window.showError("Type a formula.");
  window.showError("");
  try {
    const c = await post("/api/viewer/calc", {rec: J.rec, formula, name: $("#vCalcName").value.trim()});
    const name = "Calculated:" + c.name; J.channels = J.channels.filter(x => x.name !== name);
    J.channels.push({name, group: "Calculated", label: c.name, unit: $("#vCalcUnit").value.trim(), ok: true, derived: true, calc: c.formula, health: [], y: c.y, yr: c.yr, re: [], im: []});
    J.calcs = J.calcs.filter(x => x.name !== c.name).concat([c]); S.sel.add(name);
    buildPicker(); listCalcs(); layout();
  } catch (e) { window.showError(String(e.message || e)); }
}
function listCalcs() {
  $("#vCalcList").innerHTML = J.calcs.map(c => `<div class="row" style="align-items:center;gap:10px;margin-top:4px"><b>${esc(c.name)}</b> <span class="mono">${esc(c.formula)}</span>
    <button class="btn ghost" data-rmcalc="${esc(c.name)}" style="padding:3px 10px">Remove</button></div>`).join("");
  $("#vCalcList").onclick = e => { const n = e.target.closest("[data-rmcalc]")?.dataset.rmcalc; if (n == null) return;
    J.calcs = J.calcs.filter(c => c.name !== n); J.channels = J.channels.filter(c => c.name !== "Calculated:" + n); S.sel.delete("Calculated:" + n);
    buildPicker(); listCalcs(); layout(); };
}

// ---------- report and export ----------
function download(name, text, type) {
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], {type})); a.download = name;
  document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
function scrubList() { return $("#vRepScrub").value.split(",").map(x => x.trim()).filter(Boolean); }
function windowBody() {
  if (!$("#vRepWin").checked) return {};
  const t = J.t_ms, whole = S.view[0] <= t[0] && S.view[1] >= t[t.length - 1];
  return whole ? {at_ms: t[S.c1]} : {from_ms: S.view[0], to_ms: S.view[1], at_ms: t[S.c1]};
}
async function busyRun(fn) {
  $("#vRepBusy").style.display = "inline"; window.showError("");
  try { await fn(); } catch (e) { window.showError(String(e.message || e)); } finally { $("#vRepBusy").style.display = "none"; }
}
function wireReport() {
  $("#vRepGo").onclick = () => busyRun(async () => {
    const body = {rec: J.rec, name: J.name, title: $("#vRepTitle").value.trim(), notes: $("#vRepNotes").value,
      scrub: scrubList(), primary: S.primary, ...windowBody()};
    if (J.d87req) Object.assign(body, J.d87req);
    const r = await post("/api/viewer/report", body);
    download(r.filename, r.html, "text/html");
  });
  const exp = format => busyRun(async () => {
    const chans = J.channels.filter(c => c.ok && !c.derived && S.sel.has(c.name)).map(c => c.name);
    if (!chans.length) throw new Error("Tick at least one recorded channel on the left to export.");
    const w = $("#vRepWin").checked ? {from_ms: S.view[0], to_ms: S.view[1]} : {};
    const sc = scrubList();
    const r = await post("/api/viewer/export", {rec: J.rec, name: sc.length ? "record" : J.name, format, channels: chans,
      primary: S.primary, station: sc[0] ? "Station" : "", device: sc[1] ? "Device" : "", ...w});
    r.files.forEach(f => download(f.name, f.text, format === "csv" ? "text/csv" : "text/plain"));
  });
  $("#vCsvGo").onclick = () => exp("csv");
  $("#vCtrGo").onclick = () => exp("comtrade");
}

// ---------- saved views (per channel layout, kept in this browser) ----------
function layoutKey() {
  const names = J.channels.filter(c => !c.derived).map(c => c.name).sort().join("|");
  let h = 2166136261; for (let i = 0; i < names.length; i++) { h ^= names.charCodeAt(i); h = Math.imul(h, 16777619); }
  return "siprotec.view." + (h >>> 0).toString(16) + "." + J.channels.filter(c => !c.derived).length;
}
function setSeg(id, attr, val) { $(id).querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset[attr] === val)); }
function wireViews() {
  $("#vViewSave").onclick = () => {
    const v = {sel: [...S.sel].filter(n => !n.includes(" · ") && !n.startsWith("87T recomputed")), primary: S.primary, rms: S.rms, ref: S.ref,
      view: S.view, calcs: J.calcs.map(c => ({name: c.name, formula: c.formula,
        unit: J.channels.find(x => x.name === "Calculated:" + c.name)?.unit || ""})), saved: new Date().toISOString()};
    try { localStorage.setItem(layoutKey(), JSON.stringify(v)); $("#vViewMsg").textContent = "View saved for records with these channels."; }
    catch (e) { window.showError("Could not save the view in this browser: " + e.message); }
  };
  $("#vViewForget").onclick = () => { localStorage.removeItem(layoutKey()); $("#vViewMsg").textContent = "Saved view removed."; };
  applyView();
}
async function applyView() {
  let v; try { v = JSON.parse(localStorage.getItem(layoutKey()) || "null"); } catch { v = null; }
  if (!v) { $("#vViewMsg").textContent = ""; return; }
  const t = J.t_ms;
  S.primary = !!v.primary; S.rms = !!v.rms; setSeg("#vPS", "v", S.primary ? "1" : "0"); setSeg("#vMode", "v", S.rms ? "1" : "0");
  if (v.ref && J.channels.some(c => c.name === v.ref && c.ok)) S.ref = v.ref;
  if (Array.isArray(v.view)) { const a = Math.max(v.view[0], t[0]), b = Math.min(v.view[1], t[t.length - 1]);
    if (b > a) { S.view = [a, b]; setSeg("#vWin", "w", ""); } }
  const okNames = new Set(J.channels.filter(c => c.ok).map(c => c.name));
  S.sel = new Set((v.sel || []).filter(n => okNames.has(n)));
  for (const c of v.calcs || []) {
    try {
      const r = await post("/api/viewer/calc", {rec: J.rec, formula: c.formula, name: c.name});
      const name = "Calculated:" + r.name; J.channels = J.channels.filter(x => x.name !== name);
      J.channels.push({name, group: "Calculated", label: r.name, unit: c.unit, ok: true, derived: true, calc: r.formula, health: [], y: r.y, yr: r.yr, re: [], im: []});
      J.calcs = J.calcs.filter(x => x.name !== r.name).concat([r]);
      if ((v.sel || []).includes(name)) S.sel.add(name);
    } catch (e) { /* a formula that doesn't fit this record is skipped */ }
  }
  buildPicker(); buildRef(); listCalcs(); layout();
  $("#vViewMsg").textContent = `Saved view applied (${(v.saved || "").slice(0, 10)}).`;
}

// ---------- fault summary ----------
function showSummary() {
  const s = J.summary, ms = v => v == null ? "–" : (v >= 0 ? "+" : "") + fmt(v, 1) + " ms";
  const rel = t => t && s.inception_ms != null ? `<br><span class="vhelp">${fmt(t.t_ms - s.inception_ms, 1)} ms after inception</span>` : "";
  const tim = (lab, t) => `<div><b>${lab}</b>${t ? ms(t.t_ms) + rel(t) + `<br><span class="vhelp" title="${esc(t.signal)}">${esc(t.signal.split(":").slice(-3).join(":"))}</span>` : "–"}</div>`;
  const ph = (xs, unit) => xs.map(v => fmt(v)).join(" / ") + " " + unit;
  let h = `<h3>Fault summary</h3><p class="vsum"><b>${esc(s.sentence)}</b></p>`;
  h += `<div class="kv"><div><b>Inception</b>${ms(s.inception_ms)}</div><div><b>Fault type (suggested)</b>${esc(s.fault_type || "none")}</div><div><b>Cleared</b>${ms(s.cleared_ms)}${s.duration_ms != null ? ` · ${fmt(s.duration_ms, 1)} ms` : ""}</div>
    ${tim("First pickup", s.pickup)}${tim("First operate", s.operate)}${tim("Trip command", s.trip_command)}${tim("Breaker open", s.breaker_open)}</div>`;
  if (s.sets.length) h += `<table style="margin-top:14px"><tr><th>Current set</th><th style="text-align:right">Pre-fault RMS A / B / C</th><th style="text-align:right">Fault RMS A / B / C</th><th style="text-align:right">|3I0| in fault</th><th>Faulted</th></tr>` +
    s.sets.map(x => { const u = J.channels.find(c => c.group === x.group)?.unit || "";
      return `<tr><td>${esc(x.group)}${x.group === s.current_set ? ' <span class="tag on">used</span>' : ""}</td><td class="num">${ph(x.pre_rms, u)}</td><td class="num">${ph(x.fault_rms, u)}</td><td class="num">${fmt(x.fault_3i0)} ${esc(u)}</td><td>${x.faulted.some(Boolean) ? ["A", "B", "C"].filter((_, i) => x.faulted[i]).join("") + (x.ground ? " + ground" : "") : "–"}</td></tr>`; }).join("") + `</table>`;
  const vd = Object.entries(s.voltage_drop || {});
  if (vd.length) h += `<p class="vhelp" style="margin:10px 0 0">Voltage drop in the fault: ${vd.map(([g, d]) => `${esc(g)} ${d.map(x => fmt(100 * x, 0) + " %").join(" / ")}`).join(" · ")}</p>`;
  const fn = (lab, xs) => xs.length ? `<p class="vhelp" style="margin:8px 0 0"><b>${lab}:</b> ${xs.map(esc).join(" · ")}</p>` : "";
  h += fn("Operated", s.functions_operated) + fn("Picked up", s.functions_picked_up);
  if (s.notes.length) h += `<ul class="vnotes">${s.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>`;
  h += `<div class="row" style="margin-top:12px;gap:8px">${s.inception_ms != null ? '<button class="btn ghost" data-jump="inc">C1 one cycle after inception, C2 before it</button>' : ""}${s.cleared_ms != null ? '<button class="btn ghost" data-jump="clr">Zoom to the fault</button>' : ""}</div>
    <p class="vhelp" style="margin:8px 0 0">Rules: inception by one-cycle difference, faulted phase at ≥ 1.5× pre-fault and ≥ 50 % of the largest phase, ground at |3I0| ≥ 25 % of the largest phase. The type is a suggestion; check it on the waveforms.</p>`;
  $("#vSum").innerHTML = h;
  $("#vSum").onclick = e => { const b = e.target.closest("[data-jump]"); if (!b) return;
    const cyc = 1000 / J.line_hz;
    if (b.dataset.jump === "inc") { S.c1 = idxAt(s.inception_ms + cyc); S.c2 = idxAt(s.inception_ms - cyc / 2); }
    else { const a = s.inception_ms - 2 * cyc, z = s.cleared_ms + 2 * cyc; S.view = [Math.max(a, J.t_ms[0]), Math.min(z, J.t_ms[J.t_ms.length - 1])]; }
    document.querySelectorAll("#vWin button").forEach(x => x.classList.remove("on")); redraw(); };
}

// ---------- spectrum ----------
let spTimer = null, spKey = "";
function buildSpectrum() {
  const opts = J.channels.filter(c => c.ok && !c.derived);
  const firstI = J.sets.find(s => s.kind === "I")?.channels[0];
  $("#vSpCh").innerHTML = opts.map(c => `<option${c.name === firstI ? " selected" : ""}>${esc(c.name)}</option>`).join("");
  $("#vSpCh").onchange = () => { spKey = ""; spectrumSoon(); };
}
function spectrumSoon() { clearTimeout(spTimer); spTimer = setTimeout(spectrum, 150); }
async function spectrum() {
  const ch = $("#vSpCh")?.value; if (!ch) return;
  const key = ch + "|" + S.c1 + "|" + S.primary; if (key === spKey) return; spKey = key;
  const res = await fetch("/api/viewer/spectrum", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({rec: J.rec, channel: ch, index: S.c1 * J.step, primary: S.primary})});
  const j = await res.json(); if (!res.ok || key !== spKey) return;
  const W = 760, H = 220, Lm = 46, B = 26, T = 10, bw = (W - Lm - 10) / 15;
  const vals = j.pct.slice(1), mx = Math.max(10, ...vals.slice(1).filter(v => v != null && isFinite(v)).map(v => v * 1.15));
  const y = v => T + (1 - Math.min(v, mx) / mx) * (H - T - B);
  let svg = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px;display:block" role="img" aria-label="harmonic spectrum">`;
  niceTicks(0, mx, 4).forEach(v => svg += `<line x1="${Lm}" x2="${W - 10}" y1="${y(v)}" y2="${y(v)}" stroke="#eef0f3"/><text x="${Lm - 6}" y="${y(v) + 4}" font-size="11" fill="#5e6070" text-anchor="end">${v} %</text>`);
  vals.forEach((v, i) => { const x = Lm + i * bw + 3, h = i + 1;
    if (v != null && isFinite(v)) svg += `<rect x="${x}" y="${y(v)}" width="${bw - 6}" height="${H - B - y(v)}" fill="${h === 1 ? "#c9ccd3" : h === 2 || h === 5 ? css("--petrol") : "#7fbfbf"}"><title>${h}: ${fmt(v, 1)} % · ${fmt(j.rms[h])} ${esc(j.unit)}</title></rect>` +
      (h > 1 && v >= 1 ? `<text x="${x + (bw - 6) / 2}" y="${y(v) - 4}" font-size="10" fill="#1b1b2b" text-anchor="middle">${fmt(v, 1)}</text>` : "");
    svg += `<text x="${x + (bw - 6) / 2}" y="${H - 8}" font-size="11" fill="#5e6070" text-anchor="middle">${h}</text>`; });
  svg += `</svg>`;
  $("#vSp").innerHTML = j.too_small ? `<div class="empty">The fundamental at C1 is under 5 % of the CT rating, so percentages would be noise. Move C1 into the fault or load.</div>`
    : svg + `<p class="vhelp" style="margin:4px 0 0">% of the fundamental (bar 1 is clipped; it is 100 %). Fundamental ${fmt(j.rms[1])} ${esc(j.unit)}, DC ${fmt(j.rms[0])} ${esc(j.unit)}, window ${j.window_samples} samples ending at C1.</p>`;
}

// ---------- 87T ----------
function build87() {
  const isets = J.sets.filter(s => s.kind === "I");
  if (isets.length < 2) return;
  $("#v87card").style.display = "";
  const side = (i, s) => `<div class="vside" data-side="${i}">
      <label class="f" style="min-width:0">Side ${i + 1}${s?.name ? ` (${esc(s.name)})` : ""}<select data-k="mp">${isets.map((x, j) => `<option${j === i ? " selected" : ""}>${esc(x.group)}</option>`).join("")}</select></label>
      <label class="f" style="min-width:0">Rated current, primary A<input type="text" data-k="rated_current" value="${s ? fmt(s.rated_current, 2) : ""}"></label>
      <label class="f" style="min-width:0">Vector group numeral<input type="text" data-k="vector_group" value="${s ? s.vector_group : 0}"></label>
      <label style="display:flex;gap:6px;align-items:center;font-size:12px;color:var(--muted)"><input type="checkbox" data-k="eliminate_i0"${s?.eliminate_i0 ? " checked" : ""}> Remove I0</label></div>`;
  const t = J.teax, sides = t?.sides?.length ? t.sides : isets.slice(0, 2).map(() => null);
  const c = t?.characteristic || {threshold: 0.2, slope1: 0.3, intersection1: 0.67, slope2: 0.7, intersection2: 2.5, fast_threshold: 7.5};
  const f = (k, lab) => `<label>${lab}<input type="number" step="any" data-c="${k}" value="${c[k]}"></label>`;
  $("#v87form").innerHTML = (t ? `<p class="vhelp" style="margin:0 0 8px">Sides and characteristic from ${esc(t.name)}. Pick the measuring point that belongs to each side.</p>` : `<p class="vhelp" style="margin:0 0 8px">Enter the side ratings and the I-DIFF characteristic, or open the record with the device's TEA-X to fill them in.</p>`) +
    sides.map((s, i) => side(i, s)).join("") +
    `<div class="vform">${f("threshold", "Threshold")}${f("slope1", "Slope 1")}${f("intersection1", "Intersection 1 Irest")}${f("slope2", "Slope 2")}${f("intersection2", "Intersection 2 Irest")}${f("fast_threshold", "I-DIFF fast")}</div>
    <button class="btn" id="v87go">Compute</button> <span class="busy" id="v87busy">Computing…</span>`;
  $("#v87go").onclick = compute87;
}
async function compute87() {
  const sides = [...document.querySelectorAll("#v87form [data-side]")].map((el, i) => ({
    name: J.teax?.sides?.[i]?.name, mp: el.querySelector('[data-k="mp"]').value,
    rated_current: parseFloat(el.querySelector('[data-k="rated_current"]').value),
    vector_group: parseInt(el.querySelector('[data-k="vector_group"]').value, 10),
    eliminate_i0: el.querySelector('[data-k="eliminate_i0"]').checked}));
  if (sides.some(s => !(s.rated_current > 0) || isNaN(s.vector_group))) return window.showError("Enter a rated current and vector group numeral for every side.");
  const char = {}; document.querySelectorAll("#v87form [data-c]").forEach(i => char[i.dataset.c] = parseFloat(i.value));
  $("#v87busy").style.display = "inline"; window.showError("");
  try {
    const res = await fetch("/api/viewer/diff87t", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({rec: J.rec, sides, char})});
    const d = await res.json(); if (!res.ok) throw new Error(d.error || res.statusText);
    J.d87 = d; J.d87req = {sides, char};
    // computed Idiff / Irest as channels on the shared time axis (nearest computed point)
    J.channels = J.channels.filter(c => !c.from87);
    const near = J.t_ms.map(t => { let lo = 0, hi = d.t_ms.length - 1; while (hi - lo > 1) { const m = (lo + hi) >> 1; if (d.t_ms[m] < t) lo = m; else hi = m; } return Math.abs(d.t_ms[lo] - t) <= Math.abs(d.t_ms[hi] - t) ? lo : hi; });
    [["idiff", "87T recomputed: Idiff"], ["irest", "87T recomputed: Irest"]].forEach(([k, g]) => ["A", "B", "C"].forEach((p, i) => {
      const name = g + ":phs " + p; J.channels.push({name, group: g, label: "phs " + p, unit: "I/IrObj", ok: true, derived: true, from87: true, health: [], y: near.map(j => d[k][i][j]), re: [], im: []});
      if (k === "idiff") S.sel.add(name); }));
    buildPicker(); layout();
  } catch (e) { window.showError(String(e.message || e)); }
  finally { $("#v87busy").style.display = "none"; }
}
function draw87() {
  const d = J?.d87; if (!d) return;
  const t = J.t_ms[S.c1]; let k = 0, best = 1e18; d.t_ms.forEach((v, i) => { const x = Math.abs(v - t); if (x < best) { best = x; k = i; } });
  const W = 520, H = 400, Lm = 50, B = 36, T = 12, R = 12;
  const zoom = S.zoom87, data = v => v != null && isFinite(v);
  const xmax = zoom ? Math.max(1e-3, ...d.irest.flat().filter(data)) * 1.1 : d.curve[d.curve.length - 1][0];
  const ymax = zoom ? Math.max(1e-3, ...d.idiff.flat().filter(data)) * 1.2
    : Math.max(d.characteristic.threshold * 3, ...d.curve.map(p => p[1]), ...d.idiff.flat().filter(data)) * 1.05;
  const X = v => Lm + v / xmax * (W - Lm - R), Y = v => T + (1 - v / ymax) * (H - T - B);
  const cols = ["A", "B", "C"].map(p => css({A: "--s1", B: "--s2", C: "--s3"}[p]));
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="87T operate and restraint plane">`;
  const showCurve = !(zoom && d.characteristic.threshold > ymax);
  if (showCurve) svg += `<path d="M${X(0)} ${Y(ymax)} ` + d.curve.map(p => `L${X(p[0])} ${Y(Math.min(p[1], ymax))}`).join(" ") + ` L${X(xmax)} ${Y(ymax)} Z" fill="#fbe9ea" opacity=".7"/>`;
  niceTicks(0, xmax, 6).forEach(v => svg += `<line x1="${X(v)}" x2="${X(v)}" y1="${T}" y2="${H - B}" stroke="#eef0f3"/><text x="${X(v)}" y="${H - B + 14}" font-size="11" fill="#5e6070" text-anchor="middle">${v}</text>`);
  niceTicks(0, ymax, 5).forEach(v => svg += `<line x1="${Lm}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#eef0f3"/><text x="${Lm - 6}" y="${Y(v) + 4}" font-size="11" fill="#5e6070" text-anchor="end">${v}</text>`);
  if (showCurve) svg += `<path d="` + d.curve.map((p, i) => `${i ? "L" : "M"}${X(p[0])} ${Y(Math.min(p[1], ymax))}`).join(" ") + `" fill="none" stroke="${css("--bad")}" stroke-width="1.8"/>`;
  if (d.characteristic.fast_threshold < ymax) svg += `<line x1="${Lm}" x2="${W - R}" y1="${Y(d.characteristic.fast_threshold)}" y2="${Y(d.characteristic.fast_threshold)}" stroke="${css("--bad")}" stroke-dasharray="5 4"/><text x="${W - R - 4}" y="${Y(d.characteristic.fast_threshold) - 4}" font-size="10" fill="${css("--bad")}" text-anchor="end">I-DIFF fast</text>`;
  [0, 1, 2].forEach(i => { let p = ""; d.irest[i].forEach((r, j) => { const q = d.idiff[i][j]; if (r == null || q == null) return; p += (p ? "L" : "M") + X(Math.min(r, xmax)).toFixed(1) + " " + Y(Math.min(q, ymax)).toFixed(1); });
    svg += `<path d="${p}" fill="none" stroke="${cols[i]}" stroke-width="1.2" opacity=".75"/>`; });
  [0, 1, 2].forEach(i => { const r = d.irest[i][k], q = d.idiff[i][k]; if (r != null && q != null) svg += `<circle cx="${X(Math.min(r, xmax))}" cy="${Y(Math.min(q, ymax))}" r="5" fill="${cols[i]}" stroke="#fff" stroke-width="1.5"/>`;
    const rr = d.relay?.irest?.[i]?.y?.[k], rq = d.relay?.idiff?.[i]?.y?.[k];
    if (rr != null && rq != null && isFinite(rr) && isFinite(rq) && rr < xmax * 2 && rq < ymax * 2) svg += `<rect x="${X(Math.min(rr, xmax)) - 5}" y="${Y(Math.min(rq, ymax)) - 5}" width="10" height="10" fill="none" stroke="${cols[i]}" stroke-width="2"/>`; });
  svg += `<text x="${(W + Lm) / 2}" y="${H - 4}" font-size="11" fill="#5e6070" text-anchor="middle">Irest (I/IrObj)</text><text x="12" y="${(H - B) / 2}" font-size="11" fill="#5e6070" text-anchor="middle" transform="rotate(-90 12 ${(H - B) / 2})">Idiff (I/IrObj)</text></svg>`;
  const c = d.characteristic, lvl = r => r <= c.intersection1 ? c.threshold : r <= c.intersection2 ? c.threshold + c.slope1 * (r - c.intersection1) : c.threshold + c.slope1 * (c.intersection2 - c.intersection1) + c.slope2 * (r - c.intersection2);
  const rel = (key, i) => { const v = d.relay?.[key]?.[i]; if (!v) return "not recorded"; const y = v.y?.[k]; return v.y == null ? "invalid channel" : y == null || !isFinite(y) ? "invalid value" : fmt(y, 3); };
  const table = `<table style="min-width:340px;flex:1"><tr><th>Phase at ${fmt(d.t_ms[k], 1)} ms</th><th style="text-align:right">Idiff</th><th style="text-align:right">Irest</th><th style="text-align:right">Operate level</th><th style="text-align:right">Relay Idiff</th><th style="text-align:right">Relay Irest</th></tr>` +
    [0, 1, 2].map(i => `<tr><td><i style="display:inline-block;width:10px;height:10px;border-radius:5px;background:${cols[i]};margin-right:6px"></i>${"ABC"[i]}</td><td class="num">${fmt(d.idiff[i][k], 3)}</td><td class="num">${fmt(d.irest[i][k], 3)}</td><td class="num">${fmt(lvl(d.irest[i][k] ?? 0), 3)}</td><td class="num">${rel("idiff", i)}</td><td class="num">${rel("irest", i)}</td></tr>`).join("") + `</table>`;
  const sm = d.summary;
  $("#v87out").innerHTML = `<div class="seg" id="v87zoom" style="margin-top:14px"><button data-z="0"${zoom ? "" : ' class="on"'}>Whole characteristic</button><button data-z="1"${zoom ? ' class="on"' : ""}>Zoom to the trajectory</button></div>
    <div class="v87" style="margin-top:10px">${svg}<div style="flex:1;min-width:320px">${table}
    <p class="vhelp" style="margin:10px 0 0">Dots: recomputed at C1. Squares: the relay's own Idiff/Irest channels at C1, when they hold valid values. Shaded: operate region. Lines: the whole record.</p>
    <p style="margin:10px 0 0">Largest Idiff / operate level anywhere: <b>${fmt(sm.max_margin, 3)}</b> at ${fmt(sm.max_margin_t_ms, 1)} ms · windows in the operate region: <b>${sm.operate_points}</b> · above I-DIFF fast: <b>${sm.fast_points}</b></p>
    ${zoom && ymax < d.characteristic.threshold ? `<p class="vhelp" style="margin:6px 0 0">The operate threshold (${fmt(d.characteristic.threshold, 2)}) is above this zoomed view.</p>` : ""}
    <p class="vhelp" style="margin:6px 0 0">Not modelled: harmonic blocking, add-on stabilization, CT saturation detection and the relay's own filtering. It checks magnitudes; it does not replicate the trip decision.</p></div></div>`;
  $("#v87zoom").onclick = e => { const b = e.target.closest("button"); if (!b) return; S.zoom87 = b.dataset.z === "1"; draw87(); };
}

// ---------- settings from TEA-X ----------
function showTeax() {
  const t = J.teax;
  if (t.sides?.length >= 2 || t.characteristic) build87();
  if (!t.settings?.length) { $("#vSetCard").style.display = ""; $("#vSet").innerHTML = `<div class="empty">No settings in ${esc(t.name)} match the functions that picked up or operated in this record.</div>`; return; }
  $("#vSetCard").style.display = "";
  const groups = [...new Set(t.settings.flatMap(r => Object.keys(r.values)))].sort();
  $("#vSet").innerHTML = `<p class="vhelp" style="margin:0 0 8px">From ${esc(t.name)}. The record doesn't say which settings group was active.</p><table><tr><th>Function</th><th>Setting</th>${groups.map(g => `<th>Group ${esc(g)}</th>`).join("")}<th>Id</th></tr>` +
    t.settings.map(r => `<tr><td>${esc(r.path)}</td><td>${esc(r.name)}</td>${groups.map(g => `<td>${esc(r.values[g] ?? "")} ${r.values[g] != null ? esc(r.unit || "") : ""}</td>`).join("")}<td class="mono">${esc(r.uid)}</td></tr>`).join("") + `</table>`;
}

// ---------- record history ----------
let H = null;
async function loadHistory(body) {
  const busy = $("#vHistBusy"); busy.style.display = "inline"; window.showError("");
  try { H = await post("/api/history", body); showHistory(); }
  catch (e) { window.showError(String(e.message || e)); }
  finally { busy.style.display = "none"; }
}
$("#vHistDz").onclick = async () => {
  const p = $("#vHistPath").value.trim(); if (!p) return window.showError("Enter the path of a .dz5 file.");
  try { const a = await post("/api/dz5/open", {path: p}); loadHistory({id: a.id}); } catch (e) { window.showError(String(e.message || e)); }
};
$("#vHistGo").onclick = async () => {
  const files = [...$("#vHistFiles").files]; if (!files.length) return window.showError("Choose the .cfg and .dat files.");
  loadHistory({files: await Promise.all(files.map(readFile))});
};
function showHistory() {
  const rows = H.rows; if (!rows.length) { $("#vHist").innerHTML = `<div class="empty">No records could be read.</div>`; return; }
  const sets = [...new Set(rows.flatMap(r => Object.keys(r.peak_rms)))];
  const cols = ["--s1", "--s2", "--s3", "--petrol"].map(css);
  // trend: one point per record in time order; y = peak RMS per current set (log scale, sets differ by CT ratio)
  const W = 1080, Ht = 230, Lm = 60, B = 34, T = 12, R = 12, n = rows.length;
  const vals = rows.flatMap(r => Object.values(r.peak_rms)).filter(v => v != null && v > 0);
  const lo = Math.pow(10, Math.floor(Math.log10(Math.min(...vals)))), hi = Math.pow(10, Math.ceil(Math.log10(Math.max(...vals))));
  const X = i => Lm + (n === 1 ? 0.5 : i / (n - 1)) * (W - Lm - R), Y = v => T + (1 - (Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo))) * (Ht - T - B);
  let svg = `<svg viewBox="0 0 ${W} ${Ht}" style="width:100%;display:block" role="img" aria-label="peak current per record">`;
  for (let d = lo; d <= hi; d *= 10) svg += `<line x1="${Lm}" x2="${W - R}" y1="${Y(d)}" y2="${Y(d)}" stroke="#eef0f3"/><text x="${Lm - 6}" y="${Y(d) + 4}" font-size="11" fill="#5e6070" text-anchor="end">${d >= 1000 ? d / 1000 + "k" : d}</text>`;
  rows.forEach((r, i) => { if (r.health_critical || r.health_warning) svg += `<rect x="${X(i) - 3}" y="${T}" width="6" height="${Ht - T - B}" fill="${r.health_critical ? "#fbe9ea" : "#fff3e0"}"><title>${esc(r.label)}: ${r.health_critical} critical, ${r.health_warning} warning data-health findings</title></rect>`; });
  sets.forEach((g, si) => { let p = ""; rows.forEach((r, i) => { const v = r.peak_rms[g]; if (v > 0) p += (p ? "L" : "M") + X(i).toFixed(1) + " " + Y(v).toFixed(1); });
    svg += `<path d="${p}" fill="none" stroke="${cols[si % 4]}" stroke-width="1.5"/>`;
    rows.forEach((r, i) => { const v = r.peak_rms[g]; if (v > 0) svg += `<circle cx="${X(i)}" cy="${Y(v)}" r="${r.operated.length ? 4.5 : 2.5}" fill="${r.operated.length ? css("--bad") : cols[si % 4]}" data-hrow="${i}" style="cursor:pointer"><title>${esc(r.label)} · ${esc(r.trigger_time)} · ${esc(g)} ${fmt(v)} A${r.operated.length ? " · operated: " + esc(r.operated.join(", ")) : ""}</title></circle>`; }); });
  const every = Math.max(1, Math.ceil(n / 10));
  rows.forEach((r, i) => { if (i % every === 0 || i === n - 1) svg += `<text x="${X(i)}" y="${Ht - 18}" font-size="10" fill="#5e6070" text-anchor="middle">${esc(r.label.replace("record ", "#"))}</text><text x="${X(i)}" y="${Ht - 6}" font-size="10" fill="#5e6070" text-anchor="middle">${esc((r.trigger_time || "").slice(0, 10))}</text>`; });
  svg += `</svg>`;
  const legend = sets.map((g, si) => `<span style="margin-right:14px"><i style="display:inline-block;width:14px;height:3px;background:${cols[si % 4]};vertical-align:middle;margin-right:5px"></i>${esc(g)}</span>`).join("") +
    `<span style="margin-right:14px"><i style="display:inline-block;width:9px;height:9px;border-radius:5px;background:${css("--bad")};vertical-align:middle;margin-right:5px"></i>protection operated</span><span><i style="display:inline-block;width:9px;height:12px;background:#fbe9ea;vertical-align:middle;margin-right:5px"></i>data-health findings</span>`;
  const table = `<table style="margin-top:12px"><tr><th>Record</th><th>Trigger time</th><th>Summary</th>${sets.map(g => `<th style="text-align:right">Peak ${esc(g)}</th>`).join("")}<th>Operated</th><th>Health</th><th></th></tr>` +
    rows.map((r, i) => `<tr><td>${esc(r.label)}</td><td class="mono">${esc(r.trigger_time)}</td><td>${r.fault_type ? `<span class="tag on">${esc(r.fault_type)}</span> ` : ""}${esc(r.sentence)}</td>${sets.map(g => `<td class="num">${fmt(r.peak_rms[g])}</td>`).join("")}
      <td>${r.operated.map(esc).join("<br>") || "–"}</td><td>${r.health_critical ? `<span class="tag critical">${r.health_critical}</span> ` : ""}${r.health_warning ? `<span class="tag warning">${r.health_warning}</span>` : ""}${!r.health_critical && !r.health_warning ? '<span class="tag ok">ok</span>' : ""}</td>
      <td style="white-space:nowrap"><a href="#" data-hopen="${i}">Open</a> · <a href="#" data-hcmp="${i}">Compare</a></td></tr>`).join("") + `</table>`;
  $("#vHist").innerHTML = `<div style="margin-top:14px"><b>Peak fundamental current per record</b> <span class="vhelp">(primary A, log scale; click a dot to open the record)</span></div>${svg}<div class="vhelp" style="margin:6px 0 0">${legend}</div>` +
    (H.note ? `<p class="vhelp" style="margin:6px 0 0">${esc(H.note)}</p>` : "") + (H.errors.length ? `<ul class="vnotes">${H.errors.map(e => `<li>${esc(e)}</li>`).join("")}</ul>` : "") + table;
  $("#vHist").onclick = e => {
    const o = e.target.closest("[data-hopen],[data-hrow]"), c = e.target.closest("[data-hcmp]");
    if (o) { e.preventDefault(); const r = rows[+(o.dataset.hopen ?? o.dataset.hrow)];
      r.open.dz5 ? window.viewerOpen("/api/viewer/dz5", r.open.dz5) : window.viewerOpen("/api/viewer/history_open", r.open); }
    if (c) { e.preventDefault(); const r = rows[+c.dataset.hcmp]; window.viewerCompare(r.open.dz5 ? {dz5: r.open.dz5} : r.open); }
  };
}

window.addEventListener("resize", () => redraw());
// tabs hide the section while the page loads; draw once it is shown
document.querySelector('nav button[data-tab="viewer"]')?.addEventListener("click", () => setTimeout(redraw, 0));
})();
