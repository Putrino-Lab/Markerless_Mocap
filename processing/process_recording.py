"""Turn a recording into 3D joint positions, joint angles and a viewer: the whole pipeline.

In the Miniforge Prompt, from the repo folder:

    conda activate mocap-process
    python processing\\process_recording.py "<recording folder>" --calibration "<calibration recording folder>"
    python processing\\process_recording.py arat --calibration calib-start      (newest recordings with those labels)

--calibration takes the calibration recording's folder (calibrate.py saves its
camera_calibration.toml there) or any calibration .toml, FreeMoCap's included.

Options:
    --start 60 --end 120   only this part, in seconds from the start of the recording.
                           MediaPipe runs at about 2-4 frames per second per camera, so try a
                           minute or two first; a 10-minute recording takes 1-2 hours.
    --from-freemocap DIR   use the 2D points FreeMoCap already found for this recording (its
                           folder in freemocap_data\\recording_sessions) instead of running
                           MediaPipe: minutes instead of hours.
    --model tasks          MediaPipe's newer models instead of Holistic (experimental).
    --model rtmpose        RTMPose instead of MediaPipe (rtmpose_detector.py; compare with compare_detectors.py).
    --redo-2d              run MediaPipe again even if this folder already has 2D points.
    --whole-picture        ignore regions.json (boxes around the patient from pick_regions.py).
    --cutoff 6 --hand-cutoff 8   low-pass filter cutoffs in Hz (body, hands).
    --auto-cutoff          use the cutoffs Winter's residual analysis suggests for this recording.
    --max-error 15         drop 3D points that disagree with a camera by more than this (px).
    --max-gap 10           fill gaps up to this many frames.
    --no-videos            make the viewer without camera videos (faster; 2D points on black).
    --demo                 also render demo.mp4 (cameras, 3D skeleton and timeline in one video).

What you get, in <recording>\\processed\\ (or processed_60-120s\\ for a part):
    viewer.html            open it in Edge or Chrome: camera videos with the 2D points, the 3D
                           skeleton you can turn and zoom, a timeline coloured by tracking quality,
                           and joint angles before and after filtering
    summary.txt            how well it tracked, what the cleaning removed, angle ranges, claps
    angles.csv             joint angles and hand measures per frame (opens in Excel)
    points_3d.csv          the final 3D position of every point per frame, mm (Excel, pandas)
    quality.csv            per frame: what each camera saw, reprojection error per camera
    overview.png           the same over time
    points_3d.npy          final 3D points (frames, 75, 3) in mm, NaN where unknown
    points_3d_raw.npy      straight from triangulation, before cleaning and filtering
    keypoints_2d.npy       MediaPipe's 2D points (cameras, frames, 75, 3): x, y, confidence
    reprojection_error.npy (cameras, frames, 75) pixels
    frame_times.csv        each frame's time and the frame number in every camera's file
    calibration.toml       the calibration used
    run_info.json, log.txt settings, versions and everything printed
"""
import argparse
import csv
import json
import platform
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import angles as ang  # noqa: E402
import detect_2d  # noqa: E402
import filtering as flt  # noqa: E402
import session_io  # noqa: E402
import triangulate as tri  # noqa: E402
from keypoints import ARMS, L_ELBOW, L_SHOULDER, L_WRIST, LEFT_HAND, R_ELBOW, R_SHOULDER, R_WRIST, RIGHT_HAND, NAMES  # noqa: E402

R_ARM, L_ARM = [R_SHOULDER, R_ELBOW, R_WRIST], [L_SHOULDER, L_ELBOW, L_WRIST]
SEEN = ("R_arm_seen", "L_arm_seen", "R_hand_seen", "L_hand_seen")


class Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            try:
                try:
                    st.write(s)
                except UnicodeEncodeError:
                    st.write(s.encode("ascii", "replace").decode("ascii"))
                st.flush()
            except OSError:
                pass                           # a console that went away shouldn't stop processing; the log still gets it
        return len(s)

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except OSError:
                pass

    def __getattr__(self, name):
        return getattr(self.streams[0], name)



# Seconds per frame for three cameras on the ARC laptop (Dec 2026): MediaPipe Holistic
# 0.53, RTMPose balanced on CPU 1.63; the range allows for slower and faster machines.
SECONDS_PER_FRAME = {"holistic": (0.4, 0.7), "tasks": (0.4, 0.7), "rtmpose": (1.2, 2.0)}

