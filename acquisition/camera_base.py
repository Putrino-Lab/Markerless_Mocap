"""What every camera type shares: a frame queue, a writer thread, and the summary in session.json.

Each camera type (Orbbec, Azure Kinect, simulated) only has to deliver JPEG frames
with their timestamps through put_frame(). The writer saves the JPEG bytes exactly
as the camera sent them, one after another in <label>_<serial>.mjpeg, and writes one
CSV row per frame:

  frame                 0, 1, 2, ... in the order written
  device_index          the camera's own frame counter (blank if it has none)
  timestamp_us          the camera's own clock
  system_timestamp_us   when the computer received the frame (computer clock, microseconds)
  global_timestamp_us   camera clock synced to the computer (Orbbec only; blank otherwise)
  host_time_ns          when this script received the frame (computer clock, nanoseconds)
  byte_offset/length    where the frame sits in the .mjpeg file

If writing fails (disk full, drive unplugged) the writer stops, keeps the error,
and record_session.py ends the recording with a clear message instead of carrying on.

A camera can record several takes one after another without being restarted
(camera_service.py): each start_writer() begins a new folder with fresh counts.
"""
import csv
import math
import queue
import threading
import time
from collections import deque

CSV_FIELDS = [
    "frame", "device_index", "timestamp_us", "system_timestamp_us",
    "global_timestamp_us", "host_time_ns", "byte_offset", "byte_length",
]


PROBLEM = "Camera problem: "         # the app shows the lines from here on instead of a traceback


def slow_usb(connection):
    """True if a camera reports a USB connection slower than USB 3 (e.g. 'USB2.1')."""
    conn = (connection or "").upper()
    return conn.startswith("USB") and conn != "USB" and not conn.startswith("USB3")


class CameraStartError(RuntimeError):
    """A camera opened but its video wouldn't start. Says which camera, and what to try."""

    def __init__(self, cam, err):
        lines = [f"{PROBLEM}{cam.label} ({cam.model}, SN {cam.serial}) opened, but its video wouldn't start."]
        conn = getattr(cam, "connection", "")
        if slow_usb(conn):
            lines.append(f"It is connected at {conn}, not USB 3: use a USB 3 port on the laptop itself, or another cable.")
        text = str(err)
        if "HResult" in text:
            lines.append("That error comes from Windows' camera system. If the Windows Camera app can't show the "
                         "laptop's own camera either, Windows is the problem, not the cameras "
                         "(docs/troubleshooting.md, 'Every camera fails to start').")
        lines.append(f"Details: {text.strip()}")
        super().__init__("\n".join(lines))


