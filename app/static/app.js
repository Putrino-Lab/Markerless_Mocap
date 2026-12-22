"use strict";
// The mocap app's page: Capture (cameras, calibration, the FMA-UE/ARAT recorder, live skeleton)
// and Process & Playback (calibrating, the boxes, processing, each take's viewer in the page).
// Everything comes from the app (app/mocap_app.py): /api/state about every 0.7 s, /api/live
// (the live skeleton and board) several times a second while the live tracking is on.

const APP_NAME = "ARCHIE";                              // the system's name on the page
const APP_LONG = "ARC Human Insight & Enablement";   // what the letters stand for
const TOKEN = document.body.dataset.token;
let S = null;            // the app's state, from /api/state
let P = null;            // the tests (FMA-UE, ARAT): their tasks, items and score choices
let mode = null;         // "capture" or "process"
let selected = null;     // capture: the step shown in the right-hand panel
let procSel = null;      // process: {kind: "step", id} or {kind: "take", test, take}
let showOutput = false;
let audio = null;
const beeped = new Set();
const lastHTML = {};
const curTask = {};      // test -> the task shown in the recorder
const curTake = {};      // "test|arm|task" -> the take being scored ("" = scores without a recording)
let recClock = null;     // {start: ms} while a take records, for a smooth timer

// live tracking (skeleton and board on the pictures)
let LIVE = {};           // camera -> newest result
let liveSeen = {};       // camera -> time of the result counted last (coverage)
let bigTile = null;
let showGrid = false;
const openCams = new Set();
let cover = null;        // the calibration helper's counts for one recording: {key, cams: {...}, pairs: {...}}

const PHASES = { before: "Before the participant arrives", with: "With the participant", after: "After the session" };
const STATUS_TEXT = { todo: "Not done", ok: "Done", check: "Done: have a look", problem: "Needs redoing", running: "Running" };
const CONDITIONS = ["Stroke", "Spinal cord injury", "Traumatic brain injury", "Cerebral palsy", "Multiple sclerosis",
  "Parkinson's disease", "Peripheral nerve injury", "Healthy control"];
const RH0 = 33, LH0 = 54;
const BODY_LINKS = [[11, 12, "c"], [11, 23, "l"], [12, 24, "r"], [23, 24, "c"], [11, 13, "l"], [13, 15, "l"], [12, 14, "r"],
  [14, 16, "r"], [15, 17, "l"], [15, 19, "l"], [17, 19, "l"], [15, 21, "l"], [16, 18, "r"], [16, 20, "r"], [18, 20, "r"],
  [16, 22, "r"], [23, 25, "l"], [25, 27, "l"], [24, 26, "r"], [26, 28, "r"], [0, 7, "c"], [0, 8, "c"], [9, 10, "c"]];
const LEGS = new Set(["23-25", "25-27", "24-26", "26-28"]);
const HAND_LINKS = [[0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8], [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16], [13, 17], [0, 17], [17, 18], [18, 19], [19, 20]];
const SIDE_COLOR = { r: "#2896eb", l: "#eb4646", c: "#c8c8c8", rh: "#50dcff", lh: "#ffaa50" };   // as in the viewer
const ARM_POINTS = { right: [12, 14, 16], left: [11, 13, 15] };
const STILL_VIEWS = 20;  // still board views per camera the calibration helper aims for
const PAIR_VIEWS = 10;   // still views shared by two cameras it aims for

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const mmss = (s) => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const $ = (id) => document.getElementById(id);
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.remove("show"), 4500);
}

async function api(action, body, quiet) {
  const r = await fetch("/api/" + action, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Mocap-Token": TOKEN },
    body: JSON.stringify(body || {}),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (!quiet) toast(j.error || "Something went wrong."); throw new Error(j.error); }
  await poll();
  return j;
}

async function poll() {
  try {
    const r = await fetch("/api/state", { cache: "no-store" });
    S = await r.json();
    render();
  } catch (e) {
    $("stage-foot").textContent = "Lost contact with the app. Is its black window still open?";
  }
}

function setHTML(el, html) {           // only touch the page when something changed
  if (!el) return false;
  if (lastHTML[el.id] === html) return false;
  el.innerHTML = html; lastHTML[el.id] = html;
  return true;
}

// Redraw a panel that may hold the program's output without losing the reader's place in it:
// it follows the end only if they were at the end, and it isn't redrawn while they select text in it.
function redraw(el, html) {
  if (!el) return false;
  const sel = window.getSelection && window.getSelection();
  if (sel && !sel.isCollapsed && sel.anchorNode && el.contains(sel.anchorNode)
      && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest("pre.output")) return false;
  const old = el.querySelector("pre.output");
  const keep = old ? { top: old.scrollTop, end: old.scrollHeight - old.scrollTop - old.clientHeight < 30 } : null;
  const changed = setHTML(el, html);
  const pre = el.querySelector("pre.output");
  if (changed && pre) pre.scrollTop = !keep || keep.end ? pre.scrollHeight : keep.top;
  return changed;
}

function beep(freq) {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = freq || 880; g.gain.value = 0.25; o.connect(g); g.connect(audio.destination);
    o.start(); o.stop(audio.currentTime + 0.25);
  } catch (e) { /* no sound available */ }
}

// ------------------------------------------------------------------ tests, tasks, takes
function testName(t) { return P && P[t] ? P[t].name : t; }
function hasTable() { return !!(S.session && P && S.session.tests.some((t) => P[t] && P[t].table)); }
function flatPlace() { return hasTable() ? "on the table" : "on the seat of the empty chair (or the floor)"; }
function armOf(test) { return S.session.arm[test] || ""; }
function tasksOf(test) { return P[test].tasks; }
function taskById(test, id) { return tasksOf(test).find((t) => t.id === id); }
function takesOf(test, arm, task) {
  const a = (S.session.assessments || {})[test];
  return (a ? a.takes : []).filter((k) => (!arm || k.arm === arm) && (!task || k.task === task));
}
function best(test, arm) { return ((S.scores[test] || {})[arm] || {}).best || {}; }
function totalsOf(test, arm) { return ((S.scores[test] || {})[arm] || {}).totals || []; }
function busy() { return !!((S.job && S.job.running) || S.take); }
function camsOn() { return S.cameras.state === "on"; }

function taskState(test, arm, task) {
  const ks = takesOf(test, arm, task.id);
  const recorded = ks.filter((k) => k.folder && k.status === "kept");
  const b = best(test, arm);
  const scored = task.items.filter((i) => b[i.id] != null);
  const sum = scored.reduce((a, i) => a + b[i.id], 0);
  const max = task.items.reduce((a, i) => a + Math.max(...i.options.map((o) => o.value)), 0);
  const recording = S.take && S.take.test === test && S.take.task === task.id;
  return { recorded, all: ks, scored, sum, max, recording, done: scored.length === task.items.length };
}

function pickTask(test) {
  if (curTask[test] && taskById(test, curTask[test])) return taskById(test, curTask[test]);
  const arm = armOf(test);
  const t = tasksOf(test).find((x) => !taskState(test, arm, x).done) || tasksOf(test)[0];
  curTask[test] = t.id;
  return t;
}

function scoreTarget(test, arm, task) {
  // the take whose scores are shown: the one picked, else the newest kept recording, else scores without one
  const key = `${test}|${arm}|${task.id}`;
  const ks = takesOf(test, arm, task.id);
  if (S.take && S.take.test === test && S.take.task === task.id) return ks.find((k) => k.id === S.take.id) || null;
  if (curTake[key] !== undefined) {
    const k = ks.find((x) => x.id === curTake[key]);
    if (k) return k;
  }
  const kept = ks.filter((k) => k.folder && k.status === "kept");
  if (kept.length) return kept[kept.length - 1];
  return ks.find((k) => !k.folder) || null;
}

function takeLabel(test, k) {
  const task = taskById(test, k.task);
  return `${task ? task.name : "Whole test"}, take ${k.n}`;
}

// ------------------------------------------------------------------ the page as a whole
const capSteps = () => S.steps.filter((s) => s.phase !== "after");
const afterSteps = () => S.steps.filter((s) => s.phase === "after" && s.id !== "results");
const stepById = (id) => S.steps.find((s) => s.id === id);

function render() {
  if (!S) return;
  $("practice").hidden = !S.app.simulate;
  document.body.classList.toggle("practice", !!S.app.simulate);
  $("app-name").textContent = APP_NAME;
  $("app-long").textContent = APP_LONG;
  const have = !!S.session;
  $("start").hidden = have; $("modes").hidden = !have; $("btn-switch").hidden = !have; $("btn-details").hidden = !have;
  $("btn-keys").hidden = !have;
  if (!have) {
    $("capture").hidden = true; $("process").hidden = true;
    renderStart(); setHTML($("session-chip"), ""); document.title = APP_NAME; return;
  }
  chooseMode();
  $("capture").hidden = mode !== "capture";
  $("process").hidden = mode !== "process";
  renderChip();
  recClock = S.take ? { start: Date.now() - S.take.elapsed * 1000 } : null;
  if (mode === "capture") renderCapture(); else renderProcess();
  watchAutoBoxes();
  tick();
}

