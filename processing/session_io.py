"""Shared helpers: read a recording and write time-aligned videos.

A recording from acquisition/record_session.py has, for each camera, a .mjpeg
file of JPEG frames and a *_frames.csv with every frame's timestamps and byte
position. Until hardware sync is wired the cameras run independently, so their
frames don't line up one to one. align() takes the camera that started last as
the reference and, for each of its frames, picks the nearest-in-time frame from
every other camera, over the time all cameras were recording. Each aligned
video then has the same number of frames, and frame k shows the same moment
(within half a frame) in every camera.

clip() picks a stretch of the aligned recording (--start/--end in seconds), and
FrameReader reads single frames straight from a camera's .mjpeg by their byte position,
so the processing steps never need an intermediate video.

Standard library only, plus FFmpeg on the PATH for writing .mp4 files (and OpenCV
for FrameReader.image).
"""
import bisect
import csv
import json
import re
import shutil
import subprocess
from pathlib import Path


def _ints(rows, key):
    try:
        values = [int(float(r[key])) for r in rows]
    except (KeyError, ValueError, TypeError):
        return None
    return values if any(values) else None


def load_session(session_dir):
    """Return (meta, cameras). Each camera dict holds its label, numeric id, fps,
    video path, byte offsets/lengths, and frame times in microseconds."""
    session_dir = Path(session_dir)
    meta = json.loads((session_dir / "session.json").read_text())
    cams = []
    for c in meta["cameras"]:
        with open(session_dir / c["frames_csv"], newline="") as f:
            rows = list(csv.DictReader(f))
        digits = re.findall(r"\d+", c["label"])
        cams.append({
            "label": c["label"],
            "id": int(digits[0]) if digits else len(cams),
            "fps": c["profile"]["fps"],
            "video": session_dir / c["video_file"],
            "offset": _ints(rows, "byte_offset"),
            "length": _ints(rows, "byte_length"),
            "global": _ints(rows, "global_timestamp_us"),
            "system": _ints(rows, "system_timestamp_us"),
        })
    # One clock for every camera: the camera clocks synced to the computer if
    # all cameras have them, otherwise the time the computer received each frame.
    clock = "global" if all(c["global"] for c in cams) else "system"
    for c in cams:
        c["t"] = c[clock]
        if not c["t"] or len(c["t"]) < 2:
            raise SystemExit(f"{c['label']}: no usable timestamps in the frame log")
    meta["clock"] = clock
    return meta, sorted(cams, key=lambda c: c["id"])


def _nearest(times, t):
    i = bisect.bisect_left(times, t)
    if i == 0:
        return 0
    if i == len(times):
        return len(times) - 1
    return i if times[i] - t < t - times[i - 1] else i - 1


def align(cams):
    """Return (ref_times_us, {label: [frame index, ...]}, report lines)."""
    start = max(c["t"][0] for c in cams)
    end = min(c["t"][-1] for c in cams)
    if end <= start:
        raise SystemExit("The cameras' recordings don't overlap in time.")
    ref = max(cams, key=lambda c: c["t"][0])  # the camera that started last
    ref_times = [t for t in ref["t"] if start <= t <= end]
    picks, report = {}, []
    for c in cams:
        idx = [_nearest(c["t"], t) for t in ref_times]
        gaps_ms = [abs(c["t"][i] - t) / 1000 for i, t in zip(idx, ref_times)]
        repeats = len(idx) - len(set(idx))
        picks[c["label"]] = idx
        report.append(f"  {c['label']}: frames {idx[0]}-{idx[-1]}, worst timing gap {max(gaps_ms):.1f} ms, "
                      f"{repeats} repeated frame(s) where it dropped one")
    report.insert(0, f"Aligned {len(ref_times)} frames ({(ref_times[-1] - ref_times[0]) / 1e6:.1f} s) "
                     f"to {ref['label']}, the camera that started last")
    return ref_times, picks, report


def need_ffmpeg():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("FFmpeg not found. Install it (README, Getting started), reopen the prompt, and try again.")


def count_frames(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True)
    return int(out.stdout.strip().strip(","))


