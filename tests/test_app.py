"""The app's session logic: IDs, steps, commands and how outputs become verdicts.
The output samples are from real sessions (Dec 1 and 2, 2026)."""
import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import protocols  # noqa: E402
import session as ses  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    return ses.Settings(tmp_path / "mocap-work", direct=True)


def test_study_ids():
    assert ses.check_id("P001") is None and ses.check_id("pilot-owen") is None
    assert "MRN" in ses.check_id("12345678")
    assert ses.check_id("John Smith") and ses.check_id("") and ses.check_id("a/b")


def test_both_tests_have_their_tasks_and_scores():
    fma = protocols.items("fma-ue")
    motor = [i for i, (t, it) in fma.items() if it["part"] in ("A.I", "A.II", "A.III", "A.IV", "A.V", "B", "C", "D")]
    assert len(motor) == 33 and len(protocols.FMA_UE["tasks"]) == 26
    assert len(protocols.items("arat")) == 19 and len(protocols.ARAT["tasks"]) == 19
    top = {i: max(o["value"] for o in it["options"]) for i, (t, it) in fma.items()}
    totals = {t["name"]: (t["score"], t["max"]) for t in protocols.totals("fma-ue", top)}
    assert totals["Motor A-D"] == (66, 66) and totals["A"] == (36, 36) and totals["H"] == (12, 12)
    top["a4-flexion-180"] = 1                                       # part IV not full: part V counts 0
    assert {t["name"]: t["score"] for t in protocols.totals("fma-ue", top)}["A"] == 33
    assert {t["name"]: t["score"] for t in protocols.totals("arat", {i: 3 for i in protocols.items("arat")})}[
        "Total"] == 57
    assert protocols.valid_score("fma-ue", "a1-flexors", 2) and not protocols.valid_score("fma-ue", "a1-flexors", 1)
    ids = [i for p in protocols.PROTOCOLS.values() for i in protocols.items(p["key"])]
    assert len(ids) == len(set(ids))


def test_session_steps_and_commands(settings, tmp_path):
    st = ses.new_session(settings, "P001", 1, ["arat", "fma-ue"], "OG")
    assert st["key"].endswith("_P001-v1")
    ids = [s["id"] for s in ses.steps(st)]
    assert ids == ["cameras", "aim", "calib-start", "record-arat", "record-fma-ue", "calib-end", "calibrate",
                   "regions", "process", "results"]
    blocked = {s["id"]: s["blocked"] for s in ses.steps(st)}
    assert blocked["calibrate"] and blocked["process"] and blocked["regions"]

    stop = tmp_path / "stop"
    assert ses.commands(settings, st, "record-fma-ue", stop) == []          # recorded task by task instead
    cal = ses.commands(settings, st, "calib-start", stop)
    assert cal[0]["env"] == "service" and cal[0]["seconds"] == 90 and cal[0]["folder_label"] == "P001-v1_calib-start"
    assert cal[1]["args"] == ["{folder}"]
    assert ses.commands(settings, st, "aim", stop)[0]["kind"] == "live"

    st["recordings"] = {"calib-start": "/r/start", "calib-end": "/r/end"}
    cmds = ses.commands(settings, st, "calibrate", stop)
    assert [c["name"] for c in cmds] == ["calib-end", "calib-start"]
    assert cmds[1]["args"] == ["/r/start", "--floor", "87", "--compare", "/r/end"]
    # the end calibration failed: compare is dropped
    failed = [ses.verdict("problem", "x", calibrated={"calib-end": None})]
    assert "--compare" not in ses.adjust(cmds[1], failed, None)["args"]
    # nothing recorded: the check is skipped
    assert ses.adjust(cal[1], [], None) is None and ses.adjust(cal[1], [], "/r/f")["args"] == ["/r/f"]


def test_windows_command_activates_the_right_environment(settings, tmp_path, monkeypatch):
    root = tmp_path / "miniforge3"
    (root / "Scripts").mkdir(parents=True)
    (root / "Scripts" / "activate.bat").write_text("")
    monkeypatch.setattr(ses, "conda_root", lambda: root)
    settings.direct = False
    line, shell = ses.command_line(settings, dict(env="process", script="processing/calibrate.py",
                                                  args=["C:\\rec\\calib start", "--floor", "87"]))
    assert not shell and line.startswith('cmd.exe /d /s /c "call "')
    assert "activate.bat\" mocap-process && python -u " in line and '"C:\\rec\\calib start" --floor 87"' in line


