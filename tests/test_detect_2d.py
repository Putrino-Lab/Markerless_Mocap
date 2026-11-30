"""The 2D step with a fake detector, FreeMoCap import, and the hand-side checks."""
import json

import numpy as np
import pytest

import detect_2d
import fake_detector
import record_session
import session_io
from keypoints import L_WRIST, LH0, R_WRIST, RH0


def simulated(tmp_path, n=2, seconds=2):
    return record_session.main(["--simulate", str(n), "--seconds", str(seconds), "--warmup", "0.3", "--no-preview",
                                "--label", "t", "--out", str(tmp_path)])


def test_fake_detector_follows_each_cameras_frames(tmp_path):
    session = simulated(tmp_path)
    cl = session_io.clip(session)
    kp = detect_2d.run(cl, tmp_path / "out", model="fake", workers=1)
    assert kp.shape == (2, len(cl["keep"]), 75, 3)
    info = json.loads((tmp_path / "out" / "keypoints_2d.json").read_text())
    assert info["source"] == "fake" and info["frames"] == len(cl["keep"])
    # the simulated camera draws its dot at x = (its frame counter * 7) mod width
    import csv
    for c, cam in enumerate(cl["cams"]):
        rows = list(csv.DictReader(open(session / json.loads((session / "session.json").read_text())["cameras"][c]["frames_csv"])))
        counter = [int(rows[i]["device_index"]) for i in cl["picks"][cam["label"]]]
        expected = (np.array(counter) * 7) % 640
        found = kp[c, :, 0, 0]
        ok = np.isfinite(found) & (expected > 25) & (expected < 615)          # dot fully in the picture
        assert np.abs(found[ok] - expected[ok]).max() < 2.5


def test_detection_carries_on_after_a_stop(tmp_path, monkeypatch):
    session = simulated(tmp_path)
    cl = session_io.clip(session)
    monkeypatch.setattr(detect_2d, "SAVE_EVERY", 10)
    monkeypatch.setattr(fake_detector, "FAIL_AT", 25)
    monkeypatch.setattr(fake_detector, "calls", 0)
    with pytest.raises(KeyboardInterrupt):
        detect_2d.run(cl, tmp_path / "out", model="fake", workers=1)
    partial = json.loads((tmp_path / "out" / ".keypoints_2d_cam1.partial.json").read_text())
    assert partial["done"] == 20
    monkeypatch.setattr(fake_detector, "FAIL_AT", None)
    monkeypatch.setattr(fake_detector, "calls", 0)
    kp = detect_2d.run(cl, tmp_path / "out", model="fake", workers=1)
    assert fake_detector.calls == 2 * len(cl["keep"]) - 20         # cam1's first 20 frames weren't redone
    assert np.isfinite(kp[:, :, 0, 0]).mean() > 0.8
    assert not list((tmp_path / "out").glob(".keypoints_2d_*"))      # progress files cleaned up


def test_hand_sides():
    kp = np.full((1, 2, 75, 3), np.nan)
    kp[0, :, R_WRIST, :2] = (100, 100)
    kp[0, :, L_WRIST, :2] = (500, 100)
    kp[0, :, RH0:RH0 + 21, :2] = (505, 105)        # frame 0: hands swapped
    kp[0, :, LH0:LH0 + 21, :2] = (95, 98)
    kp[0, 1, RH0:RH0 + 21, :2] = (102, 103)       # frame 1: right way round
    kp[0, 1, LH0:LH0 + 21, :2] = (498, 99)
    assert detect_2d.fix_hand_sides(kp) == 1
    assert np.allclose(kp[0, 0, RH0, :2], (95, 98)) and np.allclose(kp[0, 0, LH0, :2], (505, 105))
    hand = np.zeros((21, 2))
    out = detect_2d.assign_hands([(hand + 490, "R")], np.array([100.0, 100]), np.array([500.0, 100]))
    assert out[0][1] == "L"                        # nearest the left wrist, whatever the label said
    out = detect_2d.assign_hands([(hand + 490, "R")], np.array([np.nan, np.nan]), np.array([500.0, 100]))
    assert out[0][1] == "R"                        # no body found: fall back on the label


def test_freemocap_import_matches_frames(tmp_path):
    session = simulated(tmp_path, seconds=1.5)
    cl = session_io.clip(session)
    n_cams, n = len(cl["cams"]), cl["n_total"]
    fmc = tmp_path / "fmc"
    (fmc / "output_data" / "raw_data").mkdir(parents=True)
    d = np.full((n_cams, n, 553, 3), np.nan)
    d[:, :, 0, 0] = np.arange(n)[None]           # frame number in x
    d[:, :, 0, 1] = 5
    np.save(fmc / detect_2d.FREEMOCAP_2D, d)
    part = session_io.clip(session, 0.5, 1.0)
    kp = detect_2d.load_freemocap(fmc, part)
    assert kp.shape == (n_cams, len(part["keep"]), 75, 3)
    assert np.array_equal(kp[0, :, 0, 0], np.array(part["keep"], np.float32))
    assert np.all(kp[:, :, 0, 2] == 1) and np.isnan(kp[:, :, 1, 2]).all()


def test_regions_crop_and_put_points_back(tmp_path):
    session = simulated(tmp_path)
    cl = session_io.clip(session)
    whole = detect_2d.run(cl, tmp_path / "a", model="fake", workers=1)
    box = [0, 0, 320, 360]                                    # left half of cam1's picture only
    detect_2d.save_regions(session, {"cam1": box})
    regions = detect_2d.load_regions(session)
    assert regions == {"cam1": box}
    cropped = detect_2d.run(cl, tmp_path / "b", model="fake", workers=1, regions=regions)
    x_whole, x_crop = whole[0, :, 0, 0], cropped[0, :, 0, 0]
    inside = np.isfinite(x_whole) & (x_whole < 300)
    outside = np.isfinite(x_whole) & (x_whole > 340)
    assert inside.any() and outside.any()
    assert np.allclose(x_crop[inside], x_whole[inside], atol=0.01)   # same pixels as without the box
    assert np.isnan(x_crop[outside]).all()                           # nothing found outside it
    assert np.allclose(cropped[1], whole[1], equal_nan=True)         # cam2 had no box
    assert json.loads((tmp_path / "b" / "keypoints_2d.json").read_text())["regions"] == {"cam1": box}