function chooseMode() {
  const job = S.job;
  if (S.take) mode = "capture";
  else if (job && job.running) {
    const st = stepById(job.step);
    mode = st && st.phase === "after" ? "process" : "capture";
  } else if (!mode) mode = "capture";
  document.querySelectorAll("[data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  const done = (list) => list.filter((s) => s.status !== "todo").length;
  const c = capSteps(), a = afterSteps();
  const btns = document.querySelectorAll("[data-mode]");
  btns[0].innerHTML = `Capture <span class="count">${done(c)}/${c.length}</span>`;
  btns[1].innerHTML = `Process &amp; Playback <span class="count">${done(a)}/${a.length}</span>`;
}

function renderChip() {
  const s = S.session, pt = s.patient || {};
  const bits = [pt.age != null ? `${pt.age}` : "", pt.sex ? pt.sex[0].toUpperCase() : "", pt.condition || "",
    pt.affected_side && pt.affected_side !== "neither" ? `${pt.affected_side} side affected` : ""].filter(Boolean);
  setHTML($("session-chip"), `<b>${esc(s.study_id)}</b>${S.name ? ` · ${esc(S.name)}` : ""} · visit ${s.visit} · ${esc(s.date)}
    ${bits.length ? ` · ${esc(bits.join(" · "))}` : ""} ${s.tests.map((t) => `<span class="tag ${t}">${esc(testName(t))}</span>`).join(" ")}`);
}

// ------------------------------------------------------------------ start screen
function renderStart() {
  const el = $("start");
  if (el.dataset.drawn !== "1") {
    el.dataset.drawn = "1";
    el.innerHTML = `
    <div class="hero"><img src="/static/icon.svg" alt="" width="46" height="46"><div><h1>${esc(APP_NAME)}</h1>
      <p>${esc(APP_LONG)} · markerless motion capture for the FMA-UE and ARAT at the Abilities Research Center</p></div></div>
    <div class="card">
      <h2>Start a session</h2>
      <fieldset><legend>Participant</legend>
      <div class="form-grid">
        <div class="form-row wide"><label for="f-name">Name <span class="note">(optional)</span></label><input id="f-name" maxlength="80" autocomplete="off">
          <div class="note">Kept only in participant_key.csv on this laptop, to match the study ID. Never in a recording, folder name or data file.</div></div>
        <div class="form-row"><label for="f-id">Study ID</label><input id="f-id" maxlength="24" placeholder="P001" autocomplete="off">
          <div class="note">Folder names and data files use this. Never an MRN.</div></div>
        <div class="form-row"><label for="f-visit">Visit</label><input id="f-visit" type="number" min="1" value="1" style="width:100px"></div>
        <div class="form-row"><label for="f-age">Age</label><input id="f-age" type="number" min="1" max="119" style="width:100px"></div>
        <div class="form-row"><label for="f-sex">Sex</label><select id="f-sex"><option value="">—</option><option value="female">Female</option><option value="male">Male</option><option value="other">Other</option></select></div>
        <div class="form-row"><label for="f-cond">Condition</label><input id="f-cond" list="conditions" maxlength="80" placeholder="e.g. Stroke">
          <datalist id="conditions">${CONDITIONS.map((c) => `<option value="${esc(c)}">`).join("")}</datalist></div>
        <div class="form-row"><label for="f-side">Affected side</label><select id="f-side"><option value="">—</option><option value="right">Right</option><option value="left">Left</option><option value="both">Both</option><option value="neither">Neither</option></select>
          <div class="note">Sets the arm tested first.</div></div>
      </div></fieldset>
      <div class="form-row"><label>Tests to record</label>
        <div class="tests">
          <label><input type="checkbox" name="f-test" value="fma-ue" checked> <span class="tag fma-ue">FMA-UE</span> Fugl-Meyer Assessment, upper extremity</label>
          <label><input type="checkbox" name="f-test" value="arat"> <span class="tag arat">ARAT</span> Action Research Arm Test <span class="hint">(optional)</span></label>
        </div>
        <div class="hint">You can add the ARAT later in the session too.</div></div>
      <div class="form-row"><label for="f-op">Your initials</label><input id="f-op" maxlength="12" style="width:120px"></div>
      <button class="primary big" id="f-go" type="button">Start session</button>
    </div>
    <div class="card"><h2>Carry on with a recent session</h2><div id="recent"></div></div>`;
    let idTouched = false;
    $("f-id").addEventListener("input", () => { idTouched = true; });
    const suggest = async (useId) => {
      try {
        const j = await api("suggest", { name: $("f-name").value, study_id: useId ? $("f-id").value : "" }, true);
        if (!useId && (!idTouched || !$("f-id").value)) $("f-id").value = j.study_id;
        $("f-visit").value = j.visit;
        if (j.known && !useId) toast(`Found in the participant key: ${j.study_id}. Visit ${j.visit}.`);
      } catch (e) { /* nothing to suggest */ }
    };
    $("f-name").addEventListener("change", () => suggest(false));
    $("f-id").addEventListener("change", () => suggest(true));
    $("f-go").onclick = () => api("session_new", {
      study_id: $("f-id").value, visit: $("f-visit").value, operator: $("f-op").value, name: $("f-name").value,
      patient: { age: $("f-age").value, sex: $("f-sex").value, condition: $("f-cond").value, affected_side: $("f-side").value },
      tests: [...document.querySelectorAll("input[name=f-test]:checked")].map((x) => x.value),
    }).then(() => { selected = null; procSel = null; mode = "capture"; });
  }
  setHTML($("recent"), S.recent.length ? S.recent.map((r) => `
    <div class="recent-item"><div><b>${esc(r.study_id)}</b> · visit ${r.visit} · ${esc(r.date)} · ${r.tests.map((t) => `<span class="tag ${t}">${esc(testName(t))}</span>`).join(" ")}
    <div class="hint">${r.steps_done} steps done · ${r.takes} takes</div></div>
    <button data-resume="${esc(r.key)}">Open</button></div>`).join("") : `<p class="hint">No sessions yet.</p>`);
}

// ------------------------------------------------------------------ capture: the session flow (left)
function renderCapture() {
  const job = S.job;
  const caps = capSteps();
  if (job && job.running && caps.find((x) => x.id === job.step)) selected = job.step;
  if (S.take) selected = `record-${S.take.test}`;
  if (!selected || !caps.find((x) => x.id === selected)) {
    selected = (caps.find((x) => x.status === "todo" && !x.blocked) || caps.find((x) => x.test) || caps[0]).id;
  }
  renderFlow(caps);
  renderCams();
  renderOverlays();
  renderGrid();
  renderRecBar();
  renderCtx();
}

function stepRow(st, n, list) {
  const job = S.job;
  const running = (job && job.running && job.step === st.id) || (S.take && st.test === S.take.test);
  const status = running ? "running" : st.status;
  const tag = st.test ? ` <span class="tag ${st.test}">${esc(testName(st.test))}</span>` : "";
  let button = "";
  if (!st.test && st.id !== "results") {
    const label = st.id === "regions" ? (st.status === "todo" ? "Draw" : "Redraw") : st.status === "todo" ? "Start" : "Again";
    const attr = st.id === "regions" ? `data-boxes` : `data-run="${st.id}"`;
    button = `<button class="small ${st.status === "todo" && !st.blocked ? "primary" : ""}" ${attr} ${busy() || st.blocked ? "disabled" : ""}>${label}</button>`;
  }
  const sel = list === "flow" ? selected === st.id : procSel && procSel.kind === "step" && procSel.id === st.id;
  const sum = st.test ? testLine(st.test) : st.summary;
  return `<div class="step ${status} ${sel ? "selected" : ""}" data-select="${st.id}">
    <div class="dot">${status === "ok" ? "✓" : status === "problem" ? "!" : status === "check" ? "?" : n}</div>
    <div><div class="title">${esc(st.title.replace(/^Record the .*/, "Record"))}${tag}</div>
      ${sum ? `<div class="sum">${esc(sum)}</div>` : ""}
      ${st.blocked && st.status === "todo" ? `<div class="blocked">${esc(st.blocked)}</div>` : ""}</div>
    <div>${running ? `<span class="pill ${S.take && st.test ? "rec" : "running"}">${S.take && st.test ? "REC" : "…"}</span>` : button}</div></div>`;
}

function testLine(test) {
  const arm = armOf(test);
  if (!arm) return "";
  const recs = takesOf(test, arm).filter((k) => k.folder && k.status === "kept");
  const main = totalsOf(test, arm).find((t) => t.name === P[test].main_total);
  return `${arm} arm · ${plural(recs.length, "take")}${main ? ` · ${main.name} ${main.score}/${main.max}` : ""}`;
}

function renderFlow(caps) {
  let html = "", phase = "", n = 0;
  for (const st of caps) {
    n++;
    if (st.phase !== phase) { phase = st.phase; html += `<div class="phase">${PHASES[phase]}</div>`; }
    if (st.id === "calib-end") {
      for (const t of Object.keys(P).filter((k) => !S.session.tests.includes(k))) {
        html += `<div class="add-test"><button class="ghost small" data-add-test="${t}" ${busy() ? "disabled" : ""}>+ Add the ${esc(testName(t))}</button>
          <span class="hint">optional</span></div>`;
      }
    }
    html += stepRow(st, n, "flow");
  }
  setHTML($("flow"), html);
}

// ------------------------------------------------------------------ capture: the cameras panel
function camHealth(c) {
  if (!c.fps || (c.age_ms != null && c.age_ms > 600)) return "problem";
  if (c.fps < 0.9 * (c.nominal_fps || 30) || c.dropped_3s > 3) return "check";
  return "ok";
}

function exposureText(c) {
  const col = c.color;
  if (!col) return "can't read it";
  const v = col.exposure_us != null ? `${col.exposure_us} µs` : col.exposure != null ? `${col.exposure}` : "?";
  return col.auto_exposure ? `automatic (now ${v})` : `fixed at ${v}`;
}

function renderCams() {
  const c = S.cameras;
  const on = c.state === "on";
  const pill = { off: ["", "Off"], starting: ["running", "Starting"], on: ["ok", `On · ${c.cameras.length}`],
    stopping: ["running", "Stopping"], failed: ["problem", "Didn't start"] }[c.state] || ["", c.state];
  setHTML($("cams-pill"), `<span class="pill ${pill[0]}">${pill[1]}</span>`);
  if (!on) {
    const btn = c.state === "starting" || c.state === "stopping" ? ""
      : `<button class="primary" data-cameras-on ${S.job && S.job.running ? "disabled" : ""}>Turn on the cameras</button>`;
    setHTML($("cams"), `<div class="cam-head"><span class="grow hint">${c.state === "starting" ? "Starting the cameras…" : "The cameras are off. They also turn on by themselves for aiming, calibration and recording."}</span></div>
      ${btn}${c.state === "failed" && c.error ? `<pre class="output" style="margin-top:8px;color:#ff9a94">${esc(c.error)}</pre>
      <div class="hint">Check each camera's power and USB cable, close Orbbec Viewer and Azure Kinect Viewer, and turn them on again. Still stuck: run "Check the cameras".</div>` : ""}`);
    return;
  }
  const sy = c.sync || {};
  let sync = "";
  if (sy.mode === "hardware") {
    const good = sy.spread_ms != null && sy.spread_ms < 3;
    sync = `<div class="sync ${good ? "ok" : "check"}"><span class="big">${good ? "✓" : "!"}</span><span class="big">Hardware sync${sy.trigger ? " (trigger box)" : ""}</span>
      <span></span><span>Frames arrive within <b class="num">${sy.spread_ms} ms</b> of each other${good ? "" : ": check the sync cables"}.</span></div>`;
  } else if (c.cameras.length > 1) {
    sync = `<div class="sync"><span class="big">≈</span><span class="big">Software sync</span>
      <span></span><span>Frames up to <b class="num">${sy.spread_ms ?? "?"} ms</b> apart now (a frame is ${sy.period_ms} ms). Processing matches them by their time stamps.</span></div>`;
  }
  const kinds = [...new Set(c.cameras.map((x) => x.kind))];
  const rows = c.cameras.map((x) => {
    const h = camHealth(x);
    const unit = x.kind === "kinect" ? "µs" : x.kind === "simulated" ? "pretend units" : "camera units";
    const val = x.color ? (x.color.exposure_us ?? x.color.exposure ?? "") : "";
    return `<div class="cam-row ${openCams.has(x.label) ? "open" : ""}" data-cam="${x.label}">
      <div class="top" data-cam-toggle="${x.label}"><span class="led ${h}"></span>
        <span><span class="name">${esc(x.label)}</span> <span class="model">${esc(x.model)}</span></span>
        <span class="rate num">${x.fps ? x.fps.toFixed(1) : "0"} fps</span><span class="chev">›</span></div>
      <div class="more"><div class="kv">
        <span>Picture</span><span>${x.width}×${x.height} at ${x.nominal_fps} fps</span>
        <span>Serial</span><span>${esc(x.serial)}</span>
        <span>Connection</span><span>${esc(x.connection || "?")}${x.sync_mode && x.sync_mode !== "STANDALONE" ? ` · sync ${esc(x.sync_mode.toLowerCase())}` : ""}</span>
        <span>Newest frame</span><span class="num">${x.age_ms != null ? `${Math.round(x.age_ms)} ms ago` : "none"}</span>
        <span>Timing</span><span class="num">${x.offset_ms != null ? `${x.offset_ms > 0 ? "+" : ""}${x.offset_ms} ms from ${esc(c.cameras[0].label)}` : "?"}</span>
        <span>Dropped</span><span class="num">${x.dropped_3s} in the last 3 s</span>
        <span>Exposure</span><span>${esc(exposureText(x))}</span></div>
        <div class="exp-row"><input type="number" min="1" id="exp-${x.label}" value="${esc(val)}" aria-label="Exposure for ${esc(x.label)}">
          <span class="hint">${unit}</span><button class="small" data-exp-set="${x.kind}" data-exp-cam="${x.label}" ${S.take ? "disabled" : ""}>Fix</button></div>
        ${kinds.length > 1 || c.cameras.filter((y) => y.kind === x.kind).length > 1 ? `<div class="hint">Applies to every ${esc(x.kind === "orbbec" ? "Femto" : x.kind)} camera.</div>` : ""}
      </div></div>`;
  }).join("");
  const anyAuto = c.cameras.some((x) => x.color && x.color.auto_exposure);
  const exp = `<div class="exposure-all">
      <button class="small primary" data-exposure="lock" ${S.take ? "disabled" : ""} title="Each camera picks its exposure for the room for a moment, then keeps it fixed (saved for next time)">Auto-set exposure for this room</button>
      ${anyAuto ? "" : `<button class="small" data-exposure="auto" ${S.take ? "disabled" : ""}>Back to automatic</button>`}</div>
    <div class="hint" style="margin-bottom:8px">${anyAuto ? "Automatic exposure is on: fast hands can blur and the cameras drift apart. Fix it once the room's lights are as they'll be." : "Exposure is fixed: the same every take."}</div>`;
  const foot = c.free_minutes != null ? `<div class="hint">Space for about ${c.free_minutes} min of recording.${c.free_minutes < 20 ? " <b>Free some space up.</b>" : ""}</div>` : "";
  const focus = document.activeElement && document.activeElement.closest("#cams input");
  if (focus) return;                                   // don't redraw under someone typing
  setHTML($("cams"), `<div class="cam-head"><span class="grow"></span><button class="small" data-cameras-off ${S.take ? "disabled" : ""}>Turn off</button></div>
    ${sync}${exp}${rows}${foot}`);
}

// ------------------------------------------------------------------ capture: live tracking panel
function trackerOpts() { return (S && S.live && S.live.opts) || {}; }

function renderOverlays() {
  const L = S.live || {}, o = L.opts || {};
  const st = L.state;
  const rate = L.stats && L.stats.rate ? Object.values(L.stats.rate) : [];
  const avg = rate.length ? (rate.reduce((a, b) => a + b, 0) / rate.length).toFixed(1) : null;
  const pill = st === "on" ? ["ok", `On${avg ? ` · ${avg}/s` : ""}`] : st === "starting" ? ["running", "Starting"]
    : st === "failed" ? ["problem", "Stopped"] : ["", "Off"];
  setHTML($("live-pill"), `<span class="pill ${pill[0]}">${pill[1]}</span>`);
  const model = S.app.simulate ? `<span>Practice skeleton</span>`
    : `<select id="ov-model" aria-label="Skeleton model"><option value="holistic" ${o.model === "holistic" ? "selected" : ""}>Body + hands</option>
       <option value="pose" ${o.model === "pose" ? "selected" : ""}>Body only (faster)</option></select>`;
  const rates = [3, 5, 8].map((r) => `<option value="${r}" ${Number(o.rate) === r ? "selected" : ""}>${r}/s</option>`).join("");
  const sw = (id, on, title, sub, dis) => `<label class="toggle"><span class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""} ${dis ? "disabled" : ""}><span></span></span>
    <span class="what">${title}<small>${sub}</small></span></label>`;
  const ms = L.stats && L.stats.ms ? `${L.stats.ms} ms per picture` : "";
  const html = `
    ${sw("ov-skeleton", o.skeleton, "Skeleton", "MediaPipe on the live pictures, a few times a second")}
    <div class="opts-row">${model}<select id="ov-rate" aria-label="Pictures per second">${rates}</select><span>${esc(ms)}</span></div>
    <div class="legend"><span><i style="background:${SIDE_COLOR.r}"></i>right</span><span><i style="background:${SIDE_COLOR.l}"></i>left</span>
      <span><i style="background:${SIDE_COLOR.rh}"></i>R hand</span><span><i style="background:${SIDE_COLOR.lh}"></i>L hand</span></div>
    ${sw("ov-board", o.board, "Calibration board", L.forced_board ? "On while a calibration records" : "Found by itself: green when held still", L.forced_board)}
    ${sw("ov-grid", showGrid, "Centre lines", "For aiming the cameras")}
    ${L.error ? `<div class="hint" style="color:var(--bad);margin-top:6px">${esc(L.error)}</div>` : ""}
    ${!camsOn() && (o.skeleton || o.board) ? `<div class="hint" style="margin-top:6px">Starts when the cameras are on.</div>` : ""}`;
  const focus = document.activeElement && document.activeElement.closest("#overlays select");
  if (!focus) setHTML($("overlays"), html);
}

// ------------------------------------------------------------------ capture: the camera grid
const tiles = {};        // label -> {el, img, canvas, badges}

function renderGrid() {
  const c = S.cameras;
  const grid = $("grid");
  const labels = camsOn() ? c.cameras.map((x) => x.label) : [];
  if (grid.dataset.labels !== labels.join(",")) {
    grid.dataset.labels = labels.join(",");
    for (const k of Object.keys(tiles)) delete tiles[k];
    if (labels.length) {
      grid.innerHTML = labels.map((l) => `<figure class="tile ${bigTile === l ? "big" : ""}" data-tile="${l}">
          <img id="img-${l}" alt="Live picture from ${l}"><canvas></canvas>
          <figcaption class="cap"><span class="l">${l}</span><span class="m" id="cap-${l}"></span><span class="grow"></span><span class="fps" id="fps-${l}"></span></figcaption>
          <div class="badges" id="badges-${l}"></div></figure>`).join("");
      labels.forEach((l) => {
        const el = grid.querySelector(`[data-tile="${l}"]`);
        tiles[l] = { el, img: el.querySelector("img"), canvas: el.querySelector("canvas") };
        startPump(l);
      });
    } else {
      grid.innerHTML = "";
    }
    for (const k of Object.keys(lastHTML)) if (k.startsWith("badges-")) delete lastHTML[k];
  }
  if (!labels.length) {
    const msg = `<div class="live-off"><span class="bigicon">◎</span>${c.state === "starting" ? "Starting the cameras…" : "The cameras are off."}
      ${c.state === "off" || c.state === "failed" ? `<div class="hint" style="margin-top:6px">Turn them on in the Cameras panel, or start a step that needs them.</div>` : ""}</div>`;
    if (grid.innerHTML !== msg) grid.innerHTML = msg;
  }
  grid.style.setProperty("--cols", labels.length <= 1 ? 1 : labels.length <= 4 ? 2 : 3);
  grid.classList.toggle("has-big", !!bigTile && labels.includes(bigTile));
  for (const [l, t] of Object.entries(tiles)) t.el.classList.toggle("big", bigTile === l);
  grid.classList.toggle("recording", !!S.take || !!(S.job && S.job.running && S.job.recording));
  for (const cam of c.cameras || []) {
    const f = $(`fps-${cam.label}`), m = $(`cap-${cam.label}`);
    if (f) {
      const txt = cam.fps ? `${cam.fps.toFixed(0)} fps` : "no frames";
      if (f.textContent !== txt) f.textContent = txt;
      f.classList.toggle("bad", camHealth(cam) === "problem");
    }
    if (m) { const t = `${cam.model}`; if (m.textContent !== t) m.textContent = t; }
  }
  let foot = "";
  if (c.state === "on" && c.take && c.take.backlog > 30) foot = `<pre>The disk is falling behind (${c.take.backlog} frames waiting).</pre>`;
  else if (c.state === "on") foot = `<span>Click a picture to make it bigger.</span><span>Live pictures are small copies: the recordings are full size.</span>`;
  setHTML($("stage-foot"), foot);
}

function startPump(label) {
  if (startPump.on[label]) return;
  startPump.on[label] = true;
  let lastUrl = null;
  const loop = async () => {
    const t = tiles[label];
    if (!t || !S || S.cameras.state !== "on") { startPump.on[label] = false; if (lastUrl) URL.revokeObjectURL(lastUrl); return; }
    if (document.hidden || mode !== "capture") { setTimeout(loop, 500); return; }
    const w = bigTile === label ? 1280 : 640;
    try {
      const r = await fetch(`/api/preview/${label}.jpg?token=${encodeURIComponent(TOKEN)}&w=${w}`, { cache: "no-store" });
      if (r.ok) {
        const url = URL.createObjectURL(await r.blob());
        t.img.src = url;
        if (lastUrl) URL.revokeObjectURL(lastUrl);
        lastUrl = url;
        setTimeout(loop, 70);
        return;
      }
    } catch (e) { /* try again shortly */ }
    setTimeout(loop, 600);
  };
  loop();
}
startPump.on = {};

// ------------------------------------------------------------------ drawing the live skeleton and board
function contentRect(img, w, h) {
  const iw = img.naturalWidth || 16, ih = img.naturalHeight || 9;
  const s = Math.min(w / iw, h / ih);
  return { x: (w - iw * s) / 2, y: (h - ih * s) / 2, w: iw * s, h: ih * s };
}

function hull(pts) {
  const p = pts.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (p.length < 3) return p;
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo = [], up = [];
  for (const q of p) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); }
  for (const q of p.reverse()) { while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}

function drawTile(label) {
  const t = tiles[label];
  if (!t) return;
  const cv = t.canvas, dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const r = contentRect(t.img, w, h);
  const X = (x) => r.x + x * r.w, Y = (y) => r.y + y * r.h;
  if (showGrid) {
    g.strokeStyle = "rgba(255,255,255,.28)"; g.lineWidth = 1; g.setLineDash([5, 5]);
    for (const f of [1 / 3, 2 / 3]) { g.beginPath(); g.moveTo(X(f), Y(0)); g.lineTo(X(f), Y(1)); g.stroke(); g.beginPath(); g.moveTo(X(0), Y(f)); g.lineTo(X(1), Y(f)); g.stroke(); }
    g.setLineDash([]); g.strokeStyle = "rgba(74,168,255,.7)";
    g.beginPath(); g.moveTo(X(0.5) - 14, Y(0.5)); g.lineTo(X(0.5) + 14, Y(0.5)); g.moveTo(X(0.5), Y(0.5) - 14); g.lineTo(X(0.5), Y(0.5) + 14); g.stroke();
  }
  const o = trackerOpts();
  if (cover && cover.cams[label] && calibSelected()) {
    const cells = cover.cams[label].cells;
    for (let i = 0; i < cells.length; i++) {
      if (!cells[i]) continue;
      const cx = i % 6, cy = Math.floor(i / 6);
      g.fillStyle = `rgba(63,185,80,${Math.min(0.32, 0.06 + 0.04 * cells[i])})`;
      g.fillRect(X(cx / 6), Y(cy / 4), r.w / 6, r.h / 4);
    }
  }
  const d = LIVE[label];
  if (!d) return;
  if (o.board && d.board && d.board.found && d.board.corners.length) {
    const col = d.board.still ? "63,185,80" : "227,179,65";
    const hp = hull(d.board.corners);
    g.fillStyle = `rgba(${col},.18)`; g.strokeStyle = `rgba(${col},.95)`; g.lineWidth = 2;
    g.beginPath(); hp.forEach(([x, y], i) => (i ? g.lineTo(X(x), Y(y)) : g.moveTo(X(x), Y(y)))); g.closePath(); g.fill(); g.stroke();
    g.fillStyle = `rgb(${col})`;
    for (const [x, y] of d.board.corners) { g.beginPath(); g.arc(X(x), Y(y), 2.2, 0, 7); g.fill(); }
  }
  if (o.skeleton && d.kp) {
    const kp = d.kp;
    const ok = (i) => kp[i] && kp[i] !== 0 && kp[i][2] >= 0.3;
    g.lineCap = "round";
    for (const [a, b, s] of BODY_LINKS) {
      if (!ok(a) || !ok(b)) continue;
      const leg = LEGS.has(`${a}-${b}`);
      g.strokeStyle = SIDE_COLOR[s]; g.globalAlpha = leg ? 0.3 : 0.95; g.lineWidth = leg ? 2 : 3.2;
      g.beginPath(); g.moveTo(X(kp[a][0]), Y(kp[a][1])); g.lineTo(X(kp[b][0]), Y(kp[b][1])); g.stroke();
    }
    for (const [first, s] of [[RH0, "rh"], [LH0, "lh"]]) {
      g.strokeStyle = SIDE_COLOR[s]; g.globalAlpha = 0.85; g.lineWidth = 1.6;
      for (const [a, b] of HAND_LINKS) {
        const p = kp[first + a], q = kp[first + b];
        if (!p || !q) continue;
        g.beginPath(); g.moveTo(X(p[0]), Y(p[1])); g.lineTo(X(q[0]), Y(q[1])); g.stroke();
      }
    }
    g.globalAlpha = 1;
    for (let i = 0; i < 33; i++) {
      if (!ok(i) || (i > 24)) continue;
      g.fillStyle = "#fff"; g.beginPath(); g.arc(X(kp[i][0]), Y(kp[i][1]), 2.6, 0, 7); g.fill();
    }
  }
}

let lastDraw = 0;
function frameLoop(ts) {
  if (ts - lastDraw > 66 && S && S.session && mode === "capture" && !document.hidden) {
    lastDraw = ts;
    for (const l of Object.keys(tiles)) drawTile(l);
  }
  requestAnimationFrame(frameLoop);
}
requestAnimationFrame(frameLoop);

// what the live tracking says per camera: badges on the pictures, the arm check, the calibration helper
function armSeen(d, arm) {
  if (!d || !d.kp) return null;
  const kp = d.kp, ids = ARM_POINTS[arm];
  const body = ids.filter((i) => kp[i] && kp[i] !== 0 && kp[i][2] >= 0.5).length;
  const hand = kp[(arm === "right" ? RH0 : LH0)] ? 1 : 0;
  return { body, hand, whole: body === 3 };
}

function calibSelected() {
  return mode === "capture" && (selected === "calib-start" || selected === "calib-end");
}

function countCoverage() {
  const job = S && S.job;
  const recording = job && job.running && job.kind === "record" && job.recording && job.recording_folder;
  if (!recording) return;
  if (!cover || cover.key !== job.recording_folder) cover = { key: job.recording_folder, cams: {}, pairs: {}, last: {} };
  const still = {};
  for (const [cam, d] of Object.entries(LIVE)) {
    const c = cover.cams[cam] || (cover.cams[cam] = { still: 0, seen: 0, cells: new Array(24).fill(0) });
    if (!d.board || liveSeen[cam] === d.t) continue;
    liveSeen[cam] = d.t;
    if (!d.board.found) continue;
    c.seen++;
    if (!d.board.still || d.board.corners.length < 6) continue;
    c.still++;
    still[cam] = d.t;
    const xs = d.board.corners.map((p) => p[0]), ys = d.board.corners.map((p) => p[1]);
    const x0 = Math.max(0, Math.floor(Math.min(...xs) * 6)), x1 = Math.min(5, Math.floor(Math.max(...xs) * 6));
    const y0 = Math.max(0, Math.floor(Math.min(...ys) * 4)), y1 = Math.min(3, Math.floor(Math.max(...ys) * 4));
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) c.cells[y * 6 + x] = Math.min(c.cells[y * 6 + x] + 1, 9);
  }
  // a shared view: two cameras saw the board still within 0.4 s of each other (counted once a second per pair)
  const cams = Object.keys(LIVE).sort();
  for (let i = 0; i < cams.length; i++) for (let j = i + 1; j < cams.length; j++) {
    const a = cams[i], b = cams[j], ta = LIVE[a].board && LIVE[a].board.still ? LIVE[a].t : null, tb = LIVE[b].board && LIVE[b].board.still ? LIVE[b].t : null;
    if (!(a in still) && !(b in still)) continue;
    if (ta == null || tb == null || Math.abs(ta - tb) > 0.4) continue;
    const k = `${a}|${b}`;
    if (cover.last[k] && Math.max(ta, tb) - cover.last[k] < 1) continue;
    cover.last[k] = Math.max(ta, tb);
    cover.pairs[k] = (cover.pairs[k] || 0) + 1;
  }
}

