"""Find the body and hands in each camera's video with MediaPipe: the 2D step.

Usually run for you by process_recording.py. On its own:

    python processing\\detect_2d.py "<recording folder>" [--start 60 --end 120]

Writes <recording>\\processed\\keypoints_2d.npy, shape (cameras, frames, 75, 3): x and y in
pixels and a confidence (MediaPipe's visibility for body points; 1 for a found hand),
NaN where nothing was found. Frames are the time-aligned frames from session_io, so
frame k is the same moment in every camera.

Models (--model):
  holistic  MediaPipe Holistic, as FreeMoCap uses it (model complexity 2, its own
            light smoothing on, 0.5 detection and tracking confidence). Needs
            mediapipe 0.10.21 (envs\\process.yml), the last release with it; 0.10.30 and later
            removed it. Laptops that already have 0.10.14 (FreeMoCap's) work too.
  tasks     MediaPipe's newer Pose Landmarker (heavy) and Hand Landmarker. Works with
            current MediaPipe; the model files are downloaded into models\\ the first
            time. Experimental: not yet checked on our recordings.

Speed: about 2-4 frames per second per camera on the ARC laptop with holistic. Each
camera runs in its own process (--workers), so two cameras take about as long as one.
Progress is saved every 300 frames: if the window is closed, run the same command
again and it carries on where it stopped.

--model rtmpose runs RTMPose (body with feet + a hand model per wrist) instead of
MediaPipe, into the same 75-point layout: see rtmpose_detector.py. To compare the two on
one recording, use compare_detectors.py.

--from-freemocap "<FreeMoCap recording folder>" reads 2D points FreeMoCap already made
for this recording instead of running MediaPipe again (minutes instead of hours).

Regions: if the recording folder has a regions.json (made by pick_regions.py), each
camera's picture is cropped to its box before MediaPipe sees it, so someone sitting
beside the patient isn't tracked by mistake. The points are put back in whole-picture
pixels. --whole-picture ignores the boxes.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402
from keypoints import L_WRIST, LH0, N_POINTS, R_WRIST, RH0  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
MODELS = REPO / "models"
TASK_MODELS = {
    "pose": ("pose_landmarker_heavy.task",
             "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/latest/pose_landmarker_heavy.task"),
    "hand": ("hand_landmarker.task",
             "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"),
}
SAVE_EVERY = 300
MISSING_PACKAGE_HELP = (
    "Usually a package the environment is missing. In the Miniforge Prompt:\n"
    "    conda activate mocap-process\n"
    "    python -m pip install python-dateutil six colorama pygments\n"
    "    python -m pip check\n"
    "pip check should say 'No broken requirements found'; if it names another package, install that too.")


# ------------------------------------------------------------------ detectors

class HolisticDetector:
    """MediaPipe Holistic (mediapipe 0.10.21 and earlier)."""
    name = "mediapipe-holistic"

    def __init__(self, complexity=2, smoothing=True, min_confidence=0.5):
        try:
            import mediapipe as mp
            holistic = mp.solutions.holistic
        except ImportError as e:
            raise SystemExit(f"MediaPipe couldn't load: {e}.\n" + MISSING_PACKAGE_HELP)
        except AttributeError:
            raise SystemExit("This MediaPipe version has no Holistic model. Use the mocap-process environment "
                             "(envs\\process.yml, mediapipe 0.10.21), or add --model tasks.")
        self.version = mp.__version__
        self.settings = dict(model_complexity=complexity, smooth_landmarks=smoothing,
                             min_detection_confidence=min_confidence, min_tracking_confidence=min_confidence)
        self.h = holistic.Holistic(static_image_mode=False, enable_segmentation=False, refine_face_landmarks=False,
                                   **self.settings)

    def detect(self, bgr, t_ms):
        import cv2
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False
        r = self.h.process(rgb)
        out = np.full((N_POINTS, 3), np.nan, np.float32)
        if r.pose_landmarks:
            for i, lm in enumerate(r.pose_landmarks.landmark[:33]):
                out[i] = (lm.x * w, lm.y * h, lm.visibility)
        for lms, first in ((r.right_hand_landmarks, RH0), (r.left_hand_landmarks, LH0)):
            if lms:
                for i, lm in enumerate(lms.landmark[:21]):
                    out[first + i] = (lm.x * w, lm.y * h, 1.0)
        return out

    def close(self):
        self.h.close()


def model_file(kind):
    name, url = TASK_MODELS[kind]
    path = MODELS / name
    if not path.exists():
        MODELS.mkdir(exist_ok=True)
        print(f"Downloading {name} (once)...")
        import urllib.request
        try:
            urllib.request.urlretrieve(url, path.with_suffix(".part"))
            path.with_suffix(".part").replace(path)
        except Exception as e:
            raise SystemExit(f"Could not download {name} ({e}). Download it in a browser from\n  {url}\n"
                             f"and save it as {path}")
    return str(path)


class TasksDetector:
    """MediaPipe Pose Landmarker (heavy) + Hand Landmarker, current MediaPipe versions."""
    name = "mediapipe-tasks"

    def __init__(self, min_confidence=0.5):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        self.mp, self.version = mp, mp.__version__
        self.settings = dict(pose_model=TASK_MODELS["pose"][0], hand_model=TASK_MODELS["hand"][0],
                             min_confidence=min_confidence)
        video = vision.RunningMode.VIDEO
        self.pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model_file("pose")), running_mode=video, num_poses=1,
            min_pose_detection_confidence=min_confidence, min_pose_presence_confidence=min_confidence,
            min_tracking_confidence=min_confidence))
        self.hands = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model_file("hand")), running_mode=video, num_hands=2,
            min_hand_detection_confidence=min_confidence, min_hand_presence_confidence=min_confidence,
            min_tracking_confidence=min_confidence))

    def detect(self, bgr, t_ms):
        import cv2
        h, w = bgr.shape[:2]
        img = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        out = np.full((N_POINTS, 3), np.nan, np.float32)
        pr = self.pose.detect_for_video(img, int(t_ms))
        if pr.pose_landmarks:
            for i, lm in enumerate(pr.pose_landmarks[0][:33]):
                out[i] = (lm.x * w, lm.y * h, lm.visibility if lm.visibility is not None else 1.0)
        hr = self.hands.detect_for_video(img, int(t_ms))
        found = []
        for lms, hd in zip(hr.hand_landmarks, hr.handedness):
            pts = np.array([(lm.x * w, lm.y * h) for lm in lms[:21]], np.float32)
            # MediaPipe labels hands as if the picture were mirrored, so "Left" is the person's right
            found.append((pts, "R" if hd[0].category_name == "Left" else "L"))
        for pts, side in assign_hands(found, out[R_WRIST, :2], out[L_WRIST, :2]):
            first = RH0 if side == "R" else LH0
            out[first:first + 21, :2] = pts
            out[first:first + 21, 2] = 1.0
        return out

    def close(self):
        self.pose.close()
        self.hands.close()


def assign_hands(found, r_wrist, l_wrist):
    """Give each found hand a side: the body wrist its own wrist is nearest to, or failing
    that its handedness label. found: [(21x2 points, label side), ...]."""
    if not found:
        return []
    if not (np.isfinite(r_wrist).all() and np.isfinite(l_wrist).all()):
        seen, out = set(), []
        for pts, side in found:
            if side not in seen:
                seen.add(side)
                out.append((pts, side))
        return out
    d = [(np.linalg.norm(p[0] - r_wrist), np.linalg.norm(p[0] - l_wrist)) for p, _ in found]
    if len(found) == 1:
        return [(found[0][0], "R" if d[0][0] <= d[0][1] else "L")]
    a = d[0][0] + d[1][1]
    b = d[0][1] + d[1][0]
    return [(found[0][0], "R"), (found[1][0], "L")] if a <= b else [(found[0][0], "L"), (found[1][0], "R")]


def fix_hand_sides(kp):
    """Swap the two hands in frames where each hand sits on the other arm's wrist (a left/right
    mix-up). kp: (n_cams, n_frames, 75, 3), changed in place. Returns how many were swapped."""
    rw, lw = kp[:, :, R_WRIST, :2], kp[:, :, L_WRIST, :2]
    rh, lh = kp[:, :, RH0, :2], kp[:, :, LH0, :2]
    with np.errstate(invalid="ignore"):
        keep_cost = np.linalg.norm(rh - rw, axis=-1) + np.linalg.norm(lh - lw, axis=-1)
        swap_cost = np.linalg.norm(rh - lw, axis=-1) + np.linalg.norm(lh - rw, axis=-1)
        swap = np.isfinite(keep_cost) & np.isfinite(swap_cost) & (swap_cost < 0.5 * keep_cost)
    c, f = np.nonzero(swap)
    r = kp[c, f, RH0:RH0 + 21].copy()
    kp[c, f, RH0:RH0 + 21] = kp[c, f, LH0:LH0 + 21]
    kp[c, f, LH0:LH0 + 21] = r
    return int(swap.sum())


def load_regions(recording):
    """{label: [x0, y0, x1, y1]} from <recording>/regions.json, or {} if there isn't one."""
    path = Path(recording) / "regions.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    return {k: [int(v) for v in box] for k, box in data.get("regions", data).items() if box}


