"""Talk to the Arduino trigger box (hardware/sync_trigger/sync_trigger.ino) over USB.

record_session.py --trigger uses this: it starts every camera first (in trigger-following
mode they wait), then tells the Arduino to start pulsing, so every camera takes frame 1
on the same pulse. At the end it compares the number of pulses with the frames each
camera saved.

On its own, in the Miniforge Prompt (mocap-capture environment):

    python acquisition\\trigger.py                 find the Arduino and run it for 10 s
    python acquisition\\trigger.py --measure 120   measure its clock against the laptop's
                                                   for 2 minutes and save the correction
    python acquisition\\trigger.py --port COM5     if it can't find the Arduino by itself

Needs pyserial (in envs\\capture.yml).
"""
import argparse
import csv
import queue
import re
import threading
import time

ARDUINO_VIDS = {0x2341, 0x2A03, 0x1A86, 0x0403, 0x10C4}   # Arduino, Arduino.org, CH340, FTDI, CP210x
RATES = (30, 25, 15, 5)


def find_port():
    """The serial port of the Arduino, or a clear error listing what's there."""
    from serial.tools import list_ports
    ports = list(list_ports.comports())
    likely = [p for p in ports if p.vid in ARDUINO_VIDS or "arduino" in (p.description or "").lower()]
    if len(likely) == 1:
        return likely[0].device
    listing = "\n".join(f"  {p.device}: {p.description}" for p in ports) or "  (none)"
    if not likely:
        raise SystemExit("No Arduino found on USB. Plug it in (the board's power light should be on) and try again. "
                         f"Serial ports seen:\n{listing}")
    raise SystemExit(f"More than one possible Arduino; choose one with --trigger COMx (or --port COMx):\n{listing}")


def parse(line):
    """'STATUS running=1 fps=30 pulses=12' -> {'running': 1, 'fps': 30, 'pulses': 12}."""
    out = {}
    for k, v in re.findall(r"(\w+)=(-?[\d.]+)", line):
        out[k] = float(v) if "." in v else int(v)
    return out


class TriggerBox:
    """The Arduino running sync_trigger.ino."""

    def __init__(self, port="auto", baud=115200, link=None):
        if link is None:
            import serial
            port = find_port() if port in (None, "", "auto") else port
            try:
                link = serial.Serial(port, baud, timeout=0.2)
            except serial.SerialException as e:
                raise SystemExit(f"Can't open {port} ({e}). Close the Arduino IDE's Serial Monitor and try again.")
        self.port, self.link = port, link
        self._reader, self._queue, self._log = None, queue.Queue(), None
        self.encoders = 0
        self.version = self._hello()
        st = self.status()
        self.trim_ppm = st.get("trim_ppm", 0)
        if st.get("running"):
            self.stop()

    def _readline(self, timeout=1.0):
        end = time.monotonic() + timeout
        buf = b""
        while time.monotonic() < end:
            chunk = self.link.readline()
            if chunk:
                buf += chunk
                if buf.endswith(b"\n"):
                    return buf.decode(errors="replace").strip()
        return buf.decode(errors="replace").strip()

    def _hello(self):
        """Opening the port restarts most Arduinos; wait for READY, else ask for its ID."""
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            line = self._readline(0.5)
            if line.startswith("READY"):
                return line.split(" ", 1)[1].split(" trim")[0]
        line = self.command("ID")
        if not line.startswith("sync_trigger"):
            raise SystemExit(f"The device on {self.port} doesn't answer like the trigger box ({line!r}). "
                             "Upload hardware/sync_trigger/sync_trigger.ino to it with the Arduino IDE.")
        return line

    def _next_line(self, timeout):
        """The next line that isn't an encoder reading: from the background reader when
        encoders are being logged, otherwise straight from the port."""
        if self._reader is not None:
            try:
                return self._queue.get(timeout=timeout)
            except queue.Empty:
                return ""
        return self._readline(timeout)

    def command(self, text, expect=None, timeout=1.5):
        self.link.write((text + "\n").encode())
        self.link.flush()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            line = self._next_line(0.3)
            if not line:
                continue
            if line.startswith("ERR"):
                raise RuntimeError(f"trigger box: {line}")
            if expect is None or line.startswith(expect):
                return line
        raise RuntimeError(f"trigger box didn't answer {text!r}")

    def start(self, fps=30):
        if fps not in RATES:
            raise SystemExit(f"The cameras can only be triggered at {', '.join(map(str, RATES))} fps, not {fps}.")
        self.command(f"START {fps}", "OK START")
        self.fps = fps

    def stop(self):
        return parse(self.command("STOP", "OK STOP")).get("pulses", 0)

    def status(self):
        return parse(self.command("STATUS", "STATUS"))

    def pulses(self):
        return self.status().get("pulses", 0)

    def set_trim(self, ppm):
        self.command(f"TRIM {int(round(ppm))}", "OK TRIM")
        self.trim_ppm = int(round(ppm))

    # -------------------------------------------------- encoder brace (firmware 1.1)

    def enable_encoders(self):
        """Look for the brace's AS5600 encoders; returns how many answered."""
        try:
            self.encoders = parse(self.command("ENC ON", "OK ENC")).get("n", 0)
        except RuntimeError as e:
            raise SystemExit(f"The trigger box didn't accept ENC ({e}). Upload sync_trigger.ino version 1.1 or later.")
        return self.encoders

    def check_encoders(self):
        """One reading per channel with the magnet's state, for assembling the brace."""
        self.link.write(b"ENC CHECK\n")
        self.link.flush()
        out, end = [], time.monotonic() + 2.0
        while time.monotonic() < end and len(out) < 2:
            line = self._next_line(0.3)
            if line.startswith("ENCCHK"):
                out.append(line)
        return out

    def log_encoders(self, path, pulses_at_start=None):
        """Write every 'E <pulse> <raw0> <raw1>' line to path (CSV) from a background thread
        until stop_logging(). Other lines still reach command()."""
        f = open(path, "w", newline="")
        w = csv.writer(f)
        w.writerow(["pulse", "raw0", "raw1", "deg0", "deg1", "host_time_s"])
        self._log = (f, w)
        self._reading = True

        def run():
            while self._reading:
                line = self._readline(0.2)
                if not line:
                    continue
                if line.startswith("E "):
                    try:
                        _, pulse, r0, r1 = line.split()
                        r0, r1 = int(r0), int(r1)
                    except ValueError:
                        continue
                    deg = [f"{r * 360 / 4096:.2f}" if r >= 0 else "" for r in (r0, r1)]
                    w.writerow([pulse, r0, r1, *deg, f"{time.monotonic():.4f}"])
                else:
                    self._queue.put(line)

        self._reader = threading.Thread(target=run, daemon=True)
        self._reader.start()

    def stop_logging(self):
        if self._reader is None:
            return
        self._reading = False
        self._reader.join(timeout=2)
        self._reader = None
        f, _ = self._log
        f.close()
        self._log = None

    def close(self):
        self.stop_logging()
        try:
            self.link.close()
        except Exception:
            pass

    def summary(self):
        return {"device": "Arduino sync_trigger", "port": self.port, "firmware": self.version,
                "trim_ppm": self.trim_ppm, "encoders": self.encoders}


