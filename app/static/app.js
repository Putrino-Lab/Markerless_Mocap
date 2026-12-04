"use strict";
const TOKEN = document.body.dataset.token;
let S = null;            // the app's state, from /api/state
let P = null;            // the tests (ARAT, FMA-UE) and their items
let selected = null;     // the step shown in the side panel
let showOutput = false;
let audio = null;
const beeped = new Set();
const lastHTML = {};

const PHASES = {
  before: "Before the participant arrives",
  with: "With the participant",
  after: "After the session (the participant can leave)",
};
const STATUS_TEXT = { todo: "Not done", ok: "Done", check: "Done: have a look", problem: "Needs redoing", running: "Running" };

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const mmss = (s) => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const $ = (id) => document.getElementById(id);

function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.remove("show"), 4000);
}

async function api(action, body) {
  const r = await fetch("/api/" + action, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Mocap-Token": TOKEN },
    body: JSON.stringify(body || {}),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { toast(j.error || "Something went wrong."); throw new Error(j.error); }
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

function beep() {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = 880; g.gain.value = 0.25; o.connect(g); g.connect(audio.destination);
    o.start(); o.stop(audio.currentTime + 0.6);
  } catch (e) { /* no sound available */ }
}

// ------------------------------------------------------------------ what to do at each step
function testName(t) { return P && P[t] ? P[t].name : t; }
// The ARAT is done at a table; the FMA-UE isn't. A session with only the FMA-UE has no table.
function hasTable() { return !!(S.session && P && S.session.tests.some((t) => P[t] && P[t].table)); }
function flatPlace() { return hasTable() ? "on the table" : "on the seat of the empty chair (or the floor)"; }

function instructions(step) {
  const id = step.id;
  const cal = S.app.calibration_seconds, flat = S.app.flat_at;
  if (id === "cameras") return `
    <ol><li>Plug in each camera's <b>power first</b>, then its USB cable straight into the laptop (the Kinect into the port marked "Kinect").</li>
    <li>Close Orbbec Viewer and Azure Kinect Viewer if they're open.</li>
    <li>Press <b>Start</b>. Every camera should be listed. A warning about USB 2 or a camera that won't open is shown here.</li></ol>`;
  if (id === "aim") return `
    <ol><li>Press <b>Start</b>. A window opens with every camera's picture. Nothing is recorded.</li>
    <li>Move the tripods until every picture shows the participant's head and shoulders with room above for a raised arm, ${hasTable() ? "the whole table" : "the lap"}, and both hands at full reach forward and out to the side.</li>
    <li>Lock the tripods and don't move them again until after the end calibration.</li>
    <li>Press <b>Close live view</b> here, or q in the camera window.</li></ol>`;
  if (id === "calib-start" || id === "calib-end") return `
    <ol><li>Have the ChArUco board ready. Press <b>Start</b>: recording starts after a 3-second countdown and lasts ${cal} seconds (${mmss(cal)}).</li>
    <li>Move the board <b>slowly</b> through the space where the hands will be: near and far, high and low, down to ${hasTable() ? "the table top" : "lap height"}. Tilt it up, down and sideways, printed side toward the cameras.</li>
    <li>At ${flat - 2} seconds the app beeps and says so: <b>lay the board flat ${flatPlace()}</b> where a camera can see it and leave it there until the end.</li></ol>
    ${id === "calib-end" ? "<p class='hint'>The cameras must not have moved since the start calibration.</p>" : ""}`;
  if (step.test) {
    const p = P[step.test];
    return `<p><b>${esc(p.long_name)}</b>, about ${esc(p.minutes)} minutes.</p>
      <ul>${p.setup.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>
      <ol><li>Sleeves above the elbows, no watch.</li>
      <li>Press <b>Start</b>. When the timer runs: <b>one clap</b> in front of the chest, then 3 seconds with ${esc(p.start_pose)}.</li>
      <li>As each item starts, click it in the list, or press <b>Next item</b> (space bar). Use <b>Break</b> for pauses and instructions. Skipped items can stay unmarked.</li>
      <li>Press <b>Stop recording</b> when the test is finished.</li></ol>`;
  }
  if (id === "calibrate") return `<p>Works out where every camera is from the calibration recordings. About 10-20 minutes; nothing to do. Leave the laptop plugged in.</p>
    <p class="hint">The start calibration also sets ${hasTable() ? "the table" : "the surface the board lay on"} as the floor, using the second the board lay flat (shown on the start calibration step).</p>`;
  if (id === "regions") return `<ol><li>Press <b>Start</b>. A window opens for each camera in turn.</li>
    <li>Drag a <b>generous box</b> around the participant: head to knees, both arms at full reach (forward, sideways and overhead)${hasTable() ? ", and the table where the hands work" : ""}.</li>
    <li>Press <b>Enter</b> for each camera. The same boxes are used for every test in this session.</li></ol>
    <p class="hint">This stops MediaPipe from following the PT or anyone else in the picture.</p>`;
  if (id === "process") return `<p>Finds the body and hands in every camera with MediaPipe, combines the cameras into 3D, cleans it and works out the joint angles, for each test.</p>
    <p>About 1-1.5 hours per 10 minutes of recording. Leave the laptop plugged in and awake. If it stops, press <b>Start</b> again and it carries on where it stopped.</p>`;
  if (id === "results") return resultsHTML();
  return "";
}

function resultsHTML() {
  const rec = S.session.recordings;
  const tests = S.session.tests.filter((t) => rec[t]);
  if (!tests.length) return "<p>Nothing recorded yet.</p>";
  return tests.map((t) => `
    <h3><span class="tag ${t}">${esc(testName(t))}</span> ${esc(P[t].long_name)}</h3>
    <div class="actions">
      <button class="primary" data-open="viewer" data-test="${t}">Open the viewer</button>
      <button data-open="summary" data-test="${t}">Summary</button>
      <button data-open="tracking" data-test="${t}">Tracking check</button>
      <button data-open="marks" data-test="${t}">Item times</button>
      <button data-open="folder" data-test="${t}">Recording folder</button>
    </div>`).join("") + `<p class="hint">The viewer opens in the browser: drag to turn the 3D skeleton, scroll to zoom, space bar to play.</p>`;
}

// ------------------------------------------------------------------ drawing the page
function render() {
  if (!S) return;
  $("practice").hidden = !S.app.simulate;
  const have = !!S.session;
  $("start").hidden = have; $("work").hidden = !have; $("btn-switch").hidden = !have;
  if (!have) { renderStart(); setHTML($("session-chip"), ""); return; }
  const s = S.session;
  setHTML($("session-chip"), `<b>${esc(s.study_id)}</b> · visit ${s.visit} · ${esc(s.date)} · ${s.tests.map((t) => `<span class="tag ${t}">${esc(testName(t))}</span>`).join(" ")}`);
  const job = S.job;
  if (!selected || !S.steps.find((x) => x.id === selected)) {
    selected = (S.steps.find((x) => x.status === "todo" && !x.blocked) || S.steps[0]).id;
  }
  if (job && job.running) selected = job.step;
  renderSteps();
  renderPanel();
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
      <div class="form-row"><label for="f-id">Study ID</label><input id="f-id" maxlength="24" placeholder="P001" autocomplete="off">
        <div class="hint">The study ID only, never a name or MRN. Folder names use it.</div></div>
      <div class="form-row"><label for="f-visit">Visit</label><input id="f-visit" type="number" min="1" value="1" style="width:100px"></div>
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
    $("f-go").onclick = () => api("session_new", {
      study_id: $("f-id").value, visit: $("f-visit").value, operator: $("f-op").value,
      tests: [...document.querySelectorAll("input[name=f-test]:checked")].map((x) => x.value),
    }).then(() => { selected = null; });
  }
  setHTML($("recent"), S.recent.length ? S.recent.map((r) => `
    <div class="recent-item"><div><b>${esc(r.study_id)}</b> · visit ${r.visit} · ${esc(r.date)} · ${r.tests.map((t) => `<span class="tag ${t}">${esc(testName(t))}</span>`).join(" ")}
    <div class="hint">${r.steps_done} steps done</div></div>
    <button data-resume="${esc(r.key)}">Open</button></div>`).join("") : `<p class="hint">No sessions yet.</p>`);
}

