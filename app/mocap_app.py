"""The mocap app: a page with a button for every step of a session, from checking the
cameras to the processed results, for anyone running a session (a PT, an RA, a student).

Start it by double-clicking "Start Mocap.bat" in the repo folder, or from a Miniforge Prompt:

    conda activate mocap-capture
    python app\\mocap_app.py

It opens http://127.0.0.1:8765 in the browser. Keep the black window open while you work;
closing it closes the app. Only this computer can reach the page.

Every command the app runs, and all its output, goes into the session's log
(Documents\\mocap-work\\sessions\\<session>.log), and the session's progress is saved after
every step, so anyone can reopen the app and carry on.

    --simulate 2    practice mode: pretend cameras, and quick practice versions of the camera
                    check, calibration, boxes and processing (app/practice); nothing is real data
    --port N        use another port if 8765 is taken
"""
import argparse
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protocols  # noqa: E402
import session as ses  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8",
                "guide.html": "text/html; charset=utf-8"}
RECORDING_PARSERS = ("record", "aim")


class Job:
    """One step running: its commands one after another, with their output."""

    def __init__(self, step_id, title, cmds, test=None):
        self.step_id, self.title, self.cmds, self.test = step_id, title, cmds, test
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
                    label=self.label, index=self.index, total=len(self.cmds),
                    elapsed=round((self.finished or now) - self.started, 1),
                    recording=self.recording_started is not None and self.running and
                    self.cmds[self.index]["parse"] in RECORDING_PARSERS,
                    recording_elapsed=None if self.recording_started is None
                    else round((self.finished or now) - self.recording_started, 1),
                    recording_folder=self.recording_folder, progress=self.progress, stage=self.stage,
                    stop_requested=self.stop_requested, lines=list(self.lines)[-60:],
                    results=[dict(status=r["status"], summary=r["summary"], details=r["details"])
                             for r in self.results],
                    kind=self.cmds[self.index]["parse"] if self.cmds else None)


