"""Azure Kinect DK through pyk4a (colour only, MJPG, depth off).

Needs pyk4a (pyk4a-bundle in envs/capture.yml, which carries the Kinect libraries).
Close the Azure Kinect Viewer first: only one program can use the camera at a time.

Depth stays off: the Femto Mega and the Azure Kinect depth sensors both use 850 nm
infrared and can disturb each other, and we only use colour.

Timestamps: the Azure Kinect's device clock is written as timestamp_us, and the
moment this script receives each frame (computer clock) as system_timestamp_us,
the same clock the Orbbec cameras use for alignment until hardware sync.

Sync: config/kinect_sync.json (written by configure_sync.py) sets STANDALONE or
SUBORDINATE. In SUBORDINATE mode the camera takes a frame on each pulse arriving at its
Sync in jack (from the Arduino trigger box), and the exposure can be fixed there too,
as Microsoft recommends for synced cameras.
"""
import color_settings
import threading
import time

import numpy as np

from camera_base import CameraBase, CameraStartError
from cameras import label_for

RESOLUTIONS = {(1280, 720): "RES_720P", (1920, 1080): "RES_1080P", (2560, 1440): "RES_1440P",
               (3840, 2160): "RES_2160P"}
RATES = {5: "FPS_5", 15: "FPS_15", 30: "FPS_30"}
OPEN_HELP = ("The Azure Kinect was found but couldn't be opened. In order:\n"
             "  1. Close Azure Kinect Viewer (check Task Manager for k4aviewer.exe): only one program can use it.\n"
             "  2. Unplug its power and USB for 10 s; plug in the power first, wait for the light, then the USB.\n"
             "  3. Try a different USB 3 port on the laptop itself (some USB controllers don't work with it).\n"
             "  4. If Azure Kinect Viewer can't open it either, it's the port, cable or driver, not this script.\n"
             "To record without it now, add --no-kinect.")


def count():
    try:
        import pyk4a
    except ImportError:
        return 0
    try:
        return pyk4a.connected_device_count()
    except Exception:
        return 0


class KinectCamera(CameraBase):
    kind = "kinect"

    def __init__(self, device_id, width, height, fps):
        import pyk4a
        from pyk4a import ColorResolution, Config, DepthMode, FPS, ImageFormat, PyK4A, WiredSyncMode
        if (width, height) not in RESOLUTIONS or fps not in RATES:
            raise SystemExit(f"Azure Kinect: {width}x{height} @ {fps} fps isn't a colour mode it supports "
                             f"(16:9 modes: {', '.join(f'{w}x{h}' for w, h in RESOLUTIONS)}; 5, 15 or 30 fps).")
        self.pyk4a = pyk4a
        from configure_sync import load_kinect_sync
        sync = load_kinect_sync()
        follow = sync["mode"].upper() == "SUBORDINATE"
        self.k4a = PyK4A(Config(color_resolution=getattr(ColorResolution, RESOLUTIONS[(width, height)]),
                                color_format=ImageFormat.COLOR_MJPG,
                                depth_mode=DepthMode.OFF,
                                camera_fps=getattr(FPS, RATES[fps]),
                                synchronized_images_only=False,
                                wired_sync_mode=WiredSyncMode.SUBORDINATE if follow else WiredSyncMode.STANDALONE,
                                subordinate_delay_off_master_usec=int(sync.get("subordinate_delay_us") or 0)),
                         device_id=device_id)
        try:
            self.k4a.open()
        except pyk4a.K4AException:
            raise SystemExit(OPEN_HELP)
        serial = self.k4a.serial
        super().__init__(serial, label_for(serial), "Azure Kinect DK")
        self.sync_mode = "SUBORDINATE" if follow else "STANDALONE"
        if follow:
            jack = getattr(self.k4a, "sync_jack_status", None)
            if jack is not None and not jack[0]:
                self.k4a.close()
                raise SystemExit(f"{self.label} (Azure Kinect) is set to follow the trigger, but nothing is plugged "
                                 "into its Sync in jack. Plug in the cable from the trigger box, or run "
                                 "acquisition\\configure_sync.py standalone.")
        self._sync_exposure_us = sync.get("exposure_us")
        self.color_settings = color_settings.apply_kinect(self.k4a, color_settings.load()["kinect"],
                                                          sync_exposure_us=self._sync_exposure_us)
        self.exposure_us = self.color_settings.get("exposure_us")
        for p in self.color_settings.get("problems", []):
            print(f"Note: {self.label} didn't accept a colour setting ({p}).")
        self.connection = "USB"
        self.profile = {"width": width, "height": height, "fps": fps, "format": "MJPG"}
        self._running = False
        self._thread = None

    def _run(self):
        while self._running:
            try:
                cap = self.k4a.get_capture(timeout=1000)
            except Exception:                    # timeout or a transient USB hiccup: keep going
                continue
            host_ns = time.time_ns()
            color = cap.color
            if color is None:
                continue
            color = np.asarray(color)
            if color.ndim != 1:                  # not the raw MJPG buffer: re-encode so the files stay the same
                import cv2
                ok, enc = cv2.imencode(".jpg", color[..., :3])
                if not ok:
                    continue
                color = enc.reshape(-1)
            # device_index stays blank: the Kinect has no frame counter, so check_session.py
            # finds dropped frames from the timestamps instead
            self.put_frame(color.astype(np.uint8).tobytes(), "",
                           getattr(cap, "color_timestamp_usec", ""), host_ns // 1000, "", host_ns)

    def start(self):
        try:
            self.k4a.start()
        except Exception as e:
            raise CameraStartError(self, e) from e
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"kinect-{self.label}", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=3)
        try:
            self.k4a.stop()
        except Exception:
            pass

    def summary(self):
        out = super().summary()
        out["exposure_us"] = self.exposure_us
        out["color_settings"] = self.color_settings
        return out

    def read_color(self):
        return color_settings.read_kinect(self.k4a)

    def apply_color(self, settings):
        self.color_settings = color_settings.apply_kinect(self.k4a, settings, sync_exposure_us=self._sync_exposure_us)
        self.exposure_us = self.color_settings.get("exposure_us")
        return self.color_settings

    def read_factory_intrinsics(self):
        try:
            from pyk4a import CalibrationType
            cal = self.k4a.calibration
            K = np.asarray(cal.get_camera_matrix(CalibrationType.COLOR), float)
            D = np.asarray(cal.get_distortion_coefficients(CalibrationType.COLOR), float).ravel()
            names = ("k1", "k2", "p1", "p2", "k3", "k4", "k5", "k6")      # OpenCV order
            self.factory_intrinsics = {
                "width": self.profile["width"], "height": self.profile["height"],
                "fx": K[0, 0], "fy": K[1, 1], "cx": K[0, 2], "cy": K[1, 2],
                "distortion": {n: float(v) for n, v in zip(names, D)},
            }
        except Exception:
            self.factory_intrinsics = None


def describe(device_id):
    """(serial, name, firmware, connection) for check_devices.py, without starting the cameras."""
    from pyk4a import PyK4A
    k = PyK4A(device_id=device_id)
    k.open()
    try:
        serial = k.serial
    finally:
        k.close()
    return serial, "Azure Kinect DK", "", "USB"