def save_regions(recording, regions):
    path = Path(recording) / "regions.json"
    path.write_text(json.dumps({"regions": {k: list(map(int, v)) for k, v in regions.items() if v},
                                "note": "boxes (x0, y0, x1, y1 in pixels) MediaPipe looks inside; "
                                        "made by processing/pick_regions.py"}, indent=2))
    return path


def make_detector(model, **opts):
    if model == "holistic":
        return HolisticDetector(**opts)
    if model == "tasks":
        return TasksDetector(min_confidence=opts.get("min_confidence", 0.5))
    if model == "rtmpose":
        from rtmpose_detector import RTMPoseDetector
        return RTMPoseDetector(**opts)
    if model == "fake":                      # tests only
        from fake_detector import FakeDetector
        return FakeDetector(**opts)
    raise SystemExit(f"Unknown model {model}")


# ------------------------------------------------------------------ running it

def _partial_paths(out_dir, label):
    return out_dir / f".keypoints_2d_{label}.partial.npy", out_dir / f".keypoints_2d_{label}.partial.json"


def detect_camera(job):
    """Run the detector over one camera's frames, saving progress. Runs in its own process."""
    cam, indices, fps, out_dir, model, opts, key, box = job
    data_path, info_path = _partial_paths(Path(out_dir), cam["label"])
    n = len(indices)
    kp, done = np.full((n, N_POINTS, 3), np.nan, np.float32), 0
    if data_path.exists() and info_path.exists():
        info = json.loads(info_path.read_text())
        if info.get("key") == key:
            kp, done = np.load(data_path), info["done"]
            if done:
                print(f"  {cam['label']}: carrying on from frame {done} of {n}", flush=True)
    if done >= n:
        return cam["label"], kp, 0.0
    detector = make_detector(model, **opts)
    t_start, last_print = time.time(), time.time()
    try:
        with session_io.FrameReader(cam) as reader:
            for k in range(done, n):
                img = reader.image(indices[k])
                if img is not None:
                    if box:
                        x0, y0, x1, y1 = box
                        found = detector.detect(np.ascontiguousarray(img[y0:y1, x0:x1]), k * 1000.0 / fps)
                        found[:, 0] += x0
                        found[:, 1] += y0
                        kp[k] = found
                    else:
                        kp[k] = detector.detect(img, k * 1000.0 / fps)
                if (k + 1) % SAVE_EVERY == 0 or k + 1 == n:
                    np.save(data_path.with_suffix(".tmp.npy"), kp)
                    os.replace(data_path.with_suffix(".tmp.npy"), data_path)
                    info_path.write_text(json.dumps({"key": key, "done": k + 1}))
                if time.time() - last_print > 30 or k + 1 == n:
                    rate = (k + 1 - done) / (time.time() - t_start)
                    left = (n - k - 1) / rate / 60 if rate else 0
                    print(f"  {cam['label']}: {k + 1}/{n} frames ({rate:.1f} per s, about {left:.0f} min left)", flush=True)
                    last_print = time.time()
    finally:
        detector.close()
    return cam["label"], kp, (n - done) / max(time.time() - t_start, 1e-9)


