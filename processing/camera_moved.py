"""Did a camera move between the calibration and a recording?

A tripod nudged by a few millimetres after calibrating shifts the picture by a few pixels,
and every 3D point after that is slightly wrong. This compares each camera's first frames
in the calibration recording with its first frames in a later recording, using the still
background (walls, floor, furniture), and reports how far the picture moved.

    python processing\\camera_moved.py "<calibration recording>" "<recording>"

process_recording.py runs this by itself when the calibration file sits in its calibration
recording's folder (camera_calibration.toml), and warns when a camera moved.

Under about 1 px: fine. 1-3 px: small; recalibrate before the next session. Over 3 px:
recalibrate and re-run processing with the new calibration if you can (record a
calibration at the end of the session too: calib-end).
"""
import argparse
from pathlib import Path

import numpy as np

import session_io

OK_PX, WARN_PX = 1.0, 3.0


def background_shift(img_a, img_b, max_features=3000):
    """Median shift (px) of matched still features between two grey images, after fitting one
    rotation + translation + scale with RANSAC (people moving in the picture are outliers).
    Returns (shift_px, rotation_deg, inliers) or (nan, nan, 0) when too few features match."""
    import cv2
    orb = cv2.ORB_create(max_features)
    ka, da = orb.detectAndCompute(img_a, None)
    kb, db = orb.detectAndCompute(img_b, None)
    if da is None or db is None or len(ka) < 20 or len(kb) < 20:
        return float("nan"), float("nan"), 0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, n in (p for p in pairs if len(p) == 2) if m.distance < 0.75 * n.distance]
    if len(good) < 20:
        return float("nan"), float("nan"), 0
    pa = np.float32([ka[m.queryIdx].pt for m in good])
    pb = np.float32([kb[m.trainIdx].pt for m in good])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if M is None or inl is None or inl.sum() < 15:
        return float("nan"), float("nan"), 0
    inl = inl.ravel().astype(bool)
    moved = np.linalg.norm((pa[inl] @ M[:, :2].T + M[:, 2]) - pa[inl], axis=1)
    rot = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
    return float(np.median(moved)), rot, int(inl.sum())


def first_frame(cam, which=5):
    """A frame near the start (skips the very first, which some cameras over-expose), grey, full size."""
    import cv2
    with session_io.FrameReader(cam) as r:
        i = min(which, len(cam["offset"]) - 1)
        return cv2.cvtColor(r.image(i), cv2.COLOR_BGR2GRAY)


def check(calibration_recording, recording, quiet=False):
    _, cams_a = session_io.load_session(calibration_recording)
    _, cams_b = session_io.load_session(recording)
    by_label = {c["label"]: c for c in cams_a}
    out = {}
    for cb in cams_b:
        ca = by_label.get(cb["label"])
        if ca is None:
            continue
        shift, rot, n = background_shift(first_frame(ca), first_frame(cb))
        out[cb["label"]] = {"shift_px": shift, "rotation_deg": rot, "matches": n}
    if not quiet:
        print(report(out))
    return out


def report(res):
    lines = ["Camera movement since calibration (still background):"]
    for label, r in res.items():
        s = r["shift_px"]
        if not np.isfinite(s):
            verdict = "couldn't tell (too few still features matched)"
        elif s < OK_PX:
            verdict = "fine"
        elif s < WARN_PX:
            verdict = "moved a little: recalibrate before the next session"
        else:
            verdict = "MOVED: recalibrate, and re-run processing with a new calibration"
        shown = f"{s:.1f} px" if np.isfinite(s) else "-"
        lines.append(f"  {label:6s} {shown:>8s}  {verdict}")
    return "\n".join(lines)


def worst(res):
    vals = [r["shift_px"] for r in res.values() if np.isfinite(r["shift_px"])]
    return max(vals) if vals else float("nan")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("calibration_recording")
    ap.add_argument("recording")
    a = ap.parse_args(argv)
    return check(Path(a.calibration_recording), Path(a.recording))


if __name__ == "__main__":
    main()
