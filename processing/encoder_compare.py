"""Compare our elbow or wrist angle with the encoder brace, frame by frame.

Record with the brace on and the trigger box running (hardware sync), then process as usual:

    python acquisition\\record_session.py --label brace-test --trigger auto --encoders
    python processing\\process_recording.py "<recording>" --calibration "<calibration.toml>"
    python processing\\encoder_compare.py "<recording>\\processed" --measure R_elbow_flexion_deg --channel 0 --zero 0 3

--zero A B: seconds A to B of the recording, when the joint was held at the brace's zero
(arm straight for the elbow). The brace's reading there becomes 0; flexion counts up from it
(the direction is found from the data). --zero-angle sets what our measure should read
there, if not 0.

Every pulse of the trigger box is one frame in every camera and one encoder reading, so the
two line up exactly; the tool still checks for a frame of lag either way and reports it.
Writes encoder_compare.csv and encoder_compare.png next to the processed folder's files.

The brace's hinge doesn't sit exactly on the elbow's axis, so expect a few degrees of
difference at the ends of the range; the curve shapes and timing should match closely.
"""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

from validate_static import read_angles


def read_encoders(recording):
    path = Path(recording) / "encoders.csv"
    if not path.exists():
        raise SystemExit(f"No encoders.csv in {recording}: record with --trigger auto --encoders.")
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    pulse = np.array([int(r["pulse"]) for r in rows])
    raw = np.array([[float(r["raw0"]), float(r["raw1"])] for r in rows])
    raw[raw < 0] = np.nan
    return pulse, raw * 360.0 / 4096.0


def unwrap_deg(a):
    out = a.copy()
    ok = np.isfinite(a)
    out[ok] = np.degrees(np.unwrap(np.radians(a[ok])))
    return out


def frame_pulses(processed, session):
    """Pulse number for each processed frame: the first camera's recorded frame index + the pulses
    already sent when recording started (frame 0 of the recording = pulse pulses_at_start + 1)."""
    with open(Path(processed) / "frame_times.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    col = [k for k in rows[0] if k.endswith("_frame")][0]
    start = int((session.get("trigger") or {}).get("pulses_at_start") or 0)
    return np.array([int(r[col]) for r in rows]) + start + 1


def compare(processed, measure, channel=0, zero=None, zero_angle=0.0, max_lag=3):
    processed = Path(processed)
    recording = processed.parent
    session = json.loads((recording / "session.json").read_text())
    if not session.get("trigger"):
        raise SystemExit("This recording wasn't hardware-triggered, so frames and encoder readings can't be matched.")
    A = read_angles(processed)
    if measure not in A:
        raise SystemExit(f"{measure} isn't a column of angles.csv")
    ours, t = A[measure], A["seconds"]
    pulse, deg = read_encoders(recording)
    enc_by_pulse = dict(zip(pulse.tolist(), unwrap_deg(deg[:, channel]).tolist()))
    fp = frame_pulses(processed, session)

    best = None
    for lag in range(-max_lag, max_lag + 1):
        enc = np.array([enc_by_pulse.get(p + lag, np.nan) for p in fp])
        ok = np.isfinite(enc) & np.isfinite(ours)
        if ok.sum() < 30:
            continue
        r = abs(np.corrcoef(enc[ok], ours[ok])[0, 1])
        if best is None or r > best[1]:
            best = (lag, r, enc)
    if best is None:
        raise SystemExit("Too few frames with both an encoder reading and our measure.")
    lag, _, enc = best
    if zero:
        m = (t >= zero[0]) & (t <= zero[1]) & np.isfinite(enc)
        if m.sum() < 3:
            raise SystemExit("No encoder readings in the --zero window.")
        enc = enc - np.median(enc[m])
    else:
        enc = enc - np.nanmedian(enc)
    ok = np.isfinite(enc) & np.isfinite(ours)
    sign = 1.0 if np.corrcoef(enc[ok], ours[ok])[0, 1] >= 0 else -1.0
    enc = sign * enc + zero_angle
    if not zero:                                   # no zero pose: report shape agreement only
        enc = enc - np.nanmean(enc[ok]) + np.nanmean(ours[ok])
    d = ours[ok] - enc[ok]
    res = {"frames": int(ok.sum()), "lag_frames": lag, "r": float(np.corrcoef(enc[ok], ours[ok])[0, 1]),
           "bias": float(d.mean()), "rmse": float(np.sqrt(np.mean(d ** 2))), "sd": float(d.std()),
           "zeroed": bool(zero)}
    with open(processed / "encoder_compare.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["seconds", "ours", "encoder"])
        for i in range(len(t)):
            w.writerow([f"{t[i]:.3f}", f"{ours[i]:.2f}" if np.isfinite(ours[i]) else "",
                        f"{enc[i]:.2f}" if np.isfinite(enc[i]) else ""])
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(11, 3.2))
        ax.plot(t, ours, lw=0.8, label=f"ours ({measure})")
        ax.plot(t, enc, lw=0.8, label="encoder brace")
        ax.set_xlabel("seconds")
        ax.set_ylabel("degrees")
        ax.legend(frameon=False)
        ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(processed / "encoder_compare.png", dpi=120)
        plt.close(fig)
    except ImportError:
        pass
    print(f"{measure} vs encoder channel {channel}: {res['frames']} frames, lag {lag} frame(s), r = {res['r']:.3f}, "
          f"bias {res['bias']:.1f} deg, RMSE {res['rmse']:.1f} deg"
          + ("" if zero else " (no --zero pose given: bias is forced to 0, only the shape is compared)"))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("processed")
    ap.add_argument("--measure", default="R_elbow_flexion_deg")
    ap.add_argument("--channel", type=int, default=0, choices=[0, 1])
    ap.add_argument("--zero", type=float, nargs=2, metavar=("START_S", "END_S"))
    ap.add_argument("--zero-angle", type=float, default=0.0)
    a = ap.parse_args(argv)
    return compare(a.processed, a.measure, a.channel, a.zero, a.zero_angle)


if __name__ == "__main__":
    main()
