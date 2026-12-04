"""The app's session logic: IDs, steps, commands and how outputs become verdicts.
The output samples are from real sessions (Dec 1 and 2, 2026)."""
import csv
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


def test_both_tests_have_their_items():
    assert len(protocols.ARAT["items"]) == 19                       # 6 grasp, 4 grip, 6 pinch, 3 gross
    assert [s for _, s, _ in protocols.ARAT["items"]].count("Pinch") == 6
    motor = [i for i in protocols.FMA_UE["items"] if not i[1].startswith("H-J")]
    assert len(motor) == 24 and len(protocols.FMA_UE["items"]) == 27
    ids = [i for p in protocols.PROTOCOLS.values() for i, _, _ in p["items"]]
    assert len(ids) == len(set(ids))


def test_session_steps_and_commands(settings, tmp_path):
    st = ses.new_session(settings, "P001", 1, ["arat", "fma-ue"], "OG")
    assert st["key"].endswith("_P001-v1")
    ids = [s["id"] for s in ses.steps(st)]
    assert ids == ["cameras", "aim", "calib-start", "record-arat", "record-fma-ue", "calib-end", "calibrate",
                   "regions", "process", "results"]
    blocked = {s["id"]: s["blocked"] for s in ses.steps(st)}
    assert blocked["calibrate"] and blocked["process"] and not blocked["record-arat"]

    stop = tmp_path / "stop"
    rec = ses.commands(settings, st, "record-fma-ue", stop)
    assert rec[0]["args"][:2] == ["--label", "P001-v1_fma-ue"] and "--stop-file" in rec[0]["args"]
    assert "--seconds" not in rec[0]["args"] and rec[1]["args"] == ["{folder}"]
    cal = ses.commands(settings, st, "calib-start", stop)[0]["args"]
    assert cal[cal.index("--seconds") + 1] == "90"

    st["recordings"] = {"calib-start": "/r/start", "calib-end": "/r/end", "arat": "/r/arat"}
    cmds = ses.commands(settings, st, "calibrate", stop)
    assert [c["name"] for c in cmds] == ["calib-end", "calib-start"]
    assert cmds[1]["args"] == ["/r/start", "--floor", "87", "--compare", "/r/end"]
    # the end calibration failed: compare is dropped
    failed = [ses.verdict("problem", "x", calibrated={"calib-end": None})]
    assert "--compare" not in ses.adjust(cmds[1], failed, None)["args"]
    # nothing recorded: the check is skipped
    assert ses.adjust(rec[1], [], None) is None and ses.adjust(rec[1], [], "/r/f")["args"] == ["/r/f"]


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


def test_item_marks_file(settings, tmp_path):
    st = ses.new_session(settings, "P002", 2, ["arat"])
    folder = tmp_path / "rec"
    folder.mkdir()
    st["recordings"]["arat"] = str(folder)
    st["arm"]["arat"] = "right"
    ses.add_mark(st, "arat", "grasp-1", 12.34, 1796300000.0)
    ses.add_mark(st, "arat", "break", 40.0, 1796300027.7)
    rows = list(csv.DictReader(open(ses.write_marks(st, "arat"), encoding="utf-8")))
    assert rows[0]["item"] == "Block, 10 cm cube" and rows[0]["arm"] == "right" and rows[0]["test"] == "ARAT"
    assert rows[1]["item_id"] == "break"
    with pytest.raises(KeyError):
        ses.add_mark(st, "arat", "c-grasp-a", 1, 1)                     # an FMA-UE item, not ARAT


def test_optional_test_added_and_removed(settings):
    st = ses.new_session(settings, "P004", 1, ["fma-ue"])
    ses.set_test(settings, st, "arat", True)
    assert st["tests"] == ["fma-ue", "arat"] and "record-arat" in [s["id"] for s in ses.steps(st)]
    ses.set_test(settings, st, "arat", False)
    assert st["tests"] == ["fma-ue"]
    with pytest.raises(ValueError):
        ses.set_test(settings, st, "fma-ue", False)                     # the last test stays
    st["recordings"]["fma-ue"] = "somewhere"
    ses.set_test(settings, st, "arat", True)
    with pytest.raises(ValueError):
        ses.set_test(settings, st, "fma-ue", False)                     # recorded: stays
    assert ses.load(settings.sessions_dir / f"{st['key']}.json")["tests"] == ["fma-ue", "arat"]


def test_resume_and_recent(settings):
    a = ses.new_session(settings, "P003", 1, ["fma-ue"])
    b = ses.new_session(settings, "P003", 1, ["arat"])                  # same day and visit: same session
    assert a["key"] == b["key"] and b["tests"] == ["fma-ue", "arat"]
    assert ses.recent_sessions(settings)[0]["study_id"] == "P003"
