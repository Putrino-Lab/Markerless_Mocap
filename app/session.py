"""What a session is, which steps it has, what each step runs, and how each step's output
becomes a verdict. No web code here, so it can be tested on its own.

A session is one participant's visit on one day. It's saved as JSON in
Documents\\mocap-work\\sessions\\<date>_<study id>-v<visit>.json after every change, with
a log of every command and its full output next to it (.log). Anyone can open the app,
pick the session, and carry on where it stopped.

Each test (FMA-UE, ARAT) is recorded task by task. Every Start/Stop of a task saves one
take: an ordinary recording folder under
    recordings\\<date>_<study id>-v<visit>_<test>\\takes\\<date>_<time>_<R|L>_<task>_t<n>\\
A task can have several takes; each take has its own scores, and a take can be discarded
(its files are kept, but it is left out of processing, the export and the totals). The
totals use each item's best score among the kept takes. The test folder also holds
assessment.json and scores.csv, rewritten after every change, and each take folder a
take.json with its labels.

The participant's name, if entered, is kept only in participant_key.csv in the mocap-work
folder, which links names to study IDs. It never goes into a folder name, a recording,
the session file or the export: those use the study ID.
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
VERSION = 2

ID_RULE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,23}$")
SEXES = ("female", "male", "other", "")
SIDES = ("left", "right", "both", "neither", "")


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
        self.key_file = self.work_dir / "participant_key.csv"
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


def clean_patient(fields):
    """Age, sex, condition and affected side, checked. No name: that goes in the key file only."""
    f = fields or {}
    age = str(f.get("age", "")).strip()
    if age:
        if not age.isdigit() or not 0 < int(age) < 120:
            raise ValueError("Age in whole years, e.g. 54.")
        age = int(age)
    else:
        age = None
    sex = str(f.get("sex", "")).strip().lower()
    if sex not in SEXES:
        raise ValueError("Sex: female, male or other.")
    side = str(f.get("affected_side", "")).strip().lower()
    if side not in SIDES:
        raise ValueError("Affected side: left, right, both or neither.")
    condition = " ".join(str(f.get("condition", "")).split())[:80]
    return dict(age=age, sex=sex, condition=condition, affected_side=side)


def session_key(study_id, visit, day=None):
    return f"{day or datetime.now():%Y-%m-%d}_{study_id}-v{int(visit)}"


def new_session(settings, study_id, visit, tests, operator="", patient=None, name=""):
    problem = check_id(study_id)
    if problem:
        raise ValueError(problem)
    tests = [t for t in tests if t in protocols.PROTOCOLS]
    if not tests:
        raise ValueError("Pick at least one test (FMA-UE or ARAT).")
    info = clean_patient(patient)
    study_id = study_id.strip()
    check_name(settings, study_id, name)
    key = session_key(study_id, visit)
    path = settings.sessions_dir / f"{key}.json"
    if path.exists():                       # same participant, visit and day: carry on with it
        state = migrate(load(path))
        for t in tests:
            if t not in state["tests"]:
                state["tests"].append(t)
                state["arm"].setdefault(t, default_arm(state))
        if any(v not in (None, "") for v in info.values()):
            state["patient"] = info
        save(settings, state)
        set_name(settings, study_id, name)
        return state
    state = dict(version=VERSION, key=key, study_id=study_id, visit=int(visit), date=key[:10],
                 operator=operator.strip()[:12], tests=tests, code_version=code_version(), patient=info,
                 created=now(), updated=now(), floor_seconds=float(settings.flat_at), recordings={},
                 previous_recordings=[], calibrated={}, calibration_used=None, regions_from=None, steps={},
                 arm={}, assessments={})
    for t in tests:
        state["arm"][t] = default_arm(state)
    save(settings, state)
    set_name(settings, study_id, name)
    return state


def default_arm(state):
    side = (state.get("patient") or {}).get("affected_side")
    return side if side in ("left", "right") else ""


def set_patient(settings, state, fields, name=None):
    state["patient"] = clean_patient(fields)
    if name is not None:
        check_name(settings, state["study_id"], name)
        set_name(settings, state["study_id"], name)
    for t in state["tests"]:
        if not state["arm"].get(t):
            state["arm"][t] = default_arm(state)
    save(settings, state)
    write_assessment_files(settings, state)
    return state


def migrate(state):
    """Open a session saved by the older app (one continuous recording per test): each test's
    recording becomes one take of a task called 'whole', so it's processed and exported like the rest."""
    if state.get("version", 1) >= VERSION:
        return state
    state["version"] = VERSION
    state.setdefault("patient", clean_patient({}))
    state.setdefault("regions_from", None)
    state.setdefault("assessments", {})
    for t in state["tests"]:
        rec = state["recordings"].pop(t, None)
        a = state["assessments"].setdefault(t, dict(folder=str(Path(rec).parent) if rec else None, takes=[]))
        if rec:
            arm = state["arm"].get(t) or "right"
            a["takes"].append(dict(id=f"{arm[0].upper()}_whole_t1", test=t, task="whole", arm=arm, n=1, folder=rec,
                                   started=None, duration_s=None, status="kept", check="ok", cameras=[], scores={},
                                   note="one continuous recording (older app); item times in item_marks.csv"))
    state["steps"].pop("record-fma-ue", None)
    state["steps"].pop("record-arat", None)
    state.pop("marks", None)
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
            state["arm"].setdefault(test, default_arm(state))
    elif test in state["tests"]:
        if takes(state, test):
            raise ValueError(f"The {name} already has takes or scores, so it stays in this session.")
        if len(state["tests"]) == 1:
            raise ValueError("A session needs at least one test.")
        state["tests"].remove(test)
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
            n_takes = sum(len(a.get("takes", [])) for a in s.get("assessments", {}).values())
            out.append(dict(key=s["key"], study_id=s["study_id"], visit=s["visit"], date=s["date"],
                            tests=s["tests"], steps_done=done, takes=n_takes))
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
    """Folder label for a recording: study ID and visit first, e.g. P001-v1_calib-start."""
    return f"{state['study_id']}-v{state['visit']}_{name}"


