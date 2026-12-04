"""Do the cameras agree on where the body is? Run it when reprojection errors are large.

    python processing\\check_tracking.py "<recording>\\processed"

Two different problems both make the 3D fall apart, and they need different fixes:

  A. A camera is following someone else. With a therapist beside the patient, MediaPipe
     can lock on to the therapist in one camera. Fix: draw a box around the patient in
     each camera (processing\\pick_regions.py) and run MediaPipe again.
  B. The calibration doesn't fit the recording: a camera was moved or turned after the
     board was recorded. Fix: a calibration recorded with the cameras exactly as they were.

How it tells them apart, without any 3D: when two cameras see the same body, each point
in one picture must lie on a particular line in the other picture (epipolar geometry).
For every frame it measures how far the points are from their lines

  - with the calibration in use, and
  - with the one geometry that fits the most points in this recording, whatever the
    calibration says (found by RANSAC, like a calibration from the body itself).

Frames that fit the recording's own geometry are frames where both cameras follow the
same body. If the calibration also fits those frames, it's fine and the rest are
mix-ups (A). If it doesn't, the calibration is off (B). The report lists the times when
the cameras disagree so you can look at them in viewer.html.

What it can't see: a camera turned exactly sideways along the line joining the cameras
moves points along their lines, which changes neither this check nor the reprojection
error. Implausible bone lengths in summary.txt (shoulders much narrower or wider than the
person's) are the clue then.

The geometry found from the body is only used for this check. It isn't accurate enough to
measure with: on our own recordings it can sit 20+ degrees away from the board calibration
while fitting almost as well, because body points are a few pixels uncertain.
"""
import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402
import triangulate as tri  # noqa: E402
from keypoints import LEFT_HAND, RIGHT_HAND  # noqa: E402

BODY_POINTS = list(range(0, 25)) + RIGHT_HAND + LEFT_HAND      # head, trunk, arms, hands (not legs)
MAX_PAIRS = 30000
AGREE_PX = 8.0
DISAGREE_PX = 25.0


def skew(t):
    return np.array([[0, -t[2], t[1]], [t[2], 0, -t[0]], [-t[1], t[0], 0]])


def sampson_px(E, x0, x1, f):
    """Distance of each point pair from fitting the geometry E, in pixels (Sampson's approximation).
    x0, x1: (n, 2) undistorted, normalised points in the two cameras."""
    a = np.c_[x0, np.ones(len(x0))]
    b = np.c_[x1, np.ones(len(x1))]
    Ea, Etb = a @ E.T, b @ E
    num = np.sum(b * Ea, axis=1)
    den = Ea[:, 0] ** 2 + Ea[:, 1] ** 2 + Etb[:, 0] ** 2 + Etb[:, 1] ** 2
    return np.abs(num) / np.sqrt(np.maximum(den, 1e-18)) * f


def correspondences(kp, c0, c1, cams, min_conf):
    """Normalised points seen confidently by both cameras: (x0, x1, frame index)."""
    a, b = kp[c0][:, BODY_POINTS], kp[c1][:, BODY_POINTS]
    ok = (np.isfinite(a[..., :2]).all(-1) & np.isfinite(b[..., :2]).all(-1)
          & (np.nan_to_num(a[..., 2]) >= min_conf) & (np.nan_to_num(b[..., 2]) >= min_conf))
    f, p = np.nonzero(ok)
    x0 = tri.undistort(a[f, p, :2].astype(float), cams[c0])
    x1 = tri.undistort(b[f, p, :2].astype(float), cams[c1])
    return x0, x1, f


def calibration_E(cams, c0, c1):
    R = cams[c1]["R"] @ cams[c0]["R"].T
    t = cams[c1]["t"] - R @ cams[c0]["t"]
    return skew(t / np.linalg.norm(t)) @ R


def recording_E(x0, x1, f):
    """The geometry fitting the most point pairs (RANSAC essential matrix), or None."""
    if len(x0) > MAX_PAIRS:
        pick = np.linspace(0, len(x0) - 1, MAX_PAIRS).astype(int)
        x0, x1 = x0[pick], x1[pick]
    E, _ = cv2.findEssentialMat(x0, x1, np.eye(3), method=cv2.RANSAC, prob=0.999, threshold=4.0 / f)
    if E is None:
        return None
    return E[:3]


def per_frame(err, frames, n):
    out = np.full(n, np.nan)
    order = np.argsort(frames, kind="stable")
    fs, es = frames[order], err[order]
    starts = np.r_[0, np.nonzero(np.diff(fs))[0] + 1]
    for s, e in zip(starts, np.r_[starts[1:], len(fs)]):
        out[fs[s]] = np.median(es[s:e])
    return out


def time_ranges(bad, seconds, min_s=2.0, max_gap=15):
    """[(start s, end s)] of stretches where bad is True (gaps of up to max_gap frames bridged)."""
    idx = np.nonzero(bad)[0]
    out = []
    if not len(idx):
        return out
    start = prev = idx[0]
    for i in list(idx[1:]) + [None]:
        if i is not None and i - prev <= max_gap:
            prev = i
            continue
        if seconds[prev] - seconds[start] >= min_s:
            out.append((seconds[start], seconds[prev]))
        if i is not None:
            start = prev = i
    return out


def pct(x, of):
    return 100.0 * x / max(of, 1)