function renderBadges() {
  const o = trackerOpts();
  for (const l of Object.keys(tiles)) {
    const d = LIVE[l];
    const b = [];
    if (o.skeleton) {
      const seen = d && d.kp ? d.kp.slice(0, 33).filter((p) => p && p[2] >= 0.5).length : 0;
      b.push(d && d.kp ? (seen >= 8 ? `<span class="badge ok">person</span>` : `<span class="badge warn">no one found</span>`) : "");
    }
    if (o.board && d && d.board) {
      b.push(d.board.found ? `<span class="badge ${d.board.still ? "ok" : "warn"}">board ${d.board.still ? "still" : "moving"} · ${d.board.ids.length}</span>`
        : d.board.markers ? `<span class="badge warn">${d.board.markers} markers</span>` : `<span class="badge">no board</span>`);
    }
    setHTML($(`badges-${l}`), b.join(""));
  }
  const iv = $("inview");
  if (iv) setHTML(iv, inViewHTML(iv.dataset.test));
  const ch = $("coach");
  if (ch) setHTML(ch, coachHTML());
}

async function liveLoop() {
  let wait = 400;
  try {
    const want = S && S.session && camsOn() && S.live && (S.live.state === "on" || S.live.state === "starting") && mode === "capture" && !document.hidden;
    if (want) {
      const r = await fetch(`/api/live?token=${encodeURIComponent(TOKEN)}`, { cache: "no-store" });
      if (r.ok) {
        const j = await r.json();
        LIVE = j.cams || {};
        if (S) S.live = j.tracker;
        countCoverage();
        renderBadges();
      }
      wait = 120;
    } else if (Object.keys(LIVE).length) {
      LIVE = {};
      renderBadges();
    }
  } catch (e) { /* try again */ }
  setTimeout(liveLoop, wait);
}