# ---------------------------------------------------------------- the participant key (names)

KEY_FIELDS = ["study_id", "name", "added"]


def read_key(settings):
    if not settings.key_file.exists():
        return []
    with open(settings.key_file, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def name_for(settings, study_id):
    rows = [r for r in read_key(settings) if r["study_id"] == study_id]
    return rows[-1]["name"] if rows else ""


def check_name(settings, study_id, name):
    """A name already linked to another study ID is probably a typo in one of them."""
    name = " ".join((name or "").split())
    if not name:
        return
    if len(name) > 80:
        raise ValueError("That name is too long.")
    others = {r["study_id"] for r in read_key(settings) if r["name"].lower() == name.lower()} - {study_id}
    if others:
        raise ValueError(f"{name} is already linked to study ID {', '.join(sorted(others))}. Use that study ID, or "
                         "check the name.")


def set_name(settings, study_id, name):
    """Link a name to a study ID in participant_key.csv (only there)."""
    name = " ".join((name or "").split())
    if not name or name_for(settings, study_id) == name:
        return
    rows = [r for r in read_key(settings) if r["study_id"] != study_id] + [
        dict(study_id=study_id, name=name, added=now())]
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    tmp = settings.key_file.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, KEY_FIELDS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, settings.key_file)


def suggest(settings, name="", study_id=""):
    """For the start form: the study ID already linked to this name (or the next free one), and the
    next visit number for that study ID."""
    name = " ".join((name or "").split()).lower()
    known = [r for r in read_key(settings) if name and r["name"].lower() == name]
    sid = (study_id or "").strip() or (known[-1]["study_id"] if known else "")
    if not sid:
        used = {r["study_id"] for r in read_key(settings)} | {
            p.stem.split("_", 1)[1].rsplit("-v", 1)[0] for p in settings.sessions_dir.glob("*_*-v*.json")}
        nums = [int(m.group(1)) for u in used if (m := re.fullmatch(r"P(\d+)", u))]
        sid = f"P{(max(nums) + 1) if nums else 1:03d}"
    visits = [load(p).get("visit", 1) for p in settings.sessions_dir.glob(f"*_{sid}-v*.json")
              if p.stem.split("_", 1)[1].rsplit("-v", 1)[0] == sid]
    today = [p for p in settings.sessions_dir.glob(f"{datetime.now():%Y-%m-%d}_{sid}-v*.json")]
    visit = load(today[-1])["visit"] if today else (max(visits) + 1 if visits else 1)
    return dict(study_id=sid, known=bool(known), visit=visit,
                linked_name=bool(study_id) and bool(name_for(settings, sid)))