class CameraBase:
    kind = "camera"          # "orbbec", "kinect", "simulated"

    def __init__(self, serial, label, model=""):
        self.serial = serial
        self.label = label
        self.model = model
        self.name = f"{label}_{serial}"
        self.firmware = ""
        self.connection = ""
        self.sync_mode = "STANDALONE"
        self.profile = {}
        self.factory_intrinsics = None
        self.latest = None               # newest JPEG, for the preview
        self.latest_n = 0                # how many frames have arrived (tells the preview a frame is new)
        self.arrivals = deque(maxlen=90)  # when the last frames arrived, to measure the live frame rate
        self.recording = False
        self.queue = queue.Queue()
        self.frames_written = 0
        self.error = None                # set if the writer fails
        self.video_path = None
        self.csv_path = None
        self.thread = None
        self.color_now = None            # the colour settings in use, as read_color() last saw them

    # -- implemented by each camera type ------------------------------------------
    def start(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def read_factory_intrinsics(self):
        """Fill self.factory_intrinsics with the lens values stored in the camera, if it has them."""

    def read_color(self):
        """The exposure, gain and white balance in use now (see color_settings.read_*), or None if
        this camera type can't say."""
        return None

    def apply_color(self, settings):
        """Apply one kind's block of config/color_settings.json while streaming; returns what the
        camera accepted. Camera types that can't change it raise ValueError."""
        raise ValueError(f"{self.label} can't change its exposure from here.")

    # -- shared --------------------------------------------------------------------
    def put_frame(self, jpeg, device_index="", timestamp_us="", system_timestamp_us="",
                  global_timestamp_us="", host_time_ns=None):
        """Called by the camera type for every new frame. Must return quickly."""
        self.latest = jpeg
        self.latest_n += 1
        self.arrivals.append(time.monotonic())
        if self.recording and self.error is None:
            self.queue.put((jpeg, device_index, timestamp_us, system_timestamp_us, global_timestamp_us,
                            host_time_ns if host_time_ns is not None else time.time_ns()))

    def start_writer(self, session_dir):
        self.queue = queue.Queue()       # a fresh queue and counts for every take
        self.frames_written = 0
        self.error = None
        self.video_path = session_dir / f"{self.name}.mjpeg"
        self.csv_path = session_dir / f"{self.name}_frames.csv"
        self.thread = threading.Thread(target=self._write, name=f"writer-{self.label}", daemon=True)
        self.thread.start()

    def _write(self):
        offset = 0
        try:
            with open(self.video_path, "wb") as video, open(self.csv_path, "w", newline="") as f:
                rows = csv.writer(f)
                rows.writerow(CSV_FIELDS)
                while True:
                    item = self.queue.get()
                    if item is None:
                        break
                    jpeg, index, ts, sys_ts, global_ts, host_ns = item
                    video.write(jpeg)
                    rows.writerow([self.frames_written, index, ts, sys_ts, global_ts, host_ns, offset, len(jpeg)])
                    offset += len(jpeg)
                    self.frames_written += 1
        except OSError as e:
            self.error = e
            self.recording = False
            while True:                  # drain so nothing waits on a dead writer
                try:
                    if self.queue.get_nowait() is None:
                        break
                except queue.Empty:
                    break

    def finish_writer(self):
        if self.thread is not None:
            self.queue.put(None)
            self.thread.join()
            self.thread = None

    def live_fps(self):
        """Frames per second arriving from the camera over the last few seconds (0 if none lately)."""
        t = list(self.arrivals)
        if len(t) < 2 or time.monotonic() - t[-1] > 1.0:
            return 0.0
        return (len(t) - 1) / (t[-1] - t[0])

    def timing(self):
        """How the frames are arriving now: age_ms (since the newest), phase_s (where in the frame
        period they arrive, on the computer's clock, so cameras can be compared) and dropped_3s
        (gaps in the last 3 seconds, in frames)."""
        t = list(self.arrivals)
        now = time.monotonic()
        if not t:
            return dict(age_ms=None, phase_s=None, dropped_3s=0)
        period = 1.0 / float(self.profile.get("fps") or 30)
        recent = [x for x in t if now - x < 3.0]
        dropped = sum(max(round((b - a) / period) - 1, 0) for a, b in zip(recent, recent[1:]))
        last = t[-30:]
        c = sum(math.cos(2 * math.pi * (x % period) / period) for x in last)
        s = sum(math.sin(2 * math.pi * (x % period) / period) for x in last)
        phase = (math.atan2(s, c) / (2 * math.pi)) % 1.0 * period
        return dict(age_ms=round((now - t[-1]) * 1000, 1), phase_s=phase, dropped_3s=int(dropped))

    def summary(self):
        return {
            "label": self.label, "serial": self.serial, "kind": self.kind, "model": self.model,
            "firmware": self.firmware, "connection": self.connection, "sync_mode": self.sync_mode,
            "profile": self.profile, "frames_written": self.frames_written,
            "video_file": self.video_path.name if self.video_path else None,
            "frames_csv": self.csv_path.name if self.csv_path else None,
            "factory_color_intrinsics": self.factory_intrinsics,
            "writer_error": str(self.error) if self.error else None,
        }
