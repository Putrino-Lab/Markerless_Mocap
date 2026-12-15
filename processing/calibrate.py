"""Calibrate 2-4 cameras (any mix of Femto Mega and Azure Kinect) from a ChArUco recording.

Record about a minute of the board being moved slowly through the space where the
patient's arms and hands will be (docs/recording_protocol.md), then:

    python processing\\calibrate.py "<calibration recording folder>"
    python processing\\calibrate.py calib-start          (the newest recording labelled calib-start)

Options:
    --floor SECONDS     at this time in the recording the board was lying flat on the table
                        (or floor), seen by at least one camera. The table then becomes the
                        reference: origin at the board's corner, z pointing up. Without it,
                        camera 1 is the origin and "up" is estimated from the cameras.
    --compare OLD.toml  say how far each camera has moved since an earlier calibration
    --fit-lens          fit each camera's lens (focal length, centre, distortion) from the
                        board instead of using the values stored in the camera
    --every N           use every Nth frame (default 1; 2 is about twice as fast)
    --board FILE        board description (default config\\charuco_board.toml)
    --out FILE          default: <recording>\\camera_calibration.toml

Writes the calibration (anipose/FreeMoCap TOML layout, millimetres, so FreeMoCap can use
it too) and calibration_report.txt next to it.

How it works:
 1. Finds the board's corners in every frame of every camera (OpenCV ChArUco detector).
 2. Lens values: the ones each camera stores at the factory (saved by record_session.py
    in session.json), unless --fit-lens.
 3. Without hardware sync, camera frames are up to half a frame (17 ms) apart. Each
    corner is moved to the reference camera's moment using its speed in the neighbouring
    frames, and views where the board moves too fast to correct are skipped. (Recordings
    made with the trigger box are already simultaneous and skip this.)
 4. A first guess of where each camera is, from the board's position as each camera sees
    it in the same frames, chained outwards from camera 1 through the camera pairs that
    share the most views.
 5. Bundle adjustment: all camera positions and all board positions are adjusted together
    to minimise the pixel distance between where corners were seen and where the
    calibration puts them (SciPy least squares, robust to a few bad detections).
 6. Checks: the leftover error per camera, and the board's squares measured in 3D
    (triangulated from the cameras) against their true size.

Written from the standard methods (Zhang's calibration, Hartley & Zisserman, Triggs et al.
on bundle adjustment), not from FreeMoCap or anipose.
"""
import argparse
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402
import triangulate as tri  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BOARD = REPO / "config" / "charuco_board.toml"
MIN_CORNERS = 6
MAX_VIEWS = 300


# ------------------------------------------------------------------ board and lens

def load_board(path=DEFAULT_BOARD):
    with open(path, "rb") as f:
        b = tomllib.load(f)
    a = cv2.aruco
    dictionary = a.getPredefinedDictionary(getattr(a, b["dictionary"]))
    board = a.CharucoBoard((b["squares_x"], b["squares_y"]), float(b["square_length_mm"]),
                           float(b["marker_length_mm"]), dictionary)
    if hasattr(board, "setLegacyPattern"):
        board.setLegacyPattern(bool(b.get("legacy_pattern", False)))   # only matters with an even number of rows
    corners = np.asarray(board.getChessboardCorners(), float).reshape(-1, 3)
    return {"board": board, "corners": corners, "square": float(b["square_length_mm"]),
            "nx": b["squares_x"] - 1, "ny": b["squares_y"] - 1, "name": b.get("name", Path(path).stem), "file": b}


def factory_lens(cam_meta):
    """(K, D) from the lens values the camera stores, or None."""
    f = cam_meta.get("factory_color_intrinsics")
    if not f:
        return None
    K = np.array([[f["fx"], 0, f["cx"]], [0, f["fy"], f["cy"]], [0, 0, 1.0]])
    d = f.get("distortion", {})
    D = np.array([d.get(k, 0.0) for k in ("k1", "k2", "p1", "p2", "k3", "k4", "k5", "k6")], float)
    if not D[5:].any():
        D = D[:5]
    return K, D


# ------------------------------------------------------------------ detection

