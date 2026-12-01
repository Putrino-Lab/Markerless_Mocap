"""Check a recording made with record_session.py.

For each camera: frames recorded, frame rate, dropped frames, and timing gaps.
With two or more cameras: how closely their frame timestamps line up.
With --flash: finds the biggest sudden brightness change (room light switched
off or on during the recording) in every camera, and reports how far apart in
time the cameras saw it. This is the camera sync test.

    python acquisition\\check_session.py "<session folder>"
    python acquisition\\check_session.py "<session folder>" --flash
"""
import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "processing"))
from session_io import find_recording  # noqa: E402


def to_int(values):
    """Column of strings to int64 array; None if any value is blank or the column is all zeros."""
    if any(v in ("", None) for v in values):
        return None
    arr = np.array([int(float(v)) for v in values], dtype=np.int64)
    return arr if arr.any() else None


def load_camera(csv_path):
    with open(csv_path, newline="") as f:
        rows = list(csv.DictReader(f))
    cols = {k: [r[k] for r in rows] for k in rows[0]} if rows else {}
    name = csv_path.name.replace("_frames.csv", "")
    return {
        "name": name,
        "label": name.split("_")[0],
        "n": len(rows),
        "index": to_int(cols.get("device_index", [])),
        "ts": to_int(cols.get("timestamp_us", [])),
        "system": to_int(cols.get("system_timestamp_us", [])),
        "global": to_int(cols.get("global_timestamp_us", [])),
        "offset": to_int(cols.get("byte_offset", [])),
        "length": to_int(cols.get("byte_length", [])),
        "video": csv_path.with_name(name + ".mjpeg"),
    }


def check_camera(cam, fps):
    print(f"\n{cam['label']} ({cam['name']})")
    ok = True
    n = cam["n"]
    if n < 2:
        print("  FAIL: fewer than 2 frames recorded")
        return False
    nominal_ms = 1000.0 / fps
    t = cam["ts"] if cam["ts"] is not None else cam["system"]
    dt = np.diff(t) / 1000.0
    span_s = (t[-1] - t[0]) / 1e6
    print(f"  Frames: {n} over {span_s:.2f} s -> {(n - 1) / span_s:.2f} fps (expected {fps})")
    print(f"  Frame interval: median {np.median(dt):.2f} ms, max {dt.max():.2f} ms (expected {nominal_ms:.2f} ms)")

    if cam["index"] is not None:
        steps = np.diff(cam["index"])
        dropped = int(np.sum(np.clip(steps - 1, 0, None)))
        source = "camera frame counter"
    else:
        dropped = int(np.sum(np.clip(np.round(dt / nominal_ms) - 1, 0, None)))
        source = "timestamps"
    long_gaps = int(np.sum(dt > 1.5 * nominal_ms))
    print(f"  Dropped frames: {dropped} (from {source}); intervals over 1.5x expected: {long_gaps}")
    if dropped > 0.001 * n or long_gaps > 0.001 * n:
        print("  CHECK: more than 0.1% of frames dropped or late")
        ok = False
    if (n - 1) / span_s < fps * 0.98:
        print("  CHECK: frame rate is more than 2% below expected")
        ok = False

    if cam["video"].exists() and cam["length"] is not None:
        size = cam["video"].stat().st_size
        expected = int(cam["length"].sum())
        if size == expected:
            print(f"  Video file: OK ({size / 1e6:.0f} MB, matches the frame log)")
        else:
            print(f"  FAIL: video file is {size} bytes but the frame log says {expected}")
            ok = False
    else:
        print("  Video file: .mjpeg not found (skipped)")
    return ok


def pick_clock(cams):
    for key, desc in (("global", "global timestamps (camera clocks synced to the computer)"),
                      ("system", "system timestamps (when the computer received each frame)")):
        if all(c[key] is not None for c in cams):
            return key, desc
    return None, None