function renderSteps() {
  const job = S.job;
  const busy = job && job.running;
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
    const running = busy && job.step === st.id;
    const status = running ? "running" : st.status;
    const pillText = st.id === "results" && !st.blocked ? "Ready" : (STATUS_TEXT[status] || status);
    const tag = st.test ? `<span class="tag ${st.test}">${esc(testName(st.test))}</span>` : "";
    let button = "";
    if (st.id !== "results") {
      const label = st.status === "todo" ? "Start" : "Run again";
      button = `<button class="${st.status === "todo" && !st.blocked ? "primary" : ""}" data-run="${st.id}" ${busy || st.blocked ? "disabled" : ""}>${label}</button>`;
    }
    let extra = "";
    if (st.id === "calib-start" && S.session.recordings["calib-start"]) {
      extra = `<div class="floor">Board lay flat at <input id="floor" type="number" step="0.5" min="1" value="${S.session.floor_seconds}"> s into the recording</div>`;
    }
    html += `<div class="step ${status} ${selected === st.id ? "selected" : ""}" data-select="${st.id}">
      <div class="num">${status === "ok" ? "✓" : status === "problem" ? "!" : n}</div>
      <div><div class="step-title">${esc(st.title)}${tag}</div>
        ${st.summary ? `<div class="step-sum">${esc(st.summary)}</div>` : ""}
        ${st.blocked && st.status === "todo" ? `<div class="step-blocked">${esc(st.blocked)}</div>` : ""}${extra}</div>
      <div class="step-side"><span class="pill ${status}">${pillText}</span>${button}</div></div>`;
  }
  const el = $("steps");
  if (document.activeElement && document.activeElement.id === "floor") return;   // don't disturb typing
  setHTML(el, html);
}