def find_calibration(path):
    path = Path(str(path))
    if not path.exists() and not str(path).lower().endswith(".toml"):
        path = session_io.find_recording(path)          # a calibration recording's label, e.g. calib-start
    if path.is_dir():
        for name in ("camera_calibration.toml", "calibration.toml"):
            if (path / name).exists():
                return path / name
        found = sorted(path.glob("*calibration*.toml"))
        if found:
            return found[0]
        raise SystemExit(f"No calibration .toml in {path}. Run processing\\calibrate.py on that recording first.")
    if not path.exists():
        raise SystemExit(f"Calibration not found: {path}")
    return path


def check_camera_movement(cal_path, recording):
    """When the calibration file sits in its own calibration recording, check that no camera moved
    between that recording and this one. Never stops processing; returns the result or None."""
    calib_rec = cal_path.parent
    if not (calib_rec / "session.json").exists() or calib_rec.resolve() == Path(recording).resolve():
        return None
    try:
        import camera_moved
        res = camera_moved.check(calib_rec, recording, quiet=True)
    except Exception as e:                       # noqa: BLE001  (a check, not a step)
        print(f"  (couldn't check for camera movement: {e})")
        return None
    print("  " + camera_moved.report(res).replace("\n", "\n  "))
    return res


def calibration_up(cal_path, cams):
    """'Up' from the calibration's metadata if it has a floor, else estimated from the cameras."""
    import tomllib
    with open(cal_path, "rb") as f:
        meta = tomllib.load(f).get("metadata", {})
    if meta.get("groundplane_calibration") and "up" in meta:     # calibrate.py --floor
        return np.array(meta["up"], float), True
    return tri.estimate_up(cams), False


def out_dir_for(recording, start, end, out):
    if out:
        return Path(out)
    part = "" if not start and end is None else f"_{start:g}-{'end' if end is None else f'{end:g}'}s"
    return Path(recording) / f"processed{part}"


def get_2d(cl, out, args):
    """Reuse, import or detect the 2D points."""
    kp_path = out / "keypoints_2d.npy"
    regions = {} if args.whole_picture else detect_2d.load_regions(args.recording)
    if kp_path.exists() and not args.redo_2d and not args.from_freemocap:
        kp = np.load(kp_path)
        info = json.loads((out / "keypoints_2d.json").read_text()) if (out / "keypoints_2d.json").exists() else {}
        same_regions = info.get("source") == "freemocap" or (info.get("regions") or {}) == regions
        same_model = info.get("source") in ("freemocap", args.model) or (info.get("source") is None
                                                                          and args.model == "holistic")
        if kp.shape[:2] == (len(cl["cams"]), len(cl["keep"])) and same_regions and same_model:
            print(f"  reusing the 2D points already in {out.name} ({info.get('source', '?')})")
            return kp, info
        if not same_regions:
            print("  the regions in regions.json have changed since MediaPipe last ran: running it again")
        elif not same_model:
            print(f"  the 2D points there are from {info.get('source')}, not {args.model}: running {args.model}")
    if args.from_freemocap:
        print(f"  reading FreeMoCap's 2D points from {args.from_freemocap}")
        kp = detect_2d.load_freemocap(args.from_freemocap, cl)
        detect_2d.save_imported(kp, out, cl, args.from_freemocap)
    else:
        n = len(cl["keep"])
        name = "RTMPose" if args.model == "rtmpose" else f"MediaPipe ({args.model})"
        lo, hi = SECONDS_PER_FRAME.get(args.model, (0.4, 0.7))
        scale = len(cl["cams"]) / 3
        print(f"  {name} on {n} frames x {len(cl['cams'])} cameras. Expect roughly "
              f"{n * lo * scale / 60:.0f}-{n * hi * scale / 60:.0f} minutes. Leave this window open; if it closes, "
              "run the same command again and it carries on.")
        detect_2d.check_mediapipe_version(args.model)
        opts = detect_2d.model_options(args.model, smoothing=not args.no_mediapipe_smoothing,
                                       rtm_mode=args.rtm_mode, rtm_backend=args.rtm_backend,
                                       rtm_hand_model=getattr(args, "rtm_hand_model", None))
        if regions:
            print("  looking only inside the boxes in regions.json: "
                  + ", ".join(f"{k} {v[2] - v[0]}x{v[3] - v[1]} px" for k, v in regions.items()))
        kp = detect_2d.run(cl, out, args.model, args.workers, regions, **opts)
    return kp, json.loads((out / "keypoints_2d.json").read_text())