CHECK_SESSION_KINECT_SLOW = """Session: 2026-12-01_115724_test-kinect  (20.33 s, sync STANDALONE)

cam3 (cam3_000361492212)
  Frames: 433 over 20.23 s -> 21.35 fps (expected 30)
  Frame interval: median 33.33 ms, max 200.01 ms (expected 33.33 ms)
  Dropped frames: 175 (from timestamps); intervals over 1.5x expected: 118
  CHECK: more than 0.1% of frames dropped or late
  Video file: OK (158 MB, matches the frame log)

Overall: CHECK the items above
"""

CHECK_SESSION_GOOD = """Session: 2026-12-02_143346_calib-end  (90.66 s, sync STANDALONE, STANDALONE, STANDALONE)

cam1 (cam1_CL2Z1650052)
  Frames: 2718 over 90.60 s -> 29.99 fps (expected 30)
  Dropped frames: 2 (from camera frame counter); intervals over 1.5x expected: 2
  Video file: OK (365 MB, matches the frame log)

cam2 (cam2_CL2Z165009V)
  Frames: 2720 over 90.63 s -> 30.00 fps (expected 30)
  Dropped frames: 0 (from camera frame counter); intervals over 1.5x expected: 0
  Video file: OK (390 MB, matches the frame log)

cam3 (cam3_000361492212)
  Frames: 2652 over 90.40 s -> 29.33 fps (expected 30)
  Dropped frames: 61 (from timestamps); intervals over 1.5x expected: 53
  Video file: OK (877 MB, matches the frame log)

Camera alignment
  cam2 vs cam1: started -10.9 ms apart; nearest-frame difference median 7.8 ms, 95th percentile 16.2 ms (half a frame is 16.7 ms)

Overall: CHECK the items above
"""


def test_recording_checks():
    assert ses.parse("check_session", CHECK_SESSION_KINECT_SLOW, 0)["status"] == "problem"
    v = ses.parse("check_session", CHECK_SESSION_GOOD, 0)
    assert v["status"] == "check" and "cam3 29.3 fps, 61 dropped (2.3%)" in v["summary"]
    ok = CHECK_SESSION_GOOD.replace("2652 over 90.40 s -> 29.33", "2718 over 90.60 s -> 29.99").replace(
        "Dropped frames: 61", "Dropped frames: 1")
    assert ses.parse("check_session", ok, 0)["status"] == "ok"


CALIBRATE_START = """Calibration from 2026-12-02_140456_calib-start (2026-12-02 15:11)
  coordinates: the table is the reference (board lying flat at 86.0 s, seen by cam2): origin at the board's corner, z up, millimetres

Leftover error per camera (pixels, RMS). Under 1 px is good, 1-2 px usable, over 2 px: record again.
  cam1      1.46 px   board in 230 views
  cam2      1.30 px   board in 201 views
  cam3      1.76 px   board in 300 views
  (1528 of 14917 corner sightings set aside as bad detections)

Board squares measured in 3D: 80.0 mm (SD 0.9 mm, 9042 pairs of corners); true size 80.0 mm.

Camera positions (mm) and distances between cameras:
  cam1     at (   1423,   -1552,    1152)
  cam2     at (   -672,   -1544,    1164)
  cam3     at (    315,   -1447,     669)

Compared with camera_calibration.toml (camera 1 as the reference in both):
  cam2: turned 0.07 deg, moved 2 mm
  cam3: turned 0.08 deg, moved 2 mm
"""


def test_calibration_check():
    v = ses.parse("calibrate", CALIBRATE_START, 0, dict(name="calib-start"))
    assert v["status"] == "check" and "1.76 px (cam3)" in v["summary"]       # usable, 1-2 px
    assert v["updates"]["calibrated"] == {"calib-start": "check"}
    assert any("cam3 669 mm" in d for d in v["details"])
    bumped = CALIBRATE_START.replace("turned 0.08 deg, moved 2 mm", "turned 2.10 deg, moved 35 mm")
    assert any("moved during the session" in d for d in ses.parse("calibrate", bumped, 0, {})["details"])
    tilted = CALIBRATE_START.replace("    669)", "     12)")
    assert any("board may not have been flat" in d for d in ses.parse("calibrate", tilted, 0, {})["details"])
    good = CALIBRATE_START.replace("1.46", "0.95").replace("1.30", "0.88").replace("1.76", "1.20")
    assert ses.parse("calibrate", good, 0, {})["status"] == "ok"
    assert ses.parse("calibrate", "Traceback ...", 1, dict(name="calib-end"))["status"] == "problem"