def run(cl, out_dir, model="holistic", workers=None, regions=None, **opts):
    """Detect 2D points in every camera for the frames of a clip (session_io.clip).
    regions: optional {label: [x0, y0, x1, y1]} boxes to look inside.
    Returns keypoints (n_cams, n_frames, 75, 3) and saves keypoints_2d.npy + .json."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    regions = regions or {}
    key = (f"{model}|{json.dumps(opts, sort_keys=True)}|{cl['keep'][0]}-{cl['keep'][-1]}|{len(cl['keep'])}"
           f"|{json.dumps(regions, sort_keys=True)}")
    jobs = [(c, cl["picks"][c["label"]], cl["fps"], str(out_dir), model, opts, key, regions.get(c["label"]))
            for c in cl["cams"]]
    workers = min(len(jobs), workers or len(jobs), os.cpu_count() or 1)
    t0 = time.time()
    if workers <= 1:
        results = [detect_camera(j) for j in jobs]
    else:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(detect_camera, jobs))
    by_label = {label: kp for label, kp, _ in results}
    kp = np.stack([by_label[c["label"]] for c in cl["cams"]])
    swapped = fix_hand_sides(kp)
    info = {"source": model, "settings": opts, "regions": regions, "frames": kp.shape[1], "cameras": cl["labels"],
            "start_s": cl["seconds"][0], "end_s": cl["seconds"][-1], "hands_swapped": swapped,
            "minutes": round((time.time() - t0) / 60, 1), "mediapipe_version": _mp_version() if model in MEDIAPIPE else "",
            "model_version": _model_version(model)}
    np.save(out_dir / "keypoints_2d.npy", kp)
    (out_dir / "keypoints_2d.json").write_text(json.dumps(info, indent=2))
    for c in cl["cams"]:
        for p in _partial_paths(out_dir, c["label"]):
            p.unlink(missing_ok=True)
    return kp


MEDIAPIPE = ("holistic", "tasks")
MIN_CONFIDENCE = {"rtmpose": 0.3}     # RTMPose's scores run lower than MediaPipe's visibility (Pose2Sim uses 0.3)


def default_min_confidence(model):
    return MIN_CONFIDENCE.get(model, 0.5)


def _model_version(model):
    if model in MEDIAPIPE:
        v = _mp_version()
        return f"mediapipe {v}" if v else ""
    if model == "rtmpose":
        from rtmpose_detector import version
        return version()
    return ""


# The MediaPipe version every laptop should process with (envs/process.yml pins it).
# Points from different versions can differ, so a study's recordings should all use one.
EXPECTED_MEDIAPIPE = "0.10.21"


def check_mediapipe_version(model, expected=EXPECTED_MEDIAPIPE):
    """Warn (loudly, but don't stop) when this laptop's MediaPipe isn't the pinned version.
    Returns the warning text, or '' when all is well."""
    if model not in MEDIAPIPE:
        return ""
    v = _mp_version()
    if not v or v == expected:
        return ""
    msg = (f"  WARNING: this laptop has MediaPipe {v}, but the study uses {expected}. Points can differ "
           f"between versions. Fix it in the Miniforge Prompt: conda activate mocap-process, then "
           f"pip install mediapipe=={expected}")
    print(msg)
    return msg


def _mp_version():
    try:
        import mediapipe
        return mediapipe.__version__
    except ImportError:
        return ""


# ------------------------------------------------------------------ FreeMoCap's 2D

FREEMOCAP_2D = Path("output_data") / "raw_data" / "mediapipe_2dData_numCams_numFrames_numTrackedPoints_pixelXY.npy"


def load_freemocap(fmc_dir, cl):
    """FreeMoCap's MediaPipe 2D points for the frames of a clip, as keypoints (confidence 1:
    FreeMoCap doesn't keep MediaPipe's visibility). Frames are matched through FreeMoCap's
    frame_times.csv when it has one, otherwise by position (the FreeMoCap run must then cover
    the whole recording, made by the old process_recording.py with the same alignment)."""
    fmc_dir = Path(fmc_dir)
    path = fmc_dir / FREEMOCAP_2D
    if not path.exists():
        raise SystemExit(f"No FreeMoCap 2D data in {fmc_dir} (looked for {FREEMOCAP_2D}).")
    d = np.load(path, mmap_mode="r")
    if d.shape[0] != len(cl["cams"]):
        raise SystemExit(f"FreeMoCap has {d.shape[0]} cameras, this recording {len(cl['cams'])}.")
    ft = fmc_dir / "frame_times.csv"
    rows = None
    if ft.exists():
        import csv
        with open(ft, newline="") as f:
            rows = list(csv.DictReader(f))
        cols = [f"{label}_frame" for label in cl["labels"]]
        if rows and all(c in rows[0] for c in cols) and len(rows) == d.shape[1]:
            lookup = {tuple(int(r[c]) for c in cols): n for n, r in enumerate(rows)}
            idx = [lookup.get(tuple(cl["picks"][label][k] for label in cl["labels"]), -1) for k in range(len(cl["keep"]))]
        else:
            rows = None
    if rows is None:
        if d.shape[1] != cl["n_total"]:
            raise SystemExit(f"FreeMoCap has {d.shape[1]} frames but the recording aligns to {cl['n_total']}, "
                             "and there's no frame_times.csv to match them up.")
        idx = list(cl["keep"])
    idx = np.array(idx)
    found = idx >= 0
    kp = np.full((d.shape[0], len(idx), N_POINTS, 3), np.nan, np.float32)
    kp[:, found, :, :2] = np.asarray(d[:, idx[found], :N_POINTS, :2])
    kp[:, found, :, 2] = np.where(np.isfinite(kp[:, found, :, 0]), 1.0, np.nan)
    if (~found).any():
        print(f"  {int((~found).sum())} frames weren't in the FreeMoCap run and are left empty")
    return kp


def save_imported(kp, out_dir, cl, source):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    np.save(out_dir / "keypoints_2d.npy", kp)
    (out_dir / "keypoints_2d.json").write_text(json.dumps({
        "source": "freemocap", "path": str(source), "frames": kp.shape[1], "cameras": cl["labels"],
        "start_s": cl["seconds"][0], "end_s": cl["seconds"][-1]}, indent=2))


def model_options(model, complexity=2, smoothing=True, rtm_mode="balanced", rtm_backend="onnxruntime",
                  rtm_hand_model=None):
    """The settings each detector takes (they're part of the key that lets an interrupted run carry on)."""
    if model == "holistic":
        return {"complexity": complexity, "smoothing": smoothing}
    if model == "rtmpose":
        opts = {"mode": rtm_mode, "backend": rtm_backend}
        if rtm_hand_model:
            opts["hand_model"] = str(rtm_hand_model)
        return opts
    return {}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", help="recording folder, or its label (e.g. arat), or 'latest'")
    ap.add_argument("--start", type=float, default=0.0, help="seconds from the start")
    ap.add_argument("--end", type=float, help="seconds from the start")
    ap.add_argument("--out", type=Path, help="default: <recording>\\processed")
    ap.add_argument("--model", choices=["holistic", "tasks", "rtmpose"], default="holistic")
    ap.add_argument("--rtm-mode", choices=["balanced", "performance", "lightweight"], default="balanced",
                    help="rtmpose only: model size (performance = RTMPose-x, slower)")
    ap.add_argument("--rtm-backend", choices=["onnxruntime", "openvino"], default="onnxruntime", help="rtmpose only")
    ap.add_argument("--rtm-hand-model", type=Path, help="rtmpose only: our own fine-tuned hand model (.onnx)")
    ap.add_argument("--complexity", type=int, default=2, choices=[0, 1, 2], help="holistic only")
    ap.add_argument("--no-mediapipe-smoothing", action="store_true", help="holistic only: turn its own smoothing off")
    ap.add_argument("--workers", type=int, help="processes to run at once (default: one per camera)")
    ap.add_argument("--from-freemocap", type=Path, help="use 2D points FreeMoCap already made for this recording")
    ap.add_argument("--whole-picture", action="store_true", help="ignore regions.json")
    a = ap.parse_args(argv)
    a.recording = session_io.find_recording(a.recording)
    cl = session_io.clip(a.recording, a.start, a.end)
    out = a.out or a.recording / "processed"
    if a.from_freemocap:
        kp = load_freemocap(a.from_freemocap, cl)
        save_imported(kp, out, cl, a.from_freemocap)
    else:
        opts = model_options(a.model, complexity=a.complexity, smoothing=not a.no_mediapipe_smoothing,
                             rtm_mode=a.rtm_mode, rtm_backend=a.rtm_backend, rtm_hand_model=a.rtm_hand_model)
        regions = {} if a.whole_picture else load_regions(a.recording)
        kp = run(cl, out, a.model, a.workers, regions, **opts)
    print(f"Saved {out / 'keypoints_2d.npy'}: {kp.shape[1]} frames from {kp.shape[0]} cameras")


if __name__ == "__main__":
    main()
