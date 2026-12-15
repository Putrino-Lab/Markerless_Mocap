"""Live 2D tracking for the app: the skeleton and the calibration board on the cameras' live
pictures, while they stream, instead of only after processing.

The app starts this (in the mocap-process environment, which has MediaPipe) once the
cameras are on, and stops it with them. It asks the camera service for each camera's
newest small picture a few times a second (the same pictures the page shows), runs
MediaPipe on it and/or looks for the ChArUco board, and prints one line per picture:

    LIVE {"cam": "cam1", "kp": [[x, y, conf], ...] or null, "board": {...} or null, ...}
    BOARD {...}       the board it recognised (see board_detect.py)
    STATS {...}       pictures per second per camera, milliseconds per picture, any problem

x and y are fractions of the picture's width and height (0-1), so the page can draw them
at any size; the 75 points are in keypoints.py's order. Nothing is saved: the live
skeleton is only to see that the cameras can follow the participant. The recordings
are processed properly afterwards (detect_2d.py, with the bigger model).

What to run is read from the app as JSON lines on stdin, e.g.
    {"skeleton": true, "board": false, "model": "holistic", "rate": 5}
and it stops when stdin closes (the app closed). By hand, for testing:

    set MOCAP_SERVICE_TOKEN=<the service's token>
    python processing\\live_tracker.py --port 51234

Models: holistic (MediaPipe Holistic, lightest setting: body and both hands), pose (MediaPipe
Pose, lightest: body only, faster), practice (a pretend skeleton around the moving dot of the
practice cameras; for practice mode and the tests).
"""
import argparse
import http.client
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from keypoints import LH0, N_POINTS, RH0  # noqa: E402

WIDTH = 640
STATS_EVERY = 2.0


# ------------------------------------------------------------------ detectors

class PracticeDetector:
    """A pretend upper body hanging from the practice cameras' orange dot, its right arm waving."""
    name = "practice"

    def detect(self, bgr, t):
        h, w = bgr.shape[:2]
        out = np.full((N_POINTS, 3), np.nan, np.float32)
        b, g, r = bgr[..., 0].astype(int), bgr[..., 1].astype(int), bgr[..., 2].astype(int)
        ys, xs = np.nonzero((r > 200) & (g > 120) & (g < 230) & (b < 80))
        if not len(xs):
            return out
        x0, y0 = xs.mean(), ys.mean()
        u = 0.09 * h                                      # a body unit, in pixels
        wave = math.sin(t * 2.0)
        body = {0: (0, 0), 7: (0.45, -0.1), 8: (-0.45, -0.1), 11: (1.0, 1.1), 12: (-1.0, 1.1),
                13: (1.35, 2.3), 15: (1.45, 3.4), 23: (0.7, 3.6), 24: (-0.7, 3.6)}
        ang = -1.2 + 0.9 * wave                           # the right shoulder's angle from straight down
        ex, ey = -1.0 - 1.15 * math.sin(-ang), 1.1 + 1.15 * math.cos(ang)
        body[14] = (ex, ey)
        body[16] = (ex - 1.1 * math.sin(-ang - 0.4), ey + 1.1 * math.cos(ang + 0.4))
        body[20] = (body[16][0] - 0.25, body[16][1] + 0.2)
        for i, (dx, dy) in body.items():
            out[i] = (x0 + dx * u, y0 + dy * u, 0.95)
        wx, wy = out[16, 0], out[16, 1]
        for k in range(21):                               # a small fan for the right hand
            finger, joint = (k - 1) // 4, (k - 1) % 4
            if k == 0:
                out[RH0] = (wx, wy, 1.0)
                continue
            a = -1.9 + 0.35 * finger + 0.25 * wave
            rr = (0.25 + 0.13 * joint) * u
            out[RH0 + k] = (wx + rr * math.cos(a), wy + rr * math.sin(a), 1.0)
        return out

    def close(self):
        pass