# ---------------------------------------------------------------- takes and scores

def assessment(settings, state, test):
    a = state["assessments"].setdefault(test, dict(folder=None, takes=[]))
    if not a.get("folder"):
        a["folder"] = str(settings.recordings_dir / f"{state['date']}_{recording_label(state, test)}")
    return a


def takes(state, test, arm=None, task=None, kept_only=False):
    out = (state.get("assessments", {}).get(test) or {}).get("takes", [])
    return [t for t in out if (arm is None or t["arm"] == arm) and (task is None or t["task"] == task)
            and (not kept_only or t["status"] == "kept")]


def find_take(state, test, take_id):
    for t in takes(state, test):
        if t["id"] == take_id:
            return t
    raise ValueError("That take isn't there.")


def arm_of(state, test):
    arm = state["arm"].get(test, "")
    if arm not in ("left", "right"):
        raise ValueError("Pick the arm being tested (left or right) first.")
    return arm


def new_take(settings, state, test, task_id):
    """A take about to be recorded: its id, number and folder (the folder isn't made yet)."""
    if test not in state["tests"]:
        raise ValueError("That test isn't in this session.")
    t = protocols.get_task(test, task_id)
    arm = arm_of(state, test)
    n = 1 + max([k["n"] for k in takes(state, test, arm, task_id)] or [0])
    take_id = f"{arm[0].upper()}_{task_id}_t{n}"
    a = assessment(settings, state, test)
    folder = Path(a["folder"]) / "takes" / f"{datetime.now():%Y-%m-%d_%H%M%S}_{take_id}"
    return dict(id=take_id, test=test, task=t["id"], arm=arm, n=n, folder=str(folder), started=now(),
                duration_s=None, status="recording", check=None, cameras=[], scores={}, note="", comment="")


def begin_take(settings, state, take):
    assessment(settings, state, take["test"])["takes"].append(take)
    save(settings, state)


def finish_take(settings, state, test, take_id, result):
    """Fold the camera service's answer for a stopped take into the session."""
    take = find_take(state, test, take_id)
    take["duration_s"] = result.get("duration_s")
    take["cameras"] = [dict(label=c["label"], frames=c["frames"], fps=c["fps"], dropped=c["dropped"])
                       for c in result.get("cameras", [])]
    take["check"] = result.get("status", "problem")
    take["status"] = "kept"
    if result.get("stop_reason") not in (None, "stopped from the app", "finished"):
        take["note"] = result["stop_reason"]
    if take["duration_s"] is not None and take["duration_s"] < 1:
        take["note"] = "under a second long"
    save(settings, state)
    write_assessment_files(settings, state, test)
    return take


def fail_take(settings, state, test, take_id, why):
    take = find_take(state, test, take_id)
    take.update(status="discarded", check="problem", note=why)
    save(settings, state)
    write_assessment_files(settings, state, test)


def discard_take(settings, state, test, take_id, discard=True):
    take = find_take(state, test, take_id)
    if take["status"] == "recording":
        raise ValueError("Stop the take first.")
    if take["folder"] is None:                 # scores given without a recording: discarding removes them
        state["assessments"][test]["takes"].remove(take)
    else:
        take["status"] = "discarded" if discard else "kept"
    save(settings, state)
    write_assessment_files(settings, state, test)


