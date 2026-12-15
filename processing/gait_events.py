"""Gait events and step measures from a processed walking recording (treadmill or overground).

    python processing\\gait_events.py "<recording>\\processed" --treadmill-speed 0.8
    python processing\\gait_events.py "<recording>\\processed"                 (overground)

Heel strike and toe off come from the feet's position relative to the pelvis along the
walking direction (Zeni et al. 2008): a heel strike is when the heel is furthest ahead of
the pelvis, a toe off when the toe is furthest behind it. This works on a treadmill, where
the body stays in place. Uses MediaPipe's heel (29, 30) and toe-tip (31, 32) points, or the
same points from RTMPose's Halpe-26 feet.

Writes gait_events.csv (one row per stride) and gait_summary.txt (left, right and
symmetry). Step length is the distance between the heels along the walking direction at
heel strike. Check the first takes against the clinic's own measure (a 10 m walk time, or
an instrumented walkway) before relying on them.
"""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

L_HEEL, R_HEEL, L_TOE, R_TOE, L_HIP, R_HIP = 29, 30, 31, 32, 23, 24


def walking_axis(xyz, up):
    """Unit horizontal vector pointing the way the person faces (toes ahead of heels)."""
    up = np.asarray(up, float) / np.linalg.norm(up)
    foot = np.concatenate([xyz[:, L_TOE] - xyz[:, L_HEEL], xyz[:, R_TOE] - xyz[:, R_HEEL]])
    foot = foot[np.isfinite(foot).all(1)]
    if len(foot) < 10:
        raise SystemExit("Too few frames with heels and toes: are the feet in every camera's view?")
    fwd = np.median(foot, axis=0)
    fwd = fwd - fwd @ up * up
    return fwd / np.linalg.norm(fwd)


def events(signal, fps, kind="max", min_stride_s=0.6):
    from scipy.signal import find_peaks
    s = signal.copy()
    ok = np.isfinite(s)
    if ok.sum() < fps:
        return np.array([], int)
    s[~ok] = np.interp(np.flatnonzero(~ok), np.flatnonzero(ok), s[ok])
    s = s if kind == "max" else -s
    prom = 0.25 * (np.percentile(s, 95) - np.percentile(s, 5))
    peaks, _ = find_peaks(s, distance=max(1, int(min_stride_s * fps)), prominence=prom)
    return peaks


def analyse(processed, treadmill_speed=None):
    processed = Path(processed)
    info = json.loads((processed / "run_info.json").read_text())
    fps = float(info.get("fps", 30))
    up = np.asarray(info.get("up", [0, 0, 1]), float)
    xyz = np.load(processed / "points_3d.npy") / 1000.0          # metres
    fwd = walking_axis(xyz, up)
    pelvis = (xyz[:, L_HIP] + xyz[:, R_HIP]) / 2
    rel = lambda p: (xyz[:, p] - pelvis) @ fwd                    # noqa: E731
    hs = {"L": events(rel(L_HEEL), fps, "max"), "R": events(rel(R_HEEL), fps, "max")}
    to = {"L": events(rel(L_TOE), fps, "min"), "R": events(rel(R_TOE), fps, "min")}
    heel = {"L": xyz[:, L_HEEL] @ fwd, "R": xyz[:, R_HEEL] @ fwd}
    all_hs = sorted([(f, s) for s in "LR" for f in hs[s]])
    rows = []
    for side in "LR":
        other = "R" if side == "L" else "L"
        h = hs[side]
        for a, b in zip(h[:-1], h[1:]):
            toes = [x for x in to[side] if a < x < b]
            prev_other = [f for f, s in all_hs if s == other and f < a]
            stride = (b - a) / fps
            row = {"foot": side, "heel_strike_s": a / fps, "stride_time_s": stride,
                   "toe_off_s": toes[0] / fps if toes else np.nan,
                   "stance_time_s": (toes[0] - a) / fps if toes else np.nan,
                   "step_time_s": (a - prev_other[-1]) / fps if prev_other else np.nan,
                   "step_length_m": abs(heel[side][a] - heel[other][a]) if np.isfinite(heel[other][a]) else np.nan}
            row["swing_time_s"] = stride - row["stance_time_s"]
            row["stance_pct"] = 100 * row["stance_time_s"] / stride
            rows.append(row)
    if not rows:
        raise SystemExit("No complete strides found: walk for at least 10 s with the feet in view.")
    with open(processed / "gait_events.csv", "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        for r in sorted(rows, key=lambda r: r["heel_strike_s"]):
            w.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})
    summ = summarize(rows, fps, pelvis @ fwd, treadmill_speed)
    (processed / "gait_summary.txt").write_text(summ + "\n", encoding="utf-8")
    print(summ)
    return rows


def summarize(rows, fps, pelvis_fwd, treadmill_speed):
    keys = ["stride_time_s", "step_time_s", "stance_pct", "swing_time_s", "step_length_m"]
    lines = [f"{'':18s}{'left':>9s}{'right':>9s}{'symmetry %':>12s}"]
    for k in keys:
        L = np.nanmean([r[k] for r in rows if r["foot"] == "L"])
        R = np.nanmean([r[k] for r in rows if r["foot"] == "R"])
        si = 100 * abs(L - R) / ((L + R) / 2) if np.isfinite(L) and np.isfinite(R) and L + R else np.nan
        lines.append(f"{k:18s}{L:>9.3f}{R:>9.3f}{si:>12.1f}")
    n_steps = sum(1 for r in rows if np.isfinite(r["step_time_s"]))
    step_time = np.nanmean([r["step_time_s"] for r in rows])
    lines.append(f"cadence: {60 / step_time:.1f} steps/min ({n_steps} steps)")
    if treadmill_speed:
        lines.append(f"walking speed: {treadmill_speed:.2f} m/s (treadmill belt)")
    else:
        ok = np.isfinite(pelvis_fwd)
        if ok.sum() > fps:
            speed = abs(pelvis_fwd[ok][-1] - pelvis_fwd[ok][0]) / (ok.sum() / fps)
            lines.append(f"walking speed: {speed:.2f} m/s (pelvis travel)")
    lines.append("Symmetry: |left - right| / mean. Check against the clinic's own measure before relying on it.")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("processed")
    ap.add_argument("--treadmill-speed", type=float, help="belt speed in m/s, if on the treadmill")
    a = ap.parse_args(argv)
    return analyse(a.processed, a.treadmill_speed)


if __name__ == "__main__":
    main()
