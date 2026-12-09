"""When a camera won't start: the message names the camera, flags USB 2 and Windows camera errors,
the cameras already running are stopped, and the app shows the message instead of a traceback."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "acquisition"))
sys.path.insert(0, str(ROOT / "app"))

from camera_base import CameraStartError, slow_usb  # noqa: E402
import record_session as rs  # noqa: E402

WINDOWS_ERROR = ('streamReader_->ReadSample(...) returned: HResult 0xc00d36ff: "The operation failed because an '
                 'invalid combination of workqueue ID and flags was specified."')


class FakeCamera:
    def __init__(self, label, fail=None, connection="USB3.2"):
        self.label, self.model, self.serial, self.connection = label, "Orbbec Femto Mega", "SN-" + label, connection
        self.fail, self.running = fail, False

    def start(self):
        if self.fail:
            raise CameraStartError(self, self.fail)
        self.running = True

    def stop(self):
        self.running = False


def test_slow_usb():
    assert slow_usb("USB2.1") and slow_usb("usb2.0")
    assert not slow_usb("USB3.2") and not slow_usb("USB3.0")
    assert not slow_usb("") and not slow_usb("USB") and not slow_usb("Ethernet")


def test_message_names_the_camera_and_what_to_try():
    msg = str(CameraStartError(FakeCamera("cam1", connection="USB2.1"), RuntimeError(WINDOWS_ERROR)))
    first = msg.splitlines()[0]
    assert first.startswith("Camera problem: cam1 (Orbbec Femto Mega, SN SN-cam1)")
    assert "USB2.1, not USB 3" in msg
    assert "Windows' camera system" in msg and "Windows Camera app" in msg
    assert msg.splitlines()[-1].startswith("Details: ") and "0xc00d36ff" in msg

    plain = str(CameraStartError(FakeCamera("cam2"), RuntimeError("timeout")))
    assert "USB 3" not in plain and "Windows" not in plain


def test_start_all_stops_the_started_cameras_and_says_which_failed():
    cams = [FakeCamera("cam1"), FakeCamera("cam2", fail=RuntimeError(WINDOWS_ERROR)), FakeCamera("cam3")]
    with pytest.raises(SystemExit) as e:
        rs.start_all(cams)
    assert str(e.value).startswith("Camera problem: cam2")
    assert not any(c.running for c in cams)          # cam1 was stopped again; cam3 never started


def test_start_all_starts_everything_when_all_is_well():
    cams = [FakeCamera("cam1"), FakeCamera("cam2")]
    rs.start_all(cams)
    assert all(c.running for c in cams)


def test_app_shows_the_camera_problem_not_the_traceback():
    import mocap_app
    lines = ["cam1 SN (Orbbec Femto Mega): 1920x1080 @ 30 fps MJPG, sync STANDALONE",
             "[12/08 14:20:43][error][WinHelpers.cpp:83] streamReader_->ReadSample(...) returned ...",
             "Camera problem: cam1 (Orbbec Femto Mega, SN X) opened, but its video wouldn't start.",
             "That error comes from Windows' camera system.",
             "Details: " + WINDOWS_ERROR,
             "Cameras stopped."]
    text = mocap_app.failure_text(lines)
    assert text.startswith("cam1 (Orbbec Femto Mega, SN X) opened")
    assert "Windows' camera system" in text and "Details" not in text and "WinHelpers" not in text
    assert mocap_app.failure_text(["a", "", "b", "c", "d", "e"]) == "b c d e"


def test_camera_output_repeats_are_collapsed_in_the_log():
    import mocap_app
    q = mocap_app.LineLimiter(limit=5)
    logged = []
    err = '[12/09 10:55:0{}.1][error][123] streamReader_->ReadSample(...) returned: HResult 0xc00d36ff'
    for i in range(1000):
        logged += q.feed(err.format(i % 10))
    logged += q.feed("Camera service ready on 127.0.0.1:5000")
    for i in range(20):
        logged += q.feed(f"line {i}")
    logged += q.flush()
    assert logged[0].endswith("0xc00d36ff") and logged[1] == "(the line above repeated 999 more times)"
    assert logged[2].startswith("Camera service ready")
    assert "(over 5 lines: the rest of this run's output is counted, not logged)" in logged
    assert logged[-1] == "(17 more lines not logged)"
    assert len(logged) < 12
