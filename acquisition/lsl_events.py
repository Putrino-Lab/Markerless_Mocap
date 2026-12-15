"""Recording events on Lab Streaming Layer (LSL), so EMG and video share one clock.

record_session.py --lsl opens an LSL marker stream called "ARC_Mocap_Events" and sends:

    recording_start <folder name> pulses_at_start=<n>   when the cameras start saving frames
    recording_stop <folder name> pulses=<n> reason=<..> when they stop

Run LabRecorder (github.com/labstreaminglayer/App-LabRecorder) on the same network,
tick this stream and the EMG system's LSL stream, and press Start before recording.
Both streams are then saved in one .xdf file with their clock offsets measured, and
processing\\emg_align.py turns them into EMG time for each video frame.

LSL can't see delays inside a device, so with the trigger box also wire its pin 8 (high
while the trigger runs) or pin 9 (one pulse per frame) into an EMG trigger or analog
input: that measures the remaining offset exactly.

Needs pylsl in the capture environment: pip install pylsl
"""
import time


class NoLSL:
    """Stand-in when --lsl isn't used (or for tests): remembers what it would have sent."""

    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append((time.monotonic(), text))

    def close(self):
        pass


class LSLEvents:
    def __init__(self, name="ARC_Mocap_Events", source_id="arc-mocap-recorder"):
        try:
            import pylsl
        except ImportError:
            raise SystemExit("--lsl needs pylsl. In the Miniforge Prompt: conda activate mocap-capture, "
                             "then pip install pylsl")
        self.pylsl = pylsl
        info = pylsl.StreamInfo(name, "Markers", 1, pylsl.IRREGULAR_RATE, pylsl.cf_string, source_id)
        self.outlet = pylsl.StreamOutlet(info)
        self.sent = []

    def send(self, text):
        t = self.pylsl.local_clock()
        self.outlet.push_sample([text], t)
        self.sent.append((t, text))

    def close(self):
        self.outlet = None


def open_events(enabled):
    return LSLEvents() if enabled else NoLSL()