def nice(col):
    """'R_grip_aperture_mm' -> 'R grip aperture'."""
    for suffix in ("_deg", "_mm_s", "_mm"):
        if col.endswith(suffix):
            col = col[: -len(suffix)]
    return col.replace("_", " ")


def coverage(mask):
    return f"{100 * np.mean(mask):5.1f}%"


def stats(e):
    e = e[np.isfinite(e)]
    return (np.median(e), np.percentile(e, 90)) if len(e) else (np.nan, np.nan)


def process(args):
    recording = args.recording = session_io.find_recording(args.recording)
    if not (recording / "session.json").exists():
        raise SystemExit(f"No session.json in {recording}: give a recording folder from record_session.py.")
    out = out_dir_for(recording, args.start, args.end, args.out)
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / "log.txt", "a", encoding="utf-8")
    before = sys.stdout                    # put back whatever was there, not sys.__stdout__ (gone in some Windows consoles)
    sys.stdout = Tee(before, log)
    try:
        return _process(args, recording, out)
    finally:
        sys.stdout = before
        log.close()


def _process(args, recording, out):
    print(f"\n===== {datetime.now():%Y-%m-%d %H:%M} process_recording {' '.join(sys.argv[1:])}")
    t_start = time.time()

    print(f"[1/6] Lining up the cameras in time -> {out}")
    cl = session_io.clip(recording, args.start, args.end)
    print("\n".join("  " + r.strip() for r in cl["report"]))
    n_cams, n = len(cl["cams"]), len(cl["keep"])
    fps = float(cl["fps"])
    session_io.write_frame_times(out / "frame_times.csv", cl)
    cal_path = find_calibration(args.calibration)
    cams = tri.load_cameras(cal_path)
    if len(cams) != n_cams:
        raise SystemExit(f"The calibration has {len(cams)} cameras but the recording {n_cams}. Use a calibration "
                         "made with the same cameras.")
    names = [c["name"] for c in cams]
    if names != cl["labels"]:
        print(f"  note: calibration cameras are named {names}, recording cameras {cl['labels']}; "
              "matching them in order.")
    dst = out / "calibration.toml"
    if dst.exists():
        dst.chmod(0o666)                    # a copy of a read-only file stays read-only; replace it anyway
        dst.unlink()
    shutil.copyfile(cal_path, dst)
    print(f"  {n} frames ({cl['seconds'][-1] - cl['seconds'][0]:.0f} s), calibration {cal_path}")
    check_camera_movement(Path(cal_path), recording)

    print("\n[2/6] 2D points in each camera")
    kp, kp_info = get_2d(cl, out, args)

    print("\n[3/6] 3D points")
    if args.min_confidence is None:
        args.min_confidence = detect_2d.default_min_confidence(kp_info.get("source", args.model))
    pts2d, weights, c2d = flt.drop_bad_2d(kp, cl["sizes"], args.min_confidence)
    xyz_raw, err, dropped = tri.triangulate_robust(pts2d, cams, weights, max_error_px=args.max_error)
    used = np.isfinite(pts2d[..., 0]) & (weights > 0) & ~dropped
    np.save(out / "points_3d_raw.npy", xyz_raw.astype(np.float32))
    np.save(out / "reprojection_error.npy", err.astype(np.float32))
    print(f"  built {np.isfinite(xyz_raw).all(-1).sum()} 3D points; "
          f"{int(dropped.sum())} camera views left out where they disagreed (3+ cameras only)")

    print("\n[4/6] Cleaning and filtering")
    settings = dict(max_reprojection_px=args.max_error, max_gap=args.max_gap,
                    cutoff_body_hz=args.cutoff, cutoff_hand_hz=args.hand_cutoff)
    # Winter's residual analysis on the cleaned, gap-filled data
    pre, _ = flt.drop_bad_3d(xyz_raw, err, used, args.max_error, flt.DEFAULTS["reprojection_factor"])
    pre, _ = flt.drop_spikes(pre, fps)
    pre, _ = flt.fill_gaps(pre, args.max_gap)
    sugg = {g: flt.residual_analysis(pre, fps, pts)[0] for g, pts in
            (("arms", ARMS), ("hands", RIGHT_HAND + LEFT_HAND))}
    print(f"  Winter residual analysis suggests {sugg['arms']} Hz for the arms, {sugg['hands']} Hz for the hands")
    if args.auto_cutoff:
        settings["cutoff_body_hz"] = sugg["arms"] or args.cutoff
        settings["cutoff_hand_hz"] = sugg["hands"] or args.hand_cutoff
    xyz, info = flt.clean_and_smooth(xyz_raw, err, used, fps, **settings)
    info["settings"]["min_confidence"] = args.min_confidence
    np.save(out / "points_3d.npy", xyz.astype(np.float32))
    write_points(out / "points_3d.csv", xyz, cl)
    print(f"  dropped {info['dropped_reprojection']} points over {args.max_error:g} px, {info['dropped_spikes']} spikes; "
          f"filled {info['filled']}; filtered at {info['settings']['cutoff_body_hz']:g} Hz (body), "
          f"{info['settings']['cutoff_hand_hz']:g} Hz (hands)")

    print("\n[5/6] Angles, summary")
    up, floor = calibration_up(cal_path, cams)
    A = ang.compute(xyz, fps, up)
    A_raw = ang.compute(xyz_raw, fps, up)
    write_angles(out / "angles.csv", A, cl)
    q = write_quality(out / "quality.csv", cl, pts2d, err, used, xyz)
    claps = ang.find_claps(xyz, fps)
    summary = summarize(recording, out, cl, cams, cal_path, kp_info, c2d, info, sugg, A, A_raw, xyz, xyz_raw,
                        err, used, q, claps, floor, dropped)
    (out / "summary.txt").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    overview_png(out / "overview.png", cl, A, A_raw, q, claps, recording.name)
    (out / "run_info.json").write_text(json.dumps({
        "recording": str(recording.resolve()), "calibration": str(Path(cal_path).resolve()),
        "start_s": args.start, "end_s": args.end, "frames": n, "fps": fps, "cameras": cl["labels"],
        "two_d": kp_info, "filter": {k: v for k, v in info["settings"].items()},
        "min_confidence": args.min_confidence, "suggested_cutoffs": sugg, "up": list(map(float, up)),
        "floor_in_calibration": floor, "python": platform.python_version(), "numpy": np.__version__,
        "made": datetime.now().isoformat(timespec="seconds")}, indent=2))

    print("\n[6/6] Viewer")
    if not args.no_viewer:
        import make_viewer
        make_viewer.build(out, recording=recording, videos=not args.no_videos)
    if args.demo:
        import make_demo_video
        make_demo_video.make_demo(out, recording=recording)
    viewer = out / "viewer.html"
    tail = f" Open {viewer}" if viewer.exists() else ""
    print(f"\nDone in {(time.time() - t_start) / 60:.1f} min.{tail}")
    return out


