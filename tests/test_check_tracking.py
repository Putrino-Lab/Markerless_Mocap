"""check_tracking tells a calibration that doesn't fit from a camera following someone else."""
import csv

import cv2
import numpy as np

import check_tracking
import triangulate as tri
from synth import look_at_cameras, moving_body

N = 360


def processed_folder(tmp_path, cams_for_2d, cams_in_file, other_person_frames=()):
    X, _ = moving_body(N)
    other, _ = moving_body(N, seed=5)
    other = other[::-1] + np.array([650.0, 0, 250])        # someone else, beside the first, moving differently
    rng = np.random.default_rng(0)
    kp = np.full((2, N, 75, 3), np.nan, np.float32)
    for c, cam in enumerate(cams_for_2d):
        body = X.copy()
        if c == 1:
            body[list(other_person_frames)] = other[list(other_person_frames)]
        kp[c, :, :, :2] = tri.project(body.reshape(-1, 3), cam).reshape(N, 75, 2) + rng.normal(0, 1.0, (N, 75, 2))
        kp[c, :, :, 2] = 1.0
    kp[:, :, 25:33] = np.nan                                 # legs out of view
    tmp_path.mkdir(parents=True, exist_ok=True)
    np.save(tmp_path / "keypoints_2d.npy", kp)
    tri.save_cameras(tmp_path / "calibration.toml", cams_in_file)
    with open(tmp_path / "frame_times.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "clock_time", "cam1_frame", "cam2_frame"])
        for i in range(N):
            w.writerow([i, f"{i / 30:.3f}", "12:00:00.000", i, i])
    return tmp_path


def tilted(cams, deg):
    """Camera 2 tilted up or down by deg after the calibration (a turn sideways would move points along the
    epipolar lines, which neither this check nor the reprojection error can see; see the module notes)."""
    out = [dict(c) for c in cams]
    R = cv2.Rodrigues(np.array([1.0, 0.1, 0.0]) / np.linalg.norm([1.0, 0.1, 0.0]) * np.radians(deg))[0] @ cams[1]["R"]
    out[1] = {**cams[1], "R": R, "rvec": cv2.Rodrigues(R)[0].ravel()}
    return out


def test_good_calibration(tmp_path):
    cams = look_at_cameras(2, size=(1280, 720), f=1000)
    assert check_tracking.check(processed_folder(tmp_path, cams, cams)) == ["ok"]
    assert "agree with each other and with the calibration" in (tmp_path / "tracking_check.txt").read_text()


def test_calibration_that_does_not_fit(tmp_path):
    cams = look_at_cameras(2, size=(1280, 720), f=1000)
    assert check_tracking.check(processed_folder(tmp_path, cams, tilted(cams, 15))) == ["calibration off"]


def test_camera_following_someone_else(tmp_path):
    cams = look_at_cameras(2, size=(1280, 720), f=1000)
    verdict = check_tracking.check(processed_folder(tmp_path, cams, cams, range(120, 260)))
    assert verdict == ["camera follows someone else"]
    report = (tmp_path / "tracking_check.txt").read_text()
    assert "(4-9 s)" in report                               # frames 120-259 = 4.0-8.6 s
