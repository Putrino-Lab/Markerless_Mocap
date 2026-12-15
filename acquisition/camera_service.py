"""Keep every camera running and record one take at a time, for the mocap app.

The app starts this once and it keeps the cameras streaming, so a take starts the moment
Start is pressed (no warm-up each time) and the app's page can show a live picture from
every camera. Each take is an ordinary recording folder (session.json, and one .mjpeg and
one _frames.csv per camera), exactly what record_session.py makes, so checking,
calibration and processing work on it unchanged.

Only this computer can reach it: it listens on 127.0.0.1, and every request needs the token
the app gives it (MOCAP_SERVICE_TOKEN). The app runs it; to try it by hand:

    python acquisition\\camera_service.py --simulate 3 --out C:\\temp\\takes

It prints "Camera service ready on 127.0.0.1:PORT" once every camera is sending frames.

    GET  /status          the cameras, their live frame rate and timing, the take being recorded
    GET  /frame/cam1      a small JPEG of cam1's newest frame (?w=960 for a bigger one)
    POST /start           {"folder": F, "seconds": S, "label": L}: record a take into the new folder F
                          (inside --out); with "seconds" it stops by itself
    POST /stop            end the take and save session.json; answers with each camera's frames
    POST /exposure        {"action": "lock"}: let every camera pick its exposure for the room, then fix
                          it there (saved in config/color_settings.json); {"action": "auto"}: back to
                          automatic; {"action": "set", "kind": "orbbec", "value": 80}: a fixed value.
                          Never during a take.
    POST /quit            stop the cameras and exit

With --exit-with-app it also stops (saving any take) when the app that started it closes.
"""
import argparse
import csv
import json
import os
import secrets
import shutil
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import color_settings  # noqa: E402
import record_session as rs  # noqa: E402
from cameras import DEFAULT_RECORDINGS_DIR  # noqa: E402

PREVIEW_WIDTH = 640
SETTLE_S = 2.5                       # how long automatic exposure gets to settle before it's fixed
SAVED_KINDS = ("orbbec", "kinect")   # simulated cameras never change the real settings file
REDUCE = {1: cv2.IMREAD_COLOR, 2: cv2.IMREAD_REDUCED_COLOR_2, 4: cv2.IMREAD_REDUCED_COLOR_4,
          8: cv2.IMREAD_REDUCED_COLOR_8}


def free_minutes(out, n_cams):
    try:
        free_gb = shutil.disk_usage(out).free / 1e9
    except OSError:
        return None
    return int(free_gb * 1000 / (rs.MB_PER_SECOND_PER_CAMERA * max(n_cams, 1)) / 60)


def frame_check(csv_path, fps):
    """Frame rate and dropped frames of one camera's take, from its frame times."""
    times = []
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            t = row.get("system_timestamp_us") or ""
            if t:
                times.append(float(t) / 1e6)
            elif row.get("host_time_ns"):
                times.append(float(row["host_time_ns"]) / 1e9)
    if len(times) < 2:
        return dict(frames=len(times), fps=0.0, dropped=0)
    t = np.array(times)
    dt = np.diff(t)
    dropped = int(np.sum(np.maximum(np.round(dt * fps) - 1, 0)))
    return dict(frames=len(times), fps=round((len(t) - 1) / (t[-1] - t[0]), 2) if t[-1] > t[0] else 0.0,
                dropped=dropped)


def offsets_ms(phases, period):
    """Each camera's frame timing relative to the first one's, in ms, within +-half a frame, and the
    spread (latest minus earliest): about 0 when the cameras are hardware-synced."""
    ref = next((p for p in phases if p is not None), None)
    out = []
    for p in phases:
        if p is None or ref is None:
            out.append(None)
            continue
        d = (p - ref + period / 2) % period - period / 2
        out.append(round(d * 1000, 1))
    known = [x for x in out if x is not None]
    return out, (round(max(known) - min(known), 1) if len(known) > 1 else 0.0)