def test_camera_and_box_checks():
    usb2 = """Cameras found: 2
  cam1       Orbbec Femto Mega | SN CL2Z1650052 | FW 1.3.1 | USB3.2
  cam2       Orbbec Femto Mega | SN CL2Z165009V | FW 1.3.1 | USB2.1
             WARNING: not on USB 3. Use a port directly on the laptop, or another cable."""
    v = ses.parse("check_devices", usb2, 0)
    assert v["status"] == "check" and "cam2 (Orbbec Femto Mega)" in v["summary"]
    assert ses.parse("check_devices", "Cameras found: 0", 0)["status"] == "problem"
    boxes = "  cam1: whole picture\n  cam2: box 1146 x 1067 px at (212, 12)\n"
    assert ses.parse("regions", boxes, 0, dict(args=["/r/arat"]))["status"] == "check"


def recorded(settings, st, test, task, seconds=12.5, status="ok"):
    """A take as if the camera service had recorded it."""
    k = ses.new_take(settings, st, test, task)
    Path(k["folder"]).mkdir(parents=True)
    ses.begin_take(settings, st, k)
    return ses.finish_take(settings, st, test, k["id"], dict(duration_s=seconds, status=status,
                           stop_reason="stopped from the app",
                           cameras=[dict(label="cam1", frames=375, fps=30.0, dropped=0)]))


def test_takes_scores_and_files(settings):
    st = ses.new_session(settings, "P002", 2, ["fma-ue"], "OG",
                         dict(age=93, sex="female", condition="Stroke", affected_side="right"), "Jane Doe")
    assert st["arm"]["fma-ue"] == "right"                           # from the affected side
    t1 = recorded(settings, st, "fma-ue", "a2-flexor-synergy")
    t2 = recorded(settings, st, "fma-ue", "a2-flexor-synergy", 9.0, "check")
    assert (t1["id"], t2["id"], t2["n"]) == ("R_a2-flexor-synergy_t1", "R_a2-flexor-synergy_t2", 2)
    assert Path(t2["folder"]).parent.parent.name.endswith("_P002-v2_fma-ue")
    ses.set_score(settings, st, "fma-ue", t1["id"], "a2-elbow-flexion", 1)
    ses.set_score(settings, st, "fma-ue", t2["id"], "a2-elbow-flexion", 2)
    ses.set_score(settings, st, "fma-ue", t2["id"], "a2-supination", 0)
    ses.set_score(settings, st, "fma-ue", "", "a1-flexors", 2)       # scored without a recording
    with pytest.raises(ValueError):
        ses.set_score(settings, st, "fma-ue", t1["id"], "a3-lumbar", 1)       # another task's item
    with pytest.raises(ValueError):
        ses.set_score(settings, st, "fma-ue", t1["id"], "a2-elbow-flexion", 3)
    assert ses.best_scores(st, "fma-ue", "right") == {"a2-elbow-flexion": 2, "a2-supination": 0, "a1-flexors": 2}
    ses.set_comment(settings, st, "fma-ue", t2["id"], "", "  Supination 0: forearm stayed pronated,\r\nelbow 2.  ")
    ses.set_comment(settings, st, "fma-ue", "", "a1-reflexes", "Biceps reflex brisk")      # no recording
    with pytest.raises(ValueError):
        ses.set_comment(settings, st, "fma-ue", "", "nope", "x")
    with pytest.raises(ValueError):
        ses.set_comment(settings, st, "fma-ue", t1["id"], "", "x" * 2001)
    assert t2["comment"] == "Supination 0: forearm stayed pronated,\nelbow 2." and t1["comment"] == ""
    ses.discard_take(settings, st, "fma-ue", t2["id"])                # a discarded take doesn't count
    assert ses.best_scores(st, "fma-ue", "right")["a2-elbow-flexion"] == 1
    ses.discard_take(settings, st, "fma-ue", t2["id"], False)
    step = next(s for s in ses.steps(st) if s["id"] == "record-fma-ue")
    assert step["status"] == "check" and "1/21 tasks recorded" in step["summary"] and "Motor A-D 4/66" in step["summary"]

    folder = Path(st["assessments"]["fma-ue"]["folder"])
    doc = json.loads((folder / "assessment.json").read_text())
    assert doc["patient"]["age"] == "90+" and doc["totals"]["right"][4]["score"] == 4
    rows = list(csv.DictReader(open(folder / "scores.csv", encoding="utf-8")))
    assert {(r["take_id"], r["item_id"], r["score"]) for r in rows if r["score"]} == {
        ("R_a2-flexor-synergy_t1", "a2-elbow-flexion", "1"), ("R_a2-flexor-synergy_t2", "a2-elbow-flexion", "2"),
        ("R_a2-flexor-synergy_t2", "a2-supination", "0"), ("R_a1-reflexes_scores", "a1-flexors", "2")}
    label = json.loads((Path(t2["folder"]) / "take.json").read_text())
    assert label["task_id"] == "a2-flexor-synergy" and label["scores"]["a2-elbow-flexion"] == 2 and label["kept"]
    assert label["comment"].startswith("Supination 0") and doc["takes"][2]["comment"] == "Biceps reflex brisk"
    assert {r["comment"] for r in rows if r["take_id"] == t2["id"]} == {"Supination 0: forearm stayed pronated,\nelbow 2."}
    # the name is only in the key file
    assert ses.name_for(settings, "P002") == "Jane Doe"
    for p in list(folder.rglob("*")) + [settings.sessions_dir / f"{st['key']}.json"]:
        if p.is_file():
            assert "Jane" not in p.read_text(encoding="utf-8", errors="ignore"), p

    st["arm"]["fma-ue"] = "left"                                     # the other arm starts its own takes
    assert recorded(settings, st, "fma-ue", "a2-flexor-synergy")["id"] == "L_a2-flexor-synergy_t1"
    cmds = ses.commands(settings, dict(st, calibration_used="/cal"), "process", "x")
    assert [c["parse"] for c in cmds] == ["process"] * 3 + ["export", "check_tracking"]
    assert ses.longest_take(st)["id"] == "R_a2-flexor-synergy_t1"


