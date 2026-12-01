"""Make the interactive viewer for a processed recording: viewer.html in the processed folder.

    python processing\\make_viewer.py "<recording>\\processed"

(process_recording.py runs this for you.) Open viewer.html in Edge or Chrome by
double-clicking it. Everything stays on this computer: the page reads
viewer_data.js and the videos\\ folder next to it, so keep the three together.

In the viewer:
  - each camera's video, with MediaPipe's 2D points drawn on (dots and lines) and the 3D
    skeleton projected back into that camera (white rings). Rings on the dots = the
    cameras agree; rings drifting off = disagreement.
  - the 3D skeleton: drag to turn it, scroll to zoom, right-drag (or Shift+drag) to move,
    double-click to reset. Buttons for front, side, top and each camera's view.
    "Before filtering" shows the raw triangulated skeleton in grey behind the filtered one.
  - joint angles now, and a chart of the last and next 10 seconds (grey = before
    filtering, colour = after).
  - a timeline of the whole recording: green where a hand was seen by 2+ cameras, orange
    by one, dark by none; the arm reprojection error per camera; claps. Click or drag on
    it to jump.
  Keys: Space play/pause, Left/Right one frame (Shift: one second), [ and ] speed.

Videos for the viewer are re-encoded at 960 px wide (H.264, which browsers can play);
add --no-videos to skip them (the 2D points are then drawn on a dark background).
"""
import argparse
import base64
import json
import shutil
import sys
import warnings
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import angles as ang  # noqa: E402
import session_io  # noqa: E402
import triangulate as tri  # noqa: E402
from keypoints import ARMS, L_SHOULDER, LEFT_HAND, NAMES, R_SHOULDER, RIGHT_HAND, all_links  # noqa: E402

TEMPLATE = Path(__file__).resolve().parent / "viewer_template.html"
ANGLE_SERIES = [("R_elbow_flexion_deg", "Elbow flexion R"), ("L_elbow_flexion_deg", "Elbow flexion L"),
                ("R_shoulder_elevation_deg", "Shoulder elevation R"), ("L_shoulder_elevation_deg", "Shoulder elevation L"),
                ("R_wrist_flexion_deg", "Wrist flexion R"), ("L_wrist_flexion_deg", "Wrist flexion L"),
                ("R_grip_aperture_mm", "Grip aperture R"), ("L_grip_aperture_mm", "Grip aperture L"),
                ("R_hand_closure_deg", "Hand closure R"), ("L_hand_closure_deg", "Hand closure L"),
                ("R_wrist_speed_mm_s", "Wrist speed R"), ("L_wrist_speed_mm_s", "Wrist speed L"),
                ("trunk_forward_mm", "Trunk forward"), ("trunk_lean_deg", "Trunk lean")]
MISSING = -32768


def _b64(a, dtype):
    return {"dtype": dtype, "shape": list(a.shape), "b64": base64.b64encode(np.ascontiguousarray(a).astype(dtype).tobytes()).decode()}


def _q(a, scale, offset=0.0):
    """float array -> little-endian int16 in units of 1/scale, MISSING for NaN or out of range."""
    v = (np.asarray(a, float) - offset) * scale
    bad = ~np.isfinite(v) | (np.abs(v) > 32000)
    out = np.where(bad, MISSING, np.round(np.nan_to_num(v))).astype("<i2")
    return out


