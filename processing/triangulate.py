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

triangulate_robust() adds one step for three or more cameras: where one camera
disagrees badly (a wrong detection), the point is solved again without it.
"""
from pathlib import Path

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
                         R=R, rvec=rvec, t=np.array(c["translation"], float), size=c.get("size", [1920, 1080])))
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


def triangulate(points2d, cams, weights=None, min_cams=2, chunk=200_000):
    """points2d: (n_cams, n_frames, n_points, 2) pixels, NaN where a camera didn't see the point.
    weights:  optional (n_cams, n_frames, n_points), e.g. MediaPipe visibility; 0 leaves a camera out.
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

    # Points seen by the same set of cameras share the shape of their equations, so each
    # set is solved in one batched SVD instead of one small SVD per point.
    key = (seen * (1 << np.arange(n_cams))[:, None]).sum(0)
    usable = seen.sum(0) >= min_cams
    for k in np.unique(key[usable]):
        cs = [c for c in range(n_cams) if (k >> c) & 1]
        idx = np.nonzero(usable & (key == k))[0]
        for start in range(0, len(idx), chunk):
            j = idx[start:start + chunk]
            x, y, ww = norm[cs][:, j, 0, None], norm[cs][:, j, 1, None], w[cs][:, j, None]   # (k, m, 1)
            rows_x = (x * P[cs, 2][:, None] - P[cs, 0][:, None]) * ww                       # (k, m, 4)
            rows_y = (y * P[cs, 2][:, None] - P[cs, 1][:, None]) * ww
            A = np.concatenate([rows_x, rows_y]).transpose(1, 0, 2)                        # (m, 2k, 4)
            X = np.linalg.svd(A)[2][:, -1]                                                  # (m, 4)
            with np.errstate(divide="ignore", invalid="ignore"):
                xyz[j] = X[:, :3] / X[:, 3:]

    xyz = xyz.reshape(n_frames, n_pts, 3)
    err = reprojection_error(xyz, points2d, cams)
    return xyz, err


def reprojection_error(xyz, points2d, cams):
    """Pixel distance between each camera's 2D point and the 3D point projected into that camera."""
    n_frames, n_pts, _ = xyz.shape
    return np.stack([np.linalg.norm(project(xyz.reshape(-1, 3), cams[c]).reshape(n_frames, n_pts, 2) - points2d[c], axis=2)
                     for c in range(len(cams))])


def triangulate_robust(points2d, cams, weights=None, min_cams=2, max_error_px=15.0):
    """triangulate(), then for points where some camera disagrees by more than max_error_px
    and at least min_cams + 1 cameras saw it, try again without each camera in turn and keep
    the version that fits best. With two cameras nothing can be dropped, so this equals
    triangulate(). Returns xyz, err and dropped (n_cams, n_frames, n_points), True where a
    camera was left out."""
    n_cams = len(cams)
    w = np.ones(points2d.shape[:3]) if weights is None else np.nan_to_num(np.asarray(weights, float), nan=0.0)
    xyz, err = triangulate(points2d, cams, w, min_cams)
    dropped = np.zeros(points2d.shape[:3], bool)
    if n_cams <= min_cams:
        return xyz, err, dropped
    seen = np.isfinite(points2d[..., 0]) & (w > 0)
    worst = np.where(seen, err, 0).max(0)
    bad = np.isfinite(worst) & (worst > max_error_px) & (seen.sum(0) > min_cams)
    if not bad.any():
        return xyz, err, dropped
    f, p = np.nonzero(bad)
    sub2d = points2d[:, f, p][:, None]                                     # (n_cams, 1, m, 2)
    subw = w[:, f, p][:, None]
    best_xyz, best_score, best_c = xyz[f, p].copy(), worst[f, p].copy(), np.full(len(f), -1)
    for c in range(n_cams):
        wc = subw.copy()
        wc[c] = 0
        x_c, e_c = triangulate(sub2d, cams, wc, min_cams)
        score = np.where(seen[:, f, p] & (np.arange(n_cams) != c)[:, None], e_c[:, 0], 0).max(0)
        better = np.isfinite(score) & (score < best_score)
        best_xyz[better], best_score[better], best_c[better] = x_c[0, better], score[better], c
    xyz[f, p] = best_xyz
    for c in range(n_cams):
        dropped[c, f[best_c == c], p[best_c == c]] = True
    err = reprojection_error(xyz, points2d, cams)
    return xyz, err, dropped


def camera_centers(cams):
    """(n_cams, 3) camera positions in world coordinates."""
    return np.stack([-c["R"].T @ c["t"] for c in cams])


def estimate_up(cams):
    """A unit 'up' direction in world coordinates, from how the cameras stand.

    Cameras on tripods are usually level side to side, so each camera's x axis (left to
    right across its image) is horizontal even when it is tilted down. Two or more cameras
    facing different ways then pin down the vertical: it's the direction at right angles
    to all their x axes. If the cameras face nearly the same way, fall back on the average
    of their image 'up' directions. Good to a few degrees; a calibration made with the
    board lying flat (calibrate.py --floor) gives the true vertical instead."""
    xs = np.stack([c["R"][0] for c in cams])            # rows of R are the camera axes in world coordinates
    ups = -np.stack([c["R"][1] for c in cams])
    mean_up = ups.mean(0)
    mean_up /= np.linalg.norm(mean_up)
    if len(cams) >= 2:
        s, v = np.linalg.svd(xs)[1:]
        if s[-2] > 0.25:                                 # the x axes really point different ways
            up = v[-1]
            return up if up @ mean_up > 0 else -up
    return mean_up


def save_cameras(path, cams, metadata=None):
    """Write cameras in the anipose/FreeMoCap TOML layout that load_cameras() reads."""
    def arr(a):
        a = np.asarray(a, float)
        if a.ndim == 1:
            return "[ " + ", ".join(repr(float(v)) for v in a) + ",]"
        return "[ " + ", ".join(arr(r) for r in a) + ",]"

    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float, np.floating, np.integer)):
            return repr(float(v)) if isinstance(v, (float, np.floating)) else str(int(v))
        if isinstance(v, (list, tuple)) and v and all(isinstance(x, str) for x in v):
            return "[ " + ", ".join(val(x) for x in v) + ",]"
        if isinstance(v, (list, tuple, np.ndarray)):
            return arr(v)
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = []
    for i, c in enumerate(cams):
        R = cv2.Rodrigues(np.asarray(c["rvec"], float))[0] if "R" not in c else c["R"]
        lines += [f"[cam_{i}]", f'name = "{c["name"]}"', f"size = [ {int(c['size'][0])}, {int(c['size'][1])},]",
                  f"matrix = {arr(c['K'])}", f"distortions = {arr(c['D'])}",
                  f"rotation = {arr(np.ravel(c['rvec']))}", f"translation = {arr(c['t'])}",
                  f"world_orientation = {arr(R.T)}", f"world_position = {arr(-R.T @ np.asarray(c['t'], float))}", ""]
    if metadata:
        lines.append("[metadata]")
        lines += [f"{k} = {val(v)}" for k, v in metadata.items()]
    Path(path).write_text("\n".join(lines) + "\n")