def set_score(settings, state, test, take_id, item_id, value, task_id=None):
    """Score an item for a take. take_id "" scores the task without a recording (e.g. reflexes)."""
    items = protocols.items(test)
    if item_id not in items:
        raise ValueError(f"{test} has no item {item_id}.")
    task, _ = items[item_id]
    if value is not None:
        value = int(value)
        if not protocols.valid_score(test, item_id, value):
            raise ValueError(f"{value} isn't a score for this item.")
    if take_id:
        take = find_take(state, test, take_id)
        if take["task"] != task["id"]:
            raise ValueError("That item belongs to another task.")
    else:
        take = no_recording_take(settings, state, test, task)
    if value is None:
        take["scores"].pop(item_id, None)
    else:
        take["scores"][item_id] = value
    save(settings, state)
    write_assessment_files(settings, state, test)
    return take


def no_recording_take(settings, state, test, task):
    """The task's scores given without a recording (e.g. reflexes): one per task and arm, made when needed."""
    arm = arm_of(state, test)
    take_id = f"{arm[0].upper()}_{task['id']}_scores"
    found = [t for t in takes(state, test) if t["id"] == take_id]
    if found:
        return found[0]
    take = dict(id=take_id, test=test, task=task["id"], arm=arm, n=0, folder=None, started=now(),
                duration_s=None, status="kept", check=None, cameras=[], scores={},
                note="scored without a recording", comment="")
    assessment(settings, state, test)["takes"].append(take)
    return take


COMMENT_MAX = 2000


def set_comment(settings, state, test, take_id, task_id, text):
    """The examiner's comment on a take's scores: why points were given or taken off. take_id ""
    is the task's scores without a recording. Kept with the scores (assessment.json, scores.csv,
    take.json), never in a file name or the session log."""
    text = (text or "").replace("\r\n", "\n").strip()
    if len(text) > COMMENT_MAX:
        raise ValueError(f"Comments can be up to {COMMENT_MAX} characters.")
    if take_id:
        take = find_take(state, test, take_id)
    else:
        try:
            task = protocols.get_task(test, task_id)
        except KeyError:
            raise ValueError("No such task.") from None
        take = no_recording_take(settings, state, test, task)
    take["comment"] = text
    save(settings, state)
    write_assessment_files(settings, state, test)
    return take


def best_scores(state, test, arm):
    """Each item's best score among the kept takes for this arm."""
    best = {}
    for t in takes(state, test, arm, kept_only=True):
        for item_id, v in t["scores"].items():
            if v is not None and (best.get(item_id) is None or v > best[item_id]):
                best[item_id] = v
    return best


def scores_view(state):
    """For the page: per test and arm, the best score of each item and the totals."""
    out = {}
    for test in state["tests"]:
        out[test] = {}
        for arm in ("left", "right"):
            if takes(state, test, arm):
                best = best_scores(state, test, arm)
                out[test][arm] = dict(best=best, totals=protocols.totals(test, best))
    return out


def export_age(age):
    """Ages over 89 are identifying (HIPAA), so files outside the session record say 90+."""
    if age is None:
        return ""
    return "90+" if int(age) >= 90 else int(age)


