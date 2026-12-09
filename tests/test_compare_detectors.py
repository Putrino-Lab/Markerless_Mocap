"""compare_detectors: finding a run that covers the time asked for, matching frames by time,
and the comparison itself (identical runs agree exactly; an RTMPose run made on the spot)."""
import csv
import json

import numpy as np
import pytest

import compare_detectors as cd
import process_recording
from test_pipeline import make_case
from test_rtmpose_detector import fake_rtmlib  # noqa: F401  (fixture)


def run_mediapipe(tmp_path, rec, fmc, out, start=None, end=None):
    argv = [str(rec), "--calibration", str(tmp_path / "cal.toml"), "--from-freemocap", str(fmc),
            "--no-videos", "--no-viewer", "--out", str(out)]
    if start is not None:
        argv += ["--start", str(start)]
    if end is not None:
        argv += ["--end", str(end)]
    return process_recording.main(argv)


def test_covers():
    assert cd.covers({"start_s": 0.0, "end_s": None}, 60, 240)
    assert cd.covers({"start_s": 0.0, "end_s": None}, 0, None)
    assert cd.covers({"start_s": 50.0, "end_s": 300.0}, 60, 240)
    assert not cd.covers({"start_s": 70.0, "end_s": None}, 60, 240)
    assert not cd.covers({"start_s": 0.0, "end_s": 200.0}, 60, 240)
    assert not cd.covers({"start_s": 0.0, "end_s": 200.0}, 60, None)


def test_match_frames_by_time():
    ta = np.arange(0, 10, 1 / 30)
    tb = ta[60:200] + 0.001                     # a shorter run, clock off by 1 ms
    ia, ib = cd.match_frames(ta, tb, start=3.0, end=5.0)
    assert len(ia) == 61 and np.allclose(ta[ia], tb[ib], atol=0.002)
    assert ta[ia][0] == pytest.approx(3.0) and ta[ia][-1] == pytest.approx(5.0)


def test_identical_runs_agree_and_reports_are_written(tmp_path):
    rec, fmc, X, flex = make_case(tmp_path)
    a = run_mediapipe(tmp_path, rec, fmc, rec / "processed")
    b = run_mediapipe(tmp_path, rec, fmc, rec / "processed_copy", start=2.0, end=8.0)
    assert cd.find_processed(rec, "holistic", 3.0, 7.0) == a          # FreeMoCap's points count as Holistic
    assert cd.find_processed(rec, "rtmpose", 0.0, None) is None
    out = cd.compare(a, b, tmp_path / "cmp", start=3.0, end=7.0)
    text = (out / "summary.txt").read_text(encoding="utf-8")
    assert "frames in both" in text and (out / "angles.png").exists()
    with open(out / "angles.csv", newline="") as f:
        rows = {r["angle"]: r for r in csv.DictReader(f)}
    elbow = rows["R_elbow_flexion_deg"]
    assert int(elbow["frames"]) > 100
    assert abs(float(elbow["mean_diff"])) < 0.5 and float(elbow["r"]) > 0.99   # same 2D points, same answer
    with open(out / "metrics.csv", newline="") as f:
        m = list(csv.reader(f))
    assert m[0][0] == "measure" and any(r[0] == "segment_length_cv_pct" for r in m)


def test_rtmpose_run_is_made_when_missing(tmp_path, fake_rtmlib):  # noqa: F811
    rec, fmc, X, flex = make_case(tmp_path, n_frames=90)
    a = run_mediapipe(tmp_path, rec, fmc, rec / "processed")
    with pytest.raises(SystemExit) as e:
        cd.main([str(rec)])                                            # RTMPose not run yet, no calibration
    assert "--calibration" in str(e.value)
    b = cd.ensure_run(rec, "rtmpose", tmp_path / "cal.toml", 0.0, None, extra=["--workers", "1"])
    info = json.loads((b / "run_info.json").read_text())
    assert info["two_d"]["source"] == "rtmpose" and info["min_confidence"] == 0.3
    assert cd.find_processed(rec, "rtmpose", 0.0, None) == b
    out = cd.compare(a, b, tmp_path / "cmp", plot=False)
    assert "RTMPose" in (out / "summary.txt").read_text(encoding="utf-8")