// ------------------------------------------------------------------ capture: the bar above the pictures
function renderRecBar() {
  const bar = $("rec-bar");
  const job = S.job;
  let html, rec = false;
  if (S.take) {
    rec = true;
    const task = taskById(S.take.test, S.take.task);
    html = `<span class="rec-dot"></span><span class="clock" id="bar-clock">0:00</span>
      <span class="what"><span class="tag ${S.take.test}">${esc(testName(S.take.test))}</span> <b>${esc(task ? task.name : S.take.task)}</b>
      <small>· ${S.take.id[0] === "R" ? "right" : "left"} arm · take ${esc(S.take.id.split("_t").pop())}</small></span>
      <button class="stop-btn" data-take-stop>Stop <kbd>Space</kbd></button>`;
  } else if (job && job.running && job.kind === "record") {
    rec = !!job.recording;
    html = `<span class="rec-dot"></span><span class="clock">${job.recording_elapsed != null ? mmss(job.recording_elapsed) : "…"}</span>
      <span class="what"><b>${esc(job.title)}</b> <small>· ${mmss(S.app.calibration_seconds)} in all</small></span>
      <button data-stop>Stop early</button>`;
  } else if (job && job.running && job.kind === "aim") {
    html = `<span class="rec-dot"></span><span class="what"><b>Aiming the cameras</b> <small>· nothing is recorded</small></span>
      <button class="primary" data-stop>Done aiming</button>`;
  } else if (job && job.running) {
    html = `<span class="rec-dot"></span><span class="what"><b>${esc(job.title)}</b> <small>· ${esc(job.label)}</small></span>`;
  } else {
    const st = stepById(selected);
    if (st && st.test && armOf(st.test) && camsOn()) {
      const task = pickTask(st.test);
      const n = takesOf(st.test, armOf(st.test), task.id).filter((k) => k.folder).length + 1;
      html = `<span class="rec-dot"></span><span class="what">Ready · <b>${esc(task.name)}</b> <small>· ${armOf(st.test)} arm · take ${n}</small></span>
        <button class="rec-btn" data-take-start="${task.id}" data-test="${st.test}" ${busy() ? "disabled" : ""}>Record <kbd>Space</kbd></button>`;
    } else if (camsOn()) {
      html = `<span class="rec-dot"></span><span class="what">Live · <small>nothing is recording</small></span>`;
    } else {
      html = `<span class="rec-dot"></span><span class="what"><small>The cameras are off.</small></span>
        <button class="small" data-cameras-on ${S.job && S.job.running ? "disabled" : ""}>Turn on</button>`;
    }
  }
  bar.classList.toggle("rec", rec);
  setHTML(bar, html);
}

// ------------------------------------------------------------------ capture: the right-hand panel
function renderCtx() {
  const job = S.job;
  const st = stepById(selected);
  let html;
  if (st.test) html = recorderHTML(st.test);
  else if (job && job.step === selected) html = jobHTML(job);
  else html = stepCard(st);
  const focus = document.activeElement && document.activeElement.closest("#ctx input, #ctx select, #ctx textarea");
  if (focus || pressing()) return;                     // don't redraw under someone typing or clicking
  if (redraw($("ctx"), html)) {
    delete lastHTML.inview; delete lastHTML.coach;
    const iv = $("inview");
    if (iv) setHTML(iv, inViewHTML(iv.dataset.test));
  }
}

// A button pressed while its panel is redrawn never gets its click (the button under the mouse is
// replaced between press and release). So nothing redraws while the mouse button is held down.
let pressedAt = 0;
function pressing() { return pressedAt && performance.now() - pressedAt < 3000; }
window.addEventListener("pointerdown", () => { pressedAt = performance.now(); }, true);
for (const ev of ["pointerup", "pointercancel", "blur"]) {
  window.addEventListener(ev, () => { if (pressedAt) { pressedAt = 0; setTimeout(render, 0); } }, true);
}

function instructions(step) {
  const id = step.id;
  const cal = S.app.calibration_seconds, flat = S.app.flat_at;
  if (id === "cameras") return `
    <ol><li>Plug in each camera's <b>power first</b>, then its USB cable straight into the laptop (the Kinect into the port marked "Kinect").</li>
    <li>Close Orbbec Viewer and Azure Kinect Viewer if they're open.</li>
    <li>Press <b>Start</b>. Every camera should be listed. The live pictures turn off while it checks.</li></ol>`;
  if (id === "aim") return `
    <ol><li>Press <b>Start</b>: the cameras' pictures appear in the middle. Nothing is recorded.</li>
    <li>Turn on the <b>Skeleton</b> (Live tracking, left) and sit in the participant's chair: every camera should draw your shoulders, arms and hands, with room above a raised arm${hasTable() ? " and the whole table in view" : ""}.</li>
    <li>Reach forward and out to the side as far as you can: the skeleton should stay on the arm. Click a picture to make it bigger.</li>
    <li>Press <b>Auto-set exposure for this room</b> (Cameras panel) once the lights are as they'll be.</li>
    <li>Lock the cameras and don't move them again until after the end calibration. Press <b>Done aiming</b>.</li></ol>`;
  if (id === "calib-start" || id === "calib-end") return `
    <ol><li>Have the ChArUco board ready and hold it up: the app finds it by itself and outlines it on the pictures.</li>
    <li>Press <b>Start</b>: it records for ${cal} seconds (${mmss(cal)}).</li>
    <li>Move the board <b>slowly</b> through the space where the hands will be: near and far, high and low, down to ${hasTable() ? "the table top" : "lap height"}, tilted up, down and sideways. <b>Hold it still for a second at each spot</b>: green means every camera that sees it can use that moment.</li>
    <li>At ${flat - 2} seconds the app beeps: <b>lay the board flat ${flatPlace()}</b> where a camera can see it and leave it there until the end.</li></ol>
    ${id === "calib-end" ? "<p class='hint'>The cameras must not have moved since the start calibration.</p>" : ""}`;
  if (id === "calibrate") return `<p>Works out where every camera is from the calibration recordings. About 10-20 minutes; nothing to do. Leave the laptop plugged in.</p>
    <p class="hint">The start calibration also sets ${hasTable() ? "the table" : "the surface the board lay on"} as the floor, using the second the board lay flat. The cameras turn off for this.</p>`;
  if (id === "regions") return `<p>Draw a <b>generous box</b> around the participant in each camera: head to knees, both arms at full reach (forward, sideways and overhead)${hasTable() ? ", and the table where the hands work" : ""}. Every take uses the same boxes. <b>Find the participant with MediaPipe</b> draws them for you from every take; check them, then save.</p>
    <p class="hint">This stops MediaPipe from following the PT or anyone else in the picture.</p>`;
  if (id === "process") return `<p>For every kept take: finds the body and hands in every camera with MediaPipe, combines the cameras into 3D, cleans it and works out the joint angles. Then writes one joint-angle file per take, named by task, and an index of every take with its scores.</p>
    <p>About 1-1.5 hours per 10 minutes of takes. Leave the laptop plugged in and awake. If it stops, press <b>Start</b> again and it carries on with the takes not done yet.</p>`;
  return "";
}

function floorHTML(id) {
  if (id !== "calib-start" || !S.session.recordings["calib-start"]) return "";
  return `<div class="board-card" style="margin-top:10px"><div class="row">The board lay flat from second <input id="floor" type="number" step="0.5" min="1" value="${S.session.floor_seconds}"> of the start calibration.</div>
    <div class="hint">Change it if it was laid down earlier or later; calibration uses it to find the ${hasTable() ? "table" : "floor"}.</div></div>`;
}

function stepCard(st) {
  const calib = st.id === "calib-start" || st.id === "calib-end";
  return `<h2>${esc(st.title)}</h2>${instructions(st)}
    ${calib ? `<div class="coach" id="coach">${coachHTML()}</div>` : ""}
    ${st.status !== "todo" ? previousResult(st) : ""}${floorHTML(st.id)}
    ${st.id !== "results" ? `<div class="actions"><button class="primary big" data-run="${st.id}" ${st.blocked || busy() ? "disabled" : ""}>${st.status === "todo" ? "Start" : "Run again"}</button></div>` : ""}
    ${st.blocked ? `<p class="hint">${esc(st.blocked)}</p>` : ""}`;
}

