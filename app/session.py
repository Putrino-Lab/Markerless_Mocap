"""What a session is, which steps it has, what each step runs, and how each step's output
becomes a verdict. No web code here, so it can be tested on its own.

A session is one participant's visit on one day. It's saved as JSON in
Documents\\mocap-work\\sessions\\<date>_<study id>-v<visit>.json after every change, with
a log of every command and its full output next to it (.log). Anyone can open the app,
pick the session, and carry on where it stopped.
"""
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protocols  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
WORK_DIR = Path.home() / "Documents" / "mocap-work"
CALIBRATION_SECONDS = 90                  # each calibration recording; the board lies flat for the last 5 s
ORDER = {"ok": 0, "check": 1, "problem": 2}

ID_RULE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,23}$")


class Settings:
    def __init__(self, work_dir=WORK_DIR, simulate=0, fake_dir=None, direct=None,
                 capture_env="mocap-capture", process_env="mocap-process", calibration_seconds=CALIBRATION_SECONDS,
                 preview=True):
        self.work_dir = Path(work_dir)
        self.preview = preview                      # False only for tests without a screen
        self.calibration_seconds = calibration_seconds
        self.flat_at = calibration_seconds - 3      # the middle of the last 5 s, when the board lies flat
        self.recordings_dir = self.work_dir / "recordings"
        self.sessions_dir = self.work_dir / "sessions"
        self.simulate = int(simulate)
        self.fake_dir = Path(fake_dir) if fake_dir else None
        # direct = run scripts with this Python instead of activating the conda environments
        self.direct = (os.name != "nt") if direct is None else direct
        self.capture_env, self.process_env = capture_env, process_env


# ---------------------------------------------------------------- the session record

def check_id(study_id):
    """None if fine, else what's wrong. Recordings are named by study ID, so no names or MRNs."""
    s = (study_id or "").strip()
    if not ID_RULE.match(s):
        return "Use the study ID: letters, numbers and dashes only (for example P001), up to 24 characters."
    if s.isdigit() and len(s) >= 6:
        return "That looks like an MRN. Use the study ID instead (for example P001), never an MRN or a name."
    return None


def session_key(study_id, visit, day=None):
    return f"{day or datetime.now():%Y-%m-%d}_{study_id}-v{int(visit)}"


def new_session(settings, study_id, visit, tests, operator=""):
    problem = check_id(study_id)
    if problem:
        raise ValueError(problem)
    tests = [t for t in tests if t in protocols.PROTOCOLS]
    if not tests:
        raise ValueError("Pick at least one test (ARAT or FMA-UE).")
    key = session_key(study_id.strip(), visit)
    path = settings.sessions_dir / f"{key}.json"
    if path.exists():                       # same participant, visit and day: carry on with it
        state = load(path)
        for t in tests:
            if t not in state["tests"]:
                state["tests"].append(t)
        save(settings, state)
        return state
    state = dict(version=1, key=key, study_id=study_id.strip(), visit=int(visit), date=key[:10],
                 operator=operator.strip()[:12], tests=tests, code_version=code_version(),
                 created=now(), updated=now(), floor_seconds=float(settings.flat_at), recordings={},
                 previous_recordings=[], calibrated={}, calibration_used=None, steps={}, marks={},
                 arm={t: "" for t in tests})
    save(settings, state)
    return state


def set_test(settings, state, test, include):
    """Add a test to the session (the ARAT is optional and often added on the day), or take
    out one that hasn't been recorded."""
    if test not in protocols.PROTOCOLS:
        raise ValueError(f"No test called {test}.")
    name = protocols.PROTOCOLS[test]["name"]
    if include:
        if test not in state["tests"]:
            state["tests"].append(test)
            state["arm"].setdefault(test, "")
    elif test in state["tests"]:
        if test in state["recordings"]:
            raise ValueError(f"The {name} is already recorded, so it stays in this session.")
        if len(state["tests"]) == 1:
            raise ValueError("A session needs at least one test.")
        state["tests"].remove(test)
        state["steps"].pop(f"record-{test}", None)
    save(settings, state)
    return state


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(settings, state):
    settings.sessions_dir.mkdir(parents=True, exist_ok=True)
    state["updated"] = now()
    path = settings.sessions_dir / f"{state['key']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def recent_sessions(settings, limit=15):
    out = []
    for p in sorted(settings.sessions_dir.glob("*.json"), reverse=True)[:limit]:
        try:
            s = load(p)
            done = sum(1 for v in s["steps"].values() if v.get("status") in ORDER)
            out.append(dict(key=s["key"], study_id=s["study_id"], visit=s["visit"], date=s["date"],
                            tests=s["tests"], steps_done=done))
        except (OSError, ValueError, KeyError):
            continue
    return out


