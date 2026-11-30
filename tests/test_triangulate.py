"""Triangulation on synthetic cameras with known answers."""
import cv2
import numpy as np

from triangulate import project, triangulate


def make_cameras(n=4, seed=0):
    rng = np.random.default_rng(seed)
    cams = []
    for i in range(n):
        angle = np.radians(-70 + 140 * i / max(n - 1, 1))          # an arc in front of the subject
        C = np.array([1500 * np.sin(angle), -300 - 200 * (i % 2), 1500 * np.cos(angle)])   # mm
        z = -C / np.linalg.norm(C)                                    # look at the origin
        x = np.cross([0, -1, 0], z); x /= np.linalg.norm(x)
        y = np.cross(z, x)
        R = np.stack([x, y, z])
        t = -R @ C
        f = 1100 + 50 * i
        K = np.array([[f, 0, 960 + 5 * i], [0, f, 540 - 3 * i], [0, 0, 1.0]])
        D = np.array([0.05 * rng.uniform(-1, 1), -0.02, 0.001, -0.001, 0.01])
        cams.append(dict(name=f"cam{i + 1}", K=K, D=D, R=R, rvec=cv2.Rodrigues(R)[0].ravel(), t=t))
    return cams


def test_exact_recovery_four_cameras():
    cams = make_cameras(4)
    rng = np.random.default_rng(1)
    xyz = rng.uniform(-300, 300, size=(20, 33, 3))
    pts = np.stack([project(xyz.reshape(-1, 3), c).reshape(20, 33, 2) for c in cams])
    out, err = triangulate(pts, cams)
    assert np.nanmax(np.abs(out - xyz)) < 1e-6
    assert np.nanmax(err) < 1e-6


def test_missing_views_and_min_cams():
    cams = make_cameras(3)
    xyz = np.array([[[0.0, 0.0, 0.0], [100.0, -50.0, 20.0]]])
    pts = np.stack([project(xyz.reshape(-1, 3), c).reshape(1, 2, 2) for c in cams])
    pts[0, 0, 0] = np.nan                                  # cam1 misses point 0
    pts[1:, 0, 1] = np.nan                                 # only cam1 sees point 1
    out, _ = triangulate(pts, cams)
    assert np.allclose(out[0, 0], xyz[0, 0], atol=1e-6)    # two cameras are enough
    assert np.isnan(out[0, 1]).all()                       # one camera is not


def test_noise_and_weights():
    cams = make_cameras(4)
    rng = np.random.default_rng(2)
    xyz = rng.uniform(-300, 300, size=(200, 1, 3))
    pts = np.stack([project(xyz.reshape(-1, 3), c).reshape(200, 1, 2) for c in cams])
    noisy = pts + rng.normal(0, 1.0, pts.shape)            # 1 px of detection noise
    noisy[3] += 40                                         # cam4 is badly off
    w = np.ones(pts.shape[:3]); w[3] = 0                   # ...and weighted out
    out_w, _ = triangulate(noisy, cams, weights=w)
    out_all, _ = triangulate(noisy, cams)
    err_w = np.linalg.norm(out_w - xyz, axis=2)
    err_all = np.linalg.norm(out_all - xyz, axis=2)
    assert np.median(err_w) < 3.0                          # millimetres
    assert np.median(err_all) > 3 * np.median(err_w)