function previousResult(st) {
  return `<div class="result ${st.status}"><b>${esc(STATUS_TEXT[st.status])}</b>${st.summary ? `: ${esc(st.summary)}` : ""}
    ${st.details && st.details.length ? `<ul>${st.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}</div>`;
}

// the calibration helper: which board, and how much each camera (and pair) has seen it still
function coachHTML() {
  const o = trackerOpts();
  const L = S.live || {};
  const b = L.board;
  let board;
  if (!o.board) {
    board = `<div class="board-card"><div class="row"><span>Turn on the board finder to check the board before recording.</span>
      <button class="small" data-board-on ${camsOn() ? "" : "disabled"}>Find the board</button></div>
      ${camsOn() ? "" : `<div class="hint">The cameras are off.</div>`}</div>`;
  } else if (!b) {
    board = `<div class="board-card"><b>Looking for the board…</b><div class="hint">Hold it up where the cameras can see it, printed side toward them.</div></div>`;
  } else if (b.ours) {
    board = `<div class="board-card found"><div class="row"><b>✓ Our board</b><span class="hint">${b.squares_x}×${b.squares_y} squares · ${b.square_length_mm} mm · ${esc(b.dictionary)}</span></div></div>`;
  } else {
    const sb = S.session.board || {};
    board = `<div class="board-card found"><div class="row"><b>A different board: ${b.squares_x}×${b.squares_y} squares</b><span class="hint">${esc(b.dictionary)}</span></div>
      <div class="row" style="margin-top:6px">One square measures <input id="board-mm" type="number" min="5" max="500" step="0.5" value="${sb.square_length_mm || ""}"> mm
      <button class="small primary" data-board-size>Save</button></div>
      <div class="hint">Measure a square with a ruler: every 3D distance scales with it.${sb.square_length_mm ? "" : " Calibration waits for this."}</div>
      <div class="row" style="margin-top:4px"><button class="small ghost" data-board-reset>Not this board? Look again</button></div></div>`;
  }
  if (!o.board) return board;
  const cams = (S.cameras.cameras || []).map((c) => c.label);
  const rows = cams.map((l) => {
    const d = LIVE[l], c = cover && cover.cams[l];
    const state = !d || !d.board ? ["none", "—"] : !d.board.found ? ["none", "not seen"] : d.board.still ? ["still", "still ✓"] : ["moving", "moving"];
    const n = c ? c.still : 0;
    return `<div class="cov"><b>${l}</b><div class="bar ${n >= STILL_VIEWS ? "ok" : ""}"><div style="width:${Math.min(100, (100 * n) / STILL_VIEWS)}%"></div></div>
      <span class="state ${state[0]}">${state[1]}</span></div>`;
  }).join("");
  const pairs = [];
  for (let i = 0; i < cams.length; i++) for (let j = i + 1; j < cams.length; j++) {
    const n = (cover && cover.pairs[`${cams[i]}|${cams[j]}`]) || 0;
    pairs.push(`<span class="${n >= PAIR_VIEWS ? "ok" : ""}">${cams[i]}–${cams[j]} ${n}</span>`);
  }
  const counting = S.job && S.job.running && S.job.kind === "record";
  return `${board}<div>${rows}</div>
    ${cams.length > 1 ? `<div class="hint" style="margin-top:2px">Still views seen by two cameras at once:</div><div class="pairs">${pairs.join("")}</div>` : ""}
    <div class="hint">${counting ? `Aim for ${STILL_VIEWS} still views in every camera and ${PAIR_VIEWS} for every pair; the green squares on the pictures show where the board has been.`
      : cover ? "Counts from the last calibration recording." : "The counts start when the recording starts."}</div>`;
}

// ------------------------------------------------------------------ the task recorder
function recorderHTML(test) {
  const p = P[test], arm = armOf(test);
  const recording = S.take && S.take.test === test;
  const armBtn = (a, label) => `<button class="${arm === a ? "on" : ""}" data-arm="${a}" data-test="${test}" ${S.take ? "disabled" : ""}>${label}</button>`;
  const head = `<div class="rec-top"><span class="tag ${test}">${esc(p.name)}</span><b>${esc(p.long_name)}</b><span class="grow"></span>
    <span class="seg">${armBtn("right", "Right arm")}${armBtn("left", "Left arm")}</span></div>`;
  if (!arm) {
    return `<div class="${test === "arat" ? "arat" : ""}">${head}<p class="cue">Pick the arm being tested to start.</p>
      <ul>${p.setup.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>`;
  }
  const totals = totalsOf(test, arm).filter((t) => t.scored || t.name === p.main_total).map((t) =>
    `<span class="total ${t.name === p.main_total ? "main" : ""}" title="${t.scored} of ${t.of} items scored">${esc(t.name)} ${t.score}/${t.max}</span>`).join("");
  const task = pickTask(test);
  const tasks = tasksOf(test), idx = tasks.findIndex((t) => t.id === task.id);
  const ts = taskState(test, arm, task);
  let strip = "", section = "";
  tasks.forEach((t, i) => {
    if (t.section !== section) { section = t.section; strip += `<div class="sec">${esc(section)}</div>`; }
    const s = taskState(test, arm, t);
    const cls = s.recording ? "rec" : s.done ? "scored" : (s.recorded.length || s.scored.length) ? "taken" : "";
    strip += `<button class="task-cell ${cls} ${t.id === task.id ? "current" : ""}" data-task="${t.id}" data-test="${test}"
      title="${esc(t.name)}${s.recorded.length ? ` · ${plural(s.recorded.length, "take")}` : ""}${s.scored.length ? ` · ${s.sum}/${s.max}` : ""}">${i + 1}</button>`;
  });
  const busyJob = S.job && S.job.running;
  let controls;
  if (recording && S.take.task === task.id) {
    controls = `<button class="stop-btn" data-take-stop>Stop <span class="rec-timer"></span></button>
      <span class="hint">Take ${esc(S.take.id.split("_t").pop())}. Score it now or after stopping.</span>`;
  } else if (recording) {
    const other = taskById(test, S.take.task);
    controls = `<button class="stop-btn" data-take-stop>Stop <span class="rec-timer"></span></button>
      <span class="hint">Still recording ${esc(other ? other.name : S.take.task)}.</span>`;
  } else {
    const n = ts.all.filter((k) => k.folder).length + 1;
    const label = n === 1 ? "Start recording" : `Record take ${n}`;
    controls = camsOn()
      ? `<button class="rec-btn ${task.record ? "" : "quiet"}" data-take-start="${task.id}" data-test="${test}" ${busyJob ? "disabled" : ""}>${label}</button>
         ${task.record ? `<span class="hint"><kbd>Space</kbd></span>` : `<span class="hint">Optional: usually scored without a recording.</span>`}`
      : `<button class="primary big" data-cameras-on ${busyJob || S.cameras.state === "starting" ? "disabled" : ""}>${S.cameras.state === "starting" ? "Cameras starting…" : "Turn on the cameras"}</button>
         <span class="hint">${task.record ? "Then record each task." : "Or just score it below: no recording needed."}</span>`;
  }
  const chips = ts.all.map((k) => takeChip(test, arm, task, k)).join("");
  const target = scoreTarget(test, arm, task);
  const scoreTitle = target && target.folder ? `Scores for take ${target.n}${target.status === "recording" ? " (recording)" : ""}` : "Scores without a recording";
  const scoreNote = target && target.status === "discarded" ? `<span class="hint">This take is discarded: its scores don't count.</span>`
    : !target ? `<span class="hint">${task.record ? "No take yet: record one to attach the scores, or score here without one." : ""}</span>` : "";
  const next = tasks[idx + 1], prev = tasks[idx - 1];
  return `<div class="${test === "arat" ? "arat" : ""}">${head}<div class="totals">${totals}</div>
    <div class="strip" aria-label="Tasks">${strip}</div>
    <div class="task-card">
      <div class="eyebrow">${esc(task.section)} · task ${idx + 1} of ${tasks.length}</div>
      <div class="task-name">${esc(task.name)}</div>
      <p class="how">${esc(task.how)}</p>
      <div class="rec-controls">${controls}</div>
      ${task.record ? `<div class="inview" id="inview" data-test="${test}"></div>` : ""}
      ${chips ? `<div class="takes">${chips}</div>` : ""}
    </div>
    <div class="score-head"><h3>${scoreTitle}</h3>${scoreNote}</div>
    ${scoreGrid(test, task, target)}
    ${commentHTML(test, task, target)}
    <div class="nav-row">
      ${prev ? `<button data-goto-task="${prev.id}" data-test="${test}">← ${esc(prev.name)}</button>` : "<span></span>"}
      ${next ? `<button class="primary" data-goto-task="${next.id}" data-test="${test}">Next: ${esc(next.name)} →</button>` : ""}
    </div>
    <div class="keys-line"><span><kbd>Space</kbd> record / stop</span><span><kbd>←</kbd> <kbd>→</kbd> task</span><span><kbd>0</kbd>–<kbd>3</kbd> score</span><span><kbd>S</kbd> skeleton</span></div>
    <p class="hint">Each take keeps its own scores. The totals use each item's best kept take.</p>
    ${p.setup.length ? `<details><summary>Set-up for the ${esc(p.name)}</summary><ul>${p.setup.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></details>` : ""}
  </div>`;
}

function inViewHTML(test) {
  if (!test || !S.session) return "";
  const arm = armOf(test);
  if (!arm || !camsOn()) return "";
  if (!trackerOpts().skeleton) return `<span>Is the ${arm} arm in every picture?</span><button class="small ghost" data-skeleton-on>Show the skeleton</button>`;
  const cams = (S.cameras.cameras || []).map((c) => c.label);
  const chips = cams.map((l) => {
    const a = armSeen(LIVE[l], arm);
    if (!a) return `<span class="badge">${l} …</span>`;
    const cls = a.whole && (a.hand || trackerOpts().model === "pose") ? "ok" : a.body ? "warn" : "bad";
    const txt = a.whole ? (a.hand ? "arm + hand" : "arm") : a.body ? "part of the arm" : "arm not seen";
    return `<span class="badge ${cls}">${l} ${txt}</span>`;
  }).join("");
  return `<span>${arm[0].toUpperCase() + arm.slice(1)} arm:</span>${chips}`;
}

function takeChip(test, arm, task, k) {
  const target = scoreTarget(test, arm, task);
  const sel = target && target.id === k.id ? "sel" : "";
  const scored = task.items.filter((i) => k.scores[i.id] != null).length;
  if (!k.folder) {
    return `<span class="take ${sel}"><button data-pick-take="${esc(k.id)}" data-test="${test}" data-task="${task.id}">
      <span class="st none"></span>No recording · ${scored}/${task.items.length}</button>
      <button class="x" title="Remove these scores" data-discard="${esc(k.id)}" data-test="${test}" data-confirm="Remove the scores given without a recording?">✕</button></span>`;
  }
  if (k.status === "recording") {
    return `<span class="take recording sel"><button><span class="st problem"></span>Take ${k.n} · recording</button></span>`;
  }
  const dur = k.duration_s != null ? mmss(k.duration_s) : "";
  const warn = k.check && k.check !== "ok" ? ` title="${esc(k.cameras.map((c) => `${c.label}: ${c.fps} fps, ${c.dropped} dropped`).join("; ") + (k.note ? `. ${k.note}` : ""))}"` : "";
  return `<span class="take ${sel} ${k.status === "discarded" ? "discarded" : ""}"${warn}>
    <button data-pick-take="${esc(k.id)}" data-test="${test}" data-task="${task.id}"><span class="st ${k.check || "none"}"></span>Take ${k.n} · ${dur} · ${scored}/${task.items.length}</button>
    ${k.status === "discarded"
      ? `<button class="x" data-keep="${esc(k.id)}" data-test="${test}" title="Use this take again">Keep</button>`
      : `<button class="x" data-discard="${esc(k.id)}" data-test="${test}" title="Leave this take out of processing and the totals (its files are kept)">Discard</button>`}</span>`;
}

// the examiner's comment on the scores: saved as they type (a moment after they stop) and when they leave the box
function commentHTML(test, task, target) {
  const takeId = target ? target.id : "";
  const where = target && target.folder ? `take ${target.n}` : "the scores without a recording";
  const text = target ? (target.comment || "") : "";
  const disabled = target && target.status === "discarded" ? "disabled" : "";
  return `<div class="comment-box">
    <label for="score-comment">Comments on the scores <span class="hint">Why points were given or taken off. Saved with ${esc(where)}. No names or MRNs.</span></label>
    <textarea id="score-comment" rows="3" maxlength="2000" ${disabled} data-test="${test}" data-take="${esc(takeId)}" data-task="${task.id}"
      placeholder="e.g. Abduction 1: elbow bent about 40° on the way up, trunk leaned left.">${esc(text)}</textarea>
    <span class="hint" id="comment-state"></span></div>`;
}

const commentTimers = {};
function saveComment(box) {
  const { test, take, task } = box.dataset, text = box.value;
  const key = `${test}|${take}|${task}`;
  clearTimeout(commentTimers[key]); delete commentTimers[key];
  const state = $("comment-state");
  if (state) state.textContent = "Saving…";
  return api("comment", { test, take, task, text }, true)
    .then(() => { const st = $("comment-state"); if (st) st.textContent = "Saved"; })
    .catch((e) => { const st = $("comment-state"); if (st) st.textContent = `Not saved: ${e.message || "try again"}`; });
}
document.addEventListener("input", (e) => {
  const box = e.target;
  if (box.id !== "score-comment") return;
  const { test, take, task } = box.dataset;
  const k = take ? takesOf(test).find((x) => x.id === take) : null;
  if (k) k.comment = box.value;                       // so a redraw before the save shows what was typed
  const state = $("comment-state");
  if (state) state.textContent = "";
  const key = `${test}|${take}|${task}`;
  clearTimeout(commentTimers[key]);
  commentTimers[key] = setTimeout(() => saveComment(box), 800);
});
document.addEventListener("change", (e) => { if (e.target.id === "score-comment") saveComment(e.target); });

function keyItem(task, target) {
  // the item the number keys score: the first one without a score on this take
  const scores = target ? target.scores : {};
  return (task.items.find((i) => scores[i.id] == null) || task.items[task.items.length - 1]).id;
}

function scoreGrid(test, task, target) {
  const scores = target ? target.scores : {};
  const disabled = target && target.status === "discarded" ? "disabled" : "";
  const takeId = target ? target.id : "";
  const same = task.items.length > 1 && task.items.every((i) => JSON.stringify(i.options) === JSON.stringify(task.items[0].options));
  const short = (o) => o.text.length <= 18;
  const keyed = keyItem(task, target);
  let html = "";
  if (same && task.items[0].options.every(short)) {
    html += `<div class="scale-head"><div class="opts compact">${task.items[0].options.map((o) => `<span>${esc(o.text)}</span>`).join("")}</div></div>`;
  }
  for (const it of task.items) {
    const compact = same && it.options.every(short);
    const opts = it.options.map((o) => `<button class="opt ${scores[it.id] === o.value ? "on" : ""}" ${disabled}
        data-score="${it.id}" data-value="${o.value}" data-test="${test}" data-take="${esc(takeId)}" data-task="${task.id}"
        title="${esc(o.text)}"><b>${o.value}</b>${compact ? "" : `<span>${esc(o.text)}</span>`}</button>`).join("");
    html += `<div class="score-row"><div class="iname">${esc(it.name)}${it.id === keyed && !disabled ? ` <kbd>${it.options.map((o) => o.value).join("/")}</kbd>` : ""}</div>
      <div class="opts ${compact ? "compact" : ""}">${opts}</div></div>`;
  }
  return `<div class="score-grid">${html}</div>`;
}

// ------------------------------------------------------------------ a step while it runs (both sides)
function jobHTML(job) {
  let body = "";
  const kind = job.kind;
  if (job.running && kind === "aim") {
    body = `${instructions(stepById("aim")).replace(/<li>Press <b>Start<\/b>[^]*?<\/li>/, "")}
      <div class="actions"><button class="primary big" data-stop>Done aiming</button></div>`;
  } else if (job.running && kind === "record") {
    body = calibrationHTML(job);
  } else if (job.running && kind === "process") {
    body = processHTML(job);
  } else if (job.running) {
    body = `<p class="cue">${esc(job.label)}…</p><div class="hint">Running for ${mmss(job.elapsed)}.</div>
      <div class="actions"><button data-stop>Stop</button></div>`;
  } else {
    const next = nextStep(job.step);
    const st = stepById(job.step);
    const lines = job.step === "process" && st ? [{ summary: st.summary, details: st.details }] : job.results;
    body = `<div class="result ${job.status}"><b>${esc(STATUS_TEXT[job.status] || job.status)}</b>
      ${lines.map((r) => `<div>${esc(r.summary)}</div>${r.details.length ? `<ul>${r.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}`).join("")}</div>
      ${job.status === "problem" ? `<p>Fix what it says, then <button data-run="${job.step}">Run again</button></p>` : ""}
      ${floorHTML(job.step)}
      ${next ? `<div class="actions"><button class="primary big" data-select-step="${next.id}">Next: ${esc(next.title)}</button></div>` : ""}`;
  }
  const out = `<details class="out-toggle" ${showOutput ? "open" : ""}><summary>Show the program's output</summary>
    <pre class="output">${esc(job.lines.join("\n"))}</pre></details>`;
  const calib = (job.step === "calib-start" || job.step === "calib-end") && job.running;
  return `<h2>${esc(job.title)}</h2>${body}${calib ? `<div class="coach" id="coach">${coachHTML()}</div>` : ""}${out}`;
}

function calibrationHTML(job) {
  const cal = S.app.calibration_seconds, flat = S.app.flat_at;
  if (job.recording_elapsed == null) return `<p class="cue">Turning the cameras on… recording begins in a few seconds.</p><button data-stop>Stop</button>`;
  const t = job.recording_elapsed;
  const flatNow = t >= flat - 2;
  if (flatNow && !beeped.has(job.step + job.recording_folder)) { beeped.add(job.step + job.recording_folder); beep(); }
  return `<div class="timer">${mmss(t)} <span class="hint">of ${mmss(cal)}</span></div>
    <div class="bar"><div style="width:${Math.min(100, (100 * t) / cal)}%"></div></div>
    ${flatNow ? `<div class="cue flat">Lay the board FLAT ${flatPlace()} now and leave it there.</div>`
      : `<div class="cue">Move the board slowly, holding it still at each spot: near and far, high and low, tilted, printed side to the cameras.</div>`}
    <div class="actions"><button data-stop>Stop early</button></div>`;
}

function processHTML(job) {
  const cams = Object.entries(job.progress || {});
  const left = cams.length ? Math.max(...cams.map(([, v]) => v.min_left)) : null;
  return `<p class="cue">${esc(job.label)}</p>
    ${job.stage ? `<div class="hint">${esc(job.stage)}</div>` : ""}
    ${cams.map(([cam, v]) => `<div class="progress-row"><span>${esc(cam)}</span>
      <div class="bar"><div style="width:${(100 * v.done) / v.total}%"></div></div>
      <span class="num">${v.done}/${v.total}</span></div>`).join("")}
    ${left != null ? `<p>About <b>${left} min</b> left for this take. Running ${mmss(job.elapsed)} so far.</p>` : `<p class="hint">Running ${mmss(job.elapsed)}.</p>`}
    <div class="actions"><button data-stop data-confirm="Stop processing? Run this step again later and it carries on with the takes not done yet.">Stop</button></div>`;
}

function nextStep(after) {
  const i = S.steps.findIndex((x) => x.id === after);
  return S.steps.slice(i + 1).find((x) => x.status === "todo" && !x.blocked && x.id !== "results") || null;
}

// ------------------------------------------------------------------ process & playback
function renderProcess() {
  const job = S.job;
  const afters = afterSteps();
  if (job && job.running && afters.find((x) => x.id === job.step)) procSel = { kind: "step", id: job.step };
  if (procSel && procSel.kind === "take" && !S.viewers.includes(`${procSel.test}|${procSel.take}`) && !takeById(procSel.test, procSel.take)) procSel = null;
  if (!procSel) {
    const todo = afters.find((x) => x.status === "todo" && !x.blocked);
    if (todo) procSel = { kind: "step", id: todo.id };
    else if (S.viewers.length) { const [t, k] = S.viewers[0].split("|"); procSel = { kind: "take", test: t, take: k }; }
    else procSel = { kind: "step", id: afters[0].id };
  }
  let html = "";
  afters.forEach((st, i) => { html += stepRow(st, i + 1, "after"); });
  setHTML($("after"), html);
  renderTakeList();
  renderFiles();
  renderProcMain();
}

function takeById(test, id) { return takesOf(test).find((k) => k.id === id); }

function renderTakeList() {
  let html = "", n = 0, done = 0;
  for (const test of S.session.tests) {
    for (const arm of ["right", "left"]) {
      const ks = takesOf(test, arm).filter((k) => k.folder && k.status === "kept");
      if (!ks.length) continue;
      html += `<div class="take-group"><span class="tag ${test}">${esc(testName(test))}</span>${arm} arm</div>`;
      for (const k of ks) {
        n++;
        const has = S.viewers.includes(`${test}|${k.id}`);
        if (has) done++;
        const on = procSel && procSel.kind === "take" && procSel.test === test && procSel.take === k.id;
        html += `<button class="take-item ${on ? "on" : ""}" data-view-test="${test}" data-view-take="${esc(k.id)}">
          <span class="t">${esc(takeLabel(test, k))}</span><span class="s ${has ? "ok" : ""}">${k.duration_s != null ? mmss(k.duration_s) : ""} ${has ? "· ▶" : "· not processed"}</span></button>`;
      }
    }
  }
  setHTML($("take-list"), html || `<p class="hint" style="padding:0 8px">No takes recorded yet.</p>`);
  setHTML($("takes-count"), n ? `${done}/${n} processed` : "");
}

function renderFiles() {
  const tests = S.session.tests.filter((t) => takesOf(t).length);
  const per = tests.map((t) => `<div class="hint" style="width:100%"><span class="tag ${t}">${esc(testName(t))}</span></div>
    <button class="small" data-open="export" data-test="${t}">Joint-angle files</button>
    <button class="small" data-open="index" data-test="${t}">Takes and scores (CSV)</button>
    <button class="small" data-open="tracking" data-test="${t}">Tracking check</button>
    <button class="small" data-open="folder" data-test="${t}">Test folder</button>`).join("");
  setHTML($("files"), `${per}<div class="hint" style="width:100%;margin-top:4px">This laptop</div>
    <button class="small ghost" data-open="recordings">Recordings folder</button><button class="small ghost" data-open="log">Session log</button>
    <div class="hint" style="width:100%">Code ${esc(S.session.code_version)} · data in ${esc(S.app.work_dir)}</div>`);
}

function renderProcMain() {
  const job = S.job;
  let head = "", body = "", flush = false;
  if (procSel.kind === "take") {
    const k = takeById(procSel.test, procSel.take);
    const has = S.viewers.includes(`${procSel.test}|${procSel.take}`);
    const base = `/take/${encodeURIComponent(TOKEN)}/${encodeURIComponent(procSel.test)}/${encodeURIComponent(procSel.take)}`;
    const items = k ? (taskById(procSel.test, k.task) || { items: [] }).items : [];
    const scores = k ? Object.entries(k.scores).map(([i, v]) => `${(items.find((x) => x.id === i) || { name: i }).name} ${v}`).join(", ") : "";
    head = `<span class="grow"><span class="tag ${procSel.test}">${esc(testName(procSel.test))}</span> <b>${esc(k ? takeLabel(procSel.test, k) : procSel.take)}</b>
      <small>· ${k ? `${k.arm} arm · ${k.duration_s != null ? mmss(k.duration_s) : ""}${scores ? ` · scores: ${esc(scores)}` : ""}` : ""}</small>
      ${k && k.comment ? `<div class="take-comment" title="The examiner's comment on the scores">${esc(k.comment)}</div>` : ""}</span>
      ${has ? `<button class="small" data-summary>Summary</button><a class="btn-link" href="${base}/viewer.html" target="_blank" rel="noopener">Open in a new tab</a>` : ""}
      <button class="small ghost" data-open="take" data-test="${procSel.test}" data-take="${esc(procSel.take)}">Folder</button>`;
    if (has) {
      flush = true;
      body = `<iframe id="viewer-frame" src="${base}/viewer.html" title="Viewer for this take"></iframe>`;
    } else {
      body = `<div class="card"><h2>Not processed yet</h2><p>Process the takes (left) to see this one's videos with the tracking, the 3D skeleton and its joint angles here.</p></div>`;
    }
  } else {
    const st = stepById(procSel.id);
    const running = job && job.step === st.id;
    head = `<span class="grow"><b>${esc(st.title)}</b> <small>${running && job.running ? "· running" : st.status !== "todo" ? `· ${esc(STATUS_TEXT[st.status])}` : ""}</small></span>`;
    if (running && (job.running || st.id !== "regions")) {
      body = `<div class="card">${jobHTML(job).replace(/^<h2>.*?<\/h2>/, "")}</div>`;
    } else if (st.id === "regions") {
      head += `<button class="small ghost" data-run="regions" ${busy() || st.blocked ? "disabled" : ""} title="The older way: a window per camera">Use the separate window</button>
        <button class="primary" data-save-boxes ${st.blocked ? "disabled" : ""}>Save boxes</button>`;
      body = boxesHTML(st);
    } else {
      body = `<div class="card">${instructions(st)}${st.status !== "todo" ? previousResult(st) : ""}
        <div class="actions"><button class="primary big" data-run="${st.id}" ${st.blocked || busy() ? "disabled" : ""}>${st.status === "todo" ? "Start" : "Run again"}</button></div>
        ${st.blocked ? `<p class="hint">${esc(st.blocked)}</p>` : ""}</div>`;
    }
  }
  setHTML($("proc-head"), head);
  $("proc-body").classList.toggle("flush", flush);
  const focus = document.activeElement && document.activeElement.closest("#proc-body input, #proc-body select");
  if (!focus && !pressing()) redraw($("proc-body"), body);
  if (procSel.kind === "step" && procSel.id === "regions") loadBoxes();
}

