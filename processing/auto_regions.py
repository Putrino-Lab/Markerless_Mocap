"""Suggest the boxes around the participant from where MediaPipe finds them.

    python processing\\auto_regions.py "<take folder>" [--takes-file list.txt] [--per-take 16]

The app runs this from "Draw boxes around the participant" (button "Find the participant
with MediaPipe"). It looks at frames spread through every take of the session, not one
picture, finds the participant in each camera with MediaPipe Pose, and puts each camera's
box around the farthest points the body reached (head to hips, both arms at full reach)
plus a margin. The person in the middle of most frames counts as the participant: a frame
where MediaPipe followed somebody else (the therapist beside the patient) is left out.

Writes <take folder>\\regions_suggested.json. Nothing uses it until the boxes are checked
and saved in the app, which writes regions.json. Prints one line per camera:
    BOX cam1 280 3 1726 1080 from 152 of 160 frames
or, when nobody was found,
    NONE cam3 nobody found in 160 frames

--takes-file lists the take folders to look through, one per line (default: only the
take folder given).
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402

VISIBLE = 0.5
BODY = list(range(0, 27))              # MediaPipe Pose: face, arms, hands, hips, knees (not the feet)
HANDS = list(range(15, 23))            # wrists and the hand points, kept for the page's dots
L_SH, R_SH, L_HIP, R_HIP = 11, 12, 23, 24
MAX_POINTS = 600                       # dots per camera kept for the page


class PoseFinder:
    """MediaPipe Pose on single pictures (static mode), as process_recording.py's environment has it."""

    def __init__(self):
        try:
            import mediapipe as mp
            pose = mp.solutions.pose
        except (ImportError, AttributeError):
            raise SystemExit("MediaPipe Pose isn't available here. Run this in the mocap-process environment "
                             "(MediaPipe 0.10.21).")
        self.p = pose.Pose(static_image_mode=True, model_complexity=1, enable_segmentation=False,
                           min_detection_confidence=0.5)

    def find(self, bgr):
        """(33, 3) array of x, y in pixels of this picture and visibility, or None."""
        import cv2
        h, w = bgr.shape[:2]
        r = self.p.process(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        if not r.pose_landmarks:
            return None
        return np.array([(lm.x * w, lm.y * h, lm.visibility) for lm in r.pose_landmarks.landmark[:33]], np.float32)

    def close(self):
        self.p.close()


def spread(n, k):
    """k frame numbers spread evenly through n frames."""
    if n <= 0:
        return []
    return sorted({int(round(x)) for x in np.linspace(0, n - 1, min(k, n))})


def torso(det):
    """Centre of the shoulders (and hips, where seen) and the shoulder width, in pixels; None if unseen."""
    sh = [det[i, :2] for i in (L_SH, R_SH) if det[i, 2] >= VISIBLE]
    if len(sh) < 2:
        return None
    hips = [det[i, :2] for i in (L_HIP, R_HIP) if det[i, 2] >= VISIBLE]
    centre = np.mean(sh + hips, axis=0)
    return centre, float(np.linalg.norm(sh[0] - sh[1]))


def participant(dets):
    """The detections that belong to the person in the middle of most frames."""
    found = [(d, torso(d)) for d in dets if d is not None]
    found = [(d, t) for d, t in found if t is not None]
    if not found:
        return [], None
    centres = np.array([t[0] for _, t in found])
    width = float(np.median([t[1] for _, t in found]))
    middle = np.median(centres, axis=0)
    reach = max(0.75 * width, 40.0)
    keep = [d for (d, t) in found if np.linalg.norm(t[0] - middle) <= reach]
    return keep, width


def box_around(dets, width, size):
    """The box (x0, y0, x1, y1) around every body point seen in these detections, with a margin
    that scales with the shoulder width: more above the head (the points stop at the eyes),
    a little past the hands (they stop at the knuckles)."""
    pts = np.concatenate([d[BODY][d[BODY, 2] >= VISIBLE, :2] for d in dets])
    if not len(pts):
        return None
    w, h = size
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    side, top, bottom = 0.35 * width, 0.6 * width, 0.3 * width
    box = [max(0, int(x0 - side)), max(0, int(y0 - top)), min(w, int(np.ceil(x1 + side))), min(h, int(np.ceil(y1 + bottom)))]
    if box[2] - box[0] < 40 or box[3] - box[1] < 40:
        return None
    return box


def hand_points(dets, limit=MAX_POINTS):
    pts = np.concatenate([d[HANDS][d[HANDS, 2] >= VISIBLE, :2] for d in dets]) if dets else np.zeros((0, 2))
    if len(pts) > limit:
        pts = pts[np.linspace(0, len(pts) - 1, limit).astype(int)]
    return [[int(round(x)), int(round(y))] for x, y in pts]


def suggest(take_folders, finder, per_take=16, say=print):
    """Look through the takes; returns {label: dict(box, used, sampled, size, points)}."""
    dets, sizes = {}, {}
    n = len(take_folders)
    for t, folder in enumerate(take_folders, 1):
        try:
            meta, cams = session_io.load_session(folder)
        except (OSError, ValueError, KeyError, SystemExit) as e:
            say(f"[{t}/{n}] {Path(folder).name}: skipped ({e})")
            continue
        by_label = {c["label"]: c for c in meta["cameras"]}
        found = []
        for cam in cams:
            label = cam["label"]
            w, h = session_io.image_size(by_label[label])
            sizes[label] = (w, h)
            reduce = 2 if w >= 1280 else 1
            got = 0
            with session_io.FrameReader(cam) as r:
                for i in spread(len(cam["offset"] or []), per_take):
                    img = r.image(i, reduce)
                    det = finder.find(img) if img is not None else None
                    if det is not None:
                        det[:, :2] *= reduce
                        got += 1
                    dets.setdefault(label, []).append(det)
            found.append(f"{label} {got}")
        say(f"[{t}/{n}] {Path(folder).name}: someone found in " + ", ".join(found))
    out = {}
    for label in sorted(dets):
        keep, width = participant(dets[label])
        box = box_around(keep, width, sizes[label]) if keep else None
        out[label] = dict(box=box, used=len(keep), sampled=len(dets[label]), size=list(sizes[label]),
                          points=hand_points(keep))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder", help="the take folder the boxes are saved with (the session's longest take)")
    ap.add_argument("--takes-file", help="text file listing the take folders to look through, one per line")
    ap.add_argument("--per-take", type=int, default=16, help="frames looked at per camera in each take")
    args = ap.parse_args(argv)
    folder = Path(args.folder)
    takes = []
    if args.takes_file:
        takes = [Path(x.strip()) for x in Path(args.takes_file).read_text(encoding="utf-8").splitlines() if x.strip()]
    if folder not in takes:
        takes.insert(0, folder)
    print(f"Looking for the participant in {len(takes)} takes, {args.per_take} frames per camera in each.")
    started = time.time()
    finder = PoseFinder()
    try:
        found = suggest(takes, finder, args.per_take)
    finally:
        finder.close()
    regions = {}
    for label, f in found.items():
        if f["box"]:
            regions[label] = f["box"]
            print("BOX %s %d %d %d %d from %d of %d frames" % ((label,) + tuple(f["box"]) + (f["used"], f["sampled"])))
        else:
            print(f"NONE {label} nobody found in {f['sampled']} frames")
    out = folder / "regions_suggested.json"
    out.write_text(json.dumps({
        "regions": regions,
        "frames": {k: [f["used"], f["sampled"]] for k, f in found.items()},
        "sizes": {k: f["size"] for k, f in found.items()},
        "points": {k: f["points"] for k, f in found.items()},
        "takes": len(takes), "made": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "note": "suggested by processing/auto_regions.py from MediaPipe Pose; not used until saved in the app"},
        indent=1))
    print(f"Suggested boxes written to {out} ({time.time() - started:.0f} s). Check them in the app, then Save boxes.")
    return 0 if regions else 1


if __name__ == "__main__":
    sys.exit(main())