class PoseDetector:
    """MediaPipe Pose at its lightest (body only)."""
    name = "mediapipe-pose"

    def __init__(self):
        import mediapipe as mp
        self.p = mp.solutions.pose.Pose(static_image_mode=False, model_complexity=0, smooth_landmarks=True,
                                        enable_segmentation=False, min_detection_confidence=0.5,
                                        min_tracking_confidence=0.5)

    def detect(self, bgr, t):
        h, w = bgr.shape[:2]
        r = self.p.process(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        out = np.full((N_POINTS, 3), np.nan, np.float32)
        if r.pose_landmarks:
            for i, lm in enumerate(r.pose_landmarks.landmark[:33]):
                out[i] = (lm.x * w, lm.y * h, lm.visibility)
        return out

    def close(self):
        self.p.close()


def make_detector(model):
    if model == "practice":
        return PracticeDetector()
    if model == "pose":
        return PoseDetector()
    if model == "holistic":
        import detect_2d
        try:
            return detect_2d.HolisticDetector(complexity=0)
        except SystemExit as e:                       # its message says what's missing
            raise RuntimeError(str(e))
    raise RuntimeError(f"unknown model {model}")


def as_list(kp, w, h):
    """75 x 3 pixels -> [[x, y, c], ...] in fractions of the picture, 0 where not found."""
    out = []
    for x, y, c in kp:
        if not (np.isfinite(x) and np.isfinite(y)):
            out.append(0)
        else:
            out.append([round(float(x) / w, 4), round(float(y) / h, 4), round(float(c) if np.isfinite(c) else 0, 2)])
    return out


# ------------------------------------------------------------------ talking to the camera service

class Service:
    def __init__(self, port, token):
        self.port, self.token, self.conn = port, token, None

    def get(self, path, timeout=3):
        for attempt in (1, 2):
            if self.conn is None:
                self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
            try:
                self.conn.request("GET", path, headers={"X-Service-Token": self.token})
                r = self.conn.getresponse()
                data = r.read()
                return r.status, data
            except (OSError, http.client.HTTPException):
                self.conn.close()
                self.conn = None
                if attempt == 2:
                    raise
        return None, b""


def say(kind, obj):
    print(f"{kind} {json.dumps(obj, separators=(',', ':'))}", flush=True)


# ------------------------------------------------------------------ the loop

class Tracker:
    def __init__(self, svc, model="holistic", rate=5.0, width=WIDTH):
        self.svc = svc
        self.opts = dict(skeleton=False, board=False, model=model, rate=float(rate))
        self.width = width
        self.detectors = {}
        self.error = None
        self.finder = None
        self.board_said = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.done = {}                               # cam -> times of pictures done (for the stats)
        self.ms = []

    def listen(self, stream):
        """Options from the app, one JSON object per line; the end of input means stop."""
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                if msg.get("model") and msg["model"] != self.opts["model"]:
                    self._close_detectors()
                    self.error = None
                if msg.get("board_reset") and self.finder is not None:
                    self.finder.reset()
                    self.board_said = None
                    say("BOARD", None)
                self.opts.update({k: msg[k] for k in ("skeleton", "board", "model", "rate") if k in msg})
        self.stop.set()

    def _close_detectors(self):
        for d in self.detectors.values():
            try:
                d.close()
            except Exception:                        # noqa: BLE001
                pass
        self.detectors = {}

    def cameras(self):
        status, data = self.svc.get("/status")
        if status != 200:
            raise RuntimeError(f"the camera service answered {status}")
        return [c["label"] for c in json.loads(data)["cameras"]]

    def one(self, cam, opts):
        status, data = self.svc.get(f"/frame/{cam}?w={self.width}")
        if status != 200:
            return None
        bgr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        t0 = time.perf_counter()
        out = dict(cam=cam, t=round(time.time(), 3), w=w, h=h, kp=None, board=None)
        if opts["skeleton"] and self.error is None:
            det = self.detectors.get(cam)
            if det is None:
                try:
                    det = self.detectors[cam] = make_detector(opts["model"])
                except Exception as e:               # noqa: BLE001  (MediaPipe missing or broken)
                    self.error = f"The live skeleton couldn't start ({opts['model']}): {e}".strip()
                    print(f"TRACKER problem: {self.error}", flush=True)
            if det is not None:
                out["kp"] = as_list(det.detect(bgr, time.time()), w, h)
        if opts["board"]:
            if self.finder is None:
                import board_detect
                self.finder = board_detect.BoardFinder()
            out["board"] = self.finder.find(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), key=cam)
            desc = self.finder.board
            if desc is not None and desc is not self.board_said:
                self.board_said = desc
                say("BOARD", desc)
        out["ms"] = round((time.perf_counter() - t0) * 1000, 1)
        self.ms.append(out["ms"])
        return out

    def run(self):
        cams, waited = [], time.time()
        while not cams and not self.stop.is_set():
            try:
                cams = self.cameras()
            except (OSError, RuntimeError, http.client.HTTPException) as e:
                if time.time() - waited > 20:
                    print(f"TRACKER problem: can't reach the cameras ({e})", flush=True)
                    return 1
                time.sleep(0.5)
        print(f"TRACKER ready: {', '.join(cams)}", flush=True)
        due = {c: 0.0 for c in cams}
        last_stats, failures = time.time(), 0
        while not self.stop.is_set():
            with self.lock:
                opts = dict(self.opts)
            if not (opts["skeleton"] or opts["board"]):
                time.sleep(0.1)
                continue
            cam = min(due, key=due.get)
            wait = due[cam] - time.monotonic()
            if wait > 0:
                time.sleep(min(wait, 0.05))
                continue
            due[cam] = time.monotonic() + 1.0 / max(opts["rate"], 0.5)
            try:
                with self.lock:
                    out = self.one(cam, opts)
                failures = 0
            except (OSError, http.client.HTTPException) as e:
                failures += 1
                if failures > 20:
                    print(f"TRACKER problem: lost the cameras ({e})", flush=True)
                    return 1
                time.sleep(0.2)
                continue
            if out is not None:
                say("LIVE", out)
                self.done.setdefault(cam, []).append(time.time())
            if time.time() - last_stats > STATS_EVERY:
                now = time.time()
                rates = {c: round(len([t for t in ts if now - t < STATS_EVERY]) / STATS_EVERY, 1)
                         for c, ts in self.done.items()}
                self.done = {c: [t for t in ts if now - t < STATS_EVERY] for c, ts in self.done.items()}
                say("STATS", dict(model=opts["model"] if opts["skeleton"] else None, rate=rates,
                                  ms=round(sum(self.ms) / len(self.ms), 1) if self.ms else None,
                                  error=self.error))
                self.ms, last_stats = [], now
        self._close_detectors()
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, required=True, help="the camera service's port")
    ap.add_argument("--model", default="holistic", choices=["holistic", "pose", "practice"])
    ap.add_argument("--rate", type=float, default=5.0, help="pictures per second per camera")
    ap.add_argument("--width", type=int, default=WIDTH)
    ap.add_argument("--skeleton", action="store_true", help="start with the skeleton on (testing by hand)")
    ap.add_argument("--board", action="store_true", help="start with board detection on (testing by hand)")
    a = ap.parse_args(argv)
    token = os.environ.get("MOCAP_SERVICE_TOKEN", "")
    tr = Tracker(Service(a.port, token), a.model, a.rate, a.width)
    tr.opts.update(skeleton=a.skeleton, board=a.board)
    threading.Thread(target=tr.listen, args=(sys.stdin,), daemon=True).start()
    sys.exit(tr.run())


if __name__ == "__main__":
    main()