// the boxes around the participant: drawn on frames from any take, anywhere in it, or suggested by MediaPipe
let BOX = null;          // {key, take, cams, takes, saved, regions, suggested, view: {test, take, at}, dots}
let autoSeen;            // the finished MediaPipe job whose boxes were already put in the editor

function boxesHTML(st) {
  if (st.blocked) return `<div class="card"><p>${esc(st.blocked)}</p></div>`;
  if (!BOX || !BOX.cams) return `<div class="card"><p class="hint">Loading a picture from each camera…</p></div>`;
  const job = S.job, sug = BOX.suggested;
  const auto = job && job.name === "auto_regions" && !job.running ? job : null;
  const used = sug ? Object.values(sug.frames || {}).reduce((a, f) => a + f[0], 0) : 0;
  const opts = BOX.takes.map((k) => `<option value="${esc(k.test)}|${esc(k.id)}">${esc(k.label)} (${mmss(k.duration_s || 0)})</option>`).join("");
  return `<div class="card" style="max-width:none;margin-bottom:12px">${instructions(st)}
      <div class="box-tools">
        <button class="small ${sug ? "" : "primary"}" data-auto-boxes ${busy() ? "disabled" : ""}
          title="Looks at frames from every take and puts each box around the farthest points MediaPipe found the participant">Find the participant with MediaPipe</button>
        ${sug ? `<button class="small" data-use-suggested title="Put MediaPipe's boxes (dashed) back in every camera">Use MediaPipe's boxes</button>` : ""}
        <label class="plain-check"><input type="checkbox" id="box-dots"> Where the hands went</label>
      </div>
      ${auto ? `<div class="result ${auto.status}"><b>${esc(auto.results.map((r) => r.summary).join(" "))}</b>${auto.results.map((r) =>
        r.details.length ? `<ul>${r.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : "").join("")}</div>` : ""}
      <p class="hint">${sug ? `Dashed: MediaPipe's box, from ${used} frames across ${sug.takes} take${sug.takes === 1 ? "" : "s"}. ` : ""}Slide through a take to see the participant's farthest reach. Drag in a picture to draw its box; drag again to redo it. Then <b>Save boxes</b>.</p>
      <div class="box-scrub">
        <select id="box-take" title="The take the pictures come from">${opts}</select>
        <input type="range" id="box-at" min="0" max="100" step="1" value="50" title="Slide through the take (arrow keys: one frame)">
        <span id="box-time" class="mono"></span>
      </div></div>
    <div id="boxes">${BOX.cams.map((c) => `<div class="box-cam" data-cam="${c.label}">
      <div class="head"><b>${c.label}</b><span class="grow hint" id="boxinfo-${c.label}"></span>
        <button class="small ghost" data-whole="${c.label}">Whole picture</button></div>
      <div class="box-pic" data-boxpic="${c.label}"><img alt="A frame from ${c.label}" data-cam="${c.label}"><canvas></canvas></div></div>`).join("")}</div>`;
}

async function loadBoxes(force, opts) {
  const step = S.steps && stepById("regions");
  if (!step || step.blocked) return;
  const key = JSON.stringify(S.session.assessments ? Object.values(S.session.assessments).map((a) => a.takes.length) : []);
  if (BOX && BOX.key === key && !force) { syncBoxControls(); showBoxFrames(); drawBoxes(); return; }
  if (loadBoxes.busy) return;
  loadBoxes.busy = true;
  try {
    const r = await fetch(`/api/regions?token=${encodeURIComponent(TOKEN)}`, { cache: "no-store" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error);
    const old = BOX;
    BOX = { key, take: j.take, cams: j.cams, takes: j.takes || [], suggested: j.suggested || null,
            saved: {}, regions: {}, dots: old ? old.dots : true };
    for (const c of j.cams) {
      BOX.saved[c.label] = j.regions[c.label] || null;
      BOX.regions[c.label] = opts && opts.keepEdits && old && c.label in old.regions ? old.regions[c.label] : BOX.saved[c.label];
    }
    if (opts && opts.useSuggested) useSuggested();
    const still = old && old.view && BOX.takes.find((k) => k.test === old.view.test && k.id === old.view.take);
    BOX.view = still ? old.view : { test: j.take.test, take: j.take.id, at: 0.5 };
    lastHTML["proc-body"] = null;
    renderProcMain();
  } catch (e) {
    toast(e.message || "Couldn't load the pictures for the boxes.");
  } finally { loadBoxes.busy = false; }
}

function useSuggested() {
  const sug = BOX && BOX.suggested;
  if (!sug) return 0;
  let n = 0;
  for (const [cam, box] of Object.entries(sug.regions || {})) if (cam in BOX.regions && box) { BOX.regions[cam] = box.slice(); n++; }
  return n;
}

// when the MediaPipe job finishes, its boxes go into the editor (not saved until Save boxes)
function watchAutoBoxes() {
  const j = S.job;
  const done = j && j.name === "auto_regions" && !j.running ? j.started : null;
  if (autoSeen === undefined) { autoSeen = done; return; }     // the page just opened: don't redo an old one
  if (done == null || done === autoSeen) return;
  autoSeen = done;
  if (j.status === "problem") return;
  loadBoxes(true, { useSuggested: true }).then(() => toast("MediaPipe's boxes are in: slide through a take to check them, then Save boxes."));
}

function frameURL(label) {
  const v = BOX.view;
  return `/api/regionframe/${label}.jpg?token=${encodeURIComponent(TOKEN)}&test=${encodeURIComponent(v.test)}` +
    `&take=${encodeURIComponent(v.take)}&at=${v.at.toFixed(4)}`;
}

// one request per picture at a time: while one loads, the newest wanted frame waits its turn
function showBoxFrames() {
  if (!BOX || !BOX.view) return;
  document.querySelectorAll("#boxes img[data-cam]").forEach((img) => {
    const want = frameURL(img.dataset.cam);
    img.dataset.want = want;
    if (!img.dataset.busy && img.getAttribute("src") !== want) { img.dataset.busy = "1"; img.src = want; }
  });
}

function frameArrived(img) {
  if (!img || img.tagName !== "IMG" || !img.dataset.cam || !img.closest("#boxes")) return;
  delete img.dataset.busy;
  if (img.dataset.want && img.getAttribute("src") !== img.dataset.want) { img.dataset.busy = "1"; img.src = img.dataset.want; return; }
  drawBoxes();
}
document.addEventListener("load", (e) => frameArrived(e.target), true);
document.addEventListener("error", (e) => frameArrived(e.target), true);

function viewTake() { return BOX && BOX.view && BOX.takes.find((k) => k.test === BOX.view.test && k.id === BOX.view.take); }

function syncBoxControls() {
  if (!BOX || !BOX.view) return;
  const k = viewTake(), dur = (k && k.duration_s) || 0;
  const sel = $("box-take"), rng = $("box-at"), dots = $("box-dots"), t = $("box-time");
  const n = Math.max(1, Math.round(dur * 30) - 1);          // one step a frame (30 per second)
  if (sel && document.activeElement !== sel) sel.value = `${BOX.view.test}|${BOX.view.take}`;
  if (rng) { if (Number(rng.max) !== n) rng.max = n; if (document.activeElement !== rng) rng.value = Math.round(BOX.view.at * n); }
  if (dots) dots.checked = !!BOX.dots;
  if (t) t.textContent = `${mmss(BOX.view.at * dur)} of ${mmss(dur)}`;
}

document.addEventListener("input", (e) => {
  if (e.target.id !== "box-at" || !BOX || !BOX.view) return;
  BOX.view.at = Number(e.target.value) / Math.max(1, Number(e.target.max));
  syncBoxControls(); showBoxFrames();
});
document.addEventListener("change", (e) => {
  if (!BOX) return;
  if (e.target.id === "box-take") {
    const [test, take] = e.target.value.split("|");
    BOX.view = { test, take, at: 0.5 }; syncBoxControls(); showBoxFrames();
  } else if (e.target.id === "box-dots") {
    BOX.dots = e.target.checked; drawBoxes();
  }
});

function sameBox(a, b) { return (!a && !b) || (a && b && a.every((v, i) => Math.round(v) === Math.round(b[i]))); }

function drawBoxes() {
  if (!BOX) return;
  const sug = BOX.suggested;
  for (const c of BOX.cams) {
    const pic = document.querySelector(`[data-boxpic="${c.label}"]`);
    if (!pic) continue;
    const img = pic.querySelector("img"), cv = pic.querySelector("canvas");
    const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    const W = img.naturalWidth || c.width || 1, H = img.naturalHeight || c.height || 1;
    const r = contentRect(img, w, h);
    const X = (x) => r.x + (x / W) * r.w, Y = (y) => r.y + (y / H) * r.h;
    const box = BOX.drag && BOX.drag.cam === c.label ? BOX.drag.box : BOX.regions[c.label];
    const info = $(`boxinfo-${c.label}`);
    if (info) info.textContent = (box ? `box ${box[2] - box[0]}×${box[3] - box[1]} px` : "whole picture (no box)")
      + (sameBox(box, BOX.saved[c.label]) ? "" : " · not saved yet");
    if (BOX.dots && sug && sug.points && sug.points[c.label]) {
      g.fillStyle = "rgba(255, 196, 0, .75)";
      for (const [x, y] of sug.points[c.label]) { g.beginPath(); g.arc(X(x), Y(y), 2.2, 0, 2 * Math.PI); g.fill(); }
    }
    const s = sug && sug.regions && sug.regions[c.label];
    if (s && !sameBox(s, box)) {
      g.save(); g.setLineDash([6, 5]); g.strokeStyle = "rgba(255, 196, 0, .9)"; g.lineWidth = 1.5;
      g.strokeRect(X(s[0]), Y(s[1]), X(s[2]) - X(s[0]), Y(s[3]) - Y(s[1])); g.restore();
    }
    if (!box) continue;
    const x0 = X(box[0]), y0 = Y(box[1]), x1 = X(box[2]), y1 = Y(box[3]);
    g.fillStyle = "rgba(0,0,0,.55)";
    g.fillRect(r.x, r.y, r.w, y0 - r.y); g.fillRect(r.x, y1, r.w, r.y + r.h - y1);
    g.fillRect(r.x, y0, x0 - r.x, y1 - y0); g.fillRect(x1, y0, r.x + r.w - x1, y1 - y0);
    g.strokeStyle = "#4aa8ff"; g.lineWidth = 2; g.strokeRect(x0, y0, x1 - x0, y1 - y0);
  }
}

function boxPoint(e, pic, label) {
  const img = pic.querySelector("img");
  const rect = pic.getBoundingClientRect();
  const r = contentRect(img, rect.width, rect.height);
  const cam = BOX.cams.find((c) => c.label === label);
  const W = img.naturalWidth || cam.width, H = img.naturalHeight || cam.height;
  const x = Math.min(Math.max((e.clientX - rect.left - r.x) / r.w, 0), 1) * W;
  const y = Math.min(Math.max((e.clientY - rect.top - r.y) / r.h, 0), 1) * H;
  return [Math.round(x), Math.round(y)];
}

document.addEventListener("mousedown", (e) => {
  const pic = e.target.closest("[data-boxpic]");
  if (!pic || !BOX) return;
  e.preventDefault();
  const label = pic.dataset.boxpic;
  const p = boxPoint(e, pic, label);
  BOX.drag = { cam: label, start: p, box: [p[0], p[1], p[0], p[1]], pic };
});
document.addEventListener("mousemove", (e) => {
  if (!BOX || !BOX.drag) return;
  const d = BOX.drag, p = boxPoint(e, d.pic, d.cam);
  d.box = [Math.min(d.start[0], p[0]), Math.min(d.start[1], p[1]), Math.max(d.start[0], p[0]), Math.max(d.start[1], p[1])];
  drawBoxes();
});
document.addEventListener("mouseup", () => {
  if (!BOX || !BOX.drag) return;
  const d = BOX.drag;
  BOX.drag = null;
  if (d.box[2] - d.box[0] > 20 && d.box[3] - d.box[1] > 20) BOX.regions[d.cam] = d.box;   // a click alone keeps the box
  drawBoxes();
});
window.addEventListener("resize", () => drawBoxes());

// ------------------------------------------------------------------ the recording timers, between polls
function tick() {
  if (S && S.take && recClock) {
    const el = (Date.now() - recClock.start) / 1000;
    const c = $("bar-clock");
    if (c && c.textContent !== mmss(el)) c.textContent = mmss(el);
    document.querySelectorAll(".rec-timer").forEach((x) => { x.textContent = mmss(el); });
    document.title = `● REC ${mmss(el)} · ${APP_NAME}`;
  } else if (S && S.job && S.job.running && S.job.recording) {
    document.title = `● REC · ${APP_NAME}`;
  } else {
    document.title = S && S.session ? `${S.session.study_id} · ${APP_NAME}` : APP_NAME;
  }
}
setInterval(tick, 250);

// ------------------------------------------------------------------ dialogs
function showModal(html) { const m = $("modal"); m.innerHTML = `<div class="card modal">${html}</div>`; m.hidden = false; }
function closeModal() { $("modal").hidden = true; $("modal").innerHTML = ""; }

function detailsHTML() {
  const pt = S.session.patient || {};
  const sel = (v, opts) => opts.map(([val, lab]) => `<option value="${val}" ${v === val ? "selected" : ""}>${lab}</option>`).join("");
  return `<h2>Participant details</h2>
    <div class="form-grid">
      <div class="form-row wide"><label for="d-name">Name <span class="note">(optional)</span></label><input id="d-name" maxlength="80" value="${esc(S.name)}">
        <div class="note">Kept only in participant_key.csv on this laptop.</div></div>
      <div class="form-row"><label for="d-age">Age</label><input id="d-age" type="number" min="1" max="119" value="${pt.age ?? ""}" style="width:100px"></div>
      <div class="form-row"><label for="d-sex">Sex</label><select id="d-sex">${sel(pt.sex || "", [["", "—"], ["female", "Female"], ["male", "Male"], ["other", "Other"]])}</select></div>
      <div class="form-row"><label for="d-cond">Condition</label><input id="d-cond" list="conditions2" maxlength="80" value="${esc(pt.condition || "")}">
        <datalist id="conditions2">${CONDITIONS.map((c) => `<option value="${esc(c)}">`).join("")}</datalist></div>
      <div class="form-row"><label for="d-side">Affected side</label><select id="d-side">${sel(pt.affected_side || "", [["", "—"], ["right", "Right"], ["left", "Left"], ["both", "Both"], ["neither", "Neither"]])}</select></div>
    </div>
    <div class="actions"><button class="primary" data-save-details>Save</button><button data-close-modal>Cancel</button></div>
    <p class="hint">Study ID ${esc(S.session.study_id)}, visit ${S.session.visit}. Age, sex, condition and side go into the test folders and the export; the name doesn't.</p>`;
}