def write_assessment_files(settings, state, test=None):
    """assessment.json and scores.csv in the test folder, take.json in each take folder. No name."""
    for t in ([test] if test else state["tests"]):
        a = state.get("assessments", {}).get(t)
        if not a or not a.get("folder") or not a.get("takes"):
            continue
        folder = Path(a["folder"])
        folder.mkdir(parents=True, exist_ok=True)
        p = protocols.PROTOCOLS[t]
        pat = dict(state.get("patient") or {})
        pat["age"] = export_age(pat.get("age"))
        arms = sorted({k["arm"] for k in a["takes"]})
        doc = dict(study_id=state["study_id"], visit=state["visit"], date=state["date"], test=t,
                   test_name=p["long_name"], operator=state.get("operator", ""), patient=pat,
                   code_version=state.get("code_version"), updated=now(),
                   score_rule="each item's best score among the kept takes",
                   item_order=list(protocols.items(t)),
                   takes=[dict(k, folder=Path(k["folder"]).name if k["folder"] else None) for k in a["takes"]],
                   best_scores={arm: best_scores(state, t, arm) for arm in arms},
                   totals={arm: protocols.totals(t, best_scores(state, t, arm)) for arm in arms})
        tmp = folder / "assessment.json.tmp"
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, folder / "assessment.json")
        items = protocols.items(t)
        with open(folder / "scores.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["study_id", "visit", "test", "arm", "section", "task_id", "task", "take", "take_id", "kept",
                        "item_id", "item", "part", "score", "duration_s", "take_folder", "comment"])
            for k in a["takes"]:
                if k["task"] == "whole":
                    continue
                task = protocols.get_task(t, k["task"])
                for it in task["items"]:
                    w.writerow([state["study_id"], state["visit"], p["name"], k["arm"], task["section"], task["id"],
                                task["name"], k["n"], k["id"], int(k["status"] == "kept"), it["id"], it["name"],
                                it["part"], k["scores"].get(it["id"], ""), k["duration_s"] or "",
                                Path(k["folder"]).name if k["folder"] else "", k.get("comment", "")])
        for k in a["takes"]:
            if k["folder"] and Path(k["folder"]).exists() and k["task"] != "whole":
                task = protocols.get_task(t, k["task"])
                label = dict(study_id=state["study_id"], visit=state["visit"], date=state["date"], test=t, arm=k["arm"],
                             section=task["section"], task_id=task["id"], task=task["name"], take=k["n"],
                             take_id=k["id"], kept=k["status"] == "kept", duration_s=k["duration_s"], check=k["check"],
                             scores={it["id"]: k["scores"].get(it["id"]) for it in task["items"]},
                             items={it["id"]: it["name"] for it in task["items"]},
                             item_max={it["id"]: max(o["value"] for o in it["options"]) for it in task["items"]},
                             note=k.get("note", ""), comment=k.get("comment", ""))
                (Path(k["folder"]) / "take.json").write_text(json.dumps(label, indent=1), encoding="utf-8")


def recorded_takes(state, test=None):
    """Kept takes with a recording, across the session's tests (or one test)."""
    out = []
    for t in ([test] if test else state["tests"]):
        out += [k for k in takes(state, t, kept_only=True) if k["folder"]]
    return out


def longest_take(state, test=None):
    recs = recorded_takes(state, test)
    return max(recs, key=lambda k: k["duration_s"] or 0) if recs else None


def is_processed(take):
    return (Path(take["folder"]) / "processed" / "run_info.json").exists()


# ---------------------------------------------------------------- the steps

def test_summary(state, test):
    p = protocols.PROTOCOLS[test]
    recs = [k for k in takes(state, test, kept_only=True) if k["folder"]]
    if not takes(state, test):
        return "todo", ""
    record_tasks = [t["id"] for t in p["tasks"] if t["record"]]
    parts = []
    for arm in ("right", "left"):
        arm_recs = [k for k in recs if k["arm"] == arm]
        if not takes(state, test, arm):
            continue
        done = len({k["task"] for k in arm_recs if k["task"] in record_tasks})
        main = next(x for x in protocols.totals(test, best_scores(state, test, arm)) if x["name"] == p["main_total"])
        parts.append(f"{arm} arm: {done}/{len(record_tasks)} tasks recorded, {main['name']} "
                     f"{main['score']}/{main['max']} ({main['scored']}/{main['of']} items scored)")
    status = "ok" if recs else "todo"
    if any(k["check"] == "problem" for k in recs):
        status = "problem"
    elif any(k["check"] == "check" for k in recs):
        status = "check"
    return status, " · ".join(parts) + f" · {len(recs)} take{'' if len(recs) == 1 else 's'}"