def detect_all(cl, B, every=1):
    """{label: {frame index: (ids, corners px)}} for every frame needed (each used frame and its neighbours)."""
    det = cv2.aruco.CharucoDetector(B["board"])
    used = range(0, len(cl["keep"]), every)
    out = {}
    for cam in cl["cams"]:
        label = cam["label"]
        frames = sorted({i + d for k in used for i in [cl["picks"][label][k]] for d in (-1, 0, 1)
                         if 0 <= i + d < len(cam["offset"])})
        found, t0 = {}, time.time()
        with session_io.FrameReader(cam) as reader:
            for n, i in enumerate(frames):
                img = reader.image(i)
                if img is None:
                    continue
                cc, ci, _, _ = det.detectBoard(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
                if ci is not None and len(ci) >= 4:
                    found[i] = (ci.ravel().astype(int), cc.reshape(-1, 2).astype(float))
                if (n + 1) % 600 == 0:
                    print(f"  {label}: {n + 1}/{len(frames)} frames", flush=True)
        print(f"  {label}: board found in {len(found)} of {len(frames)} frames ({time.time() - t0:.0f} s)")
        out[label] = found
    return out


def corrected_view(found, cam, i, t_ref, max_shift_px):
    """Corners seen in frame i, moved to time t_ref using their speed in the neighbouring
    frames. None if there's no speed estimate or the board moves too fast."""
    if i not in found:
        return None
    ids, pts = found[i]
    t = cam["t"]
    dt = (t_ref - t[i]) / 1e6
    if abs(dt) < 1e-4:
        return ids, pts
    vel = np.full(pts.shape, np.nan)
    nb = [j for j in (i - 1, i + 1) if j in found and 0 <= j < len(t)]
    for k, cid in enumerate(ids):
        ends = []
        for j in nb:
            m = np.nonzero(found[j][0] == cid)[0]
            if len(m):
                ends.append((t[j], found[j][1][m[0]]))
        if len(ends) == 2:
            vel[k] = (ends[1][1] - ends[0][1]) / ((ends[1][0] - ends[0][0]) / 1e6)
        elif len(ends) == 1:
            vel[k] = (ends[0][1] - pts[k]) / ((ends[0][0] - t[i]) / 1e6)
    ok = np.isfinite(vel).all(1)
    if ok.sum() < MIN_CORNERS:
        return None
    shift = vel[ok] * dt
    if np.median(np.linalg.norm(shift, axis=1)) > max_shift_px:
        return None
    return ids[ok], pts[ok] + shift


def board_pose(ids, pts, B, K, D):
    """(rvec, tvec, rms px) of the board in this camera, or None."""
    if len(ids) < MIN_CORNERS:
        return None
    obj = B["corners"][ids]
    # corners all on one line don't fix the pose
    if np.linalg.matrix_rank(obj[:, :2] - obj[:, :2].mean(0), tol=1e-6) < 2:
        return None
    ok, rvec, tvec = cv2.solvePnP(obj, pts, K, D, flags=cv2.SOLVEPNP_IPPE)
    if not ok:
        return None
    rvec, tvec = cv2.solvePnPRefineLM(obj, pts, K, D, rvec, tvec)
    proj = cv2.projectPoints(obj, rvec, tvec, K, D)[0].reshape(-1, 2)
    rms = float(np.sqrt(np.mean(np.sum((proj - pts) ** 2, 1))))
    if tvec[2] <= 0:
        return None
    return rvec.ravel(), tvec.ravel(), rms


def collect_views(cl, B, lenses, found, every, max_shift_px):
    """[{ 'k': aligned frame, cam index: (ids, pts, rvec, tvec) }] for frames where the board was usable."""
    views = []
    triggered = bool(cl["meta"].get("trigger"))       # hardware-synced: frames are simultaneous already
    for k in range(0, len(cl["keep"]), every):
        t_ref = cl["times_us"][k]
        v = {"k": k}
        for c, cam in enumerate(cl["cams"]):
            i = cl["picks"][cam["label"]][k]
            r = corrected_view(found[cam["label"]], cam, i, cam["t"][i] if triggered else t_ref, max_shift_px)
            if r is None:
                continue
            pose = board_pose(r[0], r[1], B, *lenses[c])
            if pose is None or pose[2] > 3.0:
                continue
            v[c] = (r[0], r[1], pose[0], pose[1])
        if len(v) > 1:
            views.append(v)
    return views


def fit_lenses(views, n_cams, B, sizes):
    """Fit each camera's lens from its own board views (Zhang's method)."""
    lenses = []
    for c in range(n_cams):
        vs = [v[c] for v in views if c in v and len(v[c][0]) >= 10]
        if len(vs) < 15:
            raise SystemExit(f"Camera {c + 1} saw the whole board too rarely to fit its lens ({len(vs)} views).")
        pick = np.linspace(0, len(vs) - 1, min(len(vs), 80)).astype(int)
        obj = [B["corners"][vs[i][0]].astype(np.float32) for i in pick]
        img = [vs[i][1].astype(np.float32) for i in pick]
        rms, K, D, _, _ = cv2.calibrateCamera(obj, img, sizes[c], None, None)
        print(f"  camera {c + 1}: lens fitted, {rms:.2f} px")
        lenses.append((K, D.ravel()))
    return lenses


# ------------------------------------------------------------------ first guess

def _rot_mean(Rs):
    U, _, Vt = np.linalg.svd(np.sum(Rs, axis=0))
    R = U @ Vt
    if np.linalg.det(R) < 0:
        U[:, -1] *= -1
        R = U @ Vt
    return R


def _angle(R):
    return np.degrees(np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1)))