function keysHTML() {
  return `<h2>Keyboard shortcuts</h2><div id="keys-help"><table>
    <tr><td><kbd>Space</kbd></td><td>Start or stop a take of the task shown (Capture, recording a test)</td></tr>
    <tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>Previous / next task</td></tr>
    <tr><td><kbd>0</kbd>–<kbd>3</kbd></td><td>Score the item marked with the keys (the first one not scored yet)</td></tr>
    <tr><td><kbd>S</kbd></td><td>Skeleton on the live pictures on or off</td></tr>
    <tr><td><kbd>B</kbd></td><td>Board finder on or off</td></tr>
    <tr><td><kbd>1</kbd>… with <kbd>Alt</kbd></td><td>Make camera 1, 2… big (again: back to all)</td></tr>
    <tr><td><kbd>?</kbd></td><td>This list</td></tr></table></div>
    <div class="actions"><button data-close-modal>Close</button></div>`;
}

// ------------------------------------------------------------------ clicks and keys
function startTake(test, task) {
  curTake[`${test}|${armOf(test)}|${task}`] = undefined;
  audio = audio || new (window.AudioContext || window.webkitAudioContext)();
  beep(660);
  return api("take_start", { test, task });
}

function stopTake() {
  const t = S.take;
  return api("take_stop").then(() => { if (t) { beep(440); curTake[`${t.test}|${armOf(t.test)}|${t.task}`] = t.id; render(); } });
}