def write_angles(path, A, cl):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "clock_time"] + ang.COLUMNS)
        for i in range(len(cl["keep"])):
            w.writerow([i, f"{cl['seconds'][i]:.3f}", cl["clock"][i]]
                       + ["" if not np.isfinite(A[c][i]) else f"{A[c][i]:.1f}" for c in ang.COLUMNS])


def write_points(path, xyz, cl):
    """One row per frame: time, then x, y, z in mm of every point (blank where unknown)."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "clock_time"] + [f"{nm}_{ax}_mm" for nm in NAMES for ax in "xyz"])
        for i in range(len(cl["keep"])):
            w.writerow([i, f"{cl['seconds'][i]:.3f}", cl["clock"][i]]
                       + ["" if not np.isfinite(v) else f"{v:.1f}" for v in xyz[i].ravel()])


def write_quality(path, cl, pts2d, err, used, xyz):
    """Per frame: what each camera saw and its reprojection error. Returns the arrays too."""
    seen = np.isfinite(pts2d[..., 0])
    q = {"arms_seen": seen[:, :, ARMS].all(2), "R_arm_seen": seen[:, :, R_ARM].all(2),
         "L_arm_seen": seen[:, :, L_ARM].all(2), "R_hand_seen": seen[:, :, RIGHT_HAND].any(2),
         "L_hand_seen": seen[:, :, LEFT_HAND].any(2)}
    e = np.where(used, err, np.nan)
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            q["arms_err"] = np.nanmedian(e[:, :, ARMS], axis=2)
            q["R_hand_err"] = np.nanmedian(e[:, :, RIGHT_HAND], axis=2)
            q["L_hand_err"] = np.nanmedian(e[:, :, LEFT_HAND], axis=2)
    q["arms_3d"] = np.isfinite(xyz[:, ARMS]).all(-1).all(1)
    q["R_arm_3d"] = np.isfinite(xyz[:, R_ARM]).all(-1).all(1)
    q["L_arm_3d"] = np.isfinite(xyz[:, L_ARM]).all(-1).all(1)
    q["R_hand_3d"] = np.isfinite(xyz[:, RIGHT_HAND]).all(-1).mean(1) > 0.5
    q["L_hand_3d"] = np.isfinite(xyz[:, LEFT_HAND]).all(-1).mean(1) > 0.5
    labels = cl["labels"]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds"] + [f"{lb}_{k}" for lb in labels for k in SEEN]
                   + [f"{lb}_{k}_px" for lb in labels for k in ("arms_err", "R_hand_err", "L_hand_err")]
                   + ["R_arm_3d", "L_arm_3d", "R_hand_3d", "L_hand_3d"])
        for i in range(len(cl["keep"])):
            row = [i, f"{cl['seconds'][i]:.3f}"]
            row += [int(q[k][c, i]) for c in range(len(labels)) for k in SEEN]
            row += ["" if not np.isfinite(q[k][c, i]) else f"{q[k][c, i]:.1f}" for c in range(len(labels))
                    for k in ("arms_err", "R_hand_err", "L_hand_err")]
            row += [int(q["R_arm_3d"][i]), int(q["L_arm_3d"][i]), int(q["R_hand_3d"][i]), int(q["L_hand_3d"][i])]
            w.writerow(row)
    return q


def summarize(recording, out, cl, cams, cal_path, kp_info, c2d, info, sugg, A, A_raw, xyz, xyz_raw, err, used, q,
              claps, floor, dropped):
    labels, n_cams = cl["labels"], len(cl["labels"])
    secs = cl["seconds"]
    src = kp_info.get("source", "?")
    if src == "freemocap":
        src = f"FreeMoCap's MediaPipe output ({Path(kp_info.get('path', '')).name})"
    elif kp_info.get("mediapipe_version"):
        src = f"{src} (MediaPipe {kp_info['mediapipe_version']})"
    two_plus = lambda m: (m.sum(0) >= 2)  # noqa: E731
    L = [f"Summary of {recording.name}" + ("" if out.name == "processed" else f" ({out.name})"),
         f"  {len(secs)} frames, {secs[-1] - secs[0]:.1f} s, {cl['clock'][0]} to {cl['clock'][-1]}",
         f"  2D points: {src}",
         f"  calibration: {cal_path}",
         "",
         "How often each camera saw it (2D, after dropping unsure points):",
         "                    " + "".join(f"{lb:>9s}" for lb in labels) + "  2+ cameras",
         "  right arm        " + "".join(f"{coverage(q['R_arm_seen'][c]):>9s}" for c in range(n_cams))
         + f"  {coverage(two_plus(q['R_arm_seen']))}",
         "  left arm         " + "".join(f"{coverage(q['L_arm_seen'][c]):>9s}" for c in range(n_cams))
         + f"  {coverage(two_plus(q['L_arm_seen']))}",
         "  right hand       " + "".join(f"{coverage(q['R_hand_seen'][c]):>9s}" for c in range(n_cams))
         + f"  {coverage(two_plus(q['R_hand_seen']))}",
         "  left hand        " + "".join(f"{coverage(q['L_hand_seen'][c]):>9s}" for c in range(n_cams))
         + f"  {coverage(two_plus(q['L_hand_seen']))}",
         "  3D needs 2+ cameras: with two cameras, anything one camera misses is a gap.",
         "",
         "Reprojection error, px (median / 90th percentile). How far each camera's 2D point is from",
         "the 3D point seen through that camera. Under ~5 px is good for MediaPipe:",
         "                    " + "".join(f"{lb:>15s}" for lb in labels)]
    for name, pts in (("arms", ARMS), ("right hand", RIGHT_HAND), ("left hand", LEFT_HAND)):
        row = f"  {name:16s} "
        for c in range(n_cams):
            m, p = stats(np.where(used[c][:, pts], err[c][:, pts], np.nan))
            row += f"   {m:5.1f} / {p:5.1f}"
        L.append(row)
    pres = max(c2d["2d_present"], 1)
    raw_n = max(info["points_3d_raw"], 1)
    s = info["settings"]
    L += ["",
          "Cleaning (what was removed before filtering):",
          f"  2D points the detector was unsure of (confidence < {s.get('min_confidence', 0.5)}): "
          f"{c2d['2d_low_confidence']} ({100 * c2d['2d_low_confidence'] / pres:.1f}%)",
          f"  2D points outside the picture: {c2d['2d_outside_picture']} ({100 * c2d['2d_outside_picture'] / pres:.1f}%)",
          f"  camera views left out where 3+ cameras disagreed: {int(dropped.sum())}",
          f"  3D points disagreeing with a camera (> {s['max_reprojection_px']:g} px and > {s['reprojection_factor']:g}x "
          f"that point's usual error): {info['dropped_reprojection']} "
          f"({100 * info['dropped_reprojection'] / raw_n:.1f}%)",
          f"  spikes (sudden jumps): {info['dropped_spikes']} ({100 * info['dropped_spikes'] / raw_n:.1f}%)",
          f"  gaps up to {s['max_gap']} frames filled: {info['filled']} points",
          f"  filter: zero-phase Butterworth, {s['cutoff_body_hz']:g} Hz body, {s['cutoff_hand_hz']:g} Hz hands. "
          f"Winter's residual analysis suggests {sugg['arms']} Hz (arms), {sugg['hands']} Hz (hands).",
          "",
          "3D coverage after cleaning (share of frames):",
          f"  right arm {coverage(q['R_arm_3d'])}   left arm {coverage(q['L_arm_3d'])}   "
          f"right hand {coverage(q['R_hand_3d'])}   left hand {coverage(q['L_hand_3d'])}",
          "  (an arm = shoulder, elbow and wrist all known)",
          "",
          "Jitter: median frame-to-frame wobble beyond smooth movement, before -> after filtering:"]
    for c, unit in (("R_elbow_flexion_deg", "deg"), ("L_elbow_flexion_deg", "deg"), ("R_wrist_flexion_deg", "deg"),
                    ("R_grip_aperture_mm", "mm")):
        L.append(f"  {nice(c):24s} {ang.jitter(A_raw[c]):6.2f} -> {ang.jitter(A[c]):5.2f} {unit}")
    for name, p in (("R wrist position", R_WRIST), ("L wrist position", L_WRIST)):
        jr = ang.jitter(np.linalg.norm(np.diff(xyz_raw[:, p], axis=0), axis=1)) if np.isfinite(xyz_raw[:, p]).any() else np.nan
        jf = ang.jitter(np.linalg.norm(np.diff(xyz[:, p], axis=0), axis=1)) if np.isfinite(xyz[:, p]).any() else np.nan
        L.append(f"  {name:24s} {jr:6.2f} -> {jf:5.2f} mm")
    seg_raw, seg = flt.segment_lengths(xyz_raw), flt.segment_lengths(xyz)
    L += ["", "Segment lengths: median, and spread (robust SD) before -> after cleaning and filtering. Real",
          "bones don't change length, so the spread is mostly tracking error:"]
    for name in seg:
        m, sd, k = seg[name]
        if k >= 10:
            L.append(f"  {name:30s} {m:5.0f} mm   spread {seg_raw[name][1]:5.1f} -> {sd:4.1f} mm")
    L += ["", "Ranges (5th-95th percentile):"]
    for c, unit in (("elbow_flexion_deg", "deg"), ("shoulder_elevation_deg", "deg"), ("wrist_flexion_deg", "deg"),
                    ("grip_aperture_mm", "mm"), ("hand_closure_deg", "deg")):
        parts = []
        for side in "RL":
            x = A[f"{side}_{c}"]
            x = x[np.isfinite(x)]
            parts.append(f"{side} {np.percentile(x, 5):4.0f} to {np.percentile(x, 95):4.0f}" if len(x) > 30 else f"{side}   --")
        L.append(f"  {nice(c):22s} {'   '.join(parts)} {unit}")
    tf = A["trunk_forward_mm"]
    if np.isfinite(tf).sum() > 30:
        L.append(f"  trunk forward          {np.nanpercentile(tf, 5):4.0f} to {np.nanpercentile(tf, 95):4.0f} mm "
                 "(from its usual position)")
        L.append(f"  trunk lean             {np.nanpercentile(A['trunk_lean_deg'], 5):4.0f} to "
                 f"{np.nanpercentile(A['trunk_lean_deg'], 95):4.0f} deg "
                 + ("(vertical from the calibration's floor)" if floor else "(vertical estimated from the cameras)"))
    L += ["", f"Claps found: {sum(len(g) for g in claps)}"]
    for g in claps:
        kind = {1: "single", 2: "double"}.get(len(g), f"{len(g)} claps")
        L.append(f"  {secs[g[0]]:7.1f} s  {cl['clock'][g[0]]}  {kind}")
    return "\n".join(L)


def overview_png(path, cl, A, A_raw, q, claps, title):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as e:
        print(f"(overview.png not made: matplotlib couldn't load: {e}. Fix: conda activate mocap-process, then "
              "python -m pip install python-dateutil six colorama pygments)")
        return
    t = np.array(cl["seconds"])

    def share(m, k=15):
        m = m.astype(float)
        c = np.convolve(m, np.ones(2 * k + 1) / (2 * k + 1), mode="same")
        return c

    colors = {"R": "#2a6fdb", "L": "#d4513b"}
    fig, ax = plt.subplots(5, 1, figsize=(16, 12), sharex=True)
    for s in "RL":
        name = "right" if s == "R" else "left"
        for a, col in ((ax[0], f"{s}_elbow_flexion_deg"), (ax[1], f"{s}_shoulder_elevation_deg"),
                       (ax[2], f"{s}_grip_aperture_mm")):
            a.plot(t, A_raw[col], color="#bbbbbb", lw=0.5)
            a.plot(t, A[col], color=colors[s], lw=0.9, label=name)
        ax[3].plot(t, share(q[f"{s}_hand_3d"]), color=colors[s], lw=1, label=name)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for c, lb in enumerate(cl["labels"]):
            e = q["arms_err"][c]
            k = 15
            sm = np.array([np.nanmedian(e[max(0, i - k):i + k + 1]) for i in range(len(e))])
            ax[4].plot(t, sm, lw=1, label=lb)
    titles = ["Elbow flexion (deg)", "Shoulder elevation (deg)", "Grip aperture (mm)",
              "Hand in 3D (share of 1 s)", "Arm reprojection error (px)"]
    for a, ttl in zip(ax, titles):
        a.set_ylabel(ttl, fontsize=9)
        a.grid(alpha=0.3)
        a.legend(loc="upper right", fontsize=8)
        for g in claps:
            a.axvline(t[g[0]], color="#e08a00", lw=1.2 if len(g) > 1 else 0.6)
    ax[3].set_ylim(-0.05, 1.05)
    ax[-1].set_xlabel("seconds (grey: before filtering; orange lines: claps)")
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", help="recording folder, or its label (e.g. arat), or 'latest'")
    ap.add_argument("--calibration", required=True,
                    help="calibration .toml, or a calibration recording's folder or label (e.g. calib-start)")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--from-freemocap", type=Path)
    ap.add_argument("--model", choices=["holistic", "tasks", "rtmpose", "fake"], default="holistic")
    ap.add_argument("--rtm-mode", choices=["balanced", "performance", "lightweight"], default="balanced")
    ap.add_argument("--rtm-backend", choices=["onnxruntime", "openvino"], default="onnxruntime")
    ap.add_argument("--rtm-hand-model", type=Path, help="rtmpose only: our own fine-tuned hand model (.onnx)")
    ap.add_argument("--no-mediapipe-smoothing", action="store_true")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--redo-2d", action="store_true")
    ap.add_argument("--whole-picture", action="store_true")
    ap.add_argument("--min-confidence", type=float, help="default 0.5 for MediaPipe, 0.3 for RTMPose")
    ap.add_argument("--max-error", type=float, default=15.0)
    ap.add_argument("--max-gap", type=int, default=10)
    ap.add_argument("--cutoff", type=float, default=6.0)
    ap.add_argument("--hand-cutoff", type=float, default=8.0)
    ap.add_argument("--auto-cutoff", action="store_true")
    ap.add_argument("--no-viewer", action="store_true")
    ap.add_argument("--no-videos", action="store_true")
    ap.add_argument("--demo", action="store_true")
    return process(ap.parse_args(argv))


if __name__ == "__main__":
    main()
