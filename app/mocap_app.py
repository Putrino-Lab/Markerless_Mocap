"""ARCHIE (ARC Human Insight & Enablement), the mocap app: a page with a button for every
step of a session, from checking the cameras to the processed results, for anyone running a
session (a PT, an RA, a student).

Start it with the ARCHIE shortcut (make_shortcuts.bat makes it) or "Start ARCHIE.bat" in the repo
folder, or from a Miniforge Prompt:

    conda activate mocap-capture
    python app\\mocap_app.py

It opens http://127.0.0.1:8765 in the browser. Keep the black window open while you work;
closing it closes the app. Only this computer can reach the page.

The page has two parts. Capture: the cameras (live pictures, frame timing, exposure), the
calibration recordings with the board found live, and the FMA-UE/ARAT task recorder, with the
skeleton drawn live on the pictures (processing/live_tracker.py). Process & Playback:
calibrating, the boxes around the participant (drawn on the page), processing, and each take's
viewer inside the page.

The cameras' live pictures are on the right of the page. While they're on, the cameras keep
running (acquisition/camera_service.py) and each Start/Stop of a task saves one take, so a
take starts the moment Start is pressed.

Every command the app runs, and all its output, goes into the session's log
(Documents\\mocap-work\\sessions\\<session>.log), and the session's progress is saved after
every change, so anyone can reopen the app and carry on.

    --simulate 2    practice mode: pretend cameras, and quick practice versions of the camera
                    check, calibration, boxes and processing (app/practice); nothing is real data
    --port N        use another port if 8765 is taken
"""
import argparse
import http.client
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from collections import OrderedDict, deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protocols  # noqa: E402
import session as ses  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8",
                "guide.html": "text/html; charset=utf-8", "icon.svg": "image/svg+xml"}
# what a take's processed folder may serve to the page (the viewer, its data and videos, the summary)
TAKE_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
              ".mp4": "video/mp4", ".txt": "text/plain; charset=utf-8", ".csv": "text/csv; charset=utf-8",
              ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg"}
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
RECORDING_PARSERS = ("record", "aim")
READY = re.compile(r"Camera service ready on 127\.0\.0\.1:(\d+)")
LABEL = re.compile(r"^cam\d+$")



def trigger_box_in_use(repo):
    """True when configure_sync.py set the cameras to follow the Arduino trigger box (every Orbbec
    SECONDARY, or the Kinect SUBORDINATE): the camera service must then start the trigger."""
    import json as _json
    cfg = Path(repo) / "config"
    try:
        orb = _json.loads((cfg / "orbbec_sync.json").read_text()).get("devices", [])
    except (OSError, ValueError):
        orb = []
    try:
        kin = _json.loads((cfg / "kinect_sync.json").read_text()).get("mode", "STANDALONE")
    except (OSError, ValueError):
        kin = "STANDALONE"
    modes = {d.get("config", {}).get("mode", "STANDALONE").upper() for d in orb}
    return kin.upper() == "SUBORDINATE" or (bool(modes) and modes == {"SECONDARY"})

class FrameIndex(list):
    """A camera's [(byte offset, length)] in one take, and the name of its .mjpeg (.video)."""
    video = ""


class Job:
    """One step running: its commands one after another, with their output."""

    def __init__(self, step_id, title, cmds, test=None, record=True, name=None):
        # record=False: the job helps with a step but isn't that step's result (the suggested boxes)
        self.step_id, self.title, self.cmds, self.test = step_id, title, cmds, test
        self.record, self.name = record, name
        self.lines = deque(maxlen=2000)
        self.started = time.time()
        self.finished = None
        self.running = True
        self.index, self.label = 0, ""
        self.recording_started = None       # time.time() when the recording itself began
        self.recording_folder = None
        self.progress, self.stage = {}, ""
        self.stop_requested = False
        self.proc = None
        self.status = None
        self.results = []

    def view(self):
        now = time.time()
        return dict(step=self.step_id, title=self.title, test=self.test, running=self.running, status=self.status,
                    name=self.name, started=round(self.started, 3),
                    label=self.label, index=self.index, total=len(self.cmds),
                    elapsed=round((self.finished or now) - self.started, 1),
                    recording=self.recording_started is not None and self.running and
                    self.cmds[self.index]["parse"] in RECORDING_PARSERS,
                    recording_elapsed=None if self.recording_started is None
                    else round((self.finished or now) - self.recording_started, 1),
                    recording_folder=self.recording_folder, progress=self.progress, stage=self.stage,
                    stop_requested=self.stop_requested, lines=list(self.lines)[-200:],
                    results=[dict(status=r["status"], summary=r["summary"], details=r["details"])
                             for r in self.results],
                    kind=self.cmds[self.index]["parse"] if self.cmds else None)



SDK_STAMP = re.compile(r"^\[\d\d/\d\d \d\d:\d\d:\d\d\.\d+\]\[\w+\]\[\d+\]")


class LineLimiter:
    """Keeps the session log readable when the camera program repeats itself (on Dec 9 one
    session's log grew to 743 MB): a line repeated back to back is logged once with a count
    (the camera SDK's own time stamp and thread number don't count as a difference), and
    after `limit` lines in one run the rest is only counted."""

    def __init__(self, limit=5000):
        self.limit, self.logged, self.dropped, self.repeat, self.last = limit, 0, 0, 0, None

    def feed(self, text):
        key = SDK_STAMP.sub("", text).strip()
        if key == self.last:
            self.repeat += 1
            return []
        out = self._repeats()
        self.last = key
        if self.logged >= self.limit:
            self.dropped += 1
            if self.dropped == 1:
                out.append(f"(over {self.limit} lines: the rest of this run's output is counted, not logged)")
            return out
        self.logged += 1
        return out + [text]

    def _repeats(self):
        out = [f"(the line above repeated {self.repeat} more times)"] if self.repeat else []
        self.repeat = 0
        return out

    def flush(self):
        out = self._repeats()
        if self.dropped:
            out.append(f"({self.dropped} more lines not logged)")
        return out