def verdict(cams):
    """ok / check / problem for a take, with the same limits the app uses for a whole recording."""
    status = "ok"
    for c in cams:
        pct = 100 * c["dropped"] / max(c["frames"] + c["dropped"], 1)
        if not c["video_ok"] or c["fps"] < 28 or pct > 5:
            return "problem"
        if c["fps"] < 29.5 or pct > 1:
            status = "check"
    return status


class Service:
    def __init__(self, cameras, trigger, args):
        self.cameras = cameras
        self.by_label = {c.label: c for c in cameras}
        self.trigger = trigger
        self.args = args
        self.out = Path(args.out).resolve()
        self.lock = threading.RLock()
        self.take = None
        self.last = None
        self.closing = threading.Event()
        self.cache = {}
        self.silent = {}

    # ------------------------------------------------------------------ what the app asks
    def status(self):
        with self.lock:
            take = None
            if self.take:
                take = dict(folder=str(self.take["folder"]), label=self.take["label"], seconds=self.take["seconds"],
                            elapsed=round(time.monotonic() - self.take["t0"], 2),
                            backlog=max(c.queue.qsize() for c in self.cameras))
            timing = [c.timing() for c in self.cameras]
            period = 1.0 / float(self.args.fps or 30)
            offs, spread = offsets_ms([t["phase_s"] for t in timing], period)
            hardware = self.trigger is not None or any(c.sync_mode != "STANDALONE" for c in self.cameras)
            return dict(cameras=[dict(label=c.label, model=c.model, serial=c.serial, kind=c.kind,
                                      fps=round(c.live_fps(), 1), width=c.profile.get("width"),
                                      height=c.profile.get("height"), nominal_fps=c.profile.get("fps"),
                                      age_ms=t["age_ms"], offset_ms=o, dropped_3s=t["dropped_3s"],
                                      sync_mode=c.sync_mode, connection=c.connection, color=c.color_now)
                                 for c, t, o in zip(self.cameras, timing, offs)],
                        sync=dict(mode="hardware" if hardware else "software", spread_ms=spread,
                                  period_ms=round(period * 1000, 1), trigger=self.trigger is not None),
                        take=take, last=self.last, free_minutes=free_minutes(self.out, len(self.cameras)))

    def frame(self, label, width=PREVIEW_WIDTH):
        """A small JPEG of the camera's newest frame, made at most once per frame and size."""
        cam = self.by_label.get(label)
        if cam is None or cam.latest is None:
            return None
        n, data = cam.latest_n, cam.latest
        key = (label, width)
        hit = self.cache.get(key)
        if hit and hit[0] == n:
            return hit[1]
        src_w = cam.profile.get("width") or 1920
        r = max([k for k in REDUCE if src_w / k >= width * 0.9] or [1])
        img = cv2.imdecode(np.frombuffer(data, np.uint8), REDUCE[r])
        if img is None:
            return None
        if img.shape[1] > width * 1.1:
            img = cv2.resize(img, (width, round(width * img.shape[0] / img.shape[1])), interpolation=cv2.INTER_AREA)
        ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 72])
        if not ok:
            return None
        out = jpg.tobytes()
        self.cache[key] = (n, out)
        return out

    def start(self, folder, seconds=0, label=""):
        with self.lock:
            if self.take is not None:
                raise ValueError("Already recording a take. Stop it first.")
            folder = Path(folder).resolve()
            if self.out not in folder.parents:
                raise ValueError(f"Takes go inside {self.out}.")
            dead = [c.label for c in self.cameras if c.live_fps() == 0]
            if dead:
                raise ValueError(f"No picture from {', '.join(dead)} right now. Check its power and USB cable, "
                                 "then turn the cameras off and on again.")
            folder.mkdir(parents=True, exist_ok=False)
            for cam in self.cameras:
                cam.start_writer(folder)
            pulses = self.trigger.pulses() if self.trigger is not None else None
            for cam in self.cameras:
                cam.recording = True
            self.take = dict(folder=folder, label=label or folder.name, seconds=float(seconds or 0),
                             t0=time.monotonic(), started_at=datetime.now().isoformat(timespec="seconds"),
                             unix_start=time.time(), pulses=pulses)
        print(f"Recording to {folder}", flush=True)
        return dict(folder=str(folder))

    def stop(self, reason="stopped from the app"):
        with self.lock:
            take = self.take
            if take is None:
                raise ValueError("Nothing is recording.")
            for cam in self.cameras:
                cam.recording = False
            duration = time.monotonic() - take["t0"]
            pulses_during = None
            if self.trigger is not None and take["pulses"] is not None:
                try:
                    pulses_during = self.trigger.pulses() - take["pulses"]
                except Exception as e:
                    print(f"Note: couldn't read the trigger box ({e}).")
            for cam in self.cameras:
                cam.finish_writer()
            folder = take["folder"]
            session = {
                "label": take["label"],
                "started_at": take["started_at"],
                "duration_s": round(duration, 2),
                "stop_reason": reason,
                "recorded_by": "camera_service.py (one take; the cameras kept running between takes)",
                "clock_note": ("Cameras hardware-triggered by the Arduino trigger box: each pulse is one frame in every "
                               "camera." if self.trigger is not None else
                               "Cameras are not hardware-synced; align them with system_timestamp_us "
                               "(when the computer received each frame)."),
                "cameras": [cam.summary() for cam in self.cameras],
            }
            if self.trigger is not None:
                session["trigger"] = {**self.trigger.summary(), "fps": self.args.fps,
                                      "pulses_during_recording": pulses_during}
            (folder / "session.json").write_text(json.dumps(session, indent=2))
            cams = []
            for cam in self.cameras:
                chk = frame_check(cam.csv_path, cam.profile.get("fps") or self.args.fps)
                cams.append(dict(label=cam.label, frames=cam.frames_written, fps=chk["fps"], dropped=chk["dropped"],
                                 video_ok=cam.error is None and cam.frames_written > 0,
                                 error=str(cam.error) if cam.error else None))
            result = dict(folder=str(folder), label=take["label"], started_at=take["started_at"],
                          unix_start=round(take["unix_start"], 3), duration_s=round(duration, 2),
                          stop_reason=reason, cameras=cams, status=verdict(cams))
            self.take, self.last = None, result
        print(f"\nSaved {folder}", flush=True)
        for c in cams:
            rate = c["frames"] / duration if duration else 0
            print(f"  {c['label']}: {c['frames']} frames in {duration:.1f} s ({rate:.1f} fps)", flush=True)
        return result

    def exposure(self, action, kind=None, value=None, settle_s=SETTLE_S):
        """Change the colour cameras' exposure while they stream (never during a take).
        lock: automatic for a moment, then fixed at what each kind of camera picked (the median, so
        cameras of a kind keep the same shutter time); auto: automatic again; set: a fixed value."""
        if action not in ("lock", "auto", "set"):
            raise ValueError("action must be lock, auto or set")
        with self.lock:
            if self.take is not None:
                raise ValueError("The exposure can't change during a take. Stop the take first.")
        cams = [c for c in self.cameras if kind in (None, "", c.kind)]
        if not cams:
            raise ValueError(f"No {kind} camera is on.")
        saved = color_settings.load()
        problems, changed = [], set()

        def apply(cam, block):
            try:
                got = cam.apply_color(dict(block)) or {}
                problems.extend(f"{cam.label}: {p}" for p in got.get("problems", []))
                return True
            except ValueError as e:
                problems.append(str(e))
            except Exception as e:                   # noqa: BLE001  (each SDK raises its own types)
                problems.append(f"{cam.label}: {e}")
            return False

        if action in ("auto", "lock"):
            for cam in cams:
                if apply(cam, {"auto": True}):
                    changed.add(cam.kind)
        if action == "lock":
            print(f"Letting the cameras pick their exposure ({settle_s:g} s)...", flush=True)
            time.sleep(settle_s)
            for k in sorted({c.kind for c in cams}):
                group = [c for c in cams if c.kind == k]
                readings = []
                for cam in group:
                    try:
                        readings.append(cam.read_color() or {})
                    except Exception as e:           # noqa: BLE001
                        problems.append(f"{cam.label}: couldn't read its exposure ({e})")
                block = color_settings.locked("kinect" if k == "kinect" else "orbbec", readings)
                if block.get("exposure_us" if k == "kinect" else "exposure") is None:
                    problems.append(f"The {k} cameras didn't report an exposure; left on automatic.")
                    continue
                for cam in group:
                    apply(cam, block)
                if k in SAVED_KINDS:
                    saved[k] = block
        elif action == "set":
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError("Give the exposure as a whole number.")
            if value <= 0:
                raise ValueError("The exposure must be above 0.")
            for k in sorted({c.kind for c in cams}):
                key = "exposure_us" if k == "kinect" else "exposure"
                base = dict(saved.get(k) or {}) if k in SAVED_KINDS else {}
                block = dict(base, auto=False, **{key: value})
                for cam in [c for c in cams if c.kind == k]:
                    apply(cam, block)
                if k in SAVED_KINDS:
                    saved[k] = block
        elif action == "auto":
            for k in changed & set(SAVED_KINDS):
                saved[k] = dict(color_settings.DEFAULT[k])
        for cam in cams:
            try:
                cam.color_now = cam.read_color()
            except Exception:                        # noqa: BLE001
                pass
        if {c.kind for c in cams} & set(SAVED_KINDS):
            color_settings.save(saved)
        for p in problems:
            print(f"Note: {p}", flush=True)
        print(f"Exposure: {action} -> " + ", ".join(f"{c.label} {c.color_now}" for c in cams), flush=True)
        return dict(cameras=[dict(label=c.label, kind=c.kind, color=c.color_now) for c in cams], problems=problems)

    # ------------------------------------------------------------------ in the background
    def watch(self):
        """Stop a timed take on time, stop a take whose writing failed, and say when a camera goes quiet."""
        warned_backlog = 0.0
        while not self.closing.is_set():
            time.sleep(0.05)
            take = self.take
            if take is not None:
                elapsed = time.monotonic() - take["t0"]
                failed = [c for c in self.cameras if c.error is not None]
                try:
                    if take["seconds"] and elapsed >= take["seconds"]:
                        self.stop("finished")
                    elif failed:
                        msg = f"writing failed for {', '.join(c.label for c in failed)}: {failed[0].error}"
                        print(f"\nSTOPPED: {msg}", flush=True)
                        self.stop(msg)
                except ValueError:
                    pass
                backlog = max(c.queue.qsize() for c in self.cameras)
                if backlog > 30 and time.monotonic() - warned_backlog > 5:
                    warned_backlog = time.monotonic()
                    print(f"WARNING: the disk is falling behind ({backlog} frames waiting)", flush=True)
            for cam in self.cameras:
                quiet = cam.live_fps() == 0
                if quiet and not self.silent.get(cam.label):
                    print(f"WARNING: no frames from {cam.label}. Check its power and USB cable.", flush=True)
                elif not quiet and self.silent.get(cam.label):
                    print(f"{cam.label} is sending frames again.", flush=True)
                self.silent[cam.label] = quiet

    def close(self, server):
        if self.closing.is_set():
            return
        self.closing.set()
        if self.take is not None:
            try:
                self.stop("the app closed")
            except ValueError:
                pass
        threading.Thread(target=server.shutdown, daemon=True).start()