def log_path(settings, state):
    return settings.sessions_dir / f"{state['key']}.log"


def now():
    return datetime.now().isoformat(timespec="seconds")


def code_version():
    try:
        r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                           timeout=5)
        return r.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def recording_label(state, name):
    """Folder label for a recording: study ID and visit first, e.g. P001-v1_arat."""
    return f"{state['study_id']}-v{state['visit']}_{name}"


# ---------------------------------------------------------------- the steps

def steps(state):
    """Every step of this session, in order, with whether it can run now."""
    rec = state["recordings"]
    tests = state["tests"]
    s = [("cameras", "before", "Check the cameras", None),
         ("aim", "before", "Aim the cameras (live view)", None),
         ("calib-start", "with", "Start calibration", None)]
    s += [(f"record-{t}", "with", f"Record the {protocols.PROTOCOLS[t]['name']}", t) for t in tests]
    s += [("calib-end", "with", "End calibration", None),
          ("calibrate", "after", "Calibrate the cameras", None),
          ("regions", "after", "Draw boxes around the participant", None),
          ("process", "after", "Process the recordings", None),
          ("results", "after", "See the results", None)]
    have_tests = [t for t in tests if t in rec]
    out = []
    for sid, phase, title, test in s:
        blocked = None
        if sid == "calibrate" and not ({"calib-start", "calib-end"} & set(rec)):
            blocked = "Record a calibration first."
        elif sid == "regions" and not have_tests:
            blocked = "Record a test first."
        elif sid == "process":
            if not have_tests:
                blocked = "Record a test first."
            elif not state.get("calibration_used"):
                blocked = "Calibrate the cameras first."
            elif not any((Path(rec[t]) / "regions.json").exists() for t in have_tests):
                blocked = "Draw the boxes around the participant first."
        elif sid == "results" and not any((Path(rec[t]) / "processed" / "viewer.html").exists() for t in have_tests):
            blocked = "Process the recordings first."
        info = state["steps"].get(sid, {})
        out.append(dict(id=sid, phase=phase, title=title, test=test, blocked=blocked,
                        status=info.get("status", "todo"), summary=info.get("summary", ""),
                        details=info.get("details", []), finished=info.get("finished")))
    return out


