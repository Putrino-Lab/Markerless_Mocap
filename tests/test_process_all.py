"""process_all.py: every recording of a day, with the day's calibration and shared boxes."""
import csv
import json
import shutil

import numpy as np

import process_all
from test_pipeline import make_case


def test_process_a_whole_day(tmp_path):
    rec, fmc, X, flex = make_case(tmp_path, n_frames=120)
    base = tmp_path / "recordings"
    base.mkdir()
    calib = base / "2026-12-01_111500_calib-start"
    shutil.copytree(rec, calib)
    shutil.copyfile(tmp_path / "cal.toml", calib / "camera_calibration.toml")
    arat = base / "2026-12-01_113000_arat"
    fma = base / "2026-12-01_120000_fma-ue"
    test = base / "2026-12-01_110000_test"
    other_day = base / "2026-11-24_150000_arat"
    for d in (arat, fma, test, other_day):
        shutil.copytree(rec, d)
    (arat / "regions.json").write_text(json.dumps({"cam1": [0, 0, 1280, 720]}))

    results = process_all.main(["2026-12-01", "--base", str(base), "--from-freemocap", str(fmc), "--no-videos",
                                "--no-viewer"])
    assert [r[0].name for r in results] == [arat.name, fma.name]          # calibration and test skipped
    assert all(status == "done" for _, status, _ in results)
    assert (fma / "regions.json").exists()                                # boxes shared from arat
    assert not (other_day / "processed").exists()                         # other days left alone

    rows = list(csv.DictReader(open(arat / "processed" / "points_3d.csv")))
    assert len(rows) == 120 and "right_wrist_x_mm" in rows[0]
    x = np.array([float(r["right_wrist_x_mm"]) for r in rows[:50]])
    assert np.median(np.abs(x - X[:50, 16, 0])) < 3                         # mm

    table = list(csv.DictReader(open(base / "processing_2026-12-01.csv")))
    assert [t["status"] for t in table] == ["done", "done"] and table[0]["right_arm_3d"].endswith("%")

    again = process_all.main(["latest", "--base", str(base), "--from-freemocap", str(fmc), "--no-videos",
                              "--no-viewer"])
    assert all(status == "already done" for _, status, _ in again)


def test_asks_for_boxes_when_none(tmp_path):
    rec, fmc, X, flex = make_case(tmp_path, n_frames=60)
    base = tmp_path / "recordings"
    base.mkdir()
    calib = base / "2026-12-01_111500_calib-start"
    shutil.copytree(rec, calib)
    shutil.copyfile(tmp_path / "cal.toml", calib / "camera_calibration.toml")
    shutil.copytree(rec, base / "2026-12-01_113000_arat")
    try:
        process_all.main(["2026-12-01", "--base", str(base), "--from-freemocap", str(fmc)])
    except SystemExit as e:
        assert "pick_regions.py" in str(e)
    else:
        raise AssertionError("should have asked for boxes")