def export_videos(out, recording, labels, width=960):
    """videos/<label>.mp4 for the frames in frame_times.csv. Returns the list of file names (or [])."""
    if not shutil.which("ffmpeg"):
        print("  FFmpeg not found, so the viewer has no videos (2D points on a dark background).")
        return []
    import csv
    with open(out / "frame_times.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    meta, cams = session_io.load_session(recording)
    by_label = {c["label"]: c for c in cams}
    names = []
    for label in labels:
        dst = out / "videos" / f"{label}.mp4"
        idx = [int(r[f"{label}_frame"]) for r in rows]
        if not dst.exists() or session_io.count_frames(dst) != len(idx):
            print(f"  writing videos/{label}.mp4 ({len(idx)} frames, {width} px wide)...", flush=True)
            session_io.encode_video(by_label[label], idx, dst, by_label[label]["fps"], width=width)
        names.append(f"videos/{label}.mp4")
    return names


def build(out, recording=None, videos=True, width=960):
    out = Path(out)
    info = json.loads((out / "run_info.json").read_text())
    recording = Path(recording or info["recording"])
    fps = float(info["fps"])
    xyz = np.load(out / "points_3d.npy").astype(float)
    raw = np.load(out / "points_3d_raw.npy").astype(float)
    kp = np.load(out / "keypoints_2d.npy")
    err = np.load(out / "reprojection_error.npy")
    cams = tri.load_cameras(out / "calibration.toml")
    secs, clock = session_io.read_frame_times(out / "frame_times.csv")
    labels = info["cameras"]
    n = kp.shape[1]
    up = np.array(info.get("up") or tri.estimate_up(cams), float)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mid = np.nanmedian((xyz[:, L_SHOULDER] + xyz[:, R_SHOULDER]) / 2, axis=0)
        if not np.isfinite(mid).all():
            mid = np.nanmedian(xyz.reshape(-1, 3), axis=0)
        fwd, left = ang.body_directions(xyz, up) if np.isfinite(xyz[:, [L_SHOULDER, R_SHOULDER]]).any() else (None, None)
    if fwd is None or not np.isfinite(fwd).all():
        centers = tri.camera_centers(cams)
        fwd = centers.mean(0) - mid
        fwd -= up * (fwd @ up)
        fwd /= np.linalg.norm(fwd)

    A = ang.compute(xyz, fps, up)
    A_raw = ang.compute(raw, fps, up)
    seen = np.isfinite(kp[..., 0])
    hand_state = []
    for pts in (RIGHT_HAND, LEFT_HAND):
        k = seen[:, :, pts].any(2).sum(0)
        hand_state.append(np.where(k >= 2, 2, np.where(k == 1, 1, 0)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        arm_err = np.nanmedian(err[:, :, ARMS], axis=2)
    claps = [g[0] for g in ang.find_claps(xyz, fps)]

    video_files = export_videos(out, recording, labels, width) if videos else []
    summary = (out / "summary.txt").read_text(encoding="utf-8") if (out / "summary.txt").exists() else ""
    data = {
        "title": recording.name + ("" if out.name == "processed" else f" ({out.name})"),
        "fps": fps, "n": n, "seconds0": secs[0] if secs else 0.0, "clock": [clock[0], clock[-1]] if clock else ["", ""],
        "labels": labels, "videos": video_files, "names": NAMES, "links": all_links(),
        "center": mid.tolist(), "up": up.tolist(), "forward": fwd.tolist(), "floor": bool(info.get("floor_in_calibration")),
        "cameras": [{"name": c["name"], "K": c["K"].tolist(), "D": c["D"].tolist(), "R": c["R"].tolist(),
                     "t": c["t"].tolist(), "size": list(map(int, c["size"]))} for c in cams],
        "series": [{"key": k, "label": lbl, "unit": "mm/s" if k.endswith("_mm_s") else "°" if k.endswith("_deg") else "mm"}
                   for k, lbl in ANGLE_SERIES],
        "claps": [int(c) for c in claps], "summary": summary,
        "arrays": {
            "p3": _b64(_q(xyz - mid, 2), "<i2"),            # 0.5 mm units, relative to center
            "p3raw": _b64(_q(raw - mid, 2), "<i2"),
            "p2": _b64(_q(kp[..., :2], 4), "<i2"),          # 0.25 px units
            "ang": _b64(np.stack([A[k] for k, _ in ANGLE_SERIES]), "<f4"),
            "angraw": _b64(np.stack([A_raw[k] for k, _ in ANGLE_SERIES]), "<f4"),
            "hands": _b64(np.stack(hand_state), "u1"),
            "armerr": _b64(arm_err, "<f4"),
        },
    }
    js = "window.MOCAP_DATA = " + json.dumps(data, separators=(",", ":")) + ";\n"
    (out / "viewer_data.js").write_text(js, encoding="utf-8")
    shutil.copy2(TEMPLATE, out / "viewer.html")
    mb = (out / "viewer_data.js").stat().st_size / 1e6
    print(f"  viewer: {out / 'viewer.html'} ({mb:.0f} MB of data"
          + (f", {len(video_files)} videos)" if video_files else ", no videos)"))
    return out / "viewer.html"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("processed", help="the processed folder made by process_recording.py, or the recording's label")
    ap.add_argument("--recording", type=Path, help="the recording folder, if it has moved")
    ap.add_argument("--no-videos", action="store_true")
    ap.add_argument("--width", type=int, default=960)
    a = ap.parse_args(argv)
    build(session_io.find_processed(a.processed), a.recording, not a.no_videos, a.width)


if __name__ == "__main__":
    main()