def check_alignment(cams, fps):
    key, desc = pick_clock(cams)
    print("\nCamera alignment")
    if key is None:
        print("  Skipped: no shared clock in the frame logs")
        return
    print(f"  Using {desc}")
    ref = cams[0]
    for cam in cams[1:]:
        start_ms = (cam[key][0] - ref[key][0]) / 1000
        # pair each reference frame with the nearest frame from this camera
        pos = np.clip(np.searchsorted(cam[key], ref[key]), 1, len(cam[key]) - 1)
        nearest = np.where(
            np.abs(cam[key][pos] - ref[key]) < np.abs(cam[key][pos - 1] - ref[key]),
            cam[key][pos], cam[key][pos - 1])
        diff_ms = np.abs(nearest - ref[key]) / 1000
        print(f"  {cam['label']} vs {ref['label']}: started {start_ms:+.1f} ms apart; "
              f"nearest-frame difference median {np.median(diff_ms):.1f} ms, "
              f"95th percentile {np.percentile(diff_ms, 95):.1f} ms (half a frame is {500 / fps:.1f} ms)")


def brightness(cam):
    values = []
    with open(cam["video"], "rb") as f:
        for off, length in zip(cam["offset"], cam["length"]):
            f.seek(int(off))
            jpeg = np.frombuffer(f.read(int(length)), np.uint8)
            img = cv2.imdecode(jpeg, cv2.IMREAD_REDUCED_GRAYSCALE_8)
            values.append(float(img.mean()) if img is not None else np.nan)
    return np.array(values)


def flash_test(cams, fps):
    print("\nFlash test (biggest sudden brightness change)")
    key, desc = pick_clock(cams)
    events = []
    for cam in cams:
        if not cam["video"].exists() or cam["offset"] is None:
            print(f"  {cam['label']}: no .mjpeg video, skipped")
            return
        b = brightness(cam)
        jumps = np.abs(np.diff(b))
        i = int(np.nanargmax(jumps))
        frame = i + 1
        typical = np.nanmedian(jumps)
        when = cam[key][frame] if key else None
        events.append((cam, frame, when))
        print(f"  {cam['label']}: frame {frame}, brightness jump {jumps[i]:.1f} "
              f"(typical frame-to-frame change {typical:.1f})")
        if jumps[i] < 10 * max(typical, 0.1):
            print("    CHECK: no clear brightness change found. Switch the room light off or on mid-recording.")
    if key is None or len(events) < 2:
        return
    ref_cam, ref_frame, ref_time = events[0]
    frame_ms = 1000 / fps
    for cam, frame, when in events[1:]:
        delta_ms = (when - ref_time) / 1000
        print(f"  {cam['label']} saw it {delta_ms:+.1f} ms from {ref_cam['label']} "
              f"({delta_ms / frame_ms:+.2f} frames)")
        if abs(delta_ms) <= frame_ms * 1.01:
            print("    OK: within one frame")
        else:
            print("    CHECK: more than one frame apart")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", help="recording folder, or its label (e.g. arat), or 'latest'")
    ap.add_argument("--flash", action="store_true", help="run the brightness-change sync test")
    args = ap.parse_args()
    args.session = find_recording(args.session)

    csvs = sorted(args.session.glob("*_frames.csv"))
    if not csvs:
        raise SystemExit(f"No *_frames.csv files in {args.session}")
    fps = 30
    meta_path = args.session / "session.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        fps = meta["cameras"][0]["profile"]["fps"]
        print(f"Session: {args.session.name}  ({meta.get('duration_s', '?')} s, sync "
              f"{', '.join(c.get('sync_mode', '?') for c in meta['cameras'])})")
        if meta.get("stop_reason", "finished") not in ("finished", "stopped with Ctrl+C"):
            print(f"  NOTE: the recording ended early: {meta['stop_reason']}")
        trig = meta.get("trigger")
        if trig and trig.get("pulses_during_recording") is not None:
            n = trig["pulses_during_recording"]
            print(f"  Hardware trigger ({trig.get('device', '?')}): {n} pulses while recording")
            for c in meta["cameras"]:
                diff = c["frames_written"] - n
                verdict = "OK" if abs(diff) <= 2 else "CHECK: missed pulses (cable, sync mode) or dropped frames"
                print(f"    {c['label']}: {c['frames_written']} frames ({diff:+d})  {verdict}")

    cams = [load_camera(p) for p in csvs]
    results = [check_camera(c, fps) for c in cams]
    if len(cams) > 1:
        check_alignment(cams, fps)
    if args.flash:
        flash_test(cams, fps)
    print("\nOverall:", "OK" if all(results) else "CHECK the items above")


if __name__ == "__main__":
    main()
