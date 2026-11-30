"""Rescue a recording from a damaged drive, keeping every frame that can still be read.

    python tools\\salvage_recording.py "<damaged session folder>" "<new session folder>" --template "<session.json of another recording with the same cameras>"

For each camera, reads its *_frames.csv, then reads every frame from the .mjpeg one
at a time by its byte position. A frame is kept if it reads without an error and
looks like a whole JPEG (starts with FF D8, ends with FF D9). Unreadable or broken
frames are skipped and listed. Nothing on the damaged drive is changed.

The new folder gets, per camera, a .mjpeg of the good frames and a *_frames.csv that
lists only those frames (same timestamps, new byte positions), plus a session.json.
If the damaged folder has no session.json (the recording never finished), one is
built from --template: camera settings and factory lens values are copied from the
camera with the same serial number, and frame counts come from what was rescued.
The result works with check_session.py, export_videos.py and the processing scripts;
time alignment fills any skipped frame with the nearest good one.
"""
import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

JPEG_START = b"\xff\xd8"
JPEG_END = b"\xff\xd9"


def read_frame(fh, offset, length):
    fh.seek(offset)
    return fh.read(length)


def looks_like_jpeg(data, length):
    return len(data) == length and data[:2] == JPEG_START and JPEG_END in data[-64:]


def ranges(numbers):
    """[1,2,3,7,8] -> '1-3, 7-8'"""
    out, start, prev = [], None, None
    for n in numbers:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}-{prev}" if prev != start else f"{start}")
            start = prev = n
    if start is not None:
        out.append(f"{start}-{prev}" if prev != start else f"{start}")
    return ", ".join(out)


