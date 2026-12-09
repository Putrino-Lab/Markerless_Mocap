"""Cleaning, filtering, angles and the whole processing chain on synthetic movement."""
import base64
import csv
import json
import sys

import numpy as np

import angles
import filtering as flt
import process_recording
import triangulate as tri
from keypoints import ARMS, RIGHT_HAND
from synth import blank_jpeg, look_at_cameras, moving_body, write_recording

FPS = 30


def test_fill_gaps_only_short_ones():
    x = np.tile(np.arange(100.0)[:, None, None], (1, 1, 3))
    x[10:15] = np.nan                          # 5 frames: filled
    x[40:60] = np.nan                          # 20 frames: left empty
    out, filled = flt.fill_gaps(x, max_gap=10)
    assert np.allclose(out[10:15, 0, 0], np.arange(10, 15))
    assert np.isnan(out[40:60]).all() and filled.sum() == 5


def test_lowpass_removes_noise_without_shifting_peaks():
    t = np.arange(600) / FPS
    true = 100 * np.sin(2 * np.pi * 1.0 * t)
    rng = np.random.default_rng(0)
    x = np.zeros((600, 1, 3))
    x[:, 0, 0] = true + rng.normal(0, 3, 600)
    out = flt.lowpass(x, FPS, 6.0)[:, 0, 0]
    assert np.std(out[30:-30] - true[30:-30]) < 2.1          # white noise SD 3 -> about 3 x sqrt(6/15) = 1.9
    lag = np.argmax(np.correlate(out - out.mean(), true - true.mean(), "full")) - (len(true) - 1)
    assert lag == 0                                                           # zero phase
    x[200:203] = np.nan                                                       # a gap: each side filtered alone
    out = flt.lowpass(x, FPS, 6.0)
    assert np.isnan(out[200:203]).all() and np.isfinite(out[:200]).all()


def test_spikes_dropped_movement_kept():
    t = np.arange(300) / FPS
    x = np.zeros((300, 1, 3))
    x[:, 0, 0] = 300 * np.sin(2 * np.pi * 0.7 * t)                          # a fast but real reach
    x[100, 0] += 120                                                         # one-frame jumps
    x[201:203, 0, 1] -= 90
    out, n = flt.drop_spikes(x, FPS)
    assert np.isnan(out[100]).all() and np.isnan(out[201:203]).all()
    assert n == 3


def test_residual_analysis_picks_a_sensible_cutoff():
    t = np.arange(1800) / FPS
    rng = np.random.default_rng(1)
    x = np.zeros((1800, 2, 3))
    for p in range(2):
        for d in range(3):
            x[:, p, d] = 80 * np.sin(2 * np.pi * (0.5 + 0.7 * p + 0.3 * d) * t + d) + rng.normal(0, 2, len(t))
    fc, cutoffs, res = flt.residual_analysis(x, FPS, [0, 1])
    assert 2.0 <= fc <= 8.0
    assert res[0] > res[-1]


def test_elbow_angle_and_claps():
    X, flex = moving_body(300)
    A = angles.compute(X, FPS, np.array([0, -1.0, 0]))
    assert np.allclose(A["R_elbow_flexion_deg"], flex, atol=1e-6)
    assert np.nanmax(np.abs(A["trunk_lean_deg"])) < 15
    X[100:110, 15] = X[100:110, 16] + 50                                     # wrists meet: a clap
    assert len(angles.find_claps(X, FPS)) == 1


def make_case(tmp_path, n_frames=360, n_cams=3, noise_px=0.7):
    """A recording folder, a calibration, and FreeMoCap-style 2D points of a moving body."""
    cams = look_at_cameras(n_cams, size=(1280, 720), f=1000)
    X, flex = moving_body(n_frames)
    rng = np.random.default_rng(3)
    pts = np.stack([tri.project(X.reshape(-1, 3), c).reshape(n_frames, 75, 2) for c in cams])
    pts += rng.normal(0, noise_px, pts.shape)
    pts[2, 50:53, 16] += 70                         # cam3 badly wrong about the right wrist for 3 frames
    pts[0, 200:240, 33:54] = np.nan                 # cam1 loses the right hand for 40 frames
    pts[:, 300:330, 54:75] = np.nan                 # nobody sees the left hand for 30 frames
    times = [[1_000_000 + 33_333 * i for i in range(n_frames)] for _ in cams]
    rec = write_recording(tmp_path / "rec", [c["name"] for c in cams], [[blank_jpeg()] * n_frames] * n_cams,
                          times, [(1280, 720)] * n_cams)
    tri.save_cameras(tmp_path / "cal.toml", cams, {"note": "synthetic"})
    fmc = tmp_path / "fmc"
    (fmc / "output_data" / "raw_data").mkdir(parents=True)
    d = np.full((n_cams, n_frames, 553, 3), np.nan)
    d[:, :, :75, :2] = pts
    np.save(fmc / "output_data" / "raw_data" / "mediapipe_2dData_numCams_numFrames_numTrackedPoints_pixelXY.npy", d)
    return rec, fmc, X, flex


def test_whole_pipeline(tmp_path):
    rec, fmc, X, flex = make_case(tmp_path)
    console = sys.stdout
    out = process_recording.main([str(rec), "--calibration", str(tmp_path / "cal.toml"), "--from-freemocap", str(fmc),
                                  "--no-videos", "--out", str(tmp_path / "processed")])
    assert sys.stdout is console                    # put back as it was, not swapped for sys.__stdout__
    assert "[6/6] Viewer" in (out / "log.txt").read_text(encoding="utf-8")
    xyz = np.load(out / "points_3d.npy")
    err = np.linalg.norm(xyz - X, axis=-1)
    assert np.nanmedian(err[:, ARMS]) < 3 and np.nanmedian(err[:, RIGHT_HAND]) < 3        # mm
    assert np.isfinite(xyz[50:53, 16]).all() and err[50:53, 16].max() < 6     # cam3 left out, not a spike
    assert np.isfinite(xyz[200:240, 33:54]).all()                             # two cameras still saw the hand
    assert np.isnan(xyz[305:325, 54:75]).all()                                # a 30-frame gap isn't invented
    raw = np.load(out / "points_3d_raw.npy")
    assert np.nanmedian(np.abs(np.diff(xyz[:, 16], 2, axis=0))) < np.nanmedian(np.abs(np.diff(raw[:, 16], 2, axis=0)))

    rows = list(csv.DictReader(open(out / "angles.csv")))
    got = np.array([float(r["R_elbow_flexion_deg"]) for r in rows])
    assert np.median(np.abs(got - flex)) < 1.5                                  # degrees
    summary = (out / "summary.txt").read_text()
    assert "camera views left out where 3+ cameras disagreed: 0" not in summary
    assert "Jitter" in summary and (out / "quality.csv").exists() and (out / "overview.png").exists()

    js = (out / "viewer_data.js").read_text()
    data = json.loads(js[js.index("{"):js.rindex("}") + 1])
    p3 = np.frombuffer(base64.b64decode(data["arrays"]["p3"]["b64"]), "<i2").reshape(len(rows), 75, 3)
    back = p3[100, 16] / 2 + np.array(data["center"])
    assert np.linalg.norm(back - xyz[100, 16]) < 1                             # 0.5 mm steps
    assert (out / "viewer.html").exists()

    # running again reuses the 2D points
    again = process_recording.main([str(rec), "--calibration", str(tmp_path / "cal.toml"), "--no-videos",
                                    "--no-viewer", "--out", str(out)])
    assert "reusing the 2D points" in (again / "log.txt").read_text()
