"""Turn 2D keypoints from several calibrated cameras into 3D points (DLT triangulation).

For each point in each frame, every camera that saw it gives a ray from that
camera through the point. The 3D position is where the rays come closest, found
with the direct linear transform (DLT): two equations per camera, solved by SVD.
Points are first undistorted to normalized image coordinates, so each camera's
projection matrix is just [R | t].

Written from the standard method (Hartley & Zisserman, Multiple View Geometry,
section 12.2), not from FreeMoCap. On the same 2D points and calibration it gives
FreeMoCap's 3D output to within 0.0001 mm (tests/test_triangulate.py checks the
method on synthetic cameras; docs/why_our_own_pipeline.md has the comparison).

Calibration files use the anipose/FreeMoCap TOML layout: one [cam_N] table per
camera with name, size, matrix (3x3), distortions (OpenCV order), rotation
(Rodrigues vector) and translation (mm), where x_camera = R @ x_world + t.

Optional weights (for example MediaPipe's per-point visibility) scale each
camera's two equations, so a camera that's unsure counts for less.
"""
import cv2
import numpy as np


def load_cameras(toml_path):
    """Cameras from a calibration .toml, in cam_0, cam_1, ... order."""
    import tomllib
    with open(toml_path, "rb") as f:
        d = tomllib.load(f)
    cams = []
    for k in sorted((k for k in d if k.startswith("cam_")), key=lambda k: int(k.split("_")[1])):
        c = d[k]
        rvec = np.array(c["rotation"], float)
        R, _ = cv2.Rodrigues(rvec)
        cams.append(dict(name=c.get("name", k), K=np.array(c["matrix"], float), D=np.array(c["distortions"], float),
                         R=R, rvec=rvec, t=np.array(c["translation"], float)))
    return cams


def undistort(points2d, cam):
    """(..., 2) pixels -> (..., 2) normalized image coordinates; NaN stays NaN."""
    out = np.full(points2d.shape, np.nan)
    p = points2d.reshape(-1, 2)
    ok = np.isfinite(p).all(1)
    if ok.any():
        out.reshape(-1, 2)[ok] = cv2.undistortPoints(
            p[ok].reshape(-1, 1, 2).astype(np.float64), cam["K"], cam["D"]).reshape(-1, 2)
    return out


def project(xyz, cam):
    """(n, 3) world points -> (n, 2) pixels in this camera; NaN stays NaN."""
    out = np.full((len(xyz), 2), np.nan)
    ok = np.isfinite(xyz).all(1)
    if ok.any():
        out[ok] = cv2.projectPoints(xyz[ok].astype(np.float64), cam["rvec"], cam["t"], cam["K"], cam["D"])[0].reshape(-1, 2)
    return out


def triangulate(points2d, cams, weights=None, min_cams=2):
    """points2d: (n_cams, n_frames, n_points, 2) pixels, NaN where a camera didn't see the point.
    weights:  optional (n_cams, n_frames, n_points), e.g. MediaPipe visibility.
    Returns xyz (n_frames, n_points, 3) in the calibration's units (mm), NaN where fewer than
    min_cams cameras saw the point, and the reprojection error in pixels (n_cams, n_frames, n_points)."""
    n_cams, n_frames, n_pts, _ = points2d.shape
    if n_cams != len(cams):
        raise ValueError(f"{n_cams} cameras of 2D points but {len(cams)} in the calibration")
    norm = np.stack([undistort(points2d[c], cams[c]) for c in range(n_cams)]).reshape(n_cams, -1, 2)
    P = np.stack([np.c_[cam["R"], cam["t"]] for cam in cams])                 # (n_cams, 3, 4)
    w = np.ones(norm.shape[:2]) if weights is None else np.nan_to_num(weights.reshape(n_cams, -1), nan=0.0)
    seen = np.isfinite(norm).all(2) & (w > 0)
    xyz = np.full((norm.shape[1], 3), np.nan)

    count = seen.sum(0)
    for k in range(min_cams, n_cams + 1):                                      # batch points by camera set size
        for j in np.nonzero(count == k)[0]:
            cs = np.nonzero(seen[:, j])[0]
            x, y = norm[cs, j, 0], norm[cs, j, 1]
            A = np.concatenate([(x[:, None] * P[cs, 2] - P[cs, 0]) * w[cs, j, None],
                                (y[:, None] * P[cs, 2] - P[cs, 1]) * w[cs, j, None]])
            X = np.linalg.svd(A)[2][-1]
            xyz[j] = X[:3] / X[3]

    xyz = xyz.reshape(n_frames, n_pts, 3)
    err = np.stack([np.linalg.norm(project(xyz.reshape(-1, 3), cams[c]).reshape(n_frames, n_pts, 2) - points2d[c], axis=2)
                    for c in range(n_cams)])
    return xyz, err
