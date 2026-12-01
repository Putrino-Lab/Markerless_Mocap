"""Draw a box around the patient in each camera, so MediaPipe only looks there.

    python processing\\pick_regions.py "<recording folder>" [--at 90]

Use it when someone else is in a camera's view, usually the therapist beside the patient:
MediaPipe follows one person per camera and can pick the wrong one.

For each camera a window shows one frame (from the middle of the recording, or --at
seconds in). Drag a box around the space the patient uses during the whole session:
head to hips, both arms at full reach, and the table area where the hands work. Leave
the therapist out if you can, but don't cut off the patient's reach. Then press Enter
(or Space). Press C for no box (the whole picture).

Saved as <recording>\\regions.json. process_recording.py uses it automatically and runs
MediaPipe again if the boxes changed. A tighter box also gives MediaPipe more pixels per
hand, which helps finger tracking.
"""
import argparse
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import detect_2d  # noqa: E402
import session_io  # noqa: E402

MAX_W, MAX_H = 1500, 850


def pick(recording, at=None):
    cl = session_io.clip(recording)
    k = len(cl["keep"]) // 2 if at is None else min(range(len(cl["keep"])), key=lambda i: abs(cl["seconds"][i] - at))
    old = detect_2d.load_regions(recording)
    regions = {}
    for cam in cl["cams"]:
        label = cam["label"]
        with session_io.FrameReader(cam) as r:
            img = r.image(cl["picks"][label][k])
        h, w = img.shape[:2]
        s = min(1.0, MAX_W / w, MAX_H / h)
        view = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        if label in old:
            x0, y0, x1, y1 = old[label]
            cv2.rectangle(view, (int(x0 * s), int(y0 * s)), (int(x1 * s), int(y1 * s)), (0, 200, 255), 1)
        cv2.putText(view, f"{label}: drag a box around the patient's whole reach, then Enter. C = whole picture.",
                    (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(view, f"{label}: drag a box around the patient's whole reach, then Enter. C = whole picture.",
                    (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        title = f"Region for {label}"
        x, y, bw, bh = cv2.selectROI(title, view, showCrosshair=False, fromCenter=False)
        cv2.destroyWindow(title)
        if bw > 10 and bh > 10:
            box = [int(x / s), int(y / s), int(min(w, (x + bw) / s)), int(min(h, (y + bh) / s))]
            regions[label] = box
            print(f"  {label}: box {box[2] - box[0]} x {box[3] - box[1]} px at ({box[0]}, {box[1]})")
        else:
            print(f"  {label}: whole picture")
    path = detect_2d.save_regions(recording, regions)
    print(f"Saved {path}. Now run process_recording.py on this recording; it will run MediaPipe again "
          "inside the boxes.")
    return regions


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", help="recording folder, or its label (e.g. arat), or 'latest'")
    ap.add_argument("--at", type=float, help="seconds into the recording to show (default: the middle)")
    a = ap.parse_args(argv)
    pick(session_io.find_recording(a.recording), a.at)


if __name__ == "__main__":
    main()