def salvage_camera(csv_src, video_src, out_dir):
    with open(csv_src, newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = [r for r in reader if r.get("byte_length")]
    if not rows:
        print(f"  {csv_src.name}: no frames listed, skipped")
        return None

    video_dst = out_dir / video_src.name
    csv_dst = out_dir / csv_src.name
    good, bad, bad_reasons = 0, [], {}
    t0 = int(rows[0]["host_time_ns"]) if rows[0].get("host_time_ns") else None

    try:
        src = open(video_src, "rb", buffering=0)
    except OSError as e:
        print(f"  {video_src.name}: cannot be opened at all ({e}).")
        return {"video": video_src.name, "listed": len(rows), "good": 0, "bad": len(rows), "unopenable": True}

    with src, open(video_dst, "wb") as dst, open(csv_dst, "w", newline="") as fcsv:
        writer = csv.DictWriter(fcsv, fieldnames=fields)
        writer.writeheader()
        offset_out = 0
        for n, row in enumerate(rows):
            offset, length = int(row["byte_offset"]), int(row["byte_length"])
            try:
                data = read_frame(src, offset, length)
            except OSError as e:
                bad.append(n)
                bad_reasons.setdefault(str(e)[:80], 0)
                bad_reasons[str(e)[:80]] += 1
                continue
            if not looks_like_jpeg(data, length):
                bad.append(n)
                bad_reasons.setdefault("incomplete or not a JPEG", 0)
                bad_reasons["incomplete or not a JPEG"] += 1
                continue
            dst.write(data)
            out = dict(row)
            out["byte_offset"] = offset_out
            out["byte_length"] = length
            writer.writerow(out)
            offset_out += length
            good += 1
            if (n + 1) % 1000 == 0:
                print(f"    {n + 1}/{len(rows)} frames checked, {len(bad)} unreadable so far")

    print(f"  {video_src.name}: kept {good} of {len(rows)} frames ({good / len(rows):.1%})")
    if bad:
        print(f"    skipped frames: {ranges(bad)}")
        if t0 is not None:
            first_bad = (int(rows[bad[0]]["host_time_ns"]) - t0) / 1e9
            print(f"    first skipped frame is {first_bad:.1f} s into the recording")
        for reason, count in bad_reasons.items():
            print(f"    {count} x {reason}")
    host = [int(r["host_time_ns"]) for r in rows if r.get("host_time_ns")]
    return {
        "video": video_src.name, "csv": csv_src.name, "listed": len(rows), "good": good, "bad": len(bad),
        "start_ns": host[0] if host else None, "end_ns": host[-1] if host else None,
    }


def build_session_json(src_dir, out_dir, results, template_path):
    existing = src_dir / "session.json"
    if existing.exists():
        try:
            meta = json.loads(existing.read_text())
        except (OSError, ValueError):
            meta = None
    else:
        meta = None

    template = {}
    if template_path:
        for cam in json.loads(Path(template_path).read_text())["cameras"]:
            template[cam["serial"]] = cam

    if meta is None:
        label = src_dir.name.split("_", 2)[-1] if src_dir.name.count("_") >= 2 else src_dir.name
        starts = [r["start_ns"] for r in results if r.get("start_ns")]
        ends = [r["end_ns"] for r in results if r.get("end_ns")]
        meta = {
            "label": label,
            "started_at": datetime.fromtimestamp(min(starts) / 1e9).isoformat(timespec="seconds") if starts else None,
            "duration_s": round((max(ends) - min(starts)) / 1e9, 2) if starts and ends else None,
            "cameras": [],
        }
        for r in results:
            name = Path(r["video"]).stem               # cam1_CL2Z1650052
            cam_label, _, serial = name.partition("_")
            cam = dict(template.get(serial, {}))
            if not cam:
                print(f"  No template entry for {serial}; assuming 1920x1080 MJPG at 30 fps, no factory lens values.")
                cam = {"profile": {"width": 1920, "height": 1080, "fps": 30, "format": "OBFormat.MJPG"},
                       "factory_color_intrinsics": None}
            cam.update({"label": cam_label, "serial": serial, "connection": "not recorded (salvaged)",
                        "video_file": r["video"], "frames_csv": r["csv"]})
            meta["cameras"].append(cam)
    by_video = {r["video"]: r for r in results}
    for cam in meta["cameras"]:
        r = by_video.get(cam["video_file"])
        if r:
            cam["frames_written"] = r["good"]
    meta["salvaged_from"] = str(src_dir)
    meta["salvage_note"] = (f"Rebuilt by salvage_recording.py on {datetime.now().isoformat(timespec='seconds')}. "
                            + "; ".join(f"{r['video']}: kept {r['good']} of {r['listed']}" for r in results))
    (out_dir / "session.json").write_text(json.dumps(meta, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", type=Path, help="the damaged session folder")
    ap.add_argument("dest", type=Path, help="new session folder (on a healthy drive)")
    ap.add_argument("--template", type=Path, help="session.json from another recording with the same cameras")
    args = ap.parse_args()

    if args.source.resolve() == args.dest.resolve():
        raise SystemExit("Pick a destination folder different from the source.")
    csvs = sorted(args.source.glob("*_frames.csv"))
    if not csvs:
        raise SystemExit(f"No *_frames.csv files in {args.source}")
    args.dest.mkdir(parents=True, exist_ok=True)

    print(f"Rescuing {args.source}\n     to {args.dest}\n")
    results = []
    for csv_src in csvs:
        video_src = args.source / (csv_src.name[: -len("_frames.csv")] + ".mjpeg")
        if not video_src.exists():
            print(f"  {video_src.name}: missing, skipped")
            continue
        r = salvage_camera(csv_src, video_src, args.dest)
        if r and not r.get("unopenable"):
            results.append(r)
    if not results:
        raise SystemExit("\nNothing could be read. Don't format the drive. See docs\\troubleshooting.md.")
    build_session_json(args.source, args.dest, results, args.template)
    print(f"\nDone. Check it with:  python acquisition\\check_session.py \"{args.dest}\"")


if __name__ == "__main__":
    main()
