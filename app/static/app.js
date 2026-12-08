"use strict";
const TOKEN = document.body.dataset.token;
let S = null;            // the app's state, from /api/state
let P = null;            // the tests (FMA-UE, ARAT): their tasks, items and score choices
let selected = null;     // the step shown in the middle panel ("details" for the participant form)
let showOutput = false;
let audio = null;
const beeped = new Set();
const lastHTML = {};
const curTask = {};      // test -> the task shown in the recorder
const curTake = {};      // "test|arm|task" -> the take being scored ("" = scores without a recording)
let recClock = null;     // {start: ms} while a take records, for a smooth timer

const PHASES = {
  before: "Before the participant arrives",
  with: "With the participant",
  after: "After the session (the participant can leave)",
};
const STATUS_TEXT = { todo: "Not done", ok: "Done", check: "Done: have a look", problem: "Needs redoing", running: "Running" };
const CONDITIONS = ["Stroke", "Spinal cord injury", "Traumatic brain injury", "Cerebral palsy", "Multiple sclerosis",
  "Parkinson's disease", "Peripheral nerve injury", "Healthy control"];

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const mmss = (s) => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const $ = (id) => document.getElementById(id);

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
    $("footer").textContent = "Lost contact with the app. Is its black window still open?";
  }
}