def failure_text(lines):
    """What to tell the user when the camera program ends badly: its own 'Camera problem:' message if it
    printed one (minus the long details line), otherwise its last few lines."""
    lines = [ln for ln in lines if ln.strip()]
    marked = [i for i, ln in enumerate(lines) if ln.startswith("Camera problem: ")]
    if marked:
        msg = [ln for ln in lines[marked[-1]:] if not ln.startswith("Details: ")]
        msg[0] = msg[0][len("Camera problem: "):]
        return " ".join(msg)
    return " ".join(lines[-4:])

class Cameras:
    """The camera service: one program that keeps every camera running, records takes on request
    and hands out small live pictures. Started by 'Turn on the cameras' (or any step that needs
    them) and stopped by 'Turn off', by steps that need the cameras to themselves, and on exit."""

    def __init__(self, app):
        self.app = app
        self.proc = None
        self.port = None
        self.token = None
        self.state = "off"                  # off, starting, on, stopping, failed
        self.lines = deque(maxlen=200)
        self.error = None
        self.cache = (0.0, None)
        self.local = threading.local()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        if self.running():
            return
        st = self.app.settings
        args = ["--out", str(st.recordings_dir), "--exit-with-app"]
        if st.simulate:
            args += ["--simulate", str(st.simulate)]
        elif trigger_box_in_use(ses.REPO):
            args += ["--trigger", "auto"]
        cmd = dict(env="capture", script="acquisition/camera_service.py", args=args)
        line, shell = ses.command_line(st, cmd)
        self.token = secrets.token_urlsafe(18)
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", MOCAP_SERVICE_TOKEN=self.token)
        kw = dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, cwd=str(ses.REPO),
                  env=env, shell=shell)
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            kw["start_new_session"] = True
        st.recordings_dir.mkdir(parents=True, exist_ok=True)
        self.lines.clear()
        self.error, self.port, self.state = None, None, "starting"
        self.app._log(f"\n----- {ses.now()} turning the cameras on\n$ "
                      f"{line if isinstance(line, str) else subprocess.list2cmdline(line)}")
        try:
            self.proc = subprocess.Popen(line, **kw)
        except OSError as e:
            self.state, self.error = "failed", f"Couldn't start the cameras: {e}"
            return
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc):
        quiet = LineLimiter()
        for raw in iter(proc.stdout.readline, b""):
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            self.lines.append(text)
            for line in quiet.feed(text):
                self.app._log(f"[cameras] {line}")
            m = READY.search(text)
            if m:
                self.port, self.state = int(m.group(1)), "on"
                threading.Thread(target=self.app.tracker.sync, daemon=True).start()
        for line in quiet.flush():
            self.app._log(f"[cameras] {line}")
        rc = proc.wait()
        if self.proc is proc:
            stopping = self.state == "stopping"
            self.state, self.port = ("off" if stopping or rc == 0 else "failed"), None
            if self.state == "failed":
                self.error = failure_text(self.lines) or f"The cameras stopped (exit {rc})."
            self.app._log(f"[cameras] stopped (exit {rc})")
            self.app._cameras_gone()

    def wait_ready(self, timeout=45, should_stop=lambda: False):
        end = time.time() + timeout
        while time.time() < end and not should_stop():
            if self.state == "on":
                return True
            if self.state in ("failed", "off"):
                return False
            time.sleep(0.1)
        return self.state == "on"

    def _conn(self, timeout):
        """One open connection to the service per thread, reused (a new one per picture would use up
        Windows' local ports over a long session)."""
        c = getattr(self.local, "conn", None)
        if c is None or getattr(self.local, "port", None) != self.port:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
            self.local.conn, self.local.port = c, self.port
        c.timeout = timeout
        if c.sock is not None:
            c.sock.settimeout(timeout)
        return c

    def request(self, method, path, body=None, timeout=5, raw=False):
        if self.state != "on" or not self.port:
            raise ValueError("The cameras aren't on.")
        data = json.dumps(body or {}).encode() if method == "POST" else None
        headers = {"X-Service-Token": self.token, "Content-Type": "application/json"}
        for attempt in (1, 2):
            # POSTs (start, stop) are rare and mustn't be sent twice: each gets a fresh connection
            c = self._conn(timeout) if method == "GET" else http.client.HTTPConnection("127.0.0.1", self.port,
                                                                                         timeout=timeout)
            try:
                c.request(method, path, body=data, headers=headers)
                r = c.getresponse()
                out = r.read()
                if method != "GET":
                    c.close()
                break
            except (OSError, http.client.HTTPException) as e:
                c.close()
                self.local.conn = None
                if attempt == 2 or method == "POST":
                    raise ValueError(f"Lost contact with the cameras ({e}).")
        if r.status != 200:
            try:
                msg = json.loads(out).get("error")
            except ValueError:
                msg = None
            raise ValueError(msg or f"The cameras answered {r.status}.")
        return out if raw else json.loads(out)

    def status(self, fresh=False):
        t, cached = self.cache
        if not fresh and time.time() - t < 0.3:
            return cached
        s = None
        if self.state == "on":
            try:
                s = self.request("GET", "/status", timeout=2)
            except ValueError:
                s = None
        self.cache = (time.time(), s)
        return s

    def frame(self, label, width):
        return self.request("GET", f"/frame/{label}?w={int(width)}", timeout=3, raw=True)

    def stop(self, wait=True):
        proc = self.proc
        self.app.tracker.stop()
        if proc is None or proc.poll() is not None:
            self.state = "off" if self.state != "failed" else self.state
            return
        self.state = "stopping"
        try:
            urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{self.port}/quit", data=b"{}", method="POST",
                headers={"X-Service-Token": self.token}), timeout=5).read()
        except (OSError, TypeError):
            pass
        if not wait:
            return
        try:
            proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            proc.wait(timeout=5)
        self.state = "off"

    def view(self):
        s = self.status() or {}
        return dict(state=self.state, error=self.error, cameras=s.get("cameras", []), take=s.get("take"),
                    sync=s.get("sync"), free_minutes=s.get("free_minutes"), lines=list(self.lines)[-8:])