def commands(settings, state, step_id, stop_file):
    """The commands a step runs, in order. '{folder}' in an argument is replaced by the folder the
    step's recording command just saved."""
    rec_dir = str(settings.recordings_dir)
    sim = ["--simulate", str(settings.simulate)] if settings.simulate else []
    if not settings.preview:
        sim.append("--no-preview")
    rec = state["recordings"]

    def record(name, seconds=None):
        args = ["--label", recording_label(state, name), "--out", rec_dir, "--stop-file", str(stop_file)] + sim
        if seconds:
            args += ["--seconds", str(seconds)]
        return [dict(env="capture", script="acquisition/record_session.py", args=args, parse="record", name=name,
                     label=f"Recording {name}"),
                dict(env="capture", script="acquisition/check_session.py", args=["{folder}"], parse="check_session",
                     name=name, label="Checking the recording")]

    if step_id == "cameras":
        return [dict(env="capture", script="acquisition/check_devices.py", args=[], parse="check_devices",
                     label="Looking for the cameras")]
    if step_id == "aim":
        return [dict(env="capture", script="acquisition/record_session.py",
                     args=["--aim", "--out", rec_dir, "--stop-file", str(stop_file)] + sim, parse="aim",
                     label="Live view")]
    if step_id in ("calib-start", "calib-end"):
        return record(step_id, settings.calibration_seconds)
    if step_id.startswith("record-"):
        return record(step_id[len("record-"):])
    if step_id == "calibrate":
        cmds = []
        if "calib-end" in rec:
            cmds.append(dict(env="process", script="processing/calibrate.py", args=[rec["calib-end"]],
                             parse="calibrate", name="calib-end", label="Calibrating from the end calibration"))
        if "calib-start" in rec:
            args = [rec["calib-start"]]
            if state.get("floor_seconds"):
                args += ["--floor", f"{float(state['floor_seconds']):g}"]
            if "calib-end" in rec:
                args += ["--compare", rec["calib-end"]]
            cmds.append(dict(env="process", script="processing/calibrate.py", args=args, parse="calibrate",
                             name="calib-start", label="Calibrating from the start calibration"))
        return cmds
    if step_id == "regions":
        first = next(t for t in state["tests"] if t in rec)
        return [dict(env="process", script="processing/pick_regions.py", args=[rec[first]], parse="regions",
                     name=first, label="Drawing the boxes (in the window that opens)")]
    if step_id == "process":
        cmds = []
        for t in state["tests"]:
            if t in rec:
                name = protocols.PROTOCOLS[t]["name"]
                cmds.append(dict(env="process", script="processing/process_recording.py",
                                 args=[rec[t], "--calibration", state["calibration_used"]], parse="process", name=t,
                                 label=f"Processing the {name} (MediaPipe takes a while)"))
                cmds.append(dict(env="process", script="processing/check_tracking.py",
                                 args=[str(Path(rec[t]) / "processed")], parse="check_tracking", name=t,
                                 label=f"Checking the {name} tracking"))
        return cmds
    return []


def adjust(cmd, results, folder):
    """Fill in or skip a command given what the step's earlier commands did; None = skip it."""
    args = list(cmd["args"])
    if "{folder}" in args:
        if not folder:
            return None                     # nothing was recorded, so nothing to check
        args = [folder if a == "{folder}" else a for a in args]
    if cmd["parse"] == "calibrate" and "--compare" in args:
        if not any((r["updates"].get("calibrated") or {}).get("calib-end") for r in results):
            i = args.index("--compare")     # the end calibration failed: nothing to compare with
            args = args[:i] + args[i + 2:]
    if cmd["parse"] == "check_tracking" and results and results[-1]["status"] == "problem":
        return None                         # its processing failed
    return dict(cmd, args=args)


def command_line(settings, cmd):
    """What to hand to subprocess.Popen for one command: (args, shell)."""
    script = settings.fake_dir / Path(cmd["script"]).name if settings.fake_dir else None
    if script is None or not script.exists():
        script = REPO / cmd["script"]
    if settings.direct:
        return [sys.executable, "-u", str(script)] + [str(a) for a in cmd["args"]], False
    env = settings.capture_env if cmd["env"] == "capture" else settings.process_env
    activate = conda_root() / "Scripts" / "activate.bat"
    inner = f'call "{activate}" {env} && python -u "{script}" ' + subprocess.list2cmdline([str(a) for a in cmd["args"]])
    return f'cmd.exe /d /s /c "{inner}"', False       # a string: handed to cmd.exe exactly as written


def conda_root():
    """The Miniforge/Anaconda folder that holds the mocap environments (Windows)."""
    cands = []
    if os.environ.get("CONDA_EXE"):
        cands.append(Path(os.environ["CONDA_EXE"]).parent.parent)
    prefix = Path(sys.prefix)
    cands.append(prefix.parent.parent if prefix.parent.name == "envs" else prefix)
    home = Path.home()
    cands += [home / "miniforge3", home / "anaconda3", home / "miniconda3", Path("C:/ProgramData/miniforge3")]
    for c in cands:
        if (c / "Scripts" / "activate.bat").exists():
            return c
    raise RuntimeError("Can't find Miniforge (no Scripts\\activate.bat). Install it as in envs/README, "
                       "or start the app from a Miniforge Prompt.")


# ---------------------------------------------------------------- reading the output

def worst(*statuses):
    return max((s for s in statuses if s in ORDER), key=ORDER.get, default="ok")


def verdict(status, summary, details=(), **updates):
    return dict(status=status, summary=summary, details=list(details), updates=updates)