function setHTML(el, html) {           // only touch the page when something changed
  if (lastHTML[el.id] !== html) { el.innerHTML = html; lastHTML[el.id] = html; }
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

// ------------------------------------------------------------------ what to do at each step
function instructions(step) {
  const id = step.id;
  const cal = S.app.calibration_seconds, flat = S.app.flat_at;
  if (id === "cameras") return `
    <ol><li>Plug in each camera's <b>power first</b>, then its USB cable straight into the laptop (the Kinect into the port marked "Kinect").</li>
    <li>Close Orbbec Viewer and Azure Kinect Viewer if they're open.</li>
    <li>Press <b>Start</b>. Every camera should be listed. The live view turns off while it checks.</li></ol>`;
  if (id === "aim") return `
    <ol><li>Press <b>Start</b>: the cameras' pictures appear on the right. Nothing is recorded.</li>
    <li>Move the tripods until every picture shows the participant's head and shoulders with room above for a raised arm, ${hasTable() ? "the whole table" : "the lap"}, and both hands at full reach forward and out to the side. Click a picture to make it bigger.</li>
    <li>Lock the tripods and don't move them again until after the end calibration.</li>
    <li>Press <b>Done aiming</b>. The live view stays on.</li></ol>`;
  if (id === "calib-start" || id === "calib-end") return `
    <ol><li>Have the ChArUco board ready. Press <b>Start</b>: it records for ${cal} seconds (${mmss(cal)}). Watch the board in the live view.</li>
    <li>Move the board <b>slowly</b> through the space where the hands will be: near and far, high and low, down to ${hasTable() ? "the table top" : "lap height"}. Tilt it up, down and sideways, printed side toward the cameras.</li>
    <li>At ${flat - 2} seconds the app beeps and says so: <b>lay the board flat ${flatPlace()}</b> where a camera can see it and leave it there until the end.</li></ol>
    ${id === "calib-end" ? "<p class='hint'>The cameras must not have moved since the start calibration.</p>" : ""}`;
  if (id === "calibrate") return `<p>Works out where every camera is from the calibration recordings. About 10-20 minutes; nothing to do. Leave the laptop plugged in.</p>
    <p class="hint">The start calibration also sets ${hasTable() ? "the table" : "the surface the board lay on"} as the floor, using the second the board lay flat (shown on the start calibration step). The live view turns off for this.</p>`;
  if (id === "regions") return `<ol><li>Press <b>Start</b>. A window opens for each camera in turn, showing the longest take.</li>
    <li>Drag a <b>generous box</b> around the participant: head to knees, both arms at full reach (forward, sideways and overhead)${hasTable() ? ", and the table where the hands work" : ""}.</li>
    <li>Press <b>Enter</b> for each camera. Every take of the session uses the same boxes.</li></ol>
    <p class="hint">This stops MediaPipe from following the PT or anyone else in the picture.</p>`;
  if (id === "process") return `<p>For every kept take: finds the body and hands in every camera with MediaPipe, combines the cameras into 3D, cleans it and works out the joint angles. Then writes one joint-angle file per take, named by task, and an index of every take with its scores.</p>
    <p>About 1-1.5 hours per 10 minutes of takes. Leave the laptop plugged in and awake. If it stops, press <b>Start</b> again and it carries on with the takes not done yet.</p>`;
  if (id === "results") return resultsHTML();
  return "";
}

function resultsHTML() {
  const tests = S.session.tests.filter((t) => takesOf(t).length);
  if (!tests.length) return "<p>Nothing recorded yet.</p>";
  return tests.map((t) => {
    const rows = takesOf(t).filter((k) => k.folder && k.status === "kept").map((k) => {
      const task = taskById(t, k.task);
      return `<div class="recent-item"><div><b>${esc(task ? task.name : "Whole test")}</b> · ${esc(k.arm)} · take ${k.n}
        <span class="hint">${k.duration_s != null ? mmss(k.duration_s) : ""}</span></div>
        <div><button class="small" data-open="viewer" data-test="${t}" data-take="${esc(k.id)}">Viewer</button>
        <button class="small" data-open="summary" data-test="${t}" data-take="${esc(k.id)}">Summary</button></div></div>`;
    }).join("");
    return `<h3><span class="tag ${t}">${esc(testName(t))}</span> ${esc(P[t].long_name)}</h3>
      <div class="actions">
        <button class="primary" data-open="export" data-test="${t}">Joint-angle files</button>
        <button data-open="index" data-test="${t}">Takes and scores (CSV)</button>
        <button data-open="tracking" data-test="${t}">Tracking check</button>
        <button data-open="folder" data-test="${t}">Test folder</button>
      </div><div style="margin-top:10px">${rows}</div>`;
  }).join("") + `<p class="hint">The export folder has one joint-angle file per take, all_takes_angles.csv with every take in one table, and takes_index.csv with each take's scores. A viewer opens in the browser: drag to turn the 3D skeleton, space bar to play.</p>`;
}

// ------------------------------------------------------------------ drawing the page
function render() {
  if (!S) return;
  $("practice").hidden = !S.app.simulate;
  const have = !!S.session;
  $("start").hidden = have; $("work").hidden = !have; $("btn-switch").hidden = !have; $("btn-details").hidden = !have;
  if (!have) { renderStart(); setHTML($("session-chip"), ""); document.title = "Mocap session"; return; }
  const s = S.session, pt = s.patient || {};
  const bits = [pt.age != null ? `${pt.age}` : "", pt.sex ? pt.sex[0].toUpperCase() : "", pt.condition || "",
    pt.affected_side && pt.affected_side !== "neither" ? `${pt.affected_side} side affected` : ""].filter(Boolean);
  setHTML($("session-chip"), `<b>${esc(s.study_id)}</b>${S.name ? ` · ${esc(S.name)}` : ""} · visit ${s.visit} · ${esc(s.date)}
    ${bits.length ? ` · ${esc(bits.join(" · "))}` : ""} ${s.tests.map((t) => `<span class="tag ${t}">${esc(testName(t))}</span>`).join(" ")}`);
  const job = S.job;
  if (selected !== "details" && (!selected || !S.steps.find((x) => x.id === selected))) {
    selected = (S.steps.find((x) => x.status === "todo" && !x.blocked) || S.steps[0]).id;
  }
  if (job && job.running) selected = job.step;
  if (S.take) selected = `record-${S.take.test}`;
  recClock = S.take ? { start: Date.now() - S.take.elapsed * 1000 } : null;
  renderSteps();
  renderPanel();
  renderLive();
  tick();
  setHTML($("footer"), `<button class="ghost" data-open="recordings">Recordings folder</button>
    <button class="ghost" data-open="log">Session log</button> · code ${esc(s.code_version)} · data in ${esc(S.app.work_dir)}`);
}

function renderStart() {
  const el = $("start");
  if (el.dataset.drawn !== "1") {
    el.dataset.drawn = "1";
    el.innerHTML = `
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
    }).then(() => { selected = null; });
  }
  setHTML($("recent"), S.recent.length ? S.recent.map((r) => `
    <div class="recent-item"><div><b>${esc(r.study_id)}</b> · visit ${r.visit} · ${esc(r.date)} · ${r.tests.map((t) => `<span class="tag ${t}">${esc(testName(t))}</span>`).join(" ")}
    <div class="hint">${r.steps_done} steps done · ${r.takes} takes</div></div>
    <button data-resume="${esc(r.key)}">Open</button></div>`).join("") : `<p class="hint">No sessions yet.</p>`);
}

function renderSteps() {
  const job = S.job;
  const busy = (job && job.running) || !!S.take;
  let html = "", phase = "", n = 0;
  for (const st of S.steps) {
    n++;
    if (st.phase !== phase) { phase = st.phase; html += `<div class="phase">${PHASES[phase]}</div>`; }
    if (st.id === "calib-end") {                       // optional tests not in this session
      for (const t of Object.keys(P).filter((k) => !S.session.tests.includes(k))) {
        html += `<div class="add-test"><button class="ghost small" data-add-test="${t}" ${busy ? "disabled" : ""}>+ Add the ${esc(testName(t))}</button>
          <span class="hint">optional</span></div>`;
      }
    }
    const running = (job && job.running && job.step === st.id) || (S.take && st.test === S.take.test);
    const status = running ? "running" : st.status;
    const pillText = st.id === "results" && !st.blocked ? "Ready"
      : st.test && running ? "Recording"
      : st.test && st.status === "ok" ? "Recorded"
      : (STATUS_TEXT[status] || status);
    const tag = st.test ? `<span class="tag ${st.test}">${esc(testName(st.test))}</span>` : "";
    let button = "";
    if (st.id !== "results" && !st.test) {
      const label = st.status === "todo" ? "Start" : "Run again";
      button = `<button class="small ${st.status === "todo" && !st.blocked ? "primary" : ""}" data-run="${st.id}" ${busy || st.blocked ? "disabled" : ""}>${label}</button>`;
    }
    let extra = "";
    if (st.id === "calib-start" && S.session.recordings["calib-start"]) {
      extra = `<div class="floor">Board flat at <input id="floor" type="number" step="0.5" min="1" value="${S.session.floor_seconds}"> s</div>`;
    }
    html += `<div class="step ${status} ${selected === st.id ? "selected" : ""}" data-select="${st.id}">
      <div class="num">${status === "ok" ? "✓" : status === "problem" ? "!" : n}</div>
      <div><div class="step-title">${esc(st.title)}${tag}</div>
        ${st.summary && !(st.test && selected === st.id) ? `<div class="step-sum">${esc(st.summary)}</div>` : ""}
        ${st.blocked && st.status === "todo" ? `<div class="step-blocked">${esc(st.blocked)}</div>` : ""}${extra}</div>
      <div class="step-side"><span class="pill ${status}">${pillText}</span>${button}</div></div>`;
    if (st.test && selected === st.id) html += taskListHTML(st.test);
  }
  if (document.activeElement && document.activeElement.id === "floor") return;   // don't disturb typing
  setHTML($("steps"), html);
}

function taskListHTML(test) {
  const arm = armOf(test);
  const cur = pickTask(test).id;
  let html = `<div class="tasks">`, section = "";
  for (const t of tasksOf(test)) {
    if (t.section !== section) { section = t.section; html += `<div class="section-name">${esc(section)}</div>`; }
    const ts = arm ? taskState(test, arm, t) : null;
    let dot = "", txt = "";
    if (ts) {
      dot = ts.recording ? "rec" : ts.done ? "scored" : (ts.recorded.length || ts.scored.length) ? "taken" : "";
      const parts = [];
      if (ts.recorded.length) parts.push(`${ts.recorded.length} take${ts.recorded.length > 1 ? "s" : ""}`);
      if (ts.scored.length) parts.push(`${ts.sum}/${ts.max}`);
      txt = parts.join(" · ");
    }
    html += `<button class="task-row ${t.id === cur ? "current" : ""}" data-task="${t.id}" data-test="${test}">
      <span class="dot ${dot}"></span><span>${esc(t.name)}</span><span class="t">${txt}</span></button>`;
  }
  return html + `</div>`;
}

function renderPanel() {
  const job = S.job;
  let html;
  if (selected === "details") html = detailsHTML();
  else {
    const st = S.steps.find((x) => x.id === selected);
    if (job && (job.running || job.step === selected) && !st.test) html = jobHTML(job);
    else if (st.test) html = recorderHTML(st.test);
    else html = `<div class="card instructions"><h2>${esc(st.title)}</h2>
      ${instructions(st)}${st.status !== "todo" ? previousResult(st) : ""}
      ${st.id !== "results" ? `<div class="actions"><button class="primary big" data-run="${st.id}" ${st.blocked || S.take ? "disabled" : ""}>${st.status === "todo" ? "Start" : "Run again"}</button></div>` : ""}
      ${st.blocked ? `<p class="hint">${esc(st.blocked)}</p>` : ""}</div>`;
  }
  const focus = document.activeElement && document.activeElement.closest("#panel input, #panel select");
  if (focus) return;                                   // don't redraw under someone typing
  setHTML($("panel"), html);
  const out = document.querySelector("#panel pre.output");
  if (out) out.scrollTop = out.scrollHeight;
}

function detailsHTML() {
  const pt = S.session.patient || {};
  const sel = (v, opts) => opts.map(([val, lab]) => `<option value="${val}" ${v === val ? "selected" : ""}>${lab}</option>`).join("");
  return `<div class="card"><h2>Participant details</h2>
    <div class="form-grid">
      <div class="form-row wide"><label for="d-name">Name <span class="note">(optional)</span></label><input id="d-name" maxlength="80" value="${esc(S.name)}">
        <div class="note">Kept only in participant_key.csv on this laptop.</div></div>
      <div class="form-row"><label for="d-age">Age</label><input id="d-age" type="number" min="1" max="119" value="${pt.age ?? ""}" style="width:100px"></div>
      <div class="form-row"><label for="d-sex">Sex</label><select id="d-sex">${sel(pt.sex || "", [["", "—"], ["female", "Female"], ["male", "Male"], ["other", "Other"]])}</select></div>
      <div class="form-row"><label for="d-cond">Condition</label><input id="d-cond" list="conditions2" maxlength="80" value="${esc(pt.condition || "")}">
        <datalist id="conditions2">${CONDITIONS.map((c) => `<option value="${esc(c)}">`).join("")}</datalist></div>
      <div class="form-row"><label for="d-side">Affected side</label><select id="d-side">${sel(pt.affected_side || "", [["", "—"], ["right", "Right"], ["left", "Left"], ["both", "Both"], ["neither", "Neither"]])}</select></div>
    </div>
    <div class="actions"><button class="primary" data-save-details>Save</button><button data-close-details>Back</button></div>
    <p class="hint">Study ID ${esc(S.session.study_id)}, visit ${S.session.visit}. Age, sex, condition and side go into the test folders and the export; the name doesn't.</p></div>`;
}

function previousResult(st) {
  return `<div class="result ${st.status}"><b>${esc(STATUS_TEXT[st.status])}</b>${st.summary ? `: ${esc(st.summary)}` : ""}
    ${st.details && st.details.length ? `<ul>${st.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}</div>`;
}

// ------------------------------------------------------------------ the task recorder
function recorderHTML(test) {
  const p = P[test], arm = armOf(test);
  const recording = S.take && S.take.test === test;
  const armBtn = (a, label) => `<button class="${arm === a ? "on" : ""}" data-arm="${a}" data-test="${test}" ${S.take ? "disabled" : ""}>${label}</button>`;
  const head = `<div class="rec-top"><h2><span class="tag ${test}">${esc(p.name)}</span> ${esc(p.long_name)}</h2>
    <span class="seg">${armBtn("right", "Right arm")} ${armBtn("left", "Left arm")}</span></div>`;
  if (!arm) {
    return `<div class="card">${head}<p class="cue">Pick the arm being tested to start.</p>
      <ul>${p.setup.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>`;
  }
  const totals = totalsOf(test, arm).filter((t) => t.scored || t.name === p.main_total).map((t) =>
    `<span class="total ${test === "arat" ? "arat" : ""} ${t.name === p.main_total ? "main" : ""}" title="${t.scored} of ${t.of} items scored">${esc(t.name)} ${t.score}/${t.max}</span>`).join("");
  const task = pickTask(test);
  const tasks = tasksOf(test), idx = tasks.findIndex((t) => t.id === task.id);
  const ts = taskState(test, arm, task);
  const camsOn = S.cameras.state === "on";
  const busy = S.job && S.job.running;
  let controls;
  if (recording && S.take.task === task.id) {
    controls = `<button class="stop-btn" data-take-stop>Stop <span class="rec-timer"></span></button>
      <span class="hint">Recording take ${esc(S.take.id.split("_t").pop())}. Score it now or after stopping.</span>`;
  } else if (recording) {
    const other = taskById(test, S.take.task);
    controls = `<button class="stop-btn" data-take-stop>Stop <span class="rec-timer"></span></button>
      <span class="hint">Still recording ${esc(other ? other.name : S.take.task)}.</span>`;
  } else {
    const n = ts.all.filter((k) => k.folder).length + 1;
    const label = n === 1 ? "Start recording" : `Record take ${n}`;
    controls = camsOn
      ? `<button class="rec-btn ${task.record ? "" : "quiet"}" data-take-start="${task.id}" data-test="${test}" ${busy ? "disabled" : ""}>${label}</button>
         ${task.record ? "" : `<span class="hint">Optional: this one is usually scored without a recording.</span>`}`
      : `<button class="primary big" data-cameras-on ${busy || S.cameras.state === "starting" ? "disabled" : ""}>${S.cameras.state === "starting" ? "Cameras starting…" : "Turn on the cameras"}</button>
         <span class="hint">${task.record ? "Then press Start for each task." : "Or just score it below: no recording needed."}</span>`;
  }
  const chips = ts.all.map((k) => takeChip(test, arm, task, k)).join("");
  const target = scoreTarget(test, arm, task);
  const scoreTitle = target ? (target.folder ? `Scores for take ${target.n}${target.status === "recording" ? " (recording)" : ""}` : "Scores without a recording")
    : "Scores without a recording";
  const scoreNote = target && target.status === "discarded" ? `<span class="hint">This take is discarded: its scores don't count.</span>`
    : !target ? `<span class="hint">${task.record ? "No take yet. Record one to attach the scores to it, or score here without one." : ""}</span>` : "";
  const next = tasks[idx + 1], prev = tasks[idx - 1];
  return `<div class="card ${test === "arat" ? "arat" : ""}">${head}<div class="totals">${totals}</div>
    <div class="eyebrow">${esc(task.section)} · task ${idx + 1} of ${tasks.length}</div>
    <div class="task-name">${esc(task.name)}</div>
    <p class="how">${esc(task.how)}</p>
    <div class="rec-controls">${controls}</div>
    ${chips ? `<div class="takes">${chips}</div>` : ""}
    <div class="score-head"><h3>${scoreTitle}</h3>${scoreNote}</div>
    ${scoreGrid(test, task, target)}
    <div class="nav-row">
      ${prev ? `<button data-goto-task="${prev.id}" data-test="${test}">← ${esc(prev.name)}</button>` : ""}
      ${next ? `<button class="primary" data-goto-task="${next.id}" data-test="${test}">Next: ${esc(next.name)} →</button>` : ""}
    </div>
    <p class="hint">Each take keeps its own scores. The totals use each item's best kept take.
      ${p.setup.length ? `<details><summary>Set-up for the ${esc(p.name)}</summary><ul>${p.setup.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></details>` : ""}</p>
  </div>`;
}

function takeChip(test, arm, task, k) {
  const target = scoreTarget(test, arm, task);
  const sel = target && target.id === k.id ? "sel" : "";
  const scored = task.items.filter((i) => k.scores[i.id] != null).length;
  if (!k.folder) {
    return `<span class="take ${sel}"><button data-pick-take="${esc(k.id)}" data-test="${test}" data-task="${task.id}">
      <span class="st none"></span>Scored without a recording · ${scored}/${task.items.length}</button>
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

function scoreGrid(test, task, target) {
  const scores = target ? target.scores : {};
  const disabled = target && target.status === "discarded" ? "disabled" : "";
  const takeId = target ? target.id : "";
  const same = task.items.length > 1 && task.items.every((i) => JSON.stringify(i.options) === JSON.stringify(task.items[0].options));
  const short = (o) => o.text.length <= 18;
  let html = "";
  if (same && task.items[0].options.every(short)) {
    html += `<div class="scale-head"><span></span><div class="opts compact">${task.items[0].options.map((o) => `<span>${esc(o.text)}</span>`).join("")}</div></div>`;
  }
  for (const it of task.items) {
    const compact = same && it.options.every(short);
    const opts = it.options.map((o) => `<button class="opt ${scores[it.id] === o.value ? "on" : ""}" ${disabled}
        data-score="${it.id}" data-value="${o.value}" data-test="${test}" data-take="${esc(takeId)}" data-task="${task.id}"
        title="${esc(o.text)}"><b>${o.value}</b>${compact ? "" : `<span>${esc(o.text)}</span>`}</button>`).join("");
    const tall = !compact && it.options.some((o) => o.text.length > 18);
    html += `<div class="score-row ${tall ? "tall" : ""}"><div class="iname">${esc(it.name)}</div>
      <div class="opts ${compact ? "compact" : ""}">${opts}</div></div>`;
  }
  return `<div class="score-grid">${html}</div>`;
}

// ------------------------------------------------------------------ the other steps while they run
function jobHTML(job) {
  let body = "";
  const kind = job.kind;
  if (job.running && kind === "aim") {
    body = `<p class="cue">Aim the cameras using the live view on the right. Click a picture to make it bigger.</p>
      <button class="primary big" data-stop>Done aiming</button>`;
  } else if (job.running && kind === "record") {
    body = calibrationHTML(job);
  } else if (job.running && kind === "process") {
    body = processHTML(job);
  } else if (job.running) {
    body = `<p class="cue">${esc(job.label)}…</p><div class="hint">Running for ${mmss(job.elapsed)}.</div>
      <button data-stop>Stop</button>`;
  } else {
    const next = nextStep(job.step);
    const st = S.steps.find((x) => x.id === job.step);
    const lines = job.step === "process" && st              // one line per take would be too long: the counts
      ? [{ summary: st.summary, details: st.details }] : job.results;
    body = `<div class="result ${job.status}"><b>${esc(STATUS_TEXT[job.status] || job.status)}</b>
      ${lines.map((r) => `<div>${esc(r.summary)}</div>${r.details.length ? `<ul>${r.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}`).join("")}</div>
      ${job.status === "problem" ? `<p>Fix what it says, then <button data-run="${job.step}">Run again</button></p>` : ""}
      ${next ? `<div class="actions"><button class="primary big" data-select-step="${next.id}">Next: ${esc(next.title)}</button></div>` : ""}
      ${job.step === "results" || job.step === "process" ? resultsHTML() : ""}`;
  }
  const out = `<details ${showOutput ? "open" : ""} id="out-toggle"><summary>Show the program's output</summary>
    <pre class="output">${esc(job.lines.join("\n"))}</pre></details>`;
  return `<div class="card"><h2>${esc(job.title)}</h2>${body}${out}</div>`;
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
      : `<div class="cue">Move the board slowly: near and far, high and low, tilting it, printed side to the cameras.</div>`}
    <button data-stop>Stop early</button>`;
}

function processHTML(job) {
  const cams = Object.entries(job.progress || {});
  const left = cams.length ? Math.max(...cams.map(([, v]) => v.min_left)) : null;
  return `<p class="cue">${esc(job.label)}</p>
    ${job.stage ? `<div class="hint">${esc(job.stage)}</div>` : ""}
    ${cams.map(([cam, v]) => `<div class="progress-row"><span>${esc(cam)}</span>
      <div class="bar"><div style="width:${(100 * v.done) / v.total}%"></div></div>
      <span>${v.done}/${v.total}</span></div>`).join("")}
    ${left != null ? `<p>About <b>${left} min</b> left for this take. Running ${mmss(job.elapsed)} so far.</p>` : `<p class="hint">Running ${mmss(job.elapsed)}.</p>`}
    <button data-stop data-confirm="Stop processing? Run this step again later and it carries on with the takes not done yet.">Stop</button>`;
}

function nextStep(after) {
  const i = S.steps.findIndex((x) => x.id === after);
  return S.steps.slice(i + 1).find((x) => x.status === "todo" && !x.blocked) || null;
}

// ------------------------------------------------------------------ the live view
const pumps = {};        // camera label -> its picture loop
let bigTile = null;

function renderLive() {
  const c = S.cameras, busy = S.job && S.job.running;
  const on = c.state === "on";
  const pill = { off: "Off", starting: "Starting…", on: `On · ${c.cameras.length} camera${c.cameras.length === 1 ? "" : "s"}`, stopping: "Stopping…", failed: "Didn't start" }[c.state] || c.state;
  const pillCls = on ? "ok" : c.state === "failed" ? "problem" : c.state === "starting" ? "running" : "";
  const btn = on || c.state === "starting"
    ? `<button class="small" data-cameras-off ${S.take ? "disabled" : ""}>Turn off</button>`
    : `<button class="small primary" data-cameras-on ${busy ? "disabled" : ""}>Turn on</button>`;
  setHTML($("live-head"), `<h2>Live view</h2><span class="pill ${pillCls}">${esc(pill)}</span>${btn}`);
  const tiles = $("tiles");
  const labels = on ? c.cameras.map((x) => x.label) : [];
  if (tiles.dataset.labels !== labels.join(",")) {
    tiles.dataset.labels = labels.join(",");
    tiles.innerHTML = labels.length ? labels.map((l) => `<figure class="tile ${bigTile === l ? "big" : ""}" data-tile="${l}">
        <img id="img-${l}" alt="Live picture from ${l}"><figcaption id="cap-${l}">${l}</figcaption></figure>`).join("")
      : `<div class="live-off">${c.state === "starting" ? "Starting the cameras…" : "The cameras are off."}
         ${c.state === "off" || c.state === "failed" ? `<div class="hint">They turn on by themselves for aiming, calibration and recording.</div>` : ""}</div>`;
    labels.forEach((l) => startPump(l));
  } else if (!labels.length) {
    const msg = `<div class="live-off">${c.state === "starting" ? "Starting the cameras…" : "The cameras are off."}
         ${c.state === "off" || c.state === "failed" ? `<div class="hint">They turn on by themselves for aiming, calibration and recording.</div>` : ""}</div>`;
    if (tiles.innerHTML !== msg) tiles.innerHTML = msg;
  }
  for (const cam of c.cameras || []) {
    const cap = $(`cap-${cam.label}`);
    if (cap) {
      const txt = `${cam.label} · ${cam.fps ? cam.fps.toFixed(0) + " fps" : "no frames"}`;
      if (cap.textContent !== txt) cap.textContent = txt;
      cap.classList.toggle("bad", !cam.fps);
    }
  }
  tiles.classList.toggle("recording", !!S.take || !!(S.job && S.job.running && S.job.recording));
  let foot = "";
  if (c.state === "failed" && c.error) foot = `<pre>${esc(c.error)}</pre><div>Check the cameras' power and cables, close Orbbec Viewer and Azure Kinect Viewer, then turn them on again. Still stuck: run "Check the cameras".</div>`;
  else if (on && c.free_minutes != null) foot = `Space for about ${c.free_minutes} min of recording.${c.free_minutes < 20 ? " <b>Free some space up.</b>" : ""}`;
  setHTML($("live-foot"), foot);
}

function startPump(label) {
  if (pumps[label]) return;
  pumps[label] = true;
  let lastUrl = null;
  const loop = async () => {
    const img = $(`img-${label}`);
    if (!img || !S || S.cameras.state !== "on") { pumps[label] = false; if (lastUrl) URL.revokeObjectURL(lastUrl); return; }
    if (document.hidden) { setTimeout(loop, 500); return; }
    const w = bigTile === label ? 1280 : 640;
    try {
      const r = await fetch(`/api/preview/${label}.jpg?token=${encodeURIComponent(TOKEN)}&w=${w}`, { cache: "no-store" });
      if (r.ok) {
        const url = URL.createObjectURL(await r.blob());
        img.src = url;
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

function tick() {                       // the recording timers, between polls
  const banner = $("rec-banner");
  if (S && S.take && recClock) {
    const el = (Date.now() - recClock.start) / 1000;
    const task = taskById(S.take.test, S.take.task);
    const txt = `REC ${mmss(el)} · ${testName(S.take.test)} · ${task ? task.name : S.take.task} · ${S.take.id[0] === "R" ? "right" : "left"} arm · take ${S.take.id.split("_t").pop()}`;
    if (banner.textContent !== txt) banner.textContent = txt;
    banner.hidden = false;
    document.querySelectorAll(".rec-timer").forEach((x) => { x.textContent = mmss(el); });
    document.title = `● REC ${mmss(el)} · Mocap`;
  } else if (S && S.job && S.job.running && S.job.recording) {
    banner.textContent = `REC ${mmss(S.job.recording_elapsed)} · ${S.job.title}`;
    banner.hidden = false;
    document.title = `● REC · Mocap`;
  } else {
    banner.hidden = true;
    document.title = "Mocap session";
  }
}
setInterval(tick, 250);

// ------------------------------------------------------------------ clicks and keys
document.addEventListener("click", (e) => {
  const b = e.target.closest("button, .step, summary, .tile");
  if (!b) return;
  if (b.tagName === "SUMMARY") { setTimeout(() => { showOutput = $("out-toggle")?.open; }, 0); return; }
  const d = b.dataset;
  if (d.tile) {
    bigTile = bigTile === d.tile ? null : d.tile;
    document.querySelectorAll(".tile").forEach((t) => t.classList.toggle("big", t.dataset.tile === bigTile));
  } else if (d.run) {
    e.stopPropagation(); audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    selected = d.run; api("run", { step: d.run });
  } else if (d.stop !== undefined) {
    if (d.confirm && !confirm(d.confirm)) return;
    api("stop");
  } else if (d.camerasOn !== undefined) {
    api("cameras_on");
  } else if (d.camerasOff !== undefined) {
    api("cameras_off");
  } else if (d.takeStart) {
    curTake[`${d.test}|${armOf(d.test)}|${d.takeStart}`] = undefined;
    beep(660); api("take_start", { test: d.test, task: d.takeStart });
  } else if (d.takeStop !== undefined) {
    const t = S.take;
    api("take_stop").then(() => { if (t) { beep(440); curTake[`${t.test}|${armOf(t.test)}|${t.task}`] = t.id; render(); } });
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
    const target = d.take ? takesOf(d.test).find((k) => k.id === d.take) : null;
    const cur = target ? target.scores[d.score] : best(d.test, armOf(d.test))[d.score];
    const value = Number(d.value);
    // pressing the chosen score again clears it
    api("score", { test: d.test, take: d.take, item: d.score, value: target && cur === value ? null : value })
      .then(() => { if (!d.take) { const k = takesOf(d.test, armOf(d.test), d.task).find((x) => !x.folder); if (k) curTake[`${d.test}|${armOf(d.test)}|${d.task}`] = k.id; render(); } });
  } else if (d.task) {
    e.stopPropagation(); curTask[d.test] = d.task; render(); window.scrollTo({ top: 0 });
  } else if (d.gotoTask) {
    curTask[d.test] = d.gotoTask; render(); window.scrollTo({ top: 0 });
    document.querySelector(".task-row.current")?.scrollIntoView({ block: "nearest" });
  } else if (d.addTest) {
    selected = `record-${d.addTest}`; api("test", { test: d.addTest, include: true });
  } else if (d.removeTest) {
    selected = null; api("test", { test: d.removeTest, include: false });
  } else if (d.arm) {
    api("arm", { test: d.test, arm: d.arm });
  } else if (d.open) {
    api("open", { what: d.open, test: d.test, take: d.take });
  } else if (d.resume) {
    selected = null; api("session_resume", { key: d.resume });
  } else if (d.saveDetails !== undefined) {
    api("patient", { name: $("d-name").value, patient: { age: $("d-age").value, sex: $("d-sex").value, condition: $("d-cond").value, affected_side: $("d-side").value } })
      .then(() => { selected = null; toast("Saved."); document.activeElement.blur(); render(); });
  } else if (d.closeDetails !== undefined) {
    selected = null; render();
  } else if (d.selectStep) {
    selected = d.selectStep; render();
  } else if (d.select && !(S.job && S.job.running) && !S.take) {
    selected = d.select; render();
  }
});

document.addEventListener("change", (e) => {
  if (e.target.id === "floor") api("floor", { seconds: e.target.value });
});

// a refused action has already been explained in the toast
window.addEventListener("unhandledrejection", (e) => e.preventDefault());

$("btn-switch").onclick = () => {
  if ((S.job && S.job.running) || S.take) { toast("Finish the take or step that's running first."); return; }
  selected = null; $("start").dataset.drawn = ""; api("session_close");
};
$("btn-details").onclick = () => { selected = "details"; render(); };
$("btn-guide").onclick = () => window.open("/static/guide.html", "_blank");

(async () => {
  P = await (await fetch("/api/protocols")).json();
  await poll();
  setInterval(poll, 700);
})();