def steps(state):
    """Every step of this session, in order, with whether it can run now."""
    rec = state["recordings"]
    tests = state["tests"]
    s = [("cameras", "before", "Check the cameras", None),
         ("aim", "before", "Aim the cameras", None),
         ("calib-start", "with", "Start calibration", None)]
    s += [(f"record-{t}", "with", f"Record the {protocols.PROTOCOLS[t]['name']}", t) for t in tests]
    s += [("calib-end", "with", "End calibration", None),
          ("calibrate", "after", "Calibrate the cameras", None),
          ("regions", "after", "Draw boxes around the participant", None),
          ("process", "after", "Process the takes", None),
          ("results", "after", "See the results", None)]
    recs = recorded_takes(state)
    out = []
    for sid, phase, title, test in s:
        blocked = None
        if sid == "calibrate" and not ({"calib-start", "calib-end"} & set(rec)):
            blocked = "Record a calibration first."
        elif sid == "calibrate" and board_needs_size(state):
            blocked = "This isn't our usual board: measure one square and type its size (Calibration panel)."
        elif sid == "regions" and not recs:
            blocked = "Record a take first."
        elif sid == "process":
            if not recs:
                blocked = "Record a take first."
            elif not state.get("calibration_used"):
                blocked = "Calibrate the cameras first."
            elif not (state.get("regions_from") and (Path(state["regions_from"]) / "regions.json").exists()):
                blocked = "Draw the boxes around the participant first."
        elif sid == "results" and not any((Path(k["folder"]) / "processed" / "viewer.html").exists() for k in recs):
            blocked = "Process the takes first."
        info = state["steps"].get(sid, {})
        status, summary = info.get("status", "todo"), info.get("summary", "")
        if test:
            status, summary = test_summary(state, test)
        out.append(dict(id=sid, phase=phase, title=title, test=test, blocked=blocked, status=status,
                        summary=summary, details=info.get("details", []), finished=info.get("finished")))
    return out


def commands(settings, state, step_id, stop_file):
    """The commands a step runs, in order. '{folder}' in an argument is replaced by the folder the
    step's recording command just saved. env 'service' commands are done by the app itself through
    the camera service (the cameras stay on); the others run as programs."""
    rec = state["recordings"]

    def record(name, seconds):
        label = recording_label(state, name)
        return [dict(env="service", kind="record", args=[], label=f"Recording {name}", parse="record", name=name,
                     folder_label=label, seconds=seconds),
                dict(env="capture", script="acquisition/check_session.py", args=["{folder}"], parse="check_session",
                     name=name, label="Checking the recording")]

    if step_id == "cameras":
        return [dict(env="capture", script="acquisition/check_devices.py", args=[], parse="check_devices",
                     label="Looking for the cameras")]
    if step_id == "aim":
        return [dict(env="service", kind="live", args=[], parse="aim", label="Live view")]
    if step_id in ("calib-start", "calib-end"):
        return record(step_id, settings.calibration_seconds)
    if step_id == "calibrate":
        cmds = []
        board = write_board(settings, state)
        extra = ["--board", str(board)] if board else []
        if "calib-end" in rec:
            cmds.append(dict(env="process", script="processing/calibrate.py", args=[rec["calib-end"]] + extra,
                             parse="calibrate", name="calib-end", label="Calibrating from the end calibration"))
        if "calib-start" in rec:
            args = [rec["calib-start"]] + extra
            if state.get("floor_seconds"):
                args += ["--floor", f"{float(state['floor_seconds']):g}"]
            if "calib-end" in rec:
                args += ["--compare", rec["calib-end"]]
            cmds.append(dict(env="process", script="processing/calibrate.py", args=args, parse="calibrate",
                             name="calib-start", label="Calibrating from the start calibration"))
        return cmds
    if step_id == "regions":
        take = longest_take(state)
        return [dict(env="process", script="processing/pick_regions.py", args=[take["folder"]], parse="regions",
                     name=take["test"], label="Drawing the boxes (in the window that opens)")]
    if step_id == "process":
        share_regions(state)                 # every take uses the boxes drawn once for the session
        cmds = []
        for test in state["tests"]:
            p = protocols.PROTOCOLS[test]
            todo = [k for k in recorded_takes(state, test)]
            if not todo:
                continue
            for i, k in enumerate(todo, 1):
                what = f"{p['name']} {k['arm']} {task_name(test, k['task'])}, take {k['n']}"
                cmds.append(dict(env="process", script="processing/process_recording.py",
                                 args=[k["folder"], "--calibration", state["calibration_used"]], parse="process",
                                 name=test, take=k["id"], what=what,
                                 label=f"Processing {what} ({i} of {len(todo)}; MediaPipe takes a while)"))
            cmds.append(dict(env="process", script="processing/export_assessment.py",
                             args=[state["assessments"][test]["folder"]], parse="export", name=test,
                             label=f"Writing the {p['name']} joint-angle files"))
            longest = longest_take(state, test)
            cmds.append(dict(env="process", script="processing/check_tracking.py",
                             args=[str(Path(longest["folder"]) / "processed")], parse="check_tracking", name=test,
                             label=f"Checking the {p['name']} tracking (on its longest take)"))
        return cmds
    return []


