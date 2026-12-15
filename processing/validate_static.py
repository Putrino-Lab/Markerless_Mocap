"""Check our angles and hand measures against known values: goniometer readings, objects of
known size, printed angle wedges.

1. Make a trial sheet for a processed staff recording, then fill it in during the session:

       python processing\\validate_static.py template "<recording>\\processed"

   writes validation_trials.csv next to it, one row per hold:
       start_s, end_s    when the pose was held (seconds, as in the viewer's timeline)
       measure           a column of angles.csv, e.g. R_elbow_flexion_deg, R_grip_aperture_mm
       reference         the goniometer reading, object diameter, or wedge angle
       note              free text (e.g. "goniometer, lateral epicondyle")

2. Score it:

       python processing\\validate_static.py score "<recording>\\processed"

   prints and saves validation_results.csv: per hold the mean and SD of our measure over the
   middle 60% of the hold, its error against the reference, and per measure the mean error
   (bias), mean absolute error and the 95% limits of agreement.

Our elbow and wrist angles are not ISB joint angles, so a steady offset against a goniometer
is expected; what matters is that the error is small and steady across poses.
"""
import argparse
import csv
from pathlib import Path

import numpy as np

TEMPLATE_ROWS = [
    ("", "", "R_elbow_flexion_deg", "", "goniometer: arm straight"),
    ("", "", "R_elbow_flexion_deg", "", "goniometer: about 45 deg"),
    ("", "", "R_elbow_flexion_deg", "", "goniometer: about 90 deg"),
    ("", "", "R_elbow_flexion_deg", "", "goniometer: about 135 deg"),
    ("", "", "R_wrist_flexion_deg", "", "wedge 30 deg, palm down"),
    ("", "", "R_grip_aperture_mm", "", "40 mm gauge, thumb and index"),
    ("", "", "R_grip_aperture_mm", "", "80 mm gauge, thumb and index"),
]


def read_angles(processed):
    with open(Path(processed) / "angles.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit("angles.csv is empty")
    cols = {k: np.array([float(r[k]) if r[k] not in ("", "nan") else np.nan for r in rows]) for k in rows[0]
            if k not in ("clock_time",)}
    return cols


def hold_stats(t, y, start, end, keep=0.6):
    """Mean and SD of y over the middle `keep` share of [start, end] (ignores getting into and out of the pose)."""
    pad = (end - start) * (1 - keep) / 2
    m = (t >= start + pad) & (t <= end - pad) & np.isfinite(y)
    if m.sum() < 3:
        return np.nan, np.nan, int(m.sum())
    return float(np.mean(y[m])), float(np.std(y[m])), int(m.sum())


def score(processed, trials_csv=None, out_csv=None):
    processed = Path(processed)
    trials_csv = Path(trials_csv) if trials_csv else processed / "validation_trials.csv"
    A = read_angles(processed)
    t = A["seconds"]
    results = []
    with open(trials_csv, newline="") as f:
        for row in csv.DictReader(f):
            if not row.get("start_s") or not row.get("reference"):
                continue
            meas = row["measure"].strip()
            if meas not in A:
                raise SystemExit(f"{meas} isn't a column of angles.csv. Columns: {', '.join(k for k in A if k not in ('frame', 'seconds'))}")
            mean, sd, n = hold_stats(t, A[meas], float(row["start_s"]), float(row["end_s"]))
            ref = float(row["reference"])
            results.append({"measure": meas, "start_s": row["start_s"], "end_s": row["end_s"], "reference": ref,
                            "ours_mean": mean, "ours_sd": sd, "frames": n, "error": mean - ref,
                            "note": row.get("note", "")})
    if not results:
        raise SystemExit(f"No filled-in rows in {trials_csv} (each needs start_s, end_s, measure and reference).")
    out_csv = Path(out_csv) if out_csv else processed / "validation_results.csv"
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, list(results[0]))
        w.writeheader()
        for r in results:
            w.writerow({k: (f"{v:.2f}" if isinstance(v, float) else v) for k, v in r.items()})
    lines = [f"{'measure':24s}{'holds':>6s}{'bias':>8s}{'MAE':>8s}{'LoA low':>9s}{'LoA high':>9s}"]
    summary = {}
    for meas in sorted({r["measure"] for r in results}):
        e = np.array([r["error"] for r in results if r["measure"] == meas and np.isfinite(r["error"])])
        if not len(e):
            continue
        bias, mae = float(e.mean()), float(np.abs(e).mean())
        sd = float(e.std(ddof=1)) if len(e) > 1 else np.nan
        summary[meas] = {"holds": len(e), "bias": bias, "mae": mae, "loa": (bias - 1.96 * sd, bias + 1.96 * sd)}
        lines.append(f"{meas:24s}{len(e):>6d}{bias:>8.1f}{mae:>8.1f}{bias - 1.96 * sd:>9.1f}{bias + 1.96 * sd:>9.1f}")
    print("\n".join(lines))
    print(f"\nPer-hold results: {out_csv}")
    return summary


def template(processed):
    path = Path(processed) / "validation_trials.csv"
    if path.exists():
        raise SystemExit(f"{path} already exists; edit it, or delete it to start again.")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["start_s", "end_s", "measure", "reference", "note"])
        w.writerows(TEMPLATE_ROWS)
    print(f"Wrote {path}. Fill in start_s, end_s and reference for each hold (Excel is fine), then run score.")
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["template", "score"])
    ap.add_argument("processed")
    ap.add_argument("--trials")
    a = ap.parse_args(argv)
    return template(a.processed) if a.action == "template" else score(a.processed, a.trials)


if __name__ == "__main__":
    main()