def parse(kind, text, rc, cmd=None, state=None):
    return PARSERS[kind](text, rc, cmd or {}, state or {})


def _tail(text, n=6):
    return [ln for ln in text.strip().splitlines() if ln.strip()][-n:]


def parse_check_devices(text, rc, cmd, state):
    m = re.search(r"Cameras found: (\d+)", text)
    found = re.findall(r"^\s+(cam\d+|UNLABELED)\s+(.+?) \| SN", text, re.M)
    notes = [ln.strip() for ln in text.splitlines()
             if any(w in ln for w in ("WARNING", "couldn't open", "New camera", "Registered as", "isn't installed"))]
    if rc != 0 or not m or int(m.group(1)) == 0:
        return verdict("problem", "No cameras found. Check each camera's power and USB cable.", _tail(text))
    names = ", ".join(f"{lab} ({model.strip()})" for lab, model in found)
    status = "check" if notes else "ok"
    return verdict(status, f"{m.group(1)} cameras: {names}", notes)


def parse_aim(text, rc, cmd, state):
    if "Aiming done" in text or rc == 0:
        return verdict("ok", "Live view closed.")
    return verdict("problem", "The live view didn't start.", _tail(text))


def parse_record(text, rc, cmd, state):
    saved = re.search(r"^Saved (.+?)\s*$", text, re.M)
    if not saved:
        return verdict("problem", "Nothing was recorded.", _tail(text))
    folder = saved.group(1).strip()
    lines = re.findall(r"^\s+(cam\d+: \d+ frames in [\d.]+ s \([\d.]+ fps\))", text, re.M)
    status = "check" if "STOPPED:" in text else "ok"
    return verdict(status, f"Saved {Path(folder).name}", lines + [ln for ln in _tail(text, 3) if "STOPPED" in ln],
                   folder=folder, recording=cmd.get("name"))


def parse_check_session(text, rc, cmd, state):
    if rc != 0 or "Overall:" not in text:
        return verdict("problem", "Couldn't check the recording.", _tail(text))
    cams, cur = [], None
    for ln in text.splitlines():
        m = re.match(r"^(\S+) \((.+)\)\s*$", ln)
        if m and not ln.startswith(" "):
            cur = dict(name=m.group(1))
            cams.append(cur)
            continue
        if cur is None:
            continue
        m = re.search(r"Frames: (\d+) over ([\d.]+) s -> ([\d.]+) fps", ln)
        if m:
            cur.update(frames=int(m.group(1)), fps=float(m.group(3)))
        m = re.search(r"Dropped frames: (\d+)", ln)
        if m:
            cur["dropped"] = int(m.group(1))
        m = re.search(r"Video file: (\S+)", ln)
        if m:
            cur["video_ok"] = m.group(1) == "OK"
    status, parts, details = "ok", [], []
    for c in cams:
        fps, frames, drop = c.get("fps", 0), max(c.get("frames", 0), 1), c.get("dropped", 0)
        pct = 100 * drop / frames
        if not c.get("video_ok", False) or fps < 28 or pct > 5:
            s = "problem"
        elif fps < 29.5 or pct > 1:
            s = "check"
        else:
            s = "ok"
        status = worst(status, s)
        parts.append(f"{c['name']} {fps:.1f} fps, {drop} dropped" + (f" ({pct:.1f}%)" if drop else ""))
    for a, b, p95 in re.findall(r"^\s+(\S+) vs (\S+): .*95th percentile ([\d.]+) ms", text, re.M):
        if float(p95) > 25:
            status = worst(status, "check")
            details.append(f"{a} and {b} are up to {float(p95):.0f} ms apart (should be under 17 ms)")
    if not cams:
        return verdict("problem", "Couldn't read the check.", _tail(text))
    if status == "problem":
        details.insert(0, "A camera dropped too many frames. Record this again; if it repeats, see the "
                          "troubleshooting table in docs/session_day.md.")
    elif status == "check":
        details.insert(0, "Usable. A few dropped frames are filled in during processing.")
    return verdict(status, " · ".join(parts), details)


