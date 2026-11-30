"""Turn a recording's .mjpeg files into .mkv videos that Pose2Sim and video players can open.

The camera's JPEG frames are copied into a standard video container without
re-encoding, so there is no quality loss. Needs FFmpeg (see the README, Getting started).

    python acquisition\\export_videos.py "<session folder>"

Writes <session folder>\\videos\\cam1.mkv, cam2.mkv, ... which is the folder
layout Pose2Sim expects. The .mjpeg files are kept.
"""
import argparse
import json
import shutil
import subprocess
from pathlib import Path


def count_frames(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True)
    return int(out.stdout.strip().strip(","))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", type=Path)
    args = ap.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("FFmpeg not found. Install it (README, Getting started), reopen the prompt, and try again.")

    meta_path = args.session / "session.json"
    if not meta_path.exists():
        raise SystemExit(f"No session.json in {args.session}")
    meta = json.loads(meta_path.read_text())
    out_dir = args.session / "videos"
    out_dir.mkdir(exist_ok=True)

    ok = True
    for cam in meta["cameras"]:
        src = args.session / cam["video_file"]
        dst = out_dir / f"{cam['label']}.mkv"
        fps = cam["profile"]["fps"]
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-framerate", str(fps), "-f", "mjpeg", "-i", str(src), "-c", "copy", str(dst)],
            check=True)
        frames = count_frames(dst)
        match = frames == cam["frames_written"]
        ok &= match
        print(f"{dst}: {frames} frames ({'matches the recording' if match else 'MISMATCH: recording has ' + str(cam['frames_written'])})")
    print("Done." if ok else "Some videos do not match their recordings; check the messages above.")


if __name__ == "__main__":
    main()
