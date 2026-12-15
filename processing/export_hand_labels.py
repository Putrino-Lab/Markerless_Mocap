"""Make hand-keypoint training labels from our own multi-camera recordings ("multiview
bootstrapping", Simon et al. 2017): where three or more cameras agree on a hand's 3D shape,
that shape projected back into each camera is a better label than any one camera's guess,
including views where the detector failed. Those labels can fine-tune RTMPose's hand
model on our own patients' hands.

    python processing\\export_hand_labels.py "<recording>\\processed" --every 15

Writes <recording>\\hand_labels\\: images\\*.jpg (a crop around each hand) and
annotations.json in COCO keypoint format (21 points, the order MediaPipe and COCO-WholeBody
hands use), ready for MMPose. Each crop comes from a frame where at least --min-views
cameras saw that hand and their reprojection error was under --max-error px.

PATIENT VIDEO: these crops are identifiable patient images. They stay in the recording
folder on approved storage, and using them to train a model needs IRB approval first.
"""
import argparse
import json
from pathlib import Path

import numpy as np

import session_io
import triangulate as tri
from keypoints import HAND_NAMES, LH0, RH0


def select_frames(xyz, kp, err, hand0, min_views=3, max_error=6.0, every=15, min_conf=0.5):
    """Frame numbers where this hand is complete in 3D, seen by >= min_views cameras, consistent."""
    pts = slice(hand0, hand0 + 21)
    complete = np.isfinite(xyz[:, pts]).all(axis=(1, 2))
    seen = (np.nan_to_num(kp[:, :, pts, 2]) >= min_conf).mean(axis=2) > 0.8       # (cams, frames)
    views = seen.sum(axis=0)
    e = np.where(seen, np.nanmean(err[:, :, pts], axis=2), np.nan)
    with np.errstate(invalid="ignore"):
        worst = np.nanmax(np.where(np.isfinite(e), e, -1), axis=0)
    ok = complete & (views >= min_views) & (worst >= 0) & (worst < max_error)
    frames = np.flatnonzero(ok)
    keep, last = [], -10 ** 9
    for f in frames:
        if f - last >= every:
            keep.append(int(f))
            last = f
    return keep


def crop_box(uv, w, h, margin=0.25, min_side=64):
    lo, hi = uv.min(0), uv.max(0)
    side = max((hi - lo).max() * (1 + 2 * margin), min_side)
    c = (lo + hi) / 2
    x0, y0 = int(round(c[0] - side / 2)), int(round(c[1] - side / 2))
    x1, y1 = x0 + int(round(side)), y0 + int(round(side))
    if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
        return None
    return x0, y0, x1, y1


def export(processed, out=None, every=15, min_views=3, max_error=6.0):
    import cv2
    processed = Path(processed)
    recording = processed.parent
    xyz = np.load(processed / "points_3d.npy")
    kp = np.load(processed / "keypoints_2d.npy", mmap_mode="r")
    err = np.load(processed / "reprojection_error.npy", mmap_mode="r")
    cams = tri.load_cameras(processed / "calibration.toml")
    _, scams = session_io.load_session(recording)
    with open(processed / "frame_times.csv") as f:
        header = f.readline().strip().split(",")
        table = np.array([line.strip().split(",") for line in f])
    labels = [h[:-len("_frame")] for h in header if h.endswith("_frame")]
    out = Path(out) if out else recording / "hand_labels"
    (out / "images").mkdir(parents=True, exist_ok=True)
    coco = {"info": {"source": str(processed), "note": "multiview-bootstrapped hand labels"},
            "images": [], "annotations": [],
            "categories": [{"id": 1, "name": "hand", "keypoints": list(HAND_NAMES),
                            "skeleton": [[0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8], [5, 9],
                                         [9, 10], [10, 11], [11, 12], [9, 13], [13, 14], [14, 15], [15, 16],
                                         [13, 17], [0, 17], [17, 18], [18, 19], [19, 20]]}]}
    readers = {c["label"]: session_io.FrameReader(c) for c in scams}
    n = 0
    try:
        for side, h0 in (("right", RH0), ("left", LH0)):
            for f in select_frames(xyz, kp, err, h0, min_views, max_error, every):
                for ci, label in enumerate(labels):
                    uv = tri.project(xyz[f, h0:h0 + 21], cams[ci])
                    w, hgt = cams[ci]["size"]
                    box = crop_box(uv, w, hgt)
                    if box is None or label not in readers:
                        continue
                    cam_frame = int(table[f, header.index(f"{label}_frame")])
                    img = readers[label].image(cam_frame)
                    x0, y0, x1, y1 = box
                    name = f"{recording.name}_{side}_{f:06d}_{label}.jpg"
                    cv2.imwrite(str(out / "images" / name), img[y0:y1, x0:x1], [cv2.IMWRITE_JPEG_QUALITY, 95])
                    n += 1
                    k = np.column_stack([uv - [x0, y0], np.full(21, 2)]).reshape(-1)
                    coco["images"].append({"id": n, "file_name": name, "width": x1 - x0, "height": y1 - y0})
                    coco["annotations"].append({"id": n, "image_id": n, "category_id": 1, "iscrowd": 0,
                                                "keypoints": [round(float(v), 2) for v in k], "num_keypoints": 21,
                                                "bbox": [0, 0, x1 - x0, y1 - y0], "area": float((x1 - x0) * (y1 - y0)),
                                                "side": side, "frame": f, "camera": label})
    finally:
        for r in readers.values():
            r.close()
    (out / "annotations.json").write_text(json.dumps(coco))
    print(f"Wrote {n} hand crops and annotations.json to {out}")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("processed")
    ap.add_argument("--out")
    ap.add_argument("--every", type=int, default=15, help="at most one frame per this many, per hand")
    ap.add_argument("--min-views", type=int, default=3)
    ap.add_argument("--max-error", type=float, default=6.0, help="px")
    a = ap.parse_args(argv)
    return export(a.processed, a.out, a.every, a.min_views, a.max_error)


if __name__ == "__main__":
    main()