def check_pair(kp, cams, c0, c1, n, secs, min_conf):
    """Returns (verdict, lines)."""
    labels = [c["name"] for c in cams]
    head = f"{labels[c0]} and {labels[c1]}"
    x0, x1, fr = correspondences(kp, c0, c1, cams, min_conf)
    if len(x0) < 300:
        return "too few", [f"{head}: only {len(x0)} body points seen confidently by both cameras; not enough to check."]
    f = float(np.sqrt(cams[c0]["K"][0, 0] * cams[c1]["K"][0, 0]))
    cal = per_frame(sampson_px(calibration_E(cams, c0, c1), x0, x1, f), fr, n)
    E = recording_E(x0, x1, f)
    own = per_frame(sampson_px(E, x0, x1, f), fr, n) if E is not None else np.full(n, np.nan)
    seen = np.isfinite(cal)
    n_seen = int(seen.sum())
    body_ok = seen & (own < AGREE_PX)
    cal_ok = seen & (cal < AGREE_PX)
    cal_bad = seen & (cal > DISAGREE_PX)
    fit_on_body = pct((body_ok & cal_ok).sum(), body_ok.sum())
    L = [f"{head}: {len(x0)} body points in {n_seen} frames seen confidently by both cameras",
         "  Distance from fitting the calibration, per frame (median of the frame's points):",
         f"    under {AGREE_PX:g} px (cameras agree)        {pct(cal_ok.sum(), n_seen):5.1f}% of frames",
         f"    {AGREE_PX:g}-{DISAGREE_PX:g} px                         {pct((seen & ~cal_ok & ~cal_bad).sum(), n_seen):5.1f}%",
         f"    over {DISAGREE_PX:g} px (cameras disagree)     {pct(cal_bad.sum(), n_seen):5.1f}%",
         f"    median {np.nanmedian(cal):.1f} px",
         f"  Frames where both cameras fit one body geometry (found from this recording): "
         f"{pct(body_ok.sum(), n_seen):.0f}%; the calibration fits {fit_on_body:.0f}% of those."]
    with np.errstate(all="ignore"):
        own_med = float(np.nanmedian(own[body_ok])) if body_ok.any() else np.nan
        cal_med = float(np.nanmedian(cal[body_ok])) if body_ok.any() else np.nan
    if body_ok.any():
        L.append(f"  On those frames: {cal_med:.1f} px from the calibration vs {own_med:.1f} px from the body's own "
                 "geometry (MediaPipe's own noise).")
    if pct(cal_ok.sum(), n_seen) >= 70:
        verdict = "ok"
        L.append("  -> The cameras agree with each other and with the calibration most of the time.")
        if cal_med > own_med + 3:
            L.append("     The calibration fits a little worse than the body's own geometry: a camera may have "
                     "moved slightly since it was recorded. Recalibrate when you can.")
        bad = cal_bad
    elif pct(body_ok.sum(), n_seen) < 30:
        verdict = "no consistent body"
        L.append("  -> The two cameras rarely agree on one body, even ignoring the calibration. Most likely a "
                 "camera is following someone else much of the time, or the person is mostly hidden. Look at "
                 "the times below in viewer.html; if a camera's skeleton is on the wrong person, draw a box "
                 "around the patient (processing\\pick_regions.py) and run MediaPipe again.")
        bad = cal_bad
    elif fit_on_body >= 60:
        verdict = "camera follows someone else"
        L.append("  -> The calibration fits whenever both cameras follow the same body; the other frames are "
                 "mix-ups. Check the times below in viewer.html; if a camera's skeleton is on the wrong person, "
                 "draw a box around the patient (processing\\pick_regions.py) and run MediaPipe again.")
        bad = seen & ~body_ok & cal_bad
    else:
        verdict = "calibration off"
        L.append("  -> Both cameras follow the same body, but the calibration doesn't fit it: a camera was moved "
                 "or turned after the calibration was recorded. The 3D for this recording can't be trusted with "
                 "this calibration. Use one recorded with the cameras exactly as they were.")
        bad = np.zeros(n, bool)
    ranges = time_ranges(bad, secs)
    if ranges:
        L.append("  When the cameras disagree (2 s or longer; check these in viewer.html):")
        for a, b in ranges[:20]:
            L.append(f"    {int(a // 60)}:{a % 60:04.1f} - {int(b // 60)}:{b % 60:04.1f}  ({a:.0f}-{b:.0f} s)")
        if len(ranges) > 20:
            L.append(f"    ... and {len(ranges) - 20} more")
    return verdict, L


def check(processed, min_conf=0.7):
    processed = Path(processed)
    kp = np.load(processed / "keypoints_2d.npy")
    cams = tri.load_cameras(processed / "calibration.toml")
    secs, _ = session_io.read_frame_times(processed / "frame_times.csv")
    n = kp.shape[1]
    lines = [f"Do the cameras agree? {processed.parent.name} ({processed.name}), {n} frames", ""]
    verdicts = []
    for c in range(1, kp.shape[0]):
        v, L = check_pair(kp, cams, 0, c, n, secs, min_conf)
        verdicts.append(v)
        lines += L + [""]
    report = "\n".join(lines)
    (processed / "tracking_check.txt").write_text(report + "\n", encoding="utf-8")
    print(report)
    print(f"Saved {processed / 'tracking_check.txt'}")
    print("Overall:", "OK" if verdicts and all(v == "ok" for v in verdicts) else "CHECK the camera pairs above")
    return verdicts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("processed", help="the processed folder made by process_recording.py, or the recording's label")
    ap.add_argument("--min-confidence", type=float, default=0.7)
    a = ap.parse_args(argv)
    a.processed = session_io.find_processed(a.processed)
    for name in ("keypoints_2d.npy", "calibration.toml", "frame_times.csv"):
        if not (a.processed / name).exists():
            raise SystemExit(f"No {name} in {a.processed}. Give the processed folder process_recording.py made.")
    check(a.processed, a.min_confidence)


if __name__ == "__main__":
    main()