def pair_poses(views, n_cams):
    """{(a, b): (R_ab, t_ab, n)} mapping camera a coordinates to camera b, from shared views."""
    pairs = {}
    for a in range(n_cams):
        for b in range(a + 1, n_cams):
            Rs, ts = [], []
            for v in views:
                if a in v and b in v:
                    Ra, Rb = cv2.Rodrigues(v[a][2])[0], cv2.Rodrigues(v[b][2])[0]
                    R = Rb @ Ra.T
                    Rs.append(R)
                    ts.append(v[b][3] - R @ v[a][3])
            if len(Rs) < 3:
                continue
            Rs, ts = np.array(Rs), np.array(ts)
            R0 = _rot_mean(Rs)
            keep = np.array([_angle(R @ R0.T) < 5 for R in Rs])
            if keep.sum() < 3:
                keep[:] = True
            pairs[(a, b)] = (_rot_mean(Rs[keep]), np.median(ts[keep], axis=0), int(len(Rs)))
    return pairs


def chain_cameras(pairs, n_cams, labels):
    """World = camera 0. Grow outwards through the pairs with the most shared views."""
    R = {0: np.eye(3)}
    t = {0: np.zeros(3)}
    while len(R) < n_cams:
        best = None
        for (a, b), (Rab, tab, n) in pairs.items():
            if (a in R) != (b in R) and (best is None or n > best[0]):
                best = (n, a, b, Rab, tab)
        if best is None:
            missing = [labels[c] for c in range(n_cams) if c not in R]
            raise SystemExit(f"{', '.join(missing)} never saw the board at the same time as the other cameras. "
                             "Record the calibration again, holding the board where each camera and at least "
                             "one other camera both see it.")
        n, a, b, Rab, tab = best
        if a in R:          # a known: x_b = Rab x_a + tab
            R[b], t[b] = Rab @ R[a], Rab @ t[a] + tab
        else:               # b known: x_a = Rab^T (x_b - tab)
            R[a], t[a] = Rab.T @ R[b], Rab.T @ (t[b] - tab)
    return [R[c] for c in range(n_cams)], [t[c] for c in range(n_cams)]


# ------------------------------------------------------------------ bundle adjustment

def rodrigues(rv):
    """(n, 3) rotation vectors -> (n, 3, 3) matrices."""
    th = np.linalg.norm(rv, axis=1)[:, None, None]
    k = np.where(th > 1e-12, rv[:, :, None] / np.maximum(th, 1e-12), 0)[..., 0]
    Kx = np.zeros((len(rv), 3, 3))
    Kx[:, 0, 1], Kx[:, 0, 2] = -k[:, 2], k[:, 1]
    Kx[:, 1, 0], Kx[:, 1, 2] = k[:, 2], -k[:, 0]
    Kx[:, 2, 0], Kx[:, 2, 1] = -k[:, 1], k[:, 0]
    return np.eye(3) + np.sin(th) * Kx + (1 - np.cos(th)) * (Kx @ Kx)