class LiveTracker:
    """processing/live_tracker.py: the skeleton and the board on the live pictures. It runs while the
    cameras are on and something is asked of it (the skeleton, the board); the page shows the newest
    result per camera."""

    def __init__(self, app):
        self.app = app
        self.proc = None
        self.state = "off"                  # off, starting, on, failed
        self.opts = dict(skeleton=False, board=False, model="practice" if app.settings.simulate else "holistic",
                         rate=5)
        self.forced_board = False           # board detection turned on for a calibration recording
        self.latest = {}
        self.board = None
        self.stats = None
        self.error = None
        self.lock = threading.Lock()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def wanted(self):
        return self.opts["skeleton"] or self.opts["board"] or self.forced_board

    def want(self, **opts):
        with self.lock:
            for k in ("skeleton", "board"):
                if k in opts:
                    self.opts[k] = bool(opts[k])
            if opts.get("model") in ("holistic", "pose", "practice"):
                self.opts["model"] = opts["model"]
            if opts.get("rate"):
                self.opts["rate"] = min(max(float(opts["rate"]), 1.0), 15.0)
            if opts.get("model") or opts.get("rate"):
                self.error = None
        self._send(dict(self._effective(), board_reset=bool(opts.get("board_reset"))))
        if opts.get("board_reset"):
            self.board = None
        self.sync()

    def _effective(self):
        return dict(self.opts, board=self.opts["board"] or self.forced_board)

    def force_board(self, on):
        self.forced_board = on
        self._send(self._effective())
        self.sync()

    def sync(self):
        """Start or stop to match what's wanted and whether the cameras are on."""
        if self.wanted() and self.app.cams.state == "on" and not self.running():
            self.start()
        elif (not self.wanted() or self.app.cams.state != "on") and self.running():
            self.stop()

    def start(self):
        cams = self.app.cams
        st = self.app.settings
        cmd = dict(env="process", script="processing/live_tracker.py",
                   args=["--port", str(cams.port), "--model", self.opts["model"], "--rate", f"{self.opts['rate']:g}"])
        line, shell = ses.command_line(st, cmd)
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", MOCAP_SERVICE_TOKEN=cams.token)
        kw = dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, cwd=str(ses.REPO),
                  env=env, shell=shell)
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            kw["start_new_session"] = True
        self.latest, self.stats, self.state, self.error = {}, None, "starting", None
        self.app._log(f"[live] {ses.now()} starting the live view's tracking ({self.opts['model']})\n$ "
                      f"{line if isinstance(line, str) else subprocess.list2cmdline(line)}")
        try:
            self.proc = subprocess.Popen(line, **kw)
        except OSError as e:
            self.state, self.error = "failed", f"Couldn't start the live tracking: {e}"
            return
        self._send(self._effective())
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _send(self, opts):
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.stdin.write((json.dumps(opts) + "\n").encode())
            proc.stdin.flush()
        except OSError:
            pass

    def _read(self, proc):
        quiet = LineLimiter(limit=500)
        tail = deque(maxlen=12)
        for raw in iter(proc.stdout.readline, b""):
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            kind, _, rest = text.partition(" ")
            try:
                if kind == "LIVE":
                    d = json.loads(rest)
                    d["got"] = time.time()
                    self.latest[d["cam"]] = d
                    self.state = "on"
                    continue
                if kind == "STATS":
                    self.stats = json.loads(rest)
                    self.state = "on"
                    if self.stats.get("error"):
                        self.error = self.stats["error"]
                    continue
                if kind == "BOARD":
                    self.board = json.loads(rest)
                    if self.board and self.app.state is not None:
                        with self.app.lock:
                            if self.app.state is not None:
                                ses.set_board(self.app.settings, self.app.state, self.board)
            except (ValueError, KeyError):
                pass
            if text.startswith("TRACKER ready"):
                self.state = "on"
            elif text.startswith("TRACKER problem: "):
                self.error = text[len("TRACKER problem: "):]
            tail.append(text)
            for line in quiet.feed(text):
                self.app._log(f"[live] {line}")
        rc = proc.wait()
        if self.proc is proc:
            if rc not in (0, None) and self.state != "off" and self.app.cams.state == "on":
                self.state = "failed"
                self.error = self.error or ("The live tracking stopped: " + " ".join(list(tail)[-3:]))
            else:
                self.state = "off"
            self.latest = {}
            self.app._log(f"[live] stopped (exit {rc})")

    def stop(self):
        proc = self.proc
        if proc is None:
            return
        self.state = "off"
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
        self.latest = {}

    def view(self):
        return dict(state=self.state, opts=self._effective(), forced_board=self.forced_board, stats=self.stats,
                    error=self.error, board=self.board)

    def live(self):
        now = time.time()
        return dict(tracker=self.view(), cams={k: v for k, v in list(self.latest.items()) if now - v["got"] < 1.5})


def kill_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


