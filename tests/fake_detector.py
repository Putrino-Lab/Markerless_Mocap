"""A stand-in for MediaPipe in the tests: finds the orange dot SimulatedCamera draws and
reports it as the nose, plus a fixed body so the rest of the pipeline has something to use."""
import numpy as np

FAIL_AT = None          # set by a test to make the detector stop partway (like a closed window)
calls = 0


class FakeDetector:
    name = "fake"
    version = ""

    def __init__(self, **opts):
        self.opts = opts

    def detect(self, bgr, t_ms):
        global calls
        calls += 1
        if FAIL_AT is not None and calls > FAIL_AT:
            raise KeyboardInterrupt("simulated stop")
        out = np.full((75, 3), np.nan, np.float32)
        b, g, r = bgr[..., 0].astype(int), bgr[..., 1].astype(int), bgr[..., 2].astype(int)
        ys, xs = np.nonzero((r > 200) & (g > 120) & (g < 230) & (b < 80))     # the orange dot
        if len(xs):
            out[0] = (xs.mean(), ys.mean(), 0.9)
        return out

    def close(self):
        pass