# ---------------------------------------------------------------- the calibration board

def set_board(settings, state, desc):
    """The board the live view recognised (board_detect.py). Our own board needs nothing more;
    another one needs its square measured before calibrating."""
    if not desc:
        return
    keep = state.get("board") or {}
    same = keep and all(keep.get(k) == desc.get(k) for k in ("squares_x", "squares_y", "dictionary", "legacy"))
    if desc.get("ours"):
        state["board"] = None
    elif not same:
        state["board"] = {k: desc.get(k) for k in ("name", "squares_x", "squares_y", "dictionary", "legacy")}
        state["board"].update(square_length_mm=None, marker_length_mm=None)
    else:
        return
    save(settings, state)


def set_board_size(settings, state, square_mm, marker_mm=None):
    b = state.get("board")
    if not b:
        raise ValueError("The usual board is in use: its size is already known.")
    sq = float(square_mm)
    if not 5 <= sq <= 500:
        raise ValueError("Give one square's side in millimetres, e.g. 80.")
    mk = float(marker_mm) if marker_mm else 0.75 * sq
    if not 0 < mk < sq:
        raise ValueError("The marker must be smaller than its square.")
    b.update(square_length_mm=sq, marker_length_mm=round(mk, 2))
    save(settings, state)


def board_needs_size(state):
    b = state.get("board")
    return bool(b and not b.get("square_length_mm"))


def write_board(settings, state):
    """The session's other board as a .toml for calibrate.py --board, or None for our usual board."""
    b = state.get("board")
    if not b or not b.get("square_length_mm"):
        return None
    path = settings.sessions_dir / f"{state['key']}_board.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([
        "# The board the app recognised in the live view; the square size was measured and typed in.",
        f'name = "{b["name"]}"', f'squares_x = {int(b["squares_x"])}', f'squares_y = {int(b["squares_y"])}',
        f'dictionary = "{b["dictionary"]}"', f'square_length_mm = {float(b["square_length_mm"]):g}',
        f'marker_length_mm = {float(b["marker_length_mm"]):g}',
        f'legacy_pattern = {"true" if b.get("legacy") else "false"}']) + "\n")
    return path


def task_name(test, task_id):
    if task_id == "whole":
        return "whole test"
    return protocols.get_task(test, task_id)["name"]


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
    if cmd["parse"] == "process" and (Path(args[0]) / "processed" / "run_info.json").exists():
        return None                         # already processed (processing again: delete its processed folder)
    if cmd["parse"] == "check_tracking" and not (Path(args[0]) / "run_info.json").exists():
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


def parse_auto_regions(text, rc, cmd, state):
    """auto_regions.py: suggested boxes, for the page to show (nothing is saved until Save boxes)."""
    boxes = re.findall(r"^BOX (cam\d+) (\d+) (\d+) (\d+) (\d+) from (\d+) of (\d+) frames", text, re.M)
    none = re.findall(r"^NONE (cam\d+)", text, re.M)
    details = [f"{c}: box {x0},{y0} to {x1},{y1} (participant in {u} of {n} frames looked at)"
               for c, x0, y0, x1, y1, u, n in boxes] + [f"{c}: nobody found, so no box" for c in none]
    if not boxes:
        return verdict("problem", "MediaPipe didn't find the participant, so there are no boxes to suggest.",
                       details or _tail(text))
    if rc != 0 or none:
        return verdict("check", f"Boxes suggested for {len(boxes)} cameras, none for {', '.join(none) or 'one'}: "
                       "check them, then Save boxes.", details)
    return verdict("ok", f"Boxes suggested for {len(boxes)} cameras: check them through the takes, then Save boxes.",
                   details)