function renderPanel() {
  const job = S.job;
  const st = S.steps.find((x) => x.id === selected);
  let html;
  if (job && (job.running || job.step === selected)) html = jobHTML(job);
  else html = `<div class="card instructions"><h2>${esc(st.title)}${st.test ? ` <span class="tag ${st.test}">${esc(testName(st.test))}</span>` : ""}</h2>
      ${instructions(st)}${st.status !== "todo" ? previousResult(st) : ""}
      ${st.id !== "results" ? `<div class="actions"><button class="primary big" data-run="${st.id}" ${st.blocked ? "disabled" : ""}>${st.status === "todo" ? "Start" : "Run again"}</button></div>` : ""}
      ${st.blocked ? `<p class="hint">${esc(st.blocked)}</p>` : ""}
      ${st.test && !S.session.recordings[st.test] && S.session.tests.length > 1
        ? `<p class="hint">Not doing the ${esc(testName(st.test))} today? <button class="ghost small" data-remove-test="${st.test}">Take it out of this session</button></p>` : ""}</div>`;
  setHTML($("panel"), html);
  const out = document.querySelector("#panel pre.output");
  if (out) out.scrollTop = out.scrollHeight;
}

function previousResult(st) {
  return `<div class="result ${st.status}"><b>${esc(STATUS_TEXT[st.status])}</b>${st.summary ? `: ${esc(st.summary)}` : ""}
    ${st.details && st.details.length ? `<ul>${st.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}</div>`;
}

function jobHTML(job) {
  let body = "";
  const kind = job.kind;
  if (job.running && kind === "aim") {
    body = `<p class="cue">The live view is open in its own window. Aim the cameras, lock the tripods, then close it.</p>
      <button class="danger big" data-stop>Close live view</button>`;
  } else if (job.running && kind === "record" && !job.test) {
    body = calibrationHTML(job);
  } else if (job.running && kind === "record" && job.test) {
    body = recordingHTML(job);
  } else if (job.running && kind === "process") {
    body = processHTML(job);
  } else if (job.running) {
    body = `<p class="cue">${esc(job.label)}…</p><div class="hint">Running for ${mmss(job.elapsed)}.</div>
      <button data-stop>Stop</button>`;
  } else {
    const next = nextStep(job.step);
    body = `<div class="result ${job.status}"><b>${esc(STATUS_TEXT[job.status] || job.status)}</b>
      ${job.results.map((r) => `<div>${esc(r.summary)}</div>${r.details.length ? `<ul>${r.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}`).join("")}</div>
      ${job.status === "problem" ? `<p>Fix what it says, then <button data-run="${job.step}">Run again</button></p>` : ""}
      ${next ? `<div class="actions"><button class="primary big" data-select-step="${next.id}">Next: ${esc(next.title)}</button></div>` : ""}
      ${job.step === "results" || job.step === "process" ? resultsHTML() : ""}`;
  }
  const out = `<details ${showOutput ? "open" : ""} id="out-toggle"><summary>Show the program's output</summary>
    <pre class="output">${esc(job.lines.join("\n"))}</pre></details>`;
  return `<div class="card"><h2>${esc(job.title)}${job.test ? ` <span class="tag ${job.test}">${esc(testName(job.test))}</span>` : ""}</h2>${body}${out}</div>`;
}

function calibrationHTML(job) {
  const cal = S.app.calibration_seconds, flat = S.app.flat_at;
  if (job.recording_elapsed == null) return `<p class="cue">Starting the cameras… recording begins in a few seconds.</p><button data-stop>Stop</button>`;
  const t = job.recording_elapsed;
  const flatNow = t >= flat - 2;
  if (flatNow && !beeped.has(job.step + job.recording_folder)) { beeped.add(job.step + job.recording_folder); beep(); }
  return `<div class="timer">${mmss(t)} <span class="hint">of ${mmss(cal)}</span></div>
    <div class="bar"><div style="width:${Math.min(100, (100 * t) / cal)}%"></div></div>
    ${flatNow ? `<div class="cue flat">Lay the board FLAT ${flatPlace()} now and leave it there.</div>`
      : `<div class="cue">Move the board slowly: near and far, high and low, tilting it, printed side to the cameras.</div>`}
    <button data-stop>Stop early</button>`;
}

function recordingHTML(job) {
  const test = job.test, p = P[test];
  const marks = S.session.marks[test] || [];
  const arm = S.session.arm[test] || "";
  const armMarks = marks.filter((m) => m.arm === arm);     // each arm goes through the items separately
  const markedAt = {};
  armMarks.forEach((m) => { markedAt[m.item] = m.seconds; });
  const last = marks.length && marks[marks.length - 1].arm === arm ? marks[marks.length - 1].item : null;
  const nextItem = nextUnmarked(test, armMarks);
  const live = job.recording_elapsed != null;
  const armBtn = (a, label) => `<button class="${arm === a ? "on" : ""}" data-arm="${a}" data-test="${test}">${label}</button>`;
  let items = "", section = "";
  for (const it of p.items) {
    if (it.section !== section) { section = it.section; items += `<div class="section-name">${esc(section)}</div>`; }
    const cls = it.id === last ? "current" : markedAt[it.id] != null ? "done" : "";
    items += `<button class="item ${cls}" data-mark="${it.id}" data-test="${test}" ${live ? "" : "disabled"}>
      <span>${esc(it.name)}</span><span class="t">${markedAt[it.id] != null ? mmss(markedAt[it.id]) : ""}</span></button>`;
  }
  return `<div class="timer">${live ? mmss(job.recording_elapsed) : "…"}</div>
    ${live ? "" : `<p class="hint">Starting the cameras… recording begins in a few seconds.</p>`}
    <div class="marks-head"><span>Arm being tested:</span><span class="seg">${armBtn("left", "Left")} ${armBtn("right", "Right")} ${armBtn("both", "Both")}</span>
      ${arm ? `<span class="hint">Switching arm starts the item list again for that arm.</span>` : `<span class="hint">Set the arm before the first item.</span>`}</div>
    <div class="next-row">
      <button class="primary big" data-mark="${nextItem ? nextItem.id : ""}" data-test="${test}" ${live && nextItem ? "" : "disabled"}>Next item: ${nextItem ? esc(nextItem.name) : "all marked"}</button>
      <button data-mark="break" data-test="${test}" ${live ? "" : "disabled"}>Break</button>
      <button data-undo="${test}" ${live && marks.length ? "" : "disabled"}>Undo</button></div>
    <div class="items">${items}</div>
    <div class="actions"><button class="danger big" data-stop>Stop recording</button></div>`;
}

function nextUnmarked(test, marks) {
  const items = P[test].items;
  const done = new Set(marks.map((m) => m.item));
  const lastReal = [...marks].reverse().find((m) => m.item !== "break");
  const start = lastReal ? items.findIndex((i) => i.id === lastReal.item) + 1 : 0;
  return items.slice(start).find((i) => !done.has(i.id)) || items.find((i) => !done.has(i.id)) || null;
}

function processHTML(job) {
  const cams = Object.entries(job.progress || {});
  const left = cams.length ? Math.max(...cams.map(([, v]) => v.min_left)) : null;
  return `<p class="cue">${esc(job.label)}</p>
    ${job.stage ? `<div class="hint">${esc(job.stage)}</div>` : ""}
    ${cams.map(([cam, v]) => `<div class="progress-row"><span>${esc(cam)}</span>
      <div class="bar"><div style="width:${(100 * v.done) / v.total}%"></div></div>
      <span>${v.done}/${v.total}</span></div>`).join("")}
    ${left != null ? `<p>About <b>${left} min</b> left for this test. Running ${mmss(job.elapsed)} so far.</p>` : `<p class="hint">Running ${mmss(job.elapsed)}.</p>`}
    <button data-stop data-confirm="Stop processing? Run this step again later and it carries on where it stopped.">Stop</button>`;
}

function nextStep(after) {
  const i = S.steps.findIndex((x) => x.id === after);
  return S.steps.slice(i + 1).find((x) => x.status === "todo" && !x.blocked) || null;
}

// ------------------------------------------------------------------ clicks and keys
document.addEventListener("click", (e) => {
  const b = e.target.closest("button, .step, summary");
  if (!b) return;
  if (b.tagName === "SUMMARY") { setTimeout(() => { showOutput = $("out-toggle")?.open; }, 0); return; }
  const d = b.dataset;
  if (d.run) {
    e.stopPropagation(); audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    selected = d.run; api("run", { step: d.run });
  } else if (d.stop !== undefined) {
    if (d.confirm && !confirm(d.confirm)) return;
    api("stop");
  } else if (d.mark !== undefined && d.mark) {
    api("mark", { test: d.test, item: d.mark });
  } else if (d.undo) {
    api("undo_mark", { test: d.undo });
  } else if (d.addTest) {
    selected = `record-${d.addTest}`; api("test", { test: d.addTest, include: true });
  } else if (d.removeTest) {
    selected = null; api("test", { test: d.removeTest, include: false });
  } else if (d.arm) {
    api("arm", { test: d.test, arm: d.arm });
  } else if (d.open) {
    api("open", { what: d.open, test: d.test });
  } else if (d.resume) {
    selected = null; api("session_resume", { key: d.resume });
  } else if (d.selectStep) {
    selected = d.selectStep; render();
  } else if (d.select && !(S.job && S.job.running)) {
    selected = d.select; render();
  }
});

document.addEventListener("change", (e) => {
  if (e.target.id === "floor") api("floor", { seconds: e.target.value });
});

document.addEventListener("keydown", (e) => {
  const job = S && S.job;
  if (!job || !job.running || job.kind !== "record" || !job.test || job.recording_elapsed == null) return;
  if (["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (e.code === "Space" || e.key === "n") {
    e.preventDefault();
    const arm = S.session.arm[job.test] || "";
    const it = nextUnmarked(job.test, (S.session.marks[job.test] || []).filter((m) => m.arm === arm));
    if (it) api("mark", { test: job.test, item: it.id });
  } else if (e.key === "b") {
    api("mark", { test: job.test, item: "break" });
  }
});

$("btn-switch").onclick = () => {
  if (S.job && S.job.running) { toast("Wait for the current step to finish, or stop it first."); return; }
  selected = null; $("start").dataset.drawn = ""; api("session_close");
};
$("btn-guide").onclick = () => window.open("/static/guide.html", "_blank");

(async () => {
  P = await (await fetch("/api/protocols")).json();
  await poll();
  setInterval(poll, 700);
})();