class App:
    def __init__(self, settings, open_files=True):
        self.settings = settings
        self.lock = threading.RLock()
        self.state = None
        self.job = None
        self.token = secrets.token_urlsafe(18)
        self.stop_file = Path(tempfile.gettempdir()) / f"mocap_stop_{os.getpid()}"
        self.open_files = open_files
        self.opened = []                    # what was opened (for tests)

    # ---------------------------------------------------------------- sessions
    def new_session(self, study_id, visit, tests, operator=""):
        with self.lock:
            self._idle()
            self.state = ses.new_session(self.settings, study_id, visit, tests, operator)
            self._log(f"===== {ses.now()} session opened by {self.state.get('operator') or '?'}"
                      f" (code {self.state.get('code_version')})")

    def resume(self, key):
        with self.lock:
            self._idle()
            path = self.settings.sessions_dir / f"{Path(key).name}.json"
            if not path.exists():
                raise ValueError("That session isn't there any more.")
            self.state = ses.load(path)
            self._log(f"===== {ses.now()} session reopened")

    def close_session(self):
        with self.lock:
            self._idle()
            self.state, self.job = None, None

    def _idle(self):
        if self.job is not None and self.job.running:
            raise ValueError("Wait for the current step to finish, or stop it first.")

    # ---------------------------------------------------------------- steps
    def run(self, step_id):
        with self.lock:
            if self.state is None:
                raise ValueError("Open a session first.")
            self._idle()
            step = next((s for s in ses.steps(self.state) if s["id"] == step_id), None)
            if step is None:
                raise ValueError(f"No step {step_id}.")
            if step["blocked"]:
                raise ValueError(step["blocked"])
            cmds = ses.commands(self.settings, self.state, step_id, self.stop_file)
            if not cmds:
                raise ValueError("This step has nothing to run.")
            if step["test"]:                # a new recording of a test starts its item marks afresh
                old = self.state["marks"].get(step["test"])
                if old:
                    self.state.setdefault("previous_marks", []).append(dict(test=step["test"], marks=old,
                                                                            replaced=ses.now()))
                self.state["marks"][step["test"]] = []
                ses.save(self.settings, self.state)
            self.job = Job(step_id, step["title"], cmds, step["test"])
            threading.Thread(target=self._run, args=(self.job,), daemon=True).start()

    def _run(self, job):
        folder = None
        for i, cmd in enumerate(job.cmds):
            cmd = ses.adjust(cmd, job.results, folder)
            if cmd is None:
                continue
            if job.stop_requested and cmd["parse"] not in ("check_session",):
                break
            job.index, job.label = i, cmd["label"]
            if cmd["parse"] in RECORDING_PARSERS:
                self.stop_file.unlink(missing_ok=True)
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
            except Exception as e:          # couldn't even start it
                out.append(f"Couldn't run this step: {e}")
                job.lines.append(out[-1])
                self._log(out[-1])
                rc = -1
            with self.lock:
                res = ses.parse(cmd["parse"], "\n".join(out), rc, cmd, self.state)
                if job.stop_requested and cmd["parse"] not in RECORDING_PARSERS + ("check_session",):
                    res = ses.verdict("problem", f"Stopped. Run this step again to carry on.", [])
                job.results.append(res)
                self._log(f"[exit {rc}] {res['status']}: {res['summary']}")
                if res["updates"].get("folder"):
                    folder = res["updates"]["folder"]
        with self.lock:
            job.status = ses.apply(self.settings, self.state, job.step_id, job.results) if job.results else "problem"
            job.running, job.finished = False, time.time()
            self.stop_file.unlink(missing_ok=True)
            self._log(f"===== {ses.now()} {job.title}: {job.status}")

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
            if job.cmds[job.index]["parse"] in RECORDING_PARSERS:
                self.stop_file.write_text("stop")           # the recording ends cleanly and is saved
                idx = job.index
                threading.Timer(20, lambda: job.running and job.index == idx and self._kill(job)).start()
            else:
                self._kill(job)

    def _kill(self, job):
        proc = job.proc
        if proc is None or proc.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    # ---------------------------------------------------------------- item marks, arm, floor
    def _recording_test(self, test):
        job = self.job
        if (job is None or not job.running or job.test != test or job.recording_started is None
                or job.cmds[job.index]["parse"] != "record"):
            raise ValueError("Marks can only be added while that test is recording.")
        return job

    def mark(self, test, item_id):
        with self.lock:
            job = self._recording_test(test)
            t = time.time()
            mark = ses.add_mark(self.state, test, item_id, t - job.recording_started, t)
            ses.save(self.settings, self.state)
            ses.write_marks(self.state, test, job.recording_folder)
            self._log(f"[mark] {mark['seconds']:.1f} s {mark['arm']} {mark['item']} {mark['name']}")

    def undo_mark(self, test):
        with self.lock:
            job = self._recording_test(test)
            if self.state["marks"].get(test):
                m = self.state["marks"][test].pop()
                ses.save(self.settings, self.state)
                ses.write_marks(self.state, test, job.recording_folder)
                self._log(f"[mark removed] {m['item']}")

    def set_test(self, test, include):
        with self.lock:
            self._idle()
            ses.set_test(self.settings, self.state, test, bool(include))
            self._log(f"[{'added' if include else 'removed'} test] {test}")

    def set_arm(self, test, arm):
        with self.lock:
            if arm not in ("left", "right", "both", ""):
                raise ValueError("Arm must be left, right or both.")
            self.state["arm"][test] = arm
            ses.save(self.settings, self.state)

    def set_floor(self, seconds):
        with self.lock:
            s = float(seconds)
            if not 0 < s <= 600:
                raise ValueError("Give the second the board lay flat, e.g. 87.")
            self.state["floor_seconds"] = s
            ses.save(self.settings, self.state)

    # ---------------------------------------------------------------- opening files
    def open(self, what, test=None):
        with self.lock:
            st = self.state
            rec = st["recordings"].get(test) if (st and test) else None
            paths = {"viewer": rec and Path(rec) / "processed" / "viewer.html",
                     "summary": rec and Path(rec) / "processed" / "summary.txt",
                     "tracking": rec and Path(rec) / "processed" / "tracking_check.txt",
                     "marks": rec and Path(rec) / "item_marks.csv",
                     "folder": rec and Path(rec),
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
            return dict(app=dict(simulate=self.settings.simulate, work_dir=str(self.settings.work_dir),
                                 flat_at=self.settings.flat_at,
                                 calibration_seconds=self.settings.calibration_seconds),
                        session=st, steps=ses.steps(st) if st else [],
                        recent=[] if st else ses.recent_sessions(self.settings),
                        job=self.job.view() if self.job else None)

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

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            path = urlparse(self.path).path
            if path == "/api/ping":
                return self._send(200, {"app": "mocap"})
            if path == "/":
                html = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{TOKEN}}", app.token)
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._send(200, app.snapshot())
            if path == "/api/protocols":
                return self._send(200, protocols.for_page())
            name = path.removeprefix("/static/")
            if name in STATIC_FILES:
                return self._send(200, (STATIC / name).read_bytes(), STATIC_FILES[name])
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok() or self.headers.get("X-Mocap-Token") != app.token:
                return self._send(403, {"error": "forbidden"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                action = urlparse(self.path).path.removeprefix("/api/")
                if action == "session_new":
                    app.new_session(body.get("study_id", ""), int(body.get("visit") or 1), body.get("tests", []),
                                    body.get("operator", ""))
                elif action == "session_resume":
                    app.resume(body["key"])
                elif action == "session_close":
                    app.close_session()
                elif action == "run":
                    app.run(body["step"])
                elif action == "stop":
                    app.stop()
                elif action == "mark":
                    app.mark(body["test"], body["item"])
                elif action == "undo_mark":
                    app.undo_mark(body["test"])
                elif action == "test":
                    app.set_test(body["test"], body.get("include", True))
                elif action == "arm":
                    app.set_arm(body["test"], body["arm"])
                elif action == "floor":
                    app.set_floor(body["seconds"])
                elif action == "open":
                    app.open(body["what"], body.get("test"))
                else:
                    return self._send(404, {"error": f"no action {action}"})
                self._send(200, {"ok": True})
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
        if app.job is not None and app.job.running:
            app.stop()
            time.sleep(2)
            app._kill(app.job)
        print("Closed.")


if __name__ == "__main__":
    main()