class SimulatedTrigger:
    """Same interface, counting pulses by the clock; for --simulate and the tests."""

    def __init__(self, *a, **k):
        self.port, self.version, self.trim_ppm, self.fps = "simulated", "simulated", 0, 30
        self._t0, self._stopped_at, self.events = None, None, []

    def start(self, fps=30):
        self.fps, self._t0, self._stopped_at = fps, time.monotonic(), None
        self.events.append("start")

    def pulses(self):
        if self._t0 is None:
            return 0
        end = self._stopped_at or time.monotonic()
        return int((end - self._t0) * self.fps) + 1

    def status(self):
        return {"running": int(self._t0 is not None and self._stopped_at is None), "fps": self.fps,
                "pulses": self.pulses(), "trim_ppm": self.trim_ppm}

    def stop(self):
        self._stopped_at = time.monotonic()
        self.events.append("stop")
        return self.pulses()

    def set_trim(self, ppm):
        self.trim_ppm = ppm

    def enable_encoders(self):
        self.encoders = 0
        return 0

    def check_encoders(self):
        return []

    def log_encoders(self, path, pulses_at_start=None):
        with open(path, "w", newline="") as f:
            csv.writer(f).writerow(["pulse", "raw0", "raw1", "deg0", "deg1", "host_time_s"])

    def stop_logging(self):
        pass

    def close(self):
        pass

    def summary(self):
        return {"device": "simulated", "port": "simulated", "firmware": "simulated", "trim_ppm": 0, "encoders": 0}


def open_trigger(port):
    return SimulatedTrigger() if str(port).lower() in ("sim", "simulated") else TriggerBox(port)


def measure(box, seconds, fps=30):
    """Run the trigger for `seconds` and compare its pulse count with the laptop's clock.
    Returns the measured clock error in ppm (positive = the Arduino runs fast)."""
    box.start(fps)
    time.sleep(1.0)
    t0, n0 = time.perf_counter(), box.pulses()
    done = threading.Event()

    def progress():
        while not done.wait(10):
            print(f"  {time.perf_counter() - t0:4.0f} s ...", flush=True)
    threading.Thread(target=progress, daemon=True).start()
    time.sleep(seconds)
    t1, n1 = time.perf_counter(), box.pulses()
    done.set()
    box.stop()
    rate = (n1 - n0) / (t1 - t0)
    return (rate / fps - 1) * 1e6, rate


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="auto")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--measure", type=float, help="seconds to measure the clock for (120 or more is best)")
    ap.add_argument("--no-save", action="store_true", help="with --measure: only report, don't save the correction")
    a = ap.parse_args(argv)
    box = TriggerBox(a.port)
    print(f"Found {box.version} on {box.port} (clock correction {box.trim_ppm} ppm).")
    try:
        if a.measure:
            print(f"Measuring its clock for {a.measure:.0f} s against the laptop's...")
            err, rate = measure(box, a.measure, a.fps)
            print(f"  {rate:.4f} pulses per second (should be {a.fps}): {err:+.0f} ppm")
            if abs(err) < 50:
                print("  Within 50 ppm: nothing to correct.")
            elif not a.no_save:
                box.set_trim(box.trim_ppm + err)
                print(f"  Saved a correction of {box.trim_ppm} ppm on the Arduino. Run --measure again to check.")
        else:
            box.start(a.fps)
            print(f"Pulsing at {a.fps} per second for 10 s (the board's light should be on)...")
            time.sleep(10)
            n = box.stop()
            print(f"Sent {n} pulses (expected about {10 * a.fps}). Working.")
    finally:
        box.close()


if __name__ == "__main__":
    main()
