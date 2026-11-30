"""Calibration on synthetic ChArUco views from three cameras with known positions."""
import cv2
import numpy as np
import pytest

import calibrate
import triangulate as tri
from synth import look_at_cameras, write_recording

SIZE = (640, 360)


def render_board(B, cam, R_b, t_b, board_img, mm_per_px):
    """Picture of the board (pose R_b, t_b in world mm) as this camera sees it (no lens distortion)."""
    Rcb = cam["R"] @ R_b
    tcb = cam["R"] @ t_b + cam["t"]
    H = cam["K"] @ np.c_[Rcb[:, 0], Rcb[:, 1], tcb] @ np.diag([mm_per_px, mm_per_px, 1.0])
    img = cv2.warpPerspective(board_img, H, SIZE, flags=cv2.INTER_AREA, borderValue=160)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def board_path(n, floor_from=None):
    """Board poses: tilting and moving in front of the cameras; flat (face up) from floor_from on."""
    poses = []
    for i in range(n):
        if floor_from is not None and i >= floor_from:
            R = cv2.Rodrigues(np.array([-np.pi / 2, 0, 0]))[0]      # face up: board z (into the board) points down (+y)
            poses.append((R, np.array([-280.0, 250, -200])))
            continue
        a = 2 * np.pi * i / n
        rv = np.array([0.35 * np.sin(a), 0.5 * np.sin(2 * a), 0.2 * np.cos(a)])
        R = cv2.Rodrigues(rv)[0]
        t = np.array([-280 + 120 * np.cos(a), -200 + 80 * np.sin(a), 100 * np.sin(3 * a)])
        poses.append((R, t))
    return poses


def make_calibration_recording(tmp_path, n_frames=72, floor_from=None):
    B = calibrate.load_board()
    cams = []
    for c in look_at_cameras(3, size=SIZE, spread=70):
        c = dict(c)
        c["D"] = np.zeros(5)
        cams.append(c)
    px = 1400
    board_img = B["board"].generateImage((px, px * 5 // 7), marginSize=0)
    mm_per_px = 7 * B["square"] / px
    frames = [[], [], []]
    for R_b, t_b in board_path(n_frames, floor_from):
        for c, cam in enumerate(cams):
            frames[c].append(render_board(B, cam, R_b, t_b, board_img, mm_per_px))
    times = [[1_000_000 + 33_333 * i for i in range(n_frames)] for _ in cams]
    rec = write_recording(tmp_path / "calib", ["cam1", "cam2", "cam3"], frames, times, [SIZE] * 3,
                          intrinsics=[(c["K"], c["D"]) for c in cams])
    return rec, cams


def test_three_camera_calibration(tmp_path):
    rec, truth = make_calibration_recording(tmp_path)
    out, cams, info = calibrate.calibrate(rec, out=tmp_path / "cal.toml")
    assert max(info["rms"]) < 0.5
    assert abs(info["square_mm"] - 80.0) < 0.4
    for (Ra, pa), (Rb, pb) in zip(calibrate.relative_to_first(cams), calibrate.relative_to_first(truth)):
        assert calibrate._angle(Ra @ Rb.T) < 0.2                   # degrees
        assert np.linalg.norm(pa - pb) < 5                          # mm
    again = tri.load_cameras(out)
    assert [c["name"] for c in again] == ["cam1", "cam2", "cam3"]
    assert "Leftover error per camera" in (tmp_path / "calibration_report.txt").read_text()


def test_floor_sets_up(tmp_path):
    rec, truth = make_calibration_recording(tmp_path, n_frames=90, floor_from=72)
    out, cams, info = calibrate.calibrate(rec, out=tmp_path / "cal.toml", floor=2.6)
    up_in_cam1 = cams[0]["R"] @ np.array([0, 0, 1.0])                # new world z, seen from camera 1
    true_up_in_cam1 = truth[0]["R"] @ np.array([0, -1.0, 0])         # world up in the synthetic scene
    assert np.degrees(np.arccos(np.clip(up_in_cam1 @ true_up_in_cam1, -1, 1))) < 1.0
    assert (tri.camera_centers(cams)[:, 2] > 0).all()                # every camera is above the table
    import tomllib
    meta = tomllib.loads(out.read_text())["metadata"]
    assert meta["groundplane_calibration"] is True and np.allclose(meta["up"], [0, 0, 1])


def test_unconnected_camera_is_reported(tmp_path):
    rec, truth = make_calibration_recording(tmp_path, n_frames=30)
    # blank out camera 3 entirely
    import json
    meta = json.loads((rec / "session.json").read_text())
    blank = cv2.imencode(".jpg", np.full((SIZE[1], SIZE[0], 3), 160, np.uint8))[1].tobytes()
    cam3 = meta["cameras"][2]
    import csv
    rows = list(csv.DictReader(open(rec / cam3["frames_csv"])))
    with open(rec / cam3["video_file"], "wb") as v:
        for r in rows:
            v.write(blank)
    with open(rec / cam3["frames_csv"], "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        for i, r in enumerate(rows):
            r["byte_offset"], r["byte_length"] = i * len(blank), len(blank)
            w.writerow(r)
    with pytest.raises(SystemExit, match="cam3 never saw the board"):
        calibrate.calibrate(rec, out=tmp_path / "cal.toml")