function score(test, take, item, value, task) {
  const target = take ? takesOf(test).find((k) => k.id === take) : null;
  const cur = target ? target.scores[item] : best(test, armOf(test))[item];
  // pressing the chosen score again clears it
  const clear = !!target && cur === value;
  if (target) { if (clear) delete target.scores[item]; else target.scores[item] = value; }   // shown before the save comes back
  return api("score", { test, take, item, value: clear ? null : value })
    .then(() => { if (!take) { const k = takesOf(test, armOf(test), task).find((x) => !x.folder); if (k) curTake[`${test}|${armOf(test)}|${task}`] = k.id; render(); } });
}

function gotoTask(test, task) {
  curTask[test] = task; render();
  $("ctx").scrollTo({ top: 0 });
}

// Score buttons act the moment they are pressed (not on release): quick, and nothing can swallow it.
function pressScore(b) {
  const d = b.dataset;
  const take = d.take ? takesOf(d.test).find((k) => k.id === d.take) : null;
  const on = b.classList.contains("on");
  b.closest(".opts").querySelectorAll("button.opt").forEach((x) => x.classList.toggle("on", x === b && !(on && take)));
  score(d.test, d.take, d.score, Number(d.value), d.task).catch(() => {});
}
document.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  const b = e.target.closest("button.opt[data-score]");
  if (!b || b.disabled) return;
  pressScore(b);
});

document.addEventListener("click", (e) => {
  if (e.target.id === "modal") { closeModal(); return; }
  const b = e.target.closest("button, .step, summary, .tile, .cam-row .top, .take-item");
  if (!b) return;
  if (b.tagName === "SUMMARY") {
    // the click comes before the browser opens or closes it, so remember the state it is about to have
    const det = b.parentElement;
    if (det && det.classList.contains("out-toggle")) showOutput = !det.open;
    return;
  }
  const d = b.dataset;
  if (d.tile) {
    bigTile = bigTile === d.tile ? null : d.tile; render();
  } else if (d.mode) {
    if (S.take && d.mode !== "capture") { toast("Stop the take first."); return; }
    mode = d.mode; render();
  } else if (d.camToggle) {
    if (openCams.has(d.camToggle)) openCams.delete(d.camToggle); else openCams.add(d.camToggle);
    lastHTML.cams = null; render();
  } else if (d.run) {
    e.stopPropagation(); audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (stepById(d.run).phase === "after") procSel = { kind: "step", id: d.run }; else selected = d.run;
    api("run", { step: d.run });
  } else if (d.boxes !== undefined) {
    e.stopPropagation(); procSel = { kind: "step", id: "regions" }; render();
  } else if (d.stop !== undefined) {
    if (d.confirm && !confirm(d.confirm)) return;
    api("stop");
  } else if (d.camerasOn !== undefined) {
    api("cameras_on");
  } else if (d.camerasOff !== undefined) {
    api("cameras_off");
  } else if (d.exposure) {
    b.disabled = true;
    toast(d.exposure === "lock" ? "Letting the cameras find their exposure (a few seconds)…" : "Back to automatic exposure.");
    api("exposure", { action: d.exposure }).then((j) => {
      toast(j.problems && j.problems.length ? j.problems.join(" ") : d.exposure === "lock" ? "Exposure fixed for this room and saved." : "Automatic exposure is on.");
    }).catch(() => {});
  } else if (d.expSet) {
    const v = $(`exp-${d.expCam}`).value;
    api("exposure", { action: "set", kind: d.expSet, value: v }).then((j) => toast(j.problems && j.problems.length ? j.problems.join(" ") : `Exposure fixed at ${v}.`)).catch(() => {});
  } else if (d.takeStart) {
    startTake(d.test, d.takeStart).catch(() => {});
  } else if (d.takeStop !== undefined) {
    stopTake().catch(() => {});
  } else if (d.pickTake) {
    curTake[`${d.test}|${armOf(d.test)}|${d.task}`] = d.pickTake; render();
  } else if (d.discard) {
    e.stopPropagation();
    if (d.confirm && !confirm(d.confirm)) return;
    api("take_discard", { test: d.test, take: d.discard, discard: true });
  } else if (d.keep) {
    e.stopPropagation();
    api("take_discard", { test: d.test, take: d.keep, discard: false });
  } else if (d.score) {
    if (e.detail === 0) pressScore(b);                  // Enter on a focused button; mouse and touch score on the press
  } else if (d.task && b.classList.contains("task-cell")) {
    gotoTask(d.test, d.task);
  } else if (d.gotoTask) {
    gotoTask(d.test, d.gotoTask);
  } else if (d.addTest) {
    selected = `record-${d.addTest}`; api("test", { test: d.addTest, include: true });
  } else if (d.arm) {
    api("arm", { test: d.test, arm: d.arm });
  } else if (d.open) {
    api("open", { what: d.open, test: d.test, take: d.take });
  } else if (d.resume) {
    selected = null; procSel = null; mode = "capture"; api("session_resume", { key: d.resume });
  } else if (d.saveDetails !== undefined) {
    api("patient", { name: $("d-name").value, patient: { age: $("d-age").value, sex: $("d-sex").value, condition: $("d-cond").value, affected_side: $("d-side").value } })
      .then(() => { closeModal(); toast("Saved."); render(); });
  } else if (d.closeModal !== undefined) {
    closeModal();
  } else if (d.selectStep) {
    const st = stepById(d.selectStep);
    if (st.phase === "after") { mode = "process"; procSel = { kind: "step", id: st.id }; } else selected = d.selectStep;
    render();
  } else if (d.boardOn !== undefined) {
    api("live", { board: true });
  } else if (d.skeletonOn !== undefined) {
    api("live", { skeleton: true });
  } else if (d.boardReset !== undefined) {
    api("live", { board_reset: true });
  } else if (d.boardSize !== undefined) {
    api("board_size", { square_mm: $("board-mm").value }).then(() => toast("Board size saved."));
  } else if (d.saveBoxes !== undefined) {
    api("regions", { regions: BOX ? BOX.regions : {} }).then((j) => { toast(j.summary); loadBoxes(true); });
  } else if (d.autoBoxes !== undefined) {
    api("auto_regions", {}).then(() => toast("Looking through every take for the participant: about a minute."));
  } else if (d.useSuggested !== undefined) {
    if (useSuggested()) drawBoxes();
  } else if (d.whole) {
    if (BOX) { BOX.regions[d.whole] = null; drawBoxes(); }
  } else if (d.viewTest) {
    procSel = { kind: "take", test: d.viewTest, take: d.viewTake }; render();
  } else if (d.summary !== undefined) {
    const base = `/take/${encodeURIComponent(TOKEN)}/${encodeURIComponent(procSel.test)}/${encodeURIComponent(procSel.take)}`;
    fetch(`${base}/summary.txt`).then((r) => (r.ok ? r.text() : Promise.reject())).then((t) =>
      showModal(`<h2>Summary</h2><pre class="summary-text">${esc(t)}</pre><div class="actions"><button data-close-modal>Close</button></div>`))
      .catch(() => toast("No summary for this take yet."));
  } else if (d.select) {
    const st = stepById(d.select);
    if (busy() && !(st.test && S.take && st.test === S.take.test)) return;
    if (st.phase === "after") procSel = { kind: "step", id: st.id }; else selected = d.select;
    render();
  }
});

document.addEventListener("change", (e) => {
  const id = e.target.id;
  if (id === "floor") api("floor", { seconds: e.target.value });
  else if (id === "ov-skeleton") api("live", { skeleton: e.target.checked });
  else if (id === "ov-board") api("live", { board: e.target.checked });
  else if (id === "ov-grid") { showGrid = e.target.checked; render(); }
  else if (id === "ov-model") { api("live", { model: e.target.value }); e.target.blur(); }
  else if (id === "ov-rate") { api("live", { rate: Number(e.target.value) }); e.target.blur(); }
});

document.addEventListener("keydown", (e) => {
  if (!S || !S.session) return;
  if (e.target.closest("input, select, textarea") || e.ctrlKey || e.metaKey) return;
  if (!$("modal").hidden) { if (e.key === "Escape") closeModal(); return; }
  const k = e.key;
  if (k === "?") { showModal(keysHTML()); e.preventDefault(); return; }
  if (e.altKey && /^[1-9]$/.test(k)) {
    const labels = Object.keys(tiles), l = labels[Number(k) - 1];
    if (l) { bigTile = bigTile === l ? null : l; render(); }
    e.preventDefault(); return;
  }
  if (mode !== "capture") return;
  if (k === "s" || k === "S") { api("live", { skeleton: !trackerOpts().skeleton }); return; }
  if (k === "b" || k === "B") { api("live", { board: !trackerOpts().board }); return; }
  const st = stepById(selected);
  if (!st || !st.test || !armOf(st.test)) return;
  const test = st.test, task = pickTask(test);
  if (k === " ") {
    e.preventDefault();
    if (document.activeElement && document.activeElement.tagName === "BUTTON") document.activeElement.blur();
    if (e.repeat) return;
    if (S.take) stopTake().catch(() => {});
    else if (!camsOn()) toast("Turn the cameras on first.");
    else if (!(S.job && S.job.running)) startTake(test, task.id).catch(() => {});
  } else if (k === "ArrowRight" || k === "ArrowLeft") {
    const tasks = tasksOf(test), i = tasks.findIndex((t) => t.id === task.id);
    const t = tasks[i + (k === "ArrowRight" ? 1 : -1)];
    if (t) { e.preventDefault(); gotoTask(test, t.id); }
  } else if (/^[0-3]$/.test(k)) {
    const target = scoreTarget(test, armOf(test), task);
    if (target && target.status === "discarded") return;
    const item = task.items.find((i) => i.id === keyItem(task, target));
    if (!item.options.some((o) => o.value === Number(k))) { toast(`${item.name}: ${item.options.map((o) => o.value).join(", ")} only.`); return; }
    score(test, target ? target.id : "", item.id, Number(k), task.id).catch(() => {});
  }
});

// a refused action has already been explained in the toast
window.addEventListener("unhandledrejection", (e) => e.preventDefault());

$("btn-switch").onclick = () => {
  if (busy()) { toast("Finish the take or step that's running first."); return; }
  selected = null; procSel = null; mode = null; BOX = null; cover = null; $("start").dataset.drawn = ""; api("session_close");
};
$("btn-details").onclick = () => showModal(detailsHTML());
$("btn-keys").onclick = () => showModal(keysHTML());
$("btn-guide").onclick = () => window.open("/static/guide.html", "_blank");

(async () => {
  P = await (await fetch("/api/protocols")).json();
  await poll();
  setInterval(poll, 700);
  liveLoop();
})();