def auto_regions_command(state):
    """The command that suggests the boxes from MediaPipe, on every kept take, saved with the longest one."""
    take = longest_take(state)
    if take is None:
        raise ValueError("Record a take first.")
    folder = Path(take["folder"])
    listing = folder / "regions_takes.txt"
    listing.write_text("\n".join(k["folder"] for k in recorded_takes(state)) + "\n", encoding="utf-8")
    return dict(env="process", script="processing/auto_regions.py", args=[str(folder), "--takes-file", str(listing)],
                parse="auto_regions", name=take["test"], label="Finding the participant in every take (MediaPipe)")


def parse_process(text, rc, cmd, state):
    name = cmd.get("what") or protocols.PROTOCOLS.get(cmd.get("name"), {}).get("name", cmd.get("name", ""))
    if rc != 0:
        return verdict("problem", f"{name}: processing stopped. Run this step again to carry on.", _tail(text, 8),
                       processed=False)
    folder = Path(cmd["args"][0]) / "processed"
    r, l = arm_coverage(folder)
    cov = "" if r is None else f": right arm in 3D {100 * r:.0f}% of frames, left arm {100 * l:.0f}%"
    return verdict("ok", f"{name} processed{cov}", [], processed=True)


def parse_export(text, rc, cmd, state):
    name = protocols.PROTOCOLS.get(cmd.get("name"), {}).get("name", cmd.get("name", ""))
    m = re.search(r"Wrote (\d+) take", text)
    if rc != 0 or not m:
        return verdict("problem", f"{name}: the joint-angle files weren't written.", _tail(text))
    missing = re.findall(r"^\s+not processed: (.+)$", text, re.M)
    n = int(m.group(1))
    return verdict("check" if missing else "ok",
                   f"{name}: joint angles for {n} take{'' if n == 1 else 's'} in the export folder",
                   [f"Not processed yet: {x}" for x in missing])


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
               process=parse_process, export=parse_export, check_tracking=parse_check_tracking,
               auto_regions=parse_auto_regions)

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
        for which, st in (u.get("calibrated") or {}).items():
            state["calibrated"][which] = st
        if u.get("regions_from"):
            state["regions_from"] = u["regions_from"]
            share_regions(state)
    if step_id == "calibrate":
        state["calibration_used"] = choose_calibration(state)
        if state["calibration_used"] is None:
            status = "problem"
    summary = " · ".join(r["summary"] for r in results if r["summary"])
    details = [d for r in results for d in r["details"]]
    if step_id == "process":                 # one line per take would be too many: count them instead
        takes_done = [r for r in results if "processed" in r["updates"]]
        failed = [r["summary"] for r in takes_done if not r["updates"]["processed"]]
        other = [r for r in results if "processed" not in r["updates"]]
        left = sum(1 for k in recorded_takes(state) if not is_processed(k))
        summary = " · ".join([f"{len(takes_done) - len(failed)} takes processed now"
                              + (f", {len(failed)} failed" if failed else "")
                              + (f", {left} still to do" if left else ", all takes done")]
                             + [r["summary"] for r in other if r["summary"]])
        details = failed + [d for r in other for d in r["details"]]
        if left and status == "ok":
            status = "check"
    state["steps"][step_id] = dict(status=status, finished=now(), summary=summary, details=details)
    save(settings, state)
    return status


def choose_calibration(state):
    """The start calibration (it sets the floor) unless it failed; then the end one."""
    cal, rec = state["calibrated"], state["recordings"]
    for which in ("calib-start", "calib-end"):
        if cal.get(which) in ("ok", "check") and which in rec:
            return rec[which]
    return None


def share_regions(state):
    """The cameras don't move during a session, so every take uses the boxes drawn once."""
    src_dir = state.get("regions_from")
    if not src_dir:
        return
    src = Path(src_dir) / "regions.json"
    if not src.exists():
        return
    for k in recorded_takes(state):
        dst = Path(k["folder"])
        if dst != Path(src_dir) and dst.exists():
            shutil.copyfile(src, dst / "regions.json")
