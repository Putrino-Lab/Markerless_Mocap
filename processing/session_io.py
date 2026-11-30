"""Shared helpers: read a recording and write time-aligned videos.

A recording from acquisition/record_session.py has, for each camera, a .mjpeg
file of JPEG frames and a *_frames.csv with every frame's timestamps and byte
position. Until hardware sync is wired the cameras run independently, so their
frames don't line up one to one. align() takes the camera that started last as
the reference and, for each of its frames, picks the nearest-in-time frame from
every other camera, over the time all cameras were recording. Each aligned
video then has the same number of frames, and frame k shows the same moment
(within half a frame) in every camera.

Standard library only, plus FFmpeg on the PATH for writing .mp4 files.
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