class App:
    def __init__(self, settings, open_files=True):
        self.settings = settings
        self.lock = threading.RLock()
        self.state = None
        self.job = None
        self._frames_cache = OrderedDict()     # (take folder, camera) -> FrameIndex, for the box editor
        self.take = None                    # the take being recorded: dict(test, id, started)
        self.token = secrets.token_urlsafe(18)
        self.stop_file = Path(tempfile.gettempdir()) / f"mocap_stop_{os.getpid()}"
        self.open_files = open_files
        self.opened = []                    # what was opened (for tests)
        self.cams = Cameras(self)
        self.tracker = LiveTracker(self)

    # ---------------------------------------------------------------- sessions
    def new_session(self, study_id, visit, tests, operator="", patient=None, name=""):
        with self.lock:
            self._idle()
            self.state = ses.new_session(self.settings, study_id, visit, tests, operator, patient, name)
            self._log(f"===== {ses.now()} session opened by {self.state.get('operator') or '?'}"
                      f" (code {self.state.get('code_version')})")

    def resume(self, key):
        with self.lock:
            self._idle()
            path = self.settings.sessions_dir / f"{Path(key).name}.json"
            if not path.exists():
                raise ValueError("That session isn't there any more.")
            self.state = ses.migrate(ses.load(path))
            ses.save(self.settings, self.state)
            self._log(f"===== {ses.now()} session reopened")

    def close_session(self):
        with self.lock:
            self._idle()
            self.state, self.job = None, None

    def set_patient(self, fields, name=None):
        with self.lock:
            self._need_session()
            ses.set_patient(self.settings, self.state, fields, name)
            self._log(f"[details] {ses.now()} participant details changed")

    def _need_session(self):
        if self.state is None:
            raise ValueError("Open a session first.")

    def _idle(self):
        if self.job is not None and self.job.running:
            raise ValueError("Wait for the current step to finish, or stop it first.")
        if self.take is not None:
            raise ValueError("Stop the take that's recording first.")

    # ---------------------------------------------------------------- cameras
    def cameras_on(self):
        with self.lock:
            if self.job is not None and self.job.running and self.job.cmds[self.job.index]["env"] != "service":
                raise ValueError("Wait for the current step to finish first.")
            self.cams.start()

    def cameras_off(self):
        with self.lock:
            if self.take is not None:
                raise ValueError("Stop the take that's recording first.")
            if self.job is not None and self.job.running and any(c["env"] == "service" for c in self.job.cmds):
                raise ValueError("Finish or stop the current step first.")
        self.cams.stop()

    def _cameras_gone(self):
        """The camera service stopped. A take that was recording is kept if anything was saved."""
        self.tracker.stop()
        with self.lock:
            take = self.take
            self.take = None
            if take and self.state:
                folder = Path(ses.find_take(self.state, take["test"], take["id"])["folder"])
                if (folder / "session.json").exists():
                    result = json.loads((folder / "session.json").read_text())
                    ses.finish_take(self.settings, self.state, take["test"], take["id"], dict(
                        duration_s=result.get("duration_s"), status="check", stop_reason=result.get("stop_reason"),
                        cameras=[dict(label=c["label"], frames=c.get("frames_written", 0), fps=0, dropped=0)
                                 for c in result.get("cameras", [])]))
                else:
                    ses.fail_take(self.settings, self.state, take["test"], take["id"],
                                  "the cameras stopped during this take; nothing usable was saved")
                self._log(f"[take] {take['id']}: the cameras stopped while it was recording")

    # ---------------------------------------------------------------- takes and scores
    def take_start(self, test, task_id):
        with self.lock:
            self._need_session()
            self._idle()
            if self.cams.state != "on":
                raise ValueError("Turn the cameras on first (top of the live view).")
            take = ses.new_take(self.settings, self.state, test, task_id)
            folder = take["folder"]
            self.cams.request("POST", "/start", dict(folder=folder, label=Path(folder).name))
            ses.begin_take(self.settings, self.state, take)
            self.take = dict(test=test, id=take["id"], task=task_id, started=time.time())
            self._log(f"[take] {ses.now()} start {test} {take['id']} -> {folder}")

    def take_stop(self):
        with self.lock:
            take = self.take
            if take is None:
                raise ValueError("Nothing is recording.")
            result = self.cams.request("POST", "/stop", timeout=30)
            self.take = None
            k = ses.finish_take(self.settings, self.state, take["test"], take["id"], result)
            self._log(f"[take] {ses.now()} stop {k['id']}: {k['duration_s']} s, {k['check']} "
                      + ", ".join(f"{c['label']} {c['frames']} frames {c['fps']} fps {c['dropped']} dropped"
                                  for c in k["cameras"]))

    def take_discard(self, test, take_id, discard):
        with self.lock:
            self._need_session()
            ses.discard_take(self.settings, self.state, test, take_id, discard)
            self._log(f"[take] {take_id} {'discarded' if discard else 'kept'}")

    def score(self, test, take_id, item_id, value):
        with self.lock:
            self._need_session()
            k = ses.set_score(self.settings, self.state, test, take_id, item_id, value)
            self._log(f"[score] {k['id']} {item_id} = {value}")

    def comment(self, test, take_id, task_id, text):
        with self.lock:
            self._need_session()
            k = ses.set_comment(self.settings, self.state, test, take_id, task_id, text)
            self._log(f"[comment] {k['id']}: {len(k['comment'])} characters")      # the text stays out of the log
            return dict(take=k["id"], comment=k["comment"])

    # ---------------------------------------------------------------- steps
    def run(self, step_id):
        with self.lock:
            self._need_session()
            self._idle()
            step = next((s for s in ses.steps(self.state) if s["id"] == step_id), None)
            if step is None:
                raise ValueError(f"No step {step_id}.")
            if step["test"]:
                raise ValueError("Record a test task by task: pick a task, then press Start.")
            if step["blocked"]:
                raise ValueError(step["blocked"])
            cmds = ses.commands(self.settings, self.state, step_id, self.stop_file)
            if not cmds:
                raise ValueError("This step has nothing to run.")
            self.job = Job(step_id, step["title"], cmds, step["test"])
            needs_cameras = any(c["env"] == "service" for c in cmds)
            if needs_cameras:
                self.cams.start()
            threading.Thread(target=self._run, args=(self.job, not needs_cameras), daemon=True).start()

    def _run(self, job, free_cameras):
        folder = None
        if free_cameras and self.cams.running():
            # The camera check needs the cameras to itself; calibration and processing need the computer's time
            job.lines.append("Turning the live view off for this step.")
            self.cams.stop()
        for i, cmd in enumerate(job.cmds):
            cmd = ses.adjust(cmd, job.results, folder)
            if cmd is None:
                continue
            if job.stop_requested and cmd["parse"] not in ("check_session",):
                break
            job.index, job.label = i, cmd["label"]
            if cmd["env"] == "service":
                out, rc = self._service_cmd(job, cmd)
            else:
                out, rc = self._program(job, cmd)
            with self.lock:
                res = ses.parse(cmd["parse"], "\n".join(out), rc, cmd, self.state)
                if job.stop_requested and cmd["parse"] not in RECORDING_PARSERS + ("check_session",):
                    res = ses.verdict("problem", "Stopped. Run this step again to carry on.", [])
                job.results.append(res)
                self._log(f"[exit {rc}] {res['status']}: {res['summary']}")
                if res["updates"].get("folder"):
                    folder = res["updates"]["folder"]
        with self.lock:
            if not job.results:
                job.status = "problem"
            elif job.record:
                job.status = ses.apply(self.settings, self.state, job.step_id, job.results)
            else:
                job.status = ses.worst(*(r["status"] for r in job.results))
            job.running, job.finished = False, time.time()
            self.stop_file.unlink(missing_ok=True)
            self._log(f"===== {ses.now()} {job.title}: {job.status}")

    def _program(self, job, cmd):
        line, shell = ses.command_line(self.settings, cmd)
        self._log(f"\n----- {ses.now()} {job.title}: {cmd['label']}\n$ "
                  f"{line if isinstance(line, str) else subprocess.list2cmdline(line)}")
        out, rc = [], None
        try:
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            kw = dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                      cwd=str(ses.REPO), env=env, shell=shell)
            if os.name == "nt":
                kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            else:
                kw["start_new_session"] = True
            job.proc = subprocess.Popen(line, **kw)
            for raw in iter(job.proc.stdout.readline, b""):
                text = raw.decode("utf-8", "replace").rstrip("\r\n")
                out.append(text)
                job.lines.append(text)
                self._log(text)
                self._watch(job, text)
            rc = job.proc.wait()
        except Exception as e:              # couldn't even start it
            out.append(f"Couldn't run this step: {e}")
            job.lines.append(out[-1])
            self._log(out[-1])
            rc = -1
        return out, rc

    def _service_cmd(self, job, cmd):
        """A step done through the camera service: the live view for aiming, or a timed calibration take."""
        self._log(f"\n----- {ses.now()} {job.title}: {cmd['label']} (through the live view)")
        out = []

        def say(text):
            out.append(text)
            job.lines.append(text)
            self._log(text)

        if self.cams.state != "on":
            say("Turning the cameras on…")
            self.cams.start()
            if not self.cams.wait_ready(should_stop=lambda: job.stop_requested):
                say(self.cams.error or "The cameras didn't start.")
                return out, 1
        if cmd["kind"] == "live":
            say("Live view on. Aim the cameras, then press Done.")
            while not job.stop_requested and self.cams.state == "on":
                time.sleep(0.2)
            say("Aiming done." if job.stop_requested else "The cameras stopped.")
            return out, 0 if job.stop_requested else 1
        folder = self.settings.recordings_dir / f"{datetime.now():%Y-%m-%d_%H%M%S}_{cmd['folder_label']}"
        self.tracker.force_board(True)          # the page shows the board found, still or moving
        try:
            return self._timed_recording(job, cmd, folder, out, say)
        finally:
            self.tracker.force_board(False)

    def _timed_recording(self, job, cmd, folder, out, say):
        try:
            self.cams.request("POST", "/start", dict(folder=str(folder), seconds=cmd["seconds"]))
        except ValueError as e:
            say(f"Couldn't start recording: {e}")
            return out, 1
        say(f"Recording to {folder}")
        self._watch(job, f"Recording to {folder}")
        result = None
        try:
            while True:
                time.sleep(0.2)
                if job.stop_requested:
                    try:
                        result = self.cams.request("POST", "/stop", dict(reason="stopped early"), timeout=30)
                    except ValueError:
                        pass             # it had just finished by itself
                    break
                if self.cams.state != "on":
                    break
                s = self.cams.status(fresh=True)
                if s is not None and (s.get("take") or {}).get("folder") != str(folder):
                    break                    # it stopped by itself after the set time
            if result is None and self.cams.state == "on":
                result = (self.cams.status(fresh=True) or {}).get("last")
        except ValueError as e:
            say(str(e))
        if not result or result.get("folder") != str(folder):
            if (folder / "session.json").exists():
                say(f"Saved {folder}")
                return out, 0
            say("The recording didn't finish: the cameras stopped.")
            return out, 1
        say(f"\nSaved {folder}")
        for c in result["cameras"]:
            rate = c["frames"] / result["duration_s"] if result["duration_s"] else 0
            say(f"  {c['label']}: {c['frames']} frames in {result['duration_s']:.1f} s ({rate:.1f} fps)")
        return out, 0

    def _watch(self, job, text):
        """Pick the live facts out of a line of output."""
        if text.startswith("Recording to "):
            with self.lock:
                job.recording_started = time.time()
                job.recording_folder = text[len("Recording to "):].strip()
            return
        m = ses.PROGRESS.search(text)
        if m:
            cam, done, total, rate, left = m.groups()
            job.progress[cam] = dict(done=int(done), total=int(total), rate=float(rate), min_left=int(left))
            return
        m = ses.STAGE.match(text.strip())
        if m:
            job.stage = f"Step {m.group(1)} of {m.group(2)}: {m.group(3)}"
            if not m.group(3).startswith("2D"):
                job.progress = {}

    def stop(self):
        with self.lock:
            job = self.job
            if job is None or not job.running:
                return
            job.stop_requested = True
            if job.cmds[job.index]["env"] == "service":
                return                                      # its loop sees the request and ends the take cleanly
            self._kill(job)

    def _kill(self, job):
        kill_tree(job.proc)

    # ---------------------------------------------------------------- tests, arm, floor
    def set_test(self, test, include):
        with self.lock:
            self._idle()
            ses.set_test(self.settings, self.state, test, bool(include))
            self._log(f"[{'added' if include else 'removed'} test] {test}")

    def set_arm(self, test, arm):
        with self.lock:
            if self.take is not None:
                raise ValueError("Stop the take that's recording first.")
            if arm not in ("left", "right"):
                raise ValueError("Arm must be left or right.")
            self.state["arm"][test] = arm
            ses.save(self.settings, self.state)

    def set_floor(self, seconds):
        with self.lock:
            s = float(seconds)
            if not 0 < s <= 600:
                raise ValueError("Give the second the board lay flat, e.g. 87.")
            self.state["floor_seconds"] = s
            ses.save(self.settings, self.state)

    # ---------------------------------------------------------------- live view, exposure, board
    def live_options(self, body):
        self.tracker.want(**{k: body[k] for k in ("skeleton", "board", "model", "rate", "board_reset") if k in body})
        if self.state is not None:
            self._log(f"[live] {ses.now()} options {self.tracker.view()['opts']}")

    def exposure(self, action, kind=None, value=None):
        with self.lock:
            if self.take is not None:
                raise ValueError("Stop the take that's recording first.")
        res = self.cams.request("POST", "/exposure", dict(action=action, kind=kind, value=value), timeout=25)
        self.cams.status(fresh=True)
        self._log(f"[exposure] {ses.now()} {action} {kind or 'all'} {value or ''}: "
                  + ", ".join(f"{c['label']} {c['color']}" for c in res["cameras"]))
        return res

    def board_size(self, square_mm, marker_mm=None):
        with self.lock:
            self._need_session()
            ses.set_board_size(self.settings, self.state, square_mm, marker_mm)
            self._log(f"[board] {ses.now()} square {square_mm} mm")

    # ---------------------------------------------------------------- boxes around the participant, in the page
    def regions_take(self):
        """The take the boxes are drawn on (the session's longest), its cameras and any boxes saved."""
        self._need_session()
        take = ses.longest_take(self.state)
        if take is None:
            raise ValueError("Record a take first.")
        folder = Path(take["folder"])
        meta = json.loads((folder / "session.json").read_text())
        src = Path(self.state["regions_from"]) / "regions.json" if self.state.get("regions_from") else None
        saved = {}
        for path in (src, folder / "regions.json"):
            if path and path.exists():
                data = json.loads(path.read_text())
                saved = data.get("regions", data)
                break
        cams = [dict(label=c["label"], width=(c.get("profile") or {}).get("width"),
                     height=(c.get("profile") or {}).get("height")) for c in meta["cameras"]]
        return take, folder, meta, cams, saved

    def regions_info(self):
        """What the page's box editor needs: the takes it can look through, the cameras, the saved
        boxes and MediaPipe's suggestion (if one was made)."""
        with self.lock:
            take, folder, meta, cams, saved = self.regions_take()
            takes = []
            for k in ses.recorded_takes(self.state):
                p = protocols.PROTOCOLS[k["test"]]
                takes.append(dict(test=k["test"], id=k["id"], duration_s=k["duration_s"],
                                  label=f"{p['name']} · {k['arm']} · {ses.task_name(k['test'], k['task'])} · take {k['n']}"))
        suggested = None
        path = folder / "regions_suggested.json"
        if path.exists():
            try:
                suggested = json.loads(path.read_text())
            except ValueError:
                suggested = None
        return dict(take=dict(test=take["test"], id=take["id"], folder=folder.name, duration_s=take["duration_s"]),
                    cams=cams, regions=saved, takes=takes, suggested=suggested)

    def auto_regions(self):
        """Suggest the boxes from MediaPipe, looking through every take (processing/auto_regions.py)."""
        with self.lock:
            self._need_session()
            self._idle()
            step = next(s for s in ses.steps(self.state) if s["id"] == "regions")
            if step["blocked"]:
                raise ValueError(step["blocked"])
            cmd = ses.auto_regions_command(self.state)
            self.job = Job("regions", "Finding the participant for the boxes", [cmd], None, record=False,
                           name="auto_regions")
            threading.Thread(target=self._run, args=(self.job, True), daemon=True).start()

    def region_frame(self, label, test=None, take_id=None, at=0.5):
        """A JPEG from a take (default: the longest), `at` of the way through it (0 to 1), straight
        out of the .mjpeg (no re-encoding), for drawing the boxes on the page."""
        with self.lock:
            self._need_session()
            if test or take_id:
                take = ses.find_take(self.state, test, take_id)
                if not take.get("folder"):
                    raise ValueError("That take has no recording.")
            else:
                take = ses.longest_take(self.state)
                if take is None:
                    raise ValueError("Record a take first.")
        folder = Path(take["folder"])
        index = self._frame_index(folder, label)
        if not index:
            raise ValueError("That camera saved no frames in this take.")
        at = min(max(at, 0.0), 1.0) if at == at else 0.5           # at == at: not NaN
        offset, length = index[int(round(at * (len(index) - 1)))]
        with open(folder / index.video, "rb") as f:
            f.seek(offset)
            return f.read(length)

    def _frame_index(self, folder, label):
        """[(byte offset, length)] of one camera's frames in one take; kept for the last few takes,
        so sliding through a take reads its frame log once."""
        key = (str(folder), label)
        hit = self._frames_cache.get(key)
        if hit is not None:
            self._frames_cache.move_to_end(key)
            return hit
        meta = json.loads((folder / "session.json").read_text())
        cam = next((c for c in meta["cameras"] if c["label"] == label), None)
        if cam is None:
            raise ValueError("No such camera in that take.")
        import csv as _csv
        with open(folder / cam["frames_csv"], newline="") as f:
            index = FrameIndex((int(r["byte_offset"]), int(r["byte_length"])) for r in _csv.DictReader(f))
        index.video = cam["video_file"]
        self._frames_cache[key] = index
        while len(self._frames_cache) > 24:
            self._frames_cache.popitem(last=False)
        return index

    def save_regions(self, regions):
        with self.lock:
            take, folder, meta, cams, saved = self.regions_take()
            labels = [c["label"] for c in cams]
            clean, lines = {}, []
            for label in labels:
                box = (regions or {}).get(label)
                cam = next(c for c in cams if c["label"] == label)
                if box:
                    x0, y0, x1, y1 = (int(round(float(v))) for v in box)
                    w, h = cam["width"] or 10 ** 5, cam["height"] or 10 ** 5
                    x0, x1 = sorted((min(max(x0, 0), w), min(max(x1, 0), w)))
                    y0, y1 = sorted((min(max(y0, 0), h), min(max(y1, 0), h)))
                    if x1 - x0 < 40 or y1 - y0 < 40:
                        raise ValueError(f"The box for {label} is too small: drag around the participant's whole reach.")
                    clean[label] = [x0, y0, x1, y1]
                    lines.append(f"  {label}: box {x0},{y0} to {x1},{y1}")
                else:
                    lines.append(f"  {label}: whole picture")
            (folder / "regions.json").write_text(json.dumps(
                {"regions": clean, "note": "boxes (x0, y0, x1, y1 in pixels) MediaPipe looks inside; "
                                           "drawn in the mocap app"}, indent=2))
            text = "Saved the boxes:\n" + "\n".join(lines)
            res = ses.parse("regions", text, 0, dict(args=[str(folder)]), self.state)
            ses.apply(self.settings, self.state, "regions", [res])
            self._log(f"[regions] {ses.now()} drawn in the page on {folder.name}\n{text}")
            return res

    # ---------------------------------------------------------------- a take's processed files, for the page
    def take_file(self, test, take_id, rel):
        with self.lock:
            self._need_session()
            take = ses.find_take(self.state, test, take_id)
        if not take.get("folder"):
            raise ValueError("That take has no recording.")
        base = (Path(take["folder"]) / "processed").resolve()
        path = (base / rel).resolve()
        if base not in path.parents or path.suffix.lower() not in TAKE_TYPES or not path.is_file():
            raise ValueError("not found")
        return path

    def viewers(self):
        """[(test, take id)] of the takes with a viewer to show."""
        if self.state is None:
            return []
        out = []
        for test in self.state["tests"]:
            for k in ses.takes(self.state, test):
                if k.get("folder") and (Path(k["folder"]) / "processed" / "viewer.html").exists():
                    out.append(f"{test}|{k['id']}")
        return out

    # ---------------------------------------------------------------- opening files
    def open(self, what, test=None, take_id=None):
        with self.lock:
            st = self.state
            a = st["assessments"].get(test) if (st and test) else None
            take = ses.find_take(st, test, take_id) if (st and test and take_id) else None
            tf = Path(take["folder"]) if take and take["folder"] else None
            paths = {"viewer": tf and tf / "processed" / "viewer.html",
                     "summary": tf and tf / "processed" / "summary.txt",
                     "take": tf,
                     "tracking": (lambda k: k and Path(k["folder"]) / "processed" / "tracking_check.txt")(
                         ses.longest_take(st, test) if (st and test) else None),
                     "folder": a and Path(a["folder"]),
                     "export": a and Path(a["folder"]) / "export",
                     "index": a and Path(a["folder"]) / "export" / "takes_index.csv",
                     "scores": a and Path(a["folder"]) / "scores.csv",
                     "recordings": self.settings.recordings_dir,
                     "log": st and ses.log_path(self.settings, st)}
            path = paths.get(what)
        if not path or not Path(path).exists():
            raise ValueError("That file isn't there yet.")
        self.opened.append(str(path))
        if self.open_files:
            if os.name == "nt":
                os.startfile(str(path))                    # noqa: S606 (opens with the default program)
            else:
                webbrowser.open(Path(path).resolve().as_uri())

    # ---------------------------------------------------------------- the page's view
    def snapshot(self):
        with self.lock:
            st = self.state
            take = None
            if self.take:
                take = dict(self.take, elapsed=round(time.time() - self.take["started"], 1))
            return dict(app=dict(simulate=self.settings.simulate, work_dir=str(self.settings.work_dir),
                                 flat_at=self.settings.flat_at,
                                 calibration_seconds=self.settings.calibration_seconds),
                        session=st, steps=ses.steps(st) if st else [],
                        name=ses.name_for(self.settings, st["study_id"]) if st else "",
                        scores=ses.scores_view(st) if st else {},
                        recent=[] if st else ses.recent_sessions(self.settings),
                        job=self.job.view() if self.job else None,
                        take=take, cameras=self.cams.view(), live=self.tracker.view(), viewers=self.viewers(),
                        board_needs_size=bool(st and ses.board_needs_size(st)))

    def shutdown(self):
        if self.take is not None:
            try:
                self.take_stop()
            except ValueError:
                pass
        if self.job is not None and self.job.running:
            self.stop()
            time.sleep(1)
            self._kill(self.job)
        self.tracker.stop()
        self.cams.stop()

    def _log(self, text):
        if self.state is None:
            return
        path = ses.log_path(self.settings, self.state)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def make_handler(app, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"        # the browser keeps its connections open (many live pictures a second)

        def log_message(self, *a):          # keep the console quiet
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self):
            return self.headers.get("Host", "") in allowed_hosts

        def _token_ok(self, token):
            return secrets.compare_digest(token or "", app.token)

        def _send_file(self, path):
            """A file, with byte ranges (the viewer seeks in its videos)."""
            size = path.stat().st_size
            ctype = TAKE_TYPES[path.suffix.lower()]
            start, end, code = 0, size - 1, 200
            m = RANGE.match(self.headers.get("Range", "").strip())
            if m and size:
                a, b = m.groups()
                if a:
                    start, end = int(a), min(int(b), size - 1) if b else size - 1
                elif b:
                    start, end = max(size - int(b), 0), size - 1
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "no-store")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (ConnectionError, OSError):
                        return                      # the viewer moved on (seeking): fine
                    left -= len(chunk)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            url = urlparse(self.path)
            path = url.path
            if path == "/api/ping":
                return self._send(200, {"app": "mocap"})
            if path == "/":
                html = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{TOKEN}}", app.token)
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._send(200, app.snapshot())
            if path == "/api/protocols":
                return self._send(200, protocols.for_page())
            q = parse_qs(url.query)
            if path == "/api/live":                       # the newest skeleton/board per camera
                if not self._token_ok(q.get("token", [""])[0]):
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, app.tracker.live())
            if path == "/api/regions":
                if not self._token_ok(q.get("token", [""])[0]):
                    return self._send(403, {"error": "forbidden"})
                try:
                    return self._send(200, app.regions_info())
                except (ValueError, OSError, KeyError) as e:
                    return self._send(400, {"error": str(e).strip("'")})
            if path.startswith("/api/regionframe/"):
                if not self._token_ok(q.get("token", [""])[0]):
                    return self._send(403, {"error": "forbidden"})
                label = path[len("/api/regionframe/"):].removesuffix(".jpg")
                if not LABEL.match(label):
                    return self._send(404, {"error": "no such camera"})
                try:
                    at = float(q.get("at", ["0.5"])[0])
                    return self._send(200, app.region_frame(label, q.get("test", [None])[0], q.get("take", [None])[0], at),
                                      "image/jpeg")
                except (ValueError, OSError, KeyError) as e:
                    return self._send(404, {"error": str(e).strip("'")})
            if path.startswith("/take/"):                 # /take/<token>/<test>/<take id>/<file in processed>
                parts = path.split("/", 5)
                if len(parts) < 6 or not self._token_ok(parts[2]):
                    return self._send(403, {"error": "forbidden"})
                from urllib.parse import unquote
                try:
                    f = app.take_file(unquote(parts[3]), unquote(parts[4]), unquote(parts[5]))
                except ValueError:
                    return self._send(404, {"error": "not found"})
                return self._send_file(f)
            if path.startswith("/api/preview/"):         # a live picture: needs the page's token
                if not self._token_ok(q.get("token", [""])[0]):
                    return self._send(403, {"error": "forbidden"})
                label = path[len("/api/preview/"):].removesuffix(".jpg")
                if not LABEL.match(label):
                    return self._send(404, {"error": "no such camera"})
                try:
                    w = min(max(int(q.get("w", ["640"])[0]), 160), 1920)
                    return self._send(200, app.cams.frame(label, w), "image/jpeg")
                except ValueError as e:
                    return self._send(503, {"error": str(e)})
            name = path.removeprefix("/static/")
            if name in STATIC_FILES:
                return self._send(200, (STATIC / name).read_bytes(), STATIC_FILES[name])
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok() or self.headers.get("X-Mocap-Token") != app.token:
                self.close_connection = True
                return self._send(403, {"error": "forbidden"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                action = urlparse(self.path).path.removeprefix("/api/")
                answer = {"ok": True}
                if action == "session_new":
                    app.new_session(body.get("study_id", ""), int(body.get("visit") or 1), body.get("tests", []),
                                    body.get("operator", ""), body.get("patient"), body.get("name", ""))
                elif action == "suggest":
                    answer = ses.suggest(app.settings, body.get("name", ""), body.get("study_id", ""))
                elif action == "session_resume":
                    app.resume(body["key"])
                elif action == "session_close":
                    app.close_session()
                elif action == "patient":
                    app.set_patient(body.get("patient"), body.get("name"))
                elif action == "run":
                    app.run(body["step"])
                elif action == "stop":
                    app.stop()
                elif action == "cameras_on":
                    app.cameras_on()
                elif action == "cameras_off":
                    app.cameras_off()
                elif action == "take_start":
                    app.take_start(body["test"], body["task"])
                elif action == "take_stop":
                    app.take_stop()
                elif action == "take_discard":
                    app.take_discard(body["test"], body["take"], bool(body.get("discard", True)))
                elif action == "score":
                    app.score(body["test"], body.get("take") or "", body["item"], body.get("value"))
                elif action == "comment":
                    answer = app.comment(body["test"], body.get("take") or "", body.get("task") or "", body.get("text"))
                elif action == "test":
                    app.set_test(body["test"], body.get("include", True))
                elif action == "arm":
                    app.set_arm(body["test"], body["arm"])
                elif action == "floor":
                    app.set_floor(body["seconds"])
                elif action == "open":
                    app.open(body["what"], body.get("test"), body.get("take"))
                elif action == "live":
                    app.live_options(body)
                elif action == "exposure":
                    answer = app.exposure(body.get("action", ""), body.get("kind"), body.get("value"))
                elif action == "board_size":
                    app.board_size(body.get("square_mm"), body.get("marker_mm"))
                elif action == "auto_regions":
                    app.auto_regions()
                elif action == "regions":
                    res = app.save_regions(body.get("regions") or {})
                    answer = dict(status=res["status"], summary=res["summary"])
                else:
                    return self._send(404, {"error": f"no action {action}"})
                self._send(200, answer)
            except (ValueError, KeyError) as e:
                self._send(400, {"error": str(e).strip("'")})

    return Handler


def already_running(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return json.loads(r.read()).get("app") == "mocap"
    except (OSError, ValueError):
        return False


def serve(settings, port=8765, open_browser=True, open_files=True):
    """Start the app; returns (server, app, url). Call server.serve_forever() to run it."""
    app = App(settings, open_files=open_files)
    for p in range(port, port + 10):
        if already_running(p):
            return None, None, f"http://127.0.0.1:{p}/"
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), make_handler(app, p))
            server.daemon_threads = True
            url = f"http://127.0.0.1:{p}/"
            if open_browser:
                threading.Timer(0.5, webbrowser.open, args=(url,)).start()
            return server, app, url
        except OSError:
            continue
    raise SystemExit(f"Ports {port}-{port + 9} are all taken. Close other programs or use --port.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--work-dir", default=str(ses.WORK_DIR), help="the mocap-work folder")
    ap.add_argument("--simulate", type=int, default=0, help="practise with N pretend cameras")
    ap.add_argument("--fake-dir", help=argparse.SUPPRESS)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    practice = Path(__file__).resolve().parent / "practice"
    settings = ses.Settings(a.work_dir, simulate=a.simulate,
                            fake_dir=a.fake_dir or (practice if a.simulate else None))
    server, app, url = serve(settings, a.port, open_browser=not a.no_browser)
    if server is None:
        print(f"The mocap app is already running: {url}")
        if not a.no_browser:
            webbrowser.open(url)
        return
    print(f"Mocap app running at {url}")
    print("Keep this window open while you work. Close it (or press Ctrl+C) to quit.")
    if settings.simulate:
        print(f"PRACTICE MODE: {settings.simulate} pretend cameras.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        app.shutdown()
        print("Closed.")


if __name__ == "__main__":
    main()
