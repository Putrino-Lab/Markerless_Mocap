"""The trigger box protocol (against a pretend Arduino) and recording with a trigger."""
import json
import threading
import time

import pytest

import configure_sync
import record_session
import trigger


class FakeArduino:
    """Speaks sync_trigger.ino's serial protocol; counts pulses by the clock."""

    def __init__(self, reset_on_open=True):
        self.out = [b"READY sync_trigger 1.0 trim_ppm=0\n"] if reset_on_open else []
        self.running, self.t0, self.fps, self.trim, self.stopped_pulses = False, None, 30, 0, 0
        self.lock = threading.Lock()

    def pulses(self):
        return int((time.monotonic() - self.t0) * self.fps) + 1 if self.running else self.stopped_pulses

    def write(self, data):
        cmd, *arg = data.decode().strip().split()
        cmd = cmd.upper()
        if cmd == "ID":
            reply = "sync_trigger 1.0"
        elif cmd == "START":
            fps = int(arg[0]) if arg else 30
            if fps not in (30, 25, 15, 5):
                reply = "ERR fps must be 30, 25, 15 or 5"
            else:
                self.running, self.t0, self.fps = True, time.monotonic(), fps
                reply = f"OK START fps={fps} trim_ppm={self.trim}"
        elif cmd == "STOP":
            self.stopped_pulses = self.pulses()
            self.running = False
            reply = f"OK STOP pulses={self.stopped_pulses}"
        elif cmd == "STATUS":
            reply = f"STATUS running={int(self.running)} fps={self.fps} pulses={self.pulses()} trim_ppm={self.trim} pulse_us=2000"
        elif cmd == "TRIM":
            self.trim = int(arg[0])
            reply = f"OK TRIM ppm={self.trim}"
        else:
            reply = f"ERR unknown command: {cmd}"
        with self.lock:
            self.out.append((reply + "\n").encode())

    def flush(self):
        pass

    def readline(self):
        with self.lock:
            if self.out:
                return self.out.pop(0)
        time.sleep(0.01)
        return b""

    def close(self):
        pass


@pytest.mark.parametrize("reset", [True, False])
def test_trigger_box_protocol(reset):
    box = trigger.TriggerBox("COM9", link=FakeArduino(reset_on_open=reset))
    assert box.version == "sync_trigger 1.0"
    box.start(30)
    time.sleep(0.3)
    n = box.pulses()
    assert 7 <= n <= 12
    assert box.stop() >= n
    box.set_trim(-120)
    assert box.status()["trim_ppm"] == -120
    with pytest.raises(SystemExit):
        box.start(60)
    with pytest.raises(RuntimeError):
        box.command("BOGUS")


def test_measure_reports_clock_error():
    fake = FakeArduino()
    box = trigger.TriggerBox("COM9", link=fake)
    # an Arduino whose clock runs 5% fast (real ones are within about 0.5%; a short test needs a big error)
    fake.pulses = lambda: int((time.monotonic() - fake.t0) * 30 * 1.05) + 1 if fake.running else fake.stopped_pulses
    err, rate = trigger.measure(box, 2.0, 30)
    assert 20000 < err < 80000


def test_recording_with_simulated_trigger(tmp_path):
    session = record_session.main(["--simulate", "2", "--seconds", "1.5", "--warmup", "0.3", "--no-preview",
                                   "--label", "trig", "--out", str(tmp_path), "--trigger", "sim"])
    meta = json.loads((session / "session.json").read_text())
    assert meta["trigger"]["device"] == "simulated"
    n = meta["trigger"]["pulses_during_recording"]
    assert 35 <= n <= 55
    assert "hardware-triggered" in meta["clock_note"]


def test_configure_sync_presets(tmp_path):
    cams = tmp_path / "cameras.toml"
    cams.write_text('[[camera]]\nserial = "A"\nlabel = "cam1"\nmodel = "Orbbec Femto Mega"\n'
                    '[[camera]]\nserial = "B"\nlabel = "cam2"\nmodel = "Orbbec Femto Mega"\n'
                    '[[camera]]\nserial = "K"\nlabel = "cam3"\nmodel = "Azure Kinect DK"\n')
    ob, kin = tmp_path / "orbbec_sync.json", tmp_path / "kinect_sync.json"
    text = configure_sync.configure("hub", "cam2", None, ob, kin, cams)
    modes = {d["serial_number"]: d["config"]["mode"] for d in json.loads(ob.read_text())["devices"]}
    assert modes == {"A": "SECONDARY", "B": "PRIMARY"} and "Primary In" in text
    configure_sync.configure("arduino", kinect_exposure=8330, orbbec_path=ob, kinect_path=kin, cameras_path=cams)
    modes = {d["serial_number"]: d["config"]["mode"] for d in json.loads(ob.read_text())["devices"]}
    assert set(modes.values()) == {"SECONDARY"}
    k = json.loads(kin.read_text())
    assert k["mode"] == "SUBORDINATE" and k["exposure_us"] == 8330
    text = configure_sync.configure("standalone", orbbec_path=ob, kinect_path=kin, cameras_path=cams)
    assert "Free-running" in text and json.loads(kin.read_text())["exposure_us"] == 8330
