"""A pretend camera for testing the recording code without hardware.

    python acquisition\\record_session.py --simulate 3 --seconds 5 --no-preview

Each simulated camera sends small JPEG frames (a moving dot, a frame counter and the
calibration board from config\\charuco_board.toml, seen from a slightly different angle
by each camera) at the requested rate, with its own start delay and a little timing
jitter, like cameras that aren't hardware-synced. The board holds still for 2.5 s, then
moves for 1 s, so practice mode can show the app's calibration helper telling the two
apart. The exposure can be set like a real camera's (the picture gets lighter or darker).
"""
import threading
import time

import cv2
import numpy as np

from camera_base import CameraBase
from cameras import REPO_ROOT

AUTO_EXPOSURE = 156                     # what "automatic" settles on (pretend camera units)
# where the board sits in each still spell: centre x, centre y (fractions of the picture), size
BOARD_POSES = [(0.42, 0.68, 1.0), (0.58, 0.64, 0.9), (0.50, 0.72, 1.1), (0.36, 0.62, 0.85), (0.62, 0.70, 1.0)]
STILL_S, MOVE_S = 2.5, 1.0


def board_picture():
    """The board as a white-margined grey picture, or None if this OpenCV has no ArUco."""
    try:
        import tomllib
        with open(REPO_ROOT / "config" / "charuco_board.toml", "rb") as f:
            b = tomllib.load(f)
        a = cv2.aruco
        board = a.CharucoBoard((b["squares_x"], b["squares_y"]), float(b["square_length_mm"]),
                               float(b["marker_length_mm"]), a.getPredefinedDictionary(getattr(a, b["dictionary"])))
        if hasattr(board, "setLegacyPattern"):
            board.setLegacyPattern(False)
        px = 60
        img = board.generateImage((b["squares_x"] * px + 2 * 14, b["squares_y"] * px + 2 * 14), marginSize=14)
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    except Exception:                                # noqa: BLE001  (no board: just leave it out)
        return None


class SimulatedCamera(CameraBase):
    kind = "simulated"

    def __init__(self, n, width=640, height=360, fps=30, start_delay_s=0.0, jitter_ms=2.0, drop_every=0):
        super().__init__(f"SIM{n:04d}", f"cam{n}", "simulated")
        self.n = n
        self.profile = {"width": width, "height": height, "fps": fps, "format": "MJPG"}
        self.connection = "simulated"
        self.start_delay_s = start_delay_s
        self.jitter_ms = jitter_ms
        self.drop_every = drop_every
        self._running = False
        self._thread = None
        self._rng = np.random.default_rng(n)
        self._board = board_picture()
        self._auto_exposure = True
        self._exposure = AUTO_EXPOSURE

    def _board_quad(self, t):
        """The board's four corners in the picture at time t (s): still, then moving to the next spot."""
        w, h = self.profile["width"], self.profile["height"]
        cycle = STILL_S + MOVE_S
        k, into = int(t // cycle), t % cycle
        a, b = BOARD_POSES[k % len(BOARD_POSES)], BOARD_POSES[(k + 1) % len(BOARD_POSES)]
        f = 0.0 if into < STILL_S else (into - STILL_S) / MOVE_S
        cx, cy, size = (a[i] + f * (b[i] - a[i]) for i in range(3))
        bw = 0.36 * w * size
        bh = bw * self._board.shape[0] / self._board.shape[1]
        skew = 0.12 * (self.n - 2)                   # each camera sees it from a little to one side
        x0, x1 = cx * w - bw / 2, cx * w + bw / 2
        yl, yr = bh * (1 - skew) / 2, bh * (1 + skew) / 2
        return np.float32([[x0, cy * h - yl], [x1, cy * h - yr], [x1, cy * h + yr], [x0, cy * h + yl]])

    def _background(self, i):
        """The picture without the dot: the board where it is now (made once per still spell)."""
        w, h = self.profile["width"], self.profile["height"]
        if self._board is None:
            return np.full((h, w, 3), 40, np.uint8)
        quad = self._board_quad(i / self.profile["fps"])
        key = tuple(np.round(quad).astype(int).ravel())
        if key != getattr(self, "_bg_key", None):
            img = np.full((h, w, 3), 40, np.uint8)
            bh, bw = self._board.shape[:2]
            src = np.float32([[0, 0], [bw, 0], [bw, bh], [0, bh]])
            cv2.warpPerspective(self._board, cv2.getPerspectiveTransform(src, quad), (w, h), dst=img,
                                borderMode=cv2.BORDER_TRANSPARENT)
            self._bg_key, self._bg = key, img
        return self._bg.copy()

    def _frame(self, i):
        w, h = self.profile["width"], self.profile["height"]
        img = self._background(i)
        x = int((i * 7) % w)
        cv2.circle(img, (x, h // 3), 20, (0, 200, 255), -1)
        cv2.putText(img, f"{self.label} {i}", (w - 150, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        if self._exposure != AUTO_EXPOSURE:
            img = cv2.convertScaleAbs(img, alpha=self._exposure / AUTO_EXPOSURE)
        ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return jpg.tobytes()

    def _run(self):
        time.sleep(self.start_delay_s)
        period = 1.0 / self.profile["fps"]
        t0 = time.perf_counter()
        i = 0
        while self._running:
            target = t0 + i * period + self._rng.normal(0, self.jitter_ms / 1000)
            delay = target - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            if not (self.drop_every and i % self.drop_every == self.drop_every - 1):
                now_ns = time.time_ns()
                self.put_frame(self._frame(i), i, int(i * period * 1e6), now_ns // 1000, "", now_ns)
            i += 1

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"sim-{self.label}", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2)

    def read_color(self):
        return {"auto_exposure": self._auto_exposure, "exposure": self._exposure, "gain": 0,
                "auto_white_balance": self._auto_exposure, "white_balance": 4600}

    def apply_color(self, settings):
        if settings.get("auto", True):
            self._auto_exposure, self._exposure = True, AUTO_EXPOSURE
        elif settings.get("exposure") is not None:
            self._auto_exposure, self._exposure = False, max(1, int(settings["exposure"]))
        return {"auto_exposure": self._auto_exposure, "exposure": self._exposure}

    def read_factory_intrinsics(self):
        w, h = self.profile["width"], self.profile["height"]
        self.factory_intrinsics = {"width": w, "height": h, "fx": 0.6 * w, "fy": 0.6 * w, "cx": w / 2, "cy": h / 2,
                                   "distortion": {"k1": 0.0, "k2": 0.0, "p1": 0.0, "p2": 0.0, "k3": 0.0}}
