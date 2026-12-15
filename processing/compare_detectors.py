"""Compare two 2D detectors on one recording: MediaPipe Holistic and RTMPose by default.

    conda activate mocap-process
    python processing\\compare_detectors.py "<recording folder>" --calibration "<recording folder>\\processed\\calibration.toml" --start 60 --end 240

For each model it uses a processed folder in the recording that already covers the time
asked for (the processed folder MediaPipe made earlier, for example), or runs
process_recording.py into processed_<model>[_<start>-<end>s], without the viewer or
videos. Use the same calibration for both: the calibration.toml in the existing
processed folder is the one MediaPipe's run used. Then, on the frames both have:

  2D          share of camera views where each point was found, above that model's own
              confidence cut (0.5 MediaPipe, 0.3 RTMPose)
  3D          share of frames with a 3D point; reprojection error (median, 90th percentile)
  steadiness  jitter of the raw 3D points (frame-to-frame change in velocity, mm per frame^2);
              spread (coefficient of variation) of segment lengths that should not change
  angles      for each angle: frames both have, mean difference (second minus first), SD of
              the difference, RMS difference, correlation

Neither model is ground truth: lower reprojection error, lower jitter and steadier segment
lengths mean more self-consistent, not more anatomically right. The angle table shows how
much the choice of detector changes the numbers we would report.

Writes compare_<first>_vs_<second>[_<start>-<end>s]\\ in the recording folder: summary.txt,
metrics.csv, angles.csv and angles.png. Everything stays on the laptop.

Any two processed folders of the same recording (MediaPipe with and without its own
smoothing, for example):

    python processing\\compare_detectors.py --folders "<rec>\\processed" "<rec>\\processed_nosmooth"

Notes on reading it: trunk_forward is measured from each run's own usual position, so it is
re-referenced here to the median over the shared frames. MediaPipe smooths its landmarks
across frames unless run with --no-mediapipe-smoothing, so its "raw" jitter is already
filtered; compare jitter only between runs made the same way.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402
from keypoints import GROUPS, SEGMENTS  # noqa: E402

NAMES = {"holistic": "MediaPipe Holistic", "tasks": "MediaPipe Tasks", "rtmpose": "RTMPose", "fake": "stand-in"}
PLOT = ["R_elbow_flexion_deg", "L_elbow_flexion_deg", "R_shoulder_elevation_deg", "L_shoulder_elevation_deg"]


# ------------------------------------------------------------------ finding or making the runs

def run_info(folder):
    p = Path(folder) / "run_info.json"
    return json.loads(p.read_text()) if p.exists() else None


def covers(info, start, end):
    """True if a run's time span includes [start, end] (end None = to the end of the recording)."""
    s, e = info.get("start_s") or 0.0, info.get("end_s")
    if s > (start or 0.0) + 1e-6:
        return False
    if e is None:
        return True
    return end is not None and e >= end - 1e-6


def find_processed(recording, model, start, end):
    """A processed folder in the recording made with this model that covers [start, end], or None."""
    found = []
    for d in sorted(Path(recording).glob("processed*")):
        info = run_info(d)
        if not info or not (d / "points_3d_raw.npy").exists() or not (d / "angles.csv").exists():
            continue
        source = (info.get("two_d") or {}).get("source", "holistic")
        if source == "freemocap":           # FreeMoCap's 2D points are MediaPipe Holistic's
            source = "holistic"
        if source == model and covers(info, start, end):
            found.append(d)
    return found[0] if found else None


def part_name(start, end):
    return "" if not start and end is None else f"_{start:g}-{'end' if end is None else f'{end:g}'}s"


def ensure_run(recording, model, calibration, start, end, extra=()):
    d = find_processed(recording, model, start, end)
    if d:
        print(f"{NAMES.get(model, model)}: using {d.name}")
        return d
    out = Path(recording) / f"processed_{model}{part_name(start, end)}"
    print(f"{NAMES.get(model, model)}: running it into {out.name} (this is the slow part)")
    import process_recording
    argv = [str(recording), "--calibration", str(calibration), "--model", model, "--out", str(out),
            "--no-viewer", "--no-videos", "--start", str(start or 0.0)] + list(extra)
    if end is not None:
        argv += ["--end", str(end)]
    process_recording.main(argv)
    return out


