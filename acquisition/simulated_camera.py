"""A pretend camera for testing the recording code without hardware.

    python acquisition\\record_session.py --simulate 3 --seconds 5 --no-preview

Each simulated camera sends small JPEG frames (a moving dot and a frame counter) at
the requested rate, with its own start delay and a little timing jitter, like
cameras that aren't hardware-synced.
"""
import threading
import time

import cv2
import numpy as np

from camera_base import CameraBase


class SimulatedCamera(CameraBase):
    kind = "simulated"

    def __init__(self, n, width=640, height=360, fps=30, start_delay_s=0.0, jitter_ms=2.0, drop_every=0):
        super().__init__(f"SIM{n:04d}", f"cam{n}", "simulated")
        self.profile = {"width": width, "height": height, "fps": fps, "format": "MJPG"}
        self.connection = "simulated"
        self.start_delay_s = start_delay_s
        self.jitter_ms = jitter_ms
        self.drop_every = drop_every
        self._running = False
        self._thread = None
        self._rng = np.random.default_rng(n)

    def _frame(self, i):
        w, h = self.profile["width"], self.profile["height"]
        img = np.full((h, w, 3), 40, np.uint8)
        x = int((i * 7) % w)
        cv2.circle(img, (x, h // 2), 20, (0, 200, 255), -1)
        cv2.putText(img, f"{self.label} {i}", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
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

    def read_factory_intrinsics(self):
        w, h = self.profile["width"], self.profile["height"]
        self.factory_intrinsics = {"width": w, "height": h, "fx": 0.6 * w, "fy": 0.6 * w, "cx": w / 2, "cy": h / 2,
                                   "distortion": {"k1": 0.0, "k2": 0.0, "p1": 0.0, "p2": 0.0, "k3": 0.0}}