def parse_calibrate(text, rc, cmd, state):
    which = cmd.get("name", "calibration")
    errs = [(c, float(e)) for c, e, _ in re.findall(r"^\s+(cam\d+)\s+([\d.]+) px\s+board in (\d+) views", text, re.M)]
    if rc != 0 or not errs:
        return verdict("problem", f"{which}: calibration failed.", _tail(text), calibrated={which: None})
    cam, err = max(errs, key=lambda x: x[1])
    status = "ok" if err <= 1.5 else "check" if err <= 2.0 else "problem"
    details = [f"Leftover error: " + ", ".join(f"{c} {e:.2f} px" for c, e in errs) +
               " (under 1 px good, 1-2 px usable, over 2 px record again)"]
    sq = re.search(r"Board squares measured in 3D: ([\d.]+) mm \(SD ([\d.]+) mm.*true size ([\d.]+) mm", text, re.S)
    if sq:
        size, true = float(sq.group(1)), float(sq.group(3))
        off = abs(size - true) / true
        status = worst(status, "ok" if off <= 0.01 else "check" if off <= 0.03 else "problem")
        details.append(f"Board squares measured at {size:.1f} mm (true {true:.0f} mm)")
    moved = re.findall(r"^\s+(cam\d+): turned ([\d.]+) deg, moved ([\d.]+) mm", text, re.M)
    if moved:
        bumped = [c for c, deg, mm in moved if float(deg) > 1 or float(mm) > 20]
        details.append("Compared with the end calibration: " +
                       ", ".join(f"{c} {float(d):.2f}° / {float(m):.0f} mm" for c, d, m in moved))
        if bumped:
            status = worst(status, "check")
            details.append(f"{', '.join(bumped)} moved during the session. Recordings made after it moved fit "
                           "the end calibration better.")
    if "the table is the reference" in text:
        heights = [(c, float(z)) for c, x, y, z in
                   re.findall(r"^\s+(cam\d+)\s+at \(\s*(-?[\d.]+),\s*(-?[\d.]+),\s*(-?[\d.]+)\)", text, re.M)]
        odd = [c for c, z in heights if not 100 <= z <= 3000]
        if odd:
            status = worst(status, "check")
            details.append("Camera heights above the flat board look wrong: the board may not have been flat at the "
                           "time used. Change the 'board flat at' second and calibrate again.")
        elif heights:
            details.append("Camera heights above the flat board: " + ", ".join(f"{c} {z:.0f} mm" for c, z in heights))
    summary = f"{'Start' if which == 'calib-start' else 'End'} calibration: worst {err:.2f} px ({cam})"
    return verdict(status, summary, details, calibrated={which: status})


def parse_regions(text, rc, cmd, state):
    boxes = re.findall(r"^\s+(cam\d+): (box .+|whole picture)\s*$", text, re.M)
    if rc != 0 or not boxes:
        return verdict("problem", "The boxes weren't saved.", _tail(text))
    whole = [c for c, b in boxes if b.startswith("whole")]
    if whole:
        return verdict("check", f"No box for {', '.join(whole)}: MediaPipe may follow other people there.",
                       [f"{c}: {b}" for c, b in boxes], regions_from=cmd.get("args", [None])[0])
    return verdict("ok", f"Boxes saved for {len(boxes)} cameras", [f"{c}: {b}" for c, b in boxes],
                   regions_from=cmd.get("args", [None])[0])


def parse_process(text, rc, cmd, state):
    name = protocols.PROTOCOLS.get(cmd.get("name"), {}).get("name", cmd.get("name", ""))
    if rc != 0:
        return verdict("problem", f"{name}: processing stopped. Run this step again to carry on.", _tail(text, 8))
    folder = Path(cmd["args"][0]) / "processed"
    r, l = arm_coverage(folder)
    cov = "" if r is None else f": right arm in 3D {100 * r:.0f}% of frames, left arm {100 * l:.0f}%"
    return verdict("ok", f"{name} processed{cov}", [])


def parse_check_tracking(text, rc, cmd, state):
    name = protocols.PROTOCOLS.get(cmd.get("name"), {}).get("name", cmd.get("name", ""))
    if rc != 0 or "Overall:" not in text:
        return verdict("problem", f"{name}: couldn't check the tracking.", _tail(text))
    arrows = [ln.strip()[3:] for ln in text.splitlines() if ln.strip().startswith("-> ")]
    if "Overall: OK" in text:
        return verdict("ok", f"{name}: the cameras agree", arrows)
    return verdict("check", f"{name}: some cameras disagree; look at tracking_check.txt and the viewer", arrows)