def distort_project(Xc, K, D):
    """Camera-frame points (n, 3) -> pixels with the OpenCV lens model (up to 8 coefficients)."""
    d = np.zeros(8)
    d[:len(D)] = D[:8]
    k1, k2, p1, p2, k3, k4, k5, k6 = d
    x, y = Xc[:, 0] / Xc[:, 2], Xc[:, 1] / Xc[:, 2]
    r2 = x * x + y * y
    radial = (1 + k1 * r2 + k2 * r2 ** 2 + k3 * r2 ** 3) / (1 + k4 * r2 + k5 * r2 ** 2 + k6 * r2 ** 3)
    xd = x * radial + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
    yd = y * radial + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
    return np.c_[K[0, 0] * xd + K[0, 2], K[1, 1] * yd + K[1, 2]]


def bundle_adjust(views, cam_R, cam_t, lenses, B):
    n_cams = len(cam_R)
    obs_c, obs_v, obs_j, obs_uv = [], [], [], []
    for vi, v in enumerate(views):
        for c in range(n_cams):
            if c in v:
                ids, pts = v[c][0], v[c][1]
                obs_c += [c] * len(ids)
                obs_v += [vi] * len(ids)
                obs_j += list(ids)
                obs_uv.append(pts)
    obs_c, obs_v, obs_j = np.array(obs_c), np.array(obs_v), np.array(obs_j)
    obs_uv = np.concatenate(obs_uv)
    obj = B["corners"]

    # board pose per view (in world), from the camera that saw most corners
    v_rv, v_t = [], []
    for v in views:
        c = max((c for c in range(n_cams) if c in v), key=lambda c: len(v[c][0]))
        Rvc = cv2.Rodrigues(v[c][2])[0]
        Rw = cam_R[c].T @ Rvc
        v_rv.append(cv2.Rodrigues(Rw)[0].ravel())
        v_t.append(cam_R[c].T @ (v[c][3] - cam_t[c]))
    x0 = np.concatenate([np.concatenate([cv2.Rodrigues(cam_R[c])[0].ravel(), cam_t[c]]) for c in range(1, n_cams)]
                        + [np.concatenate([r, t]) for r, t in zip(v_rv, v_t)])
    nc = 6 * (n_cams - 1)

    def unpack(x):
        crv = np.vstack([np.zeros(3), x[:nc].reshape(-1, 6)[:, :3]]) if n_cams > 1 else np.zeros((1, 3))
        ct = np.vstack([np.zeros(3), x[:nc].reshape(-1, 6)[:, 3:]]) if n_cams > 1 else np.zeros((1, 3))
        vp = x[nc:].reshape(-1, 6)
        return crv, ct, vp[:, :3], vp[:, 3:]

    def residuals(x, mask=None):
        crv, ct, vrv, vt = unpack(x)
        CR, VR = rodrigues(crv), rodrigues(vrv)
        Xw = np.einsum("nij,nj->ni", VR[obs_v], obj[obs_j]) + vt[obs_v]
        Xc = np.einsum("nij,nj->ni", CR[obs_c], Xw) + ct[obs_c]
        res = np.empty((len(obs_c), 2))
        for c in range(n_cams):
            m = obs_c == c
            res[m] = distort_project(Xc[m], *lenses[c]) - obs_uv[m]
        if mask is not None:
            res[~mask] = 0
        return res.ravel()

    A = lil_matrix((2 * len(obs_c), len(x0)), dtype=np.uint8)
    rows = np.arange(len(obs_c))
    for k in range(6):
        for r in (2 * rows, 2 * rows + 1):
            A[r, nc + 6 * obs_v + k] = 1
            m = obs_c > 0
            A[r[m], 6 * (obs_c[m] - 1) + k] = 1

    keep = np.ones(len(obs_c), bool)
    x = x0
    for _ in range(2):              # fit, drop gross outliers (> 5 px), fit again
        sol = least_squares(residuals, x, jac_sparsity=A, loss="huber", f_scale=1.0, x_scale="jac",
                            method="trf", kwargs={"mask": keep}, max_nfev=200, verbose=0)
        x = sol.x
        e = np.linalg.norm(residuals(x).reshape(-1, 2), axis=1)
        new_keep = e < max(5.0, 5 * np.median(e))
        if (new_keep == keep).all():
            break
        keep = new_keep
    crv, ct, vrv, vt = unpack(x)
    e = np.linalg.norm(residuals(x).reshape(-1, 2), axis=1)
    rms = [float(np.sqrt(np.mean(e[(obs_c == c) & keep] ** 2))) for c in range(n_cams)]
    cams_R = list(rodrigues(crv))
    return cams_R, list(ct), rodrigues(vrv), vt, rms, int((~keep).sum()), len(obs_c)