# ------------------------------------------------------------------ reading a run

NEEDED = ("frame_times.csv", "angles.csv", "keypoints_2d.npy", "points_3d_raw.npy", "points_3d.npy",
          "reprojection_error.npy")


def load(folder):
    folder = Path(folder)
    missing = [n for n in NEEDED if not (folder / n).exists()]
    if missing:
        raise SystemExit(f"{folder} is missing {', '.join(missing)}: process the recording again with the current "
                         "process_recording.py, or point --models at another run.")
    info = run_info(folder) or {}
    seconds, _ = session_io.read_frame_times(folder / "frame_times.csv")
    with open(folder / "angles.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    cols = [c for c in (rows[0].keys() if rows else []) if c not in ("frame", "seconds", "clock_time")]
    angles = {c: np.array([float(r[c]) if r[c] not in ("", None) else np.nan for r in rows]) for c in cols}
    return {"folder": folder, "info": info, "t": np.asarray(seconds, float),
            "kp": np.load(folder / "keypoints_2d.npy", mmap_mode="r"),
            "raw": np.load(folder / "points_3d_raw.npy"), "clean": np.load(folder / "points_3d.npy"),
            "err": np.load(folder / "reprojection_error.npy", mmap_mode="r"), "angles": angles,
            "min_conf": info.get("min_confidence") or 0.5}


def match_frames(ta, tb, start=None, end=None, tol=0.005):
    """Indices (ia, ib) of frames at the same time (within tol s) in both runs, inside [start, end]."""
    ia = np.arange(len(ta))
    keep = np.ones(len(ta), bool)
    if start is not None:
        keep &= ta >= start - 1e-6
    if end is not None:
        keep &= ta <= end + 1e-6
    ia = ia[keep]
    order = np.argsort(tb)
    pos = np.clip(np.searchsorted(tb[order], ta[ia]), 1, len(tb) - 1) if len(tb) > 1 else np.zeros(len(ia), int)
    left, right = order[np.maximum(pos - 1, 0)], order[pos]
    ib = np.where(np.abs(tb[left] - ta[ia]) <= np.abs(tb[right] - ta[ia]), left, right)
    ok = np.abs(tb[ib] - ta[ia]) <= tol
    return ia[ok], ib[ok]


# ------------------------------------------------------------------ measures

def _pct(x):
    return float(100 * np.mean(x)) if np.size(x) else float("nan")


def group_metrics(run, idx, points):
    kp = np.asarray(run["kp"][:, idx][:, :, points])                 # (cams, frames, pts, 3)
    found2d = np.isfinite(kp[..., 0]) & (np.nan_to_num(kp[..., 2], nan=0.0) >= run["min_conf"])
    raw = run["raw"][idx][:, points]
    err = np.asarray(run["err"][:, idx][:, :, points], float)
    e = err[np.isfinite(err)]
    d2 = raw[2:] - 2 * raw[1:-1] + raw[:-2]
    jit = np.linalg.norm(d2, axis=-1)
    jit = jit[np.isfinite(jit)]
    return {"2d_found_pct": _pct(found2d), "3d_present_pct": _pct(np.isfinite(raw).all(-1)),
            "reproj_median_px": float(np.median(e)) if e.size else float("nan"),
            "reproj_p90_px": float(np.percentile(e, 90)) if e.size else float("nan"),
            "jitter_median_mm": float(np.median(jit)) if jit.size else float("nan")}


def segment_cv(run, idx):
    out = {}
    for name, (a, b) in SEGMENTS.items():
        L = np.linalg.norm(run["clean"][idx, a] - run["clean"][idx, b], axis=-1)
        L = L[np.isfinite(L)]
        out[name] = (float(100 * L.std() / L.mean()) if L.size > 10 and L.mean() > 0 else float("nan"), int(L.size))
    return out


RELATIVE = ("trunk_forward_mm",)          # measured from the run's own median position


def rereference(run, idx):
    """Measures taken relative to a run's own median (trunk_forward) are re-zeroed on the shared frames,
    so a whole-session run and a part-session run can be compared."""
    for c in RELATIVE:
        a = run["angles"].get(c)
        if a is None:
            continue
        a = np.asarray(a, float).copy()
        sub = a[idx]
        if np.isfinite(sub).any():
            a = a - np.nanmedian(sub)
        run["angles"][c] = a


def smoothing_note(run):
    s = ((run["info"].get("two_d") or {}).get("settings") or {})
    return "MediaPipe smoothing off" if s.get("smoothing") is False else ""


def angle_agreement(A, B, ia, ib):
    rows = []
    for c in A["angles"]:
        if c not in B["angles"]:
            continue
        a, b = A["angles"][c][ia], B["angles"][c][ib]
        ok = np.isfinite(a) & np.isfinite(b)
        n = int(ok.sum())
        if n < 10:
            rows.append({"angle": c, "frames": n, "mean_diff": np.nan, "sd_diff": np.nan, "rms_diff": np.nan, "r": np.nan})
            continue
        d = b[ok] - a[ok]
        r = float(np.corrcoef(a[ok], b[ok])[0, 1]) if a[ok].std() > 0 and b[ok].std() > 0 else np.nan
        rows.append({"angle": c, "frames": n, "mean_diff": float(d.mean()), "sd_diff": float(d.std()),
                     "rms_diff": float(np.sqrt(np.mean(d ** 2))), "r": r})
    return rows


# ------------------------------------------------------------------ writing it up

def model_name(run):
    src = (run["info"].get("two_d") or {}).get("source", "?")
    if src == "freemocap":
        return "MediaPipe Holistic (FreeMoCap)"
    return NAMES.get(src, src)


def fmt(v, nd=1):
    return "-" if v is None or not np.isfinite(v) else f"{v:.{nd}f}"


def compare(folder_a, folder_b, out_dir, start=None, end=None, plot=True):
    A, B = load(folder_a), load(folder_b)
    na, nb = model_name(A), model_name(B)
    na, nb = (f"{n} ({smoothing_note(r)})" if smoothing_note(r) else n for n, r in ((na, A), (nb, B)))
    if na == nb:
        na, nb = f"{na} ({A['folder'].name})", f"{nb} ({B['folder'].name})"
    ia, ib = match_frames(A["t"], B["t"], start, end)
    if len(ia) < 10:
        raise SystemExit(f"The two runs share only {len(ia)} frames: check they are from the same recording "
                         "and cover the same time.")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    groups = {"arms (shoulders, elbows, wrists)": GROUPS["arms"], "trunk": GROUPS["trunk"],
              "right hand": GROUPS["right_hand"], "left hand": GROUPS["left_hand"]}
    gm = {g: (group_metrics(A, ia, pts), group_metrics(B, ib, pts)) for g, pts in groups.items()}
    sa, sb = segment_cv(A, ia), segment_cv(B, ib)
    rereference(A, ia)
    rereference(B, ib)
    ag = angle_agreement(A, B, ia, ib)

    with open(out_dir / "metrics.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["measure", "group", na, nb])
        for g, (ma, mb) in gm.items():
            for k in ma:
                w.writerow([k, g, fmt(ma[k], 2), fmt(mb[k], 2)])
        for s in SEGMENTS:
            w.writerow(["segment_length_cv_pct", s, fmt(sa[s][0], 2), fmt(sb[s][0], 2)])
    with open(out_dir / "angles.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["angle", "frames", "mean_diff", "sd_diff", "rms_diff", "r"])
        w.writeheader()
        for r in ag:
            w.writerow({k: (fmt(v, 3) if isinstance(v, float) else v) for k, v in r.items()})

    t0, t1 = A["t"][ia[0]], A["t"][ia[-1]]
    W = max(20, len(na) + 2, len(nb) + 2)
    L = [f"{na} vs {nb}",
         f"  first:  {A['folder']}",
         f"  second: {B['folder']}",
         f"  {len(ia)} frames in both, {t0:.1f}-{t1:.1f} s",
         "",
         "Neither is ground truth: lower reprojection error and jitter and steadier segments mean more",
         "self-consistent tracking across the cameras, not more anatomically right.",
         "Jitter is of each run's raw 3D points: MediaPipe with its own smoothing on is already filtered.",
         "trunk_forward is re-zeroed to each run's median over the shared frames.",
         "",
         f"{'':34s}{na:>{W}s}{nb:>{W}s}"]
    labels = {"2d_found_pct": "2D found (% of camera views)", "3d_present_pct": "3D point present (% frames)",
              "reproj_median_px": "reprojection error, median (px)", "reproj_p90_px": "reprojection error, 90th pct (px)",
              "jitter_median_mm": "jitter, median (mm/frame^2)"}
    for g, (ma, mb) in gm.items():
        L.append(g)
        for k, lab in labels.items():
            L.append(f"  {lab:32s}{fmt(ma[k]):>{W}s}{fmt(mb[k]):>{W}s}")
    L += ["", "Segment length spread (coefficient of variation, %; lower = steadier)"]
    for s in SEGMENTS:
        L.append(f"  {s:32s}{fmt(sa[s][0]):>{W}s}{fmt(sb[s][0]):>{W}s}")
    L += ["", f"Angles: {nb} minus {na}, on frames both have",
          f"  {'':28s}{'frames':>8s}{'mean diff':>11s}{'SD diff':>9s}{'RMS diff':>10s}{'r':>7s}"]
    for r in ag:
        L.append(f"  {r['angle']:28s}{r['frames']:>8d}{fmt(r['mean_diff']):>11s}{fmt(r['sd_diff']):>9s}"
                 f"{fmt(r['rms_diff']):>10s}{fmt(r['r'], 2):>7s}")
    L += ["", "Units: degrees for *_deg, mm for *_mm, mm/s for *_mm_s."]
    text = "\n".join(L)
    (out_dir / "summary.txt").write_text(text + "\n", encoding="utf-8")
    if plot:
        plot_angles(A, B, ia, ib, na, nb, out_dir / "angles.png")
    print(text)
    print(f"\nSaved in {out_dir}")
    return out_dir


def plot_angles(A, B, ia, ib, na, nb, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cols = [c for c in PLOT if c in A["angles"] and c in B["angles"]]
    if not cols:
        return
    fig, axes = plt.subplots(len(cols), 1, figsize=(11, 2.3 * len(cols)), sharex=True)
    axes = np.atleast_1d(axes)
    t = A["t"][ia]
    for ax, c in zip(axes, cols):
        ax.plot(t, A["angles"][c][ia], lw=0.8, color="#2a6db0", label=na)
        ax.plot(t, B["angles"][c][ib], lw=0.8, color="#d9822b", label=nb)
        ax.set_ylabel(c.replace("_deg", " (°)").replace("_", " "), fontsize=8)
        ax.grid(alpha=0.3)
    axes[0].legend(loc="upper right", fontsize=8, frameon=False)
    axes[-1].set_xlabel("seconds")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", nargs="?", help="recording folder, or its label, or 'latest'")
    ap.add_argument("--folders", nargs=2, metavar=("FIRST", "SECOND"),
                    help="compare these two processed folders instead (same recording)")
    ap.add_argument("--calibration", help="needed only if a model still has to be run")
    ap.add_argument("--models", nargs=2, default=["holistic", "rtmpose"], metavar=("FIRST", "SECOND"))
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--rtm-mode", choices=["balanced", "performance", "lightweight"], default="balanced")
    a = ap.parse_args(argv)
    if a.folders:
        fa, fb = (Path(f) for f in a.folders)
        for f in (fa, fb):
            if not f.is_dir():
                raise SystemExit(f"Not a folder: {f}")
        out = fa.parent / f"compare_{fa.name}_vs_{fb.name}{part_name(a.start, a.end)}"
        return compare(fa, fb, out, a.start, a.end)
    if not a.recording:
        raise SystemExit("Give a recording folder, or --folders FIRST SECOND.")
    rec = session_io.find_recording(a.recording)
    folders = []
    for m in a.models:
        if not find_processed(rec, m, a.start, a.end) and not a.calibration:
            raise SystemExit(f"{NAMES.get(m, m)} still has to be run on this recording: add --calibration "
                             f"(for example \"{rec / 'processed' / 'calibration.toml'}\").")
        extra = ["--rtm-mode", a.rtm_mode] if m == "rtmpose" else []
        folders.append(ensure_run(rec, m, a.calibration, a.start, a.end, extra))
    out = rec / f"compare_{a.models[0]}_vs_{a.models[1]}{part_name(a.start, a.end)}"
    return compare(folders[0], folders[1], out, a.start, a.end)


if __name__ == "__main__":
    main()