PARSERS = dict(check_devices=parse_check_devices, aim=parse_aim, record=parse_record,
               check_session=parse_check_session, calibrate=parse_calibrate, regions=parse_regions,
               process=parse_process, check_tracking=parse_check_tracking)

PROGRESS = re.compile(r"(cam\d+): (\d+)/(\d+) frames \(([\d.]+) per s, about (\d+) min left\)")
STAGE = re.compile(r"^\[(\d)/(\d)\] (.+)$")


def arm_coverage(processed):
    path = Path(processed) / "quality.csv"
    if not path.exists():
        return None, None
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or "R_arm_3d" not in rows[0]:
        return None, None
    return tuple(sum(int(r[k]) for r in rows) / len(rows) for k in ("R_arm_3d", "L_arm_3d"))


# ---------------------------------------------------------------- applying a step's results

def apply(settings, state, step_id, results):
    """Fold the verdicts of a step's commands into the session and do the follow-up file work."""
    status = worst(*(r["status"] for r in results)) if results else "problem"
    for r in results:
        u = r["updates"]
        if u.get("folder") and u.get("recording"):
            name = u["recording"]
            old = state["recordings"].get(name)
            if old and old != u["folder"]:
                state["previous_recordings"].append(dict(name=name, path=old, replaced=now()))
            state["recordings"][name] = u["folder"]
            if name == "calib-start":
                state["floor_seconds"] = float(settings.flat_at)
            if name in protocols.PROTOCOLS:
                write_marks(state, name)
        for which, st in (u.get("calibrated") or {}).items():
            state["calibrated"][which] = st
        if u.get("regions_from"):
            share_regions(state, Path(u["regions_from"]))
    if step_id == "calibrate":
        state["calibration_used"] = choose_calibration(state)
        if state["calibration_used"] is None:
            status = "problem"
    state["steps"][step_id] = dict(status=status, finished=now(),
                                   summary=" · ".join(r["summary"] for r in results if r["summary"]),
                                   details=[d for r in results for d in r["details"]])
    save(settings, state)
    return status


def choose_calibration(state):
    """The start calibration (it sets the floor) unless it failed; then the end one."""
    cal, rec = state["calibrated"], state["recordings"]
    for which in ("calib-start", "calib-end"):
        if cal.get(which) in ("ok", "check") and which in rec:
            return rec[which]
    return None


def share_regions(state, source_folder):
    """The cameras don't move during a session, so every test recording uses the same boxes."""
    src = Path(source_folder) / "regions.json"
    if not src.exists():
        return
    for t in state["tests"]:
        dst_dir = state["recordings"].get(t)
        if dst_dir and Path(dst_dir) != Path(source_folder) and Path(dst_dir).exists():
            shutil.copyfile(src, Path(dst_dir) / "regions.json")


def add_mark(state, test, item_id, seconds, unix_time):
    it = protocols.item(test, item_id)
    mark = dict(item=it[0], section=it[1], name=it[2], arm=state["arm"].get(test, ""), seconds=round(seconds, 2),
                clock=datetime.fromtimestamp(unix_time).isoformat(timespec="milliseconds"),
                unix_time=round(unix_time, 3))
    state["marks"].setdefault(test, []).append(mark)
    return mark


def write_marks(state, test, folder=None):
    """item_marks.csv in the test's recording folder: when each item started, in seconds from the start
    of the recording and as clock time (which matches the frame timestamps)."""
    folder = folder or state["recordings"].get(test)
    if not folder or not Path(folder).exists():
        return None
    path = Path(folder) / "item_marks.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["test", "arm", "item_id", "section", "item", "seconds_from_start", "clock_time", "unix_time"])
        for m in state["marks"].get(test, []):
            w.writerow([protocols.PROTOCOLS[test]["name"], m["arm"], m["item"], m["section"], m["name"],
                        f"{m['seconds']:.2f}", m["clock"], f"{m['unix_time']:.3f}"])
    return path