def write_video(cam, indices, out_path, fps):
    """Write the chosen frames (in order, repeats allowed) to out_path without re-encoding."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.stem + "_frames.tmp.mjpeg")
    with open(cam["video"], "rb") as src, open(tmp, "wb") as dst:
        for i in indices:
            src.seek(cam["offset"][i])
            dst.write(src.read(cam["length"][i]))
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(fps),
                    "-f", "mjpeg", "-i", str(tmp), "-c", "copy", str(out_path)], check=True)
    tmp.unlink()
    frames = count_frames(out_path)
    if frames != len(indices):
        raise SystemExit(f"{out_path}: wrote {frames} frames, expected {len(indices)}")
    return frames


def image_size(cam_meta):
    p = cam_meta["profile"]
    return int(p["width"]), int(p["height"])


def clip(session_dir, start_s=0.0, end_s=None):
    """The aligned frames between start_s and end_s (seconds from the start of the aligned
    recording). Returns a dict with meta, cams, report, keep (indices into the whole
    aligned recording), times_us, seconds (from the aligned start), clock (HH:MM:SS.mmm)
    and picks {label: [frame index in that camera, ...]}."""
    from datetime import datetime
    meta, cams = load_session(session_dir)
    ref_times, picks, report = align(cams)
    t0 = ref_times[0]
    keep = [k for k, t in enumerate(ref_times)
            if (t - t0) / 1e6 >= (start_s or 0) and (end_s is None or (t - t0) / 1e6 < end_s)]
    if not keep:
        raise SystemExit(f"No frames between {start_s} s and {end_s} s; the recording is "
                         f"{(ref_times[-1] - t0) / 1e6:.0f} s long.")
    times = [ref_times[k] for k in keep]
    by_label = {c["label"]: c for c in meta["cameras"]}
    return {
        "dir": Path(session_dir), "meta": meta, "cams": cams, "report": report, "keep": keep,
        "n_total": len(ref_times), "times_us": times,
        "seconds": [(t - t0) / 1e6 for t in times],
        "clock": [datetime.fromtimestamp(t / 1e6).strftime("%H:%M:%S.%f")[:-3] for t in times],
        "picks": {c["label"]: [picks[c["label"]][k] for k in keep] for c in cams},
        "labels": [c["label"] for c in cams],
        "sizes": [image_size(by_label[c["label"]]) for c in cams],
        "fps": cams[0]["fps"],
    }


def write_frame_times(path, cl):
    """frame_times.csv: for each processed frame, seconds, clock time and each camera's frame number."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "clock_time"] + [f"{label}_frame" for label in cl["labels"]])
        for n in range(len(cl["keep"])):
            w.writerow([n, f"{cl['seconds'][n]:.3f}", cl["clock"][n]] + [cl["picks"][label][n] for label in cl["labels"]])


def read_frame_times(path):
    """(seconds list, clock list) from frame_times.csv."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    return [float(r["seconds"]) for r in rows], [r["clock_time"] for r in rows]


class FrameReader:
    """Read frames from one camera's .mjpeg by frame number."""

    def __init__(self, cam):
        self.cam = cam
        self.f = open(cam["video"], "rb")

    def jpeg(self, i):
        self.f.seek(self.cam["offset"][i])
        return self.f.read(self.cam["length"][i])

    def image(self, i, reduce=1):
        """BGR image (OpenCV); reduce=2, 4 or 8 decodes at a fraction of the size, faster."""
        import cv2
        import numpy as np
        flag = {1: cv2.IMREAD_COLOR, 2: cv2.IMREAD_REDUCED_COLOR_2, 4: cv2.IMREAD_REDUCED_COLOR_4,
                8: cv2.IMREAD_REDUCED_COLOR_8}[reduce]
        return cv2.imdecode(np.frombuffer(self.jpeg(i), np.uint8), flag)

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def encode_video(cam, indices, out_path, fps, width=None, crf=23):
    """Re-encode the chosen frames to H.264 (plays in any browser), optionally scaled to
    width pixels wide, with a keyframe every second so the viewer can jump around quickly."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    vf = ["-vf", f"scale={width}:-2"] if width else []
    proc = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(fps),
                             "-f", "mjpeg", "-i", "-", *vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                             "-g", str(int(fps)), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_path)],
                            stdin=subprocess.PIPE)
    try:
        with open(cam["video"], "rb") as src:
            for i in indices:
                src.seek(cam["offset"][i])
                proc.stdin.write(src.read(cam["length"][i]))
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode:
        raise SystemExit(f"FFmpeg could not write {out_path}.")
    return out_path


RECORDINGS_DIR = Path.home() / "Documents" / "mocap-work" / "recordings"


def find_recording(name, base=None, quiet=False):
    """A recording folder from a path, or from a short name: the label given to
    record_session.py ("calib-start", "arat") or "latest". With a short name the newest
    matching folder in Documents\\mocap-work\\recordings is used, and its name is printed."""
    p = Path(str(name))
    if p.exists():
        return p
    base = Path(base) if base else RECORDINGS_DIR
    if not base.exists():
        raise SystemExit(f"{name} isn't a folder, and there's no recordings folder at {base} to look in.")
    folders = sorted(d for d in base.iterdir() if d.is_dir() and (d / "session.json").exists())
    key = str(name)
    match = folders if key.lower() == "latest" else [d for d in folders if d.name == key or d.name.endswith("_" + key)]
    if not match:
        recent = ", ".join(d.name for d in folders[-5:]) or "none"
        raise SystemExit(f"No recording called {key} in {base}. Most recent: {recent}")
    if not quiet:
        print(f"Using {match[-1].name}")
    return match[-1]


def find_processed(name, base=None):
    """A processed folder from a path, or <recording>\\processed for a recording's short name."""
    p = Path(str(name))
    if p.exists():
        return p
    return find_recording(name, base) / "processed"