def make_handler(svc, token, port_box):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"        # keep connections open: the live view asks many times a second

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self):
            host_ok = self.headers.get("Host", "") in (f"127.0.0.1:{port_box[0]}", f"localhost:{port_box[0]}")
            return host_ok and secrets.compare_digest(self.headers.get("X-Service-Token", ""), token)

        def do_GET(self):
            if not self._allowed():
                return self._send(403, {"error": "forbidden"})
            url = urlparse(self.path)
            if url.path == "/status":
                return self._send(200, svc.status())
            if url.path.startswith("/frame/"):
                try:
                    w = min(max(int(parse_qs(url.query).get("w", [PREVIEW_WIDTH])[0]), 160), 1920)
                except ValueError:
                    w = PREVIEW_WIDTH
                jpg = svc.frame(url.path[len("/frame/"):], w)
                if jpg is None:
                    return self._send(404, {"error": "no frame"})
                return self._send(200, jpg, "image/jpeg")
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._allowed():
                self.close_connection = True
                return self._send(403, {"error": "forbidden"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                path = urlparse(self.path).path
                if path == "/start":
                    return self._send(200, svc.start(body["folder"], body.get("seconds") or 0, body.get("label", "")))
                if path == "/stop":
                    return self._send(200, svc.stop(body.get("reason") or "stopped from the app"))
                if path == "/exposure":
                    return self._send(200, svc.exposure(body.get("action", ""), body.get("kind"), body.get("value"),
                                                        min(max(float(body.get("settle_s", SETTLE_S)), 0.0), 10.0)))
                if path == "/quit":
                    self._send(200, {"ok": True})
                    svc.close(self.server)
                    return None
                return self._send(404, {"error": "not found"})
            except (ValueError, KeyError, OSError) as e:
                return self._send(400, {"error": str(e).strip("'")})

    return Handler


def run(args):
    token = os.environ.get("MOCAP_SERVICE_TOKEN") or secrets.token_urlsafe(18)
    args.list_profiles = False
    cameras, keep = rs.open_cameras(args)
    trigger = None
    if args.trigger:
        from trigger import open_trigger
        trigger = open_trigger(args.trigger)
        print(f"Trigger: {trigger.version} on {trigger.port}")
    server, svc = None, None
    try:
        rs.start_all(cameras)
        for k in keep:
            if hasattr(k, "enable_timestamp_sync"):
                k.enable_timestamp_sync()
        if trigger is not None:
            trigger.start(args.fps)
        start = time.monotonic()
        while any(c.latest is None for c in cameras) or time.monotonic() - start < args.warmup:
            missing = [c.label for c in cameras if c.latest is None]
            if missing and time.monotonic() - start > 15:
                raise SystemExit(f"No frames from {', '.join(missing)} after 15 s. Check power and cables, and close "
                                 "Orbbec Viewer and Azure Kinect Viewer.")
            time.sleep(0.05)
        for cam in cameras:
            cam.read_factory_intrinsics()
            try:
                cam.color_now = cam.read_color()
            except Exception:                        # noqa: BLE001  (only shown in the app)
                cam.color_now = None

        svc = Service(cameras, trigger, args)
        port_box = [args.port]
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(svc, token, port_box))
        server.daemon_threads = True
        port_box[0] = server.server_address[1]
        threading.Thread(target=svc.watch, name="watch", daemon=True).start()
        if args.exit_with_app:
            def wait_for_app():
                for _ in sys.stdin:          # the app never writes; this ends when the app closes
                    pass
                print("The app closed, so the cameras are stopping.", flush=True)
                svc.close(server)
            threading.Thread(target=wait_for_app, name="stdin", daemon=True).start()
        if "MOCAP_SERVICE_TOKEN" not in os.environ:
            print(f"Token: {token}")
        print(f"Camera service ready on 127.0.0.1:{port_box[0]}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            svc.close(server)
    finally:
        if svc is not None and svc.take is not None:
            try:
                svc.stop("the camera service stopped")
            except ValueError:
                pass
        if trigger is not None:
            try:
                trigger.stop()
            except Exception:
                pass
            trigger.close()
        for cam in cameras:
            try:
                cam.stop()
            except Exception as e:
                print(f"Note: {cam.label} didn't stop cleanly ({e}).")
        if server is not None:
            server.server_close()
    print("Cameras stopped.", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(DEFAULT_RECORDINGS_DIR), help="the folder every take must go inside")
    ap.add_argument("--port", type=int, default=0, help="port to listen on (default: any free one)")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--warmup", type=float, default=1.0, help="seconds of streaming before it says it's ready")
    ap.add_argument("--no-kinect", action="store_true")
    ap.add_argument("--no-orbbec", action="store_true")
    ap.add_argument("--simulate", type=int, default=0, help="N pretend cameras (practice and tests)")
    ap.add_argument("--allow-removable", action="store_true", help="allow takes on a flash drive")
    ap.add_argument("--trigger", help="'auto' or a COM port for the Arduino trigger box ('sim' for a pretend one)")
    ap.add_argument("--exit-with-app", action="store_true", help="stop when the program that started this closes")
    run(ap.parse_args(argv))


if __name__ == "__main__":
    main()