# ------------------------------------------------------------------ checks and world frame

def square_check(views, cams, B):
    """Triangulate every corner seen by 2+ cameras and measure neighbouring corners' spacing (mm)."""
    n_cams = len(cams)
    nid = len(B["corners"])
    pts = np.full((n_cams, len(views), nid, 2), np.nan)
    for vi, v in enumerate(views):
        for c in range(n_cams):
            if c in v:
                pts[c, vi, v[c][0]] = v[c][1]
    xyz, _ = tri.triangulate(pts, cams)
    nx = B["nx"]
    d = []
    for j in range(nid):
        for nb in (j + 1 if (j + 1) % nx else None, j + nx if j + nx < nid else None):
            if nb is not None:
                d.append(np.linalg.norm(xyz[:, j] - xyz[:, nb], axis=1))
    d = np.concatenate(d)
    d = d[np.isfinite(d)]
    return (float(np.median(d)), float(np.std(d)), len(d)) if len(d) else (np.nan, np.nan, 0)


def floor_frame(cl, B, lenses, found, cams_R, cams_t, seconds):
    """New camera poses with the board lying flat at `seconds` as the world: origin at its
    corner, x along its rows, z up. Returns (R list, t list, description)."""
    k = int(np.argmin(np.abs(np.array(cl["seconds"]) - seconds)))
    best = None
    # the frame nearest the given time (within half a second) where a camera saw most of the board
    for kk in sorted(range(max(0, k - 15), min(len(cl["keep"]), k + 16)), key=lambda x: abs(x - k)):
        for c, cam in enumerate(cl["cams"]):
            i = cl["picks"][cam["label"]][kk]
            if i in found[cam["label"]]:
                ids, pts = found[cam["label"]][i]
                pose = board_pose(ids, pts, B, *lenses[c])
                if pose is not None and (best is None or len(ids) > best[0]):
                    best = (len(ids), c, pose, kk)
        if best is not None and best[0] >= 0.5 * len(B["corners"]):
            break
    if best is None:
        raise SystemExit(f"No camera saw the board around {seconds} s, so --floor can't use it. "
                         "Check the time in the recording (the preview shows it), or leave --floor out.")
    _, c, (rvec, tvec, _), kk = best
    Rbc = cv2.Rodrigues(rvec)[0]
    Rb = cams_R[c].T @ Rbc                      # board in world (camera 0) coordinates
    tb = cams_R[c].T @ (tvec - cams_t[c])
    M = np.diag([1.0, -1.0, -1.0])               # board z points into the board, so world z = -board z
    newR = [R @ Rb @ M for R in cams_R]
    newt = [R @ tb + t for R, t in zip(cams_R, cams_t)]
    return newR, newt, f"board lying flat at {cl['seconds'][kk]:.1f} s, seen by {cl['labels'][c]}"


def relative_to_first(cams):
    """Each camera's rotation and position in camera 1's coordinates (independent of the world frame)."""
    R0, t0 = cams[0]["R"], cams[0]["t"]
    out = []
    for c in cams:
        Rrel = c["R"] @ R0.T
        pos = R0 @ (-c["R"].T @ c["t"]) + t0
        out.append((Rrel, pos))
    return out