def test_participant_key_and_suggestions(settings):
    assert ses.suggest(settings, "Ann Lee")["study_id"] == "P001"
    ses.new_session(settings, "P001", 1, ["fma-ue"], name="Ann Lee")
    ses.new_session(settings, "P007", 1, ["fma-ue"])
    s = ses.suggest(settings, "ann  lee")
    assert s["study_id"] == "P001" and s["known"] and s["visit"] == 1        # today's session: same visit
    assert ses.suggest(settings, "Bo Kim")["study_id"] == "P008"
    with pytest.raises(ValueError):                                     # same name, another study ID
        ses.new_session(settings, "P009", 1, ["fma-ue"], name="Ann Lee")
    with pytest.raises(ValueError):
        ses.new_session(settings, "P010", 1, ["fma-ue"], patient=dict(age="54 years"))


def test_older_sessions_open(settings, tmp_path):
    old = dict(version=1, key="2026-12-01_P005-v1", study_id="P005", visit=1, date="2026-12-01", operator="OG",
               tests=["fma-ue"], recordings={"calib-start": "/r/cal", "fma-ue": str(tmp_path / "x_fma-ue")},
               previous_recordings=[], calibrated={}, calibration_used=None, steps={"record-fma-ue": {}},
               marks={"fma-ue": []}, arm={"fma-ue": "right"}, floor_seconds=87.0)
    st = ses.migrate(old)
    k = ses.takes(st, "fma-ue")[0]
    assert k["task"] == "whole" and k["folder"].endswith("x_fma-ue") and "fma-ue" not in st["recordings"]
    assert next(s for s in ses.steps(st) if s["id"] == "record-fma-ue")["summary"].endswith("· 1 take")


def test_optional_test_added_and_removed(settings):
    st = ses.new_session(settings, "P004", 1, ["fma-ue"])
    ses.set_test(settings, st, "arat", True)
    assert st["tests"] == ["fma-ue", "arat"] and "record-arat" in [s["id"] for s in ses.steps(st)]
    ses.set_test(settings, st, "arat", False)
    assert st["tests"] == ["fma-ue"]
    with pytest.raises(ValueError):
        ses.set_test(settings, st, "fma-ue", False)                     # the last test stays
    ses.set_test(settings, st, "arat", True)
    st["arm"]["fma-ue"] = "right"
    ses.set_score(settings, st, "fma-ue", "", "a1-flexors", 0)
    with pytest.raises(ValueError):
        ses.set_test(settings, st, "fma-ue", False)                     # has scores: stays
    assert ses.load(settings.sessions_dir / f"{st['key']}.json")["tests"] == ["fma-ue", "arat"]


def test_resume_and_recent(settings):
    a = ses.new_session(settings, "P003", 1, ["fma-ue"])
    b = ses.new_session(settings, "P003", 1, ["arat"])                  # same day and visit: same session
    assert a["key"] == b["key"] and b["tests"] == ["fma-ue", "arat"]
    assert ses.recent_sessions(settings)[0]["study_id"] == "P003"