def compare(cams, old_path):
    old = tri.load_cameras(old_path)
    lines = [f"Compared with {Path(old_path).name} (camera 1 as the reference in both):"]
    if len(old) != len(cams):
        return lines + [f"  it has {len(old)} cameras, this one {len(cams)}; not compared."]
    for i, ((Ra, pa), (Rb, pb)) in enumerate(zip(relative_to_first(cams), relative_to_first(old))):
        if i == 0:
            continue
        lines.append(f"  {cams[i]['name']}: turned {_angle(Ra @ Rb.T):.2f} deg, moved {np.linalg.norm(pa - pb):.0f} mm")
    lines.append("  Under about 1 deg and 20 mm: the cameras haven't moved. More: something was bumped, "
                 "so use the new calibration.")
    return lines


# ------------------------------------------------------------------ main

def calibrate(recording, board_path=DEFAULT_BOARD, out=None, every=1, floor=None, compare_to=None,
              fit_lens=False, max_shift_px=1.5, max_views=MAX_VIEWS):
    recording = Path(recording)
    t_start = time.time()
    B = load_board(board_path)
    cl = session_io.clip(recording)
    meta_by_label = {c["label"]: c for c in cl["meta"]["cameras"]}
    labels, n_cams = cl["labels"], len(cl["cams"])
    print(f"Calibrating {n_cams} cameras ({', '.join(labels)}) from {recording.name}, board {B['name']}")
    print("\n".join("  " + r.strip() for r in cl["report"]))

    print("\n[1/4] Finding the board in every frame")
    found = detect_all(cl, B, every)

    lenses = [factory_lens(meta_by_label[label]) for label in labels]
    if fit_lens or any(lz is None for lz in lenses):
        print("\n[lens] Fitting each camera's lens from the board")
        rough = [(np.array([[w * 0.6, 0, w / 2], [0, w * 0.6, h / 2], [0, 0, 1.0]]), np.zeros(5)) for w, h in cl["sizes"]]
        lenses = fit_lenses(collect_views(cl, B, rough, found, every, max_shift_px * 4), n_cams, B, cl["sizes"])
        lens_note = "fitted from the board"
    else:
        lens_note = "factory values stored in each camera"

    print("\n[2/4] Board views seen by more than one camera")
    views = collect_views(cl, B, lenses, found, every, max_shift_px)
    shared = [v for v in views if sum(1 for c in range(n_cams) if c in v) >= 2]
    if len(shared) < 10:
        raise SystemExit(f"Only {len(shared)} moments where two cameras saw the board clearly at once. Record the "
                         "calibration again: move the board slowly, and keep it where 2+ cameras see it.")
    if len(shared) > max_views:
        shared = [shared[i] for i in np.linspace(0, len(shared) - 1, max_views).astype(int)]
    per_cam = [sum(1 for v in shared if c in v) for c in range(n_cams)]
    for c in range(n_cams):
        print(f"  {labels[c]}: in {per_cam[c]} of the {len(shared)} views used")
    pairs = pair_poses(shared, n_cams)

    print("\n[3/4] Placing the cameras")
    R0, t0 = chain_cameras(pairs, n_cams, labels)
    cams_R, cams_t, _, _, rms, n_out, n_obs = bundle_adjust(shared, R0, t0, lenses, B)
    world_note = "camera 1 is the origin (its lens), millimetres; 'up' estimated from the cameras"
    if floor is not None:
        cams_R, cams_t, desc = floor_frame(cl, B, lenses, found, cams_R, cams_t, floor)
        world_note = f"the table is the reference ({desc}): origin at the board's corner, z up, millimetres"

    cams = []
    for c in range(n_cams):
        R = np.asarray(cams_R[c])
        cams.append({"name": labels[c], "size": cl["sizes"][c], "K": lenses[c][0], "D": lenses[c][1], "R": R,
                     "rvec": cv2.Rodrigues(R)[0].ravel(), "t": np.asarray(cams_t[c], float)})

    print("\n[4/4] Checking")
    sq, sq_sd, sq_n = square_check(shared, cams, B)
    centers = tri.camera_centers(cams)
    up = np.array([0, 0, 1.0]) if floor is not None else tri.estimate_up(cams)

    lines = [f"Calibration from {recording.name} ({datetime.now():%Y-%m-%d %H:%M})",
             f"  board {B['name']}, lens values: {lens_note}",
             f"  coordinates: {world_note}", "",
             "Leftover error per camera (pixels, RMS). Under 1 px is good, 1-2 px usable, over 2 px: record again.",
             *[f"  {labels[c]:8s} {rms[c]:5.2f} px   board in {per_cam[c]} views" for c in range(n_cams)],
             f"  ({n_out} of {n_obs} corner sightings set aside as bad detections)", "",
             f"Board squares measured in 3D: {sq:.1f} mm (SD {sq_sd:.1f} mm, {sq_n} pairs of corners); "
             f"true size {B['square']:.1f} mm.",
             "  Within 1% means distances in the results are right; more means the board size in "
             "config/charuco_board.toml or the calibration is off.", "",
             "Camera positions (mm) and distances between cameras:"]
    for c in range(n_cams):
        lines.append(f"  {labels[c]:8s} at ({centers[c][0]:7.0f}, {centers[c][1]:7.0f}, {centers[c][2]:7.0f})")
    for a in range(n_cams):
        for b in range(a + 1, n_cams):
            n_shared = pairs.get((a, b), (None, None, 0))[2]
            lines.append(f"  {labels[a]}-{labels[b]}: {np.linalg.norm(centers[a] - centers[b]):.0f} mm apart, "
                         f"{n_shared} shared views")
    warn = [c for c in range(n_cams) if per_cam[c] < 30]
    if warn:
        lines.append("")
        lines.append("WARNING: " + ", ".join(labels[c] for c in warn) + " saw the board in under 30 shared views. "
                     "Record again and spend more time where that camera and its neighbours overlap.")
    if max(rms) > 2:
        lines.append("WARNING: an error over 2 px. Check that no camera moved during the recording, then record again.")
    if compare_to:
        lines += [""] + compare(cams, compare_to)

    out = Path(out) if out else recording / "camera_calibration.toml"
    tri.save_cameras(out, cams, {
        "charuco_square_size": B["square"], "charuco_board": B["name"],
        "path_to_recorded_videos": str(recording.resolve()),
        "date_time_calibrated": cl["meta"].get("started_at") or datetime.now().isoformat(timespec="seconds"),
        "groundplane_calibration": floor is not None, "up": up,
        "rms_px": rms, "views": len(shared), "square_measured_mm": sq,
        "made_by": "Markerless_Mocap processing/calibrate.py", "lens": lens_note, "note": world_note})
    report = "\n".join(lines)
    (out.parent / "calibration_report.txt").write_text(report + "\n")
    print("\n" + report)
    print(f"\nSaved {out}\n  and {out.parent / 'calibration_report.txt'} ({(time.time() - t_start) / 60:.1f} min)")
    return out, cams, {"rms": rms, "square_mm": sq, "views": len(shared)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", help="calibration recording folder, or its label (calib-start), or 'latest'")
    ap.add_argument("--board", type=Path, default=DEFAULT_BOARD)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--floor", type=float, help="seconds into the recording when the board lay flat on the table")
    ap.add_argument("--compare", help="an earlier calibration: a .toml, or a calibration recording's folder or label")
    ap.add_argument("--fit-lens", action="store_true")
    ap.add_argument("--max-shift", type=float, default=1.5,
                    help="skip views where the board moved more than this many px between camera frames")
    a = ap.parse_args(argv)
    a.recording = session_io.find_recording(a.recording)
    if not (a.recording / "session.json").exists():
        raise SystemExit(f"No session.json in {a.recording}: give the calibration recording's folder.")
    compare_to = a.compare
    if compare_to and not str(compare_to).lower().endswith(".toml"):
        compare_to = session_io.find_recording(compare_to) / "camera_calibration.toml"
        if not compare_to.exists():
            raise SystemExit(f"{compare_to.parent.name} hasn't been calibrated yet: run calibrate.py on it first.")
    calibrate(a.recording, a.board, a.out, a.every, a.floor, compare_to, a.fit_lens, a.max_shift)


if __name__ == "__main__":
    main()
