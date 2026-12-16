"""The parts behind the app's newer page: the board finder, the live tracker, the take files the
page's viewer loads (with byte ranges), the boxes drawn on the page, another board's size, and
the real viewer inside the page."""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "processing"))
sys.path.insert(0, str(ROOT / "acquisition"))
import board_detect  # noqa: E402
import color_settings  # noqa: E402
import mocap_app  # noqa: E402
import session as ses  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def board_picture(sx, sy, dic, legacy=False, skew=0.0, shift=0):
    a = cv2.aruco
    b = a.CharucoBoard((sx, sy), 1.0, 0.75, a.getPredefinedDictionary(getattr(a, dic)))
    b.setLegacyPattern(legacy)
    img = b.generateImage((sx * 50 + 20, sy * 50 + 20), marginSize=10)
    out = np.full((720, 1280), 60, np.uint8)
    bh, bw = img.shape
    s = min(700 / bw, 500 / bh)
    cx, cy, w2, h2 = 640 + shift, 360, bw * s / 2, bh * s / 2
    dst = np.float32([[cx - w2, cy - h2 * (1 - skew)], [cx + w2, cy - h2 * (1 + skew)],
                      [cx + w2, cy + h2 * (1 + skew)], [cx - w2, cy + h2 * (1 - skew)]])
    H = cv2.getPerspectiveTransform(np.float32([[0, 0], [bw, 0], [bw, bh], [0, bh]]), dst)
    cv2.warpPerspective(img, H, (1280, 720), dst=out, borderMode=cv2.BORDER_TRANSPARENT)
    return cv2.resize(out, (640, 360), interpolation=cv2.INTER_AREA)


@pytest.mark.parametrize("sx,sy,dic,legacy", [(7, 5, "DICT_4X4_50", False), (5, 3, "DICT_4X4_250", False),
                                               (10, 7, "DICT_4X4_50", False), (5, 7, "DICT_6X6_250", False),
                                               (8, 6, "DICT_5X5_100", True)])
def test_board_finder_recognises_the_board(sx, sy, dic, legacy):
    f = board_detect.BoardFinder()
    for i in range(3):
        r = f.find(board_picture(sx, sy, dic, legacy, skew=0.05 * i, shift=40 * i), key="cam1", now=float(i))
    b = f.board
    assert (b["squares_x"], b["squares_y"], b["legacy"]) == (sx, sy, legacy)
    assert b["ours"] == ((sx, sy, dic) == (7, 5, "DICT_4X4_50"))
    assert b["dictionary"].startswith(dic.rsplit("_", 1)[0]) and r["found"] and len(r["ids"]) >= 8
    assert (b["square_length_mm"] == 80.0) if b["ours"] else b["square_length_mm"] is None


def test_board_still_or_moving():
    f = board_detect.BoardFinder()
    still = [f.find(board_picture(7, 5, "DICT_4X4_50"), "c", now=t)["still"] for t in (0.0, 0.2, 0.4)]
    moved = f.find(board_picture(7, 5, "DICT_4X4_50", shift=60), "c", now=0.6)
    assert still == [False, True, True] and not moved["still"] and moved["speed"] > 0.1
    assert not f.find(np.full((360, 640), 90, np.uint8), "c")["found"]          # nothing there


def test_locked_exposure_is_the_median():
    reads = [dict(exposure=80, gain=10, white_balance=4500), dict(exposure=120, gain=12, white_balance=4700),
             dict(exposure=100, gain=None, white_balance=4600)]
    assert color_settings.locked("orbbec", reads) == {"auto": False, "exposure": 100, "gain": 12, "white_balance": 4600}
    k = color_settings.locked("kinect", [dict(exposure_us=8330, white_balance=4512)])
    assert k == {"auto": False, "exposure_us": 8330, "gain": None, "white_balance": 4510}


def test_live_tracker_with_pretend_cameras(tmp_path):
    env = dict(os.environ, MOCAP_SERVICE_TOKEN="tok", PYTHONUNBUFFERED="1")
    svc = subprocess.Popen([sys.executable, "-u", str(ROOT / "acquisition" / "camera_service.py"), "--simulate", "2",
                            "--out", str(tmp_path), "--exit-with-app"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env)
    port = None
    end = time.time() + 30
    while port is None and time.time() < end:
        m = re.search(r"ready on 127\.0\.0\.1:(\d+)", svc.stdout.readline().decode())
        port = int(m.group(1)) if m else None
    assert port
    tr = subprocess.Popen([sys.executable, "-u", str(ROOT / "processing" / "live_tracker.py"), "--port", str(port),
                           "--model", "practice", "--rate", "6"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, env=env)
    tr.stdin.write(b'{"skeleton": true, "board": true}\n')
    tr.stdin.flush()
    lines, end = [], time.time() + 6
    while time.time() < end:
        line = tr.stdout.readline().decode().strip()
        if not line:
            break
        lines.append(line)
        if sum(x.startswith("STATS") for x in lines) >= 1 and sum(x.startswith("LIVE") for x in lines) > 15:
            break
    tr.stdin.close()                                  # the app closing: it stops
    assert tr.wait(timeout=10) == 0
    svc.stdin.close()
    svc.wait(timeout=20)
    live = [json.loads(x[5:]) for x in lines if x.startswith("LIVE ")]
    assert {d["cam"] for d in live} == {"cam1", "cam2"}
    d = live[-1]
    assert len(d["kp"]) == 75 and 0 < d["kp"][0][0] < 1 and d["kp"][33] != 0           # body and right hand
    assert d["board"]["found"] and 16 <= len(d["board"]["ids"]) <= 24 and all(0 <= x <= 1 for x, y in d["board"]["corners"])
    board = json.loads(next(x for x in lines if x.startswith("BOARD "))[6:])
    assert board["ours"] and board["squares_x"] == 7
    stats = json.loads(next(x for x in lines if x.startswith("STATS "))[6:])
    assert stats["model"] == "practice" and stats["error"] is None and all(r > 2 for r in stats["rate"].values())


# ------------------------------------------------------------------ the app: files, boxes, board

@pytest.fixture
def app_with_take(tmp_path):
    """An app with a session holding one recorded take (a synthetic recording)."""
    sys.path.insert(0, str(ROOT / "tests"))
    from synth import write_recording
    settings = ses.Settings(tmp_path / "mocap-work", direct=True, preview=False)
    server, app, url = mocap_app.serve(settings, free_port(), open_browser=False, open_files=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.new_session("P009", 1, ["fma-ue"], "OG", {"affected_side": "right"})
    st = app.state
    take = ses.new_take(settings, st, "fma-ue", "a2-flexor-synergy")
    frames = []
    for c in range(2):
        cam = []
        for i in range(9):
            img = np.full((360, 640, 3), 30 * c, np.uint8)
            cv2.putText(img, f"{c}-{i}", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 2)
            cam.append(img)
        frames.append(cam)
    times = [[1_000_000 + 33_333 * i for i in range(9)] for _ in range(2)]
    write_recording(take["folder"], ["cam1", "cam2"], frames, times, [(640, 360)] * 2)
    ses.begin_take(settings, st, take)
    ses.finish_take(settings, st, "fma-ue", take["id"], dict(duration_s=0.3, status="ok", cameras=[]))
    yield app, url, settings, take
    server.shutdown()


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, dict(r.headers), r.read()


def post(url, app, action, body):
    req = urllib.request.Request(f"{url}api/{action}", data=json.dumps(body).encode(), method="POST",
                                 headers={"X-Mocap-Token": app.token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def test_take_files_with_byte_ranges(app_with_take):
    app, url, settings, take = app_with_take
    out = Path(take["folder"]) / "processed"
    (out / "videos").mkdir(parents=True)
    (out / "viewer.html").write_text("<html>viewer</html>")
    data = bytes(range(256)) * 8
    (out / "videos" / "cam1.mp4").write_bytes(data)
    (out / "secret.npy").write_bytes(b"x")
    base = f"{url}take/{app.token}/fma-ue/{take['id']}"
    code, h, body = get(f"{base}/viewer.html")
    assert code == 200 and body == b"<html>viewer</html>" and h["Content-Type"].startswith("text/html")
    code, h, body = get(f"{base}/videos/cam1.mp4", {"Range": "bytes=10-19"})
    assert code == 206 and body == data[10:20] and h["Content-Range"] == f"bytes 10-19/{len(data)}"
    code, h, body = get(f"{base}/videos/cam1.mp4", {"Range": "bytes=-5"})
    assert code == 206 and body == data[-5:]
    code, h, body = get(f"{base}/videos/cam1.mp4")
    assert code == 200 and body == data and h["Accept-Ranges"] == "bytes"
    assert f"fma-ue|{take['id']}" in app.snapshot()["viewers"]
    for bad in (f"{url}take/wrong/fma-ue/{take['id']}/viewer.html",       # the token is in the path
                f"{base}/../session.json", f"{base}/%2e%2e/session.json",    # nothing outside processed/
                f"{base}/secret.npy", f"{url}take/{app.token}/fma-ue/nope/viewer.html"):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(bad)
        assert e.value.code in (403, 404)
    with pytest.raises(urllib.error.HTTPError) as e:
        get(f"{base}/videos/cam1.mp4", {"Range": f"bytes={len(data) + 5}-"})
    assert e.value.code == 416


def test_boxes_drawn_on_the_page(app_with_take):
    app, url, settings, take = app_with_take
    code, h, info = get(f"{url}api/regions?token={app.token}")
    info = json.loads(info)
    assert info["take"]["id"] == take["id"] and [c["label"] for c in info["cams"]] == ["cam1", "cam2"]
    assert info["cams"][0]["width"] == 640 and info["regions"] == {}
    code, h, jpg = get(f"{url}api/regionframe/cam2.jpg?token={app.token}")
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    assert code == 200 and img.shape == (360, 640, 3) and 20 < img[200, 300].mean() < 40     # camera 2's grey
    with pytest.raises(urllib.error.HTTPError):
        get(f"{url}api/regionframe/cam2.jpg?token=wrong")
    with pytest.raises(urllib.error.HTTPError):
        post(url, app, "regions", {"regions": {"cam1": [10, 10, 30, 30]}})           # too small to be right
    res = post(url, app, "regions", {"regions": {"cam1": [600.4, 20, 90, 900], "cam2": None}})
    assert res["status"] == "check" and "cam2" in res["summary"]
    saved = json.loads((Path(take["folder"]) / "regions.json").read_text())["regions"]
    assert saved == {"cam1": [90, 20, 600, 360]}                                     # sorted, kept in the picture
    st = app.state
    assert st["steps"]["regions"]["status"] == "check" and st["regions_from"] == take["folder"]
    assert not next(s for s in ses.steps(st) if s["id"] == "process")["blocked"].startswith("Draw")
    assert json.loads(get(f"{url}api/regions?token={app.token}")[2])["regions"] == saved


def test_box_editor_slides_through_any_take(app_with_take):
    app, url, settings, take = app_with_take
    info = json.loads(get(f"{url}api/regions?token={app.token}")[2])
    assert info["takes"] == [dict(test="fma-ue", id=take["id"], duration_s=0.3,
                                  label="FMA-UE · right · Flexor synergy · take 1")]
    assert info["suggested"] is None

    def frame(at, cam="cam1", **extra):
        q = "&".join(f"{k}={v}" for k, v in dict(test="fma-ue", take=take["id"], at=at, **extra).items())
        return cv2.imdecode(np.frombuffer(get(f"{url}api/regionframe/{cam}.jpg?token={app.token}&{q}")[2], np.uint8),
                            cv2.IMREAD_COLOR)

    first, middle, last = frame(0), frame(0.5), frame(1)
    assert np.abs(first.astype(int) - last.astype(int)).max() > 100          # the text "0-0" vs "0-8"
    assert np.array_equal(middle, frame(0.47)) and np.array_equal(frame(7), last) and np.array_equal(frame(-1), first)
    assert np.array_equal(frame("nan"), middle)
    for bad in (f"{url}api/regionframe/cam1.jpg?token={app.token}&test=fma-ue&take=nope",
                f"{url}api/regionframe/cam9.jpg?token={app.token}",
                f"{url}api/regionframe/cam1.jpg?token={app.token}&at=x"):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(bad)
        assert e.value.code in (400, 404)


def test_mediapipe_suggests_the_boxes(app_with_take):
    """The suggestion runs as a job (here the practice stand-in) and is only shown: saving is still the user's."""
    app, url, settings, take = app_with_take
    settings.fake_dir = ROOT / "app" / "practice"
    assert post(url, app, "auto_regions", {}) == {"ok": True}
    end = time.time() + 30
    while app.job.running and time.time() < end:
        time.sleep(0.1)
    job = app.snapshot()["job"]
    assert job["status"] == "ok" and job["name"] == "auto_regions" and job["step"] == "regions"
    assert "Boxes suggested for 2 cameras" in job["results"][0]["summary"]
    assert (Path(take["folder"]) / "regions_takes.txt").read_text().strip() == take["folder"]
    info = json.loads(get(f"{url}api/regions?token={app.token}")[2])
    assert set(info["suggested"]["regions"]) == {"cam1", "cam2"} and info["regions"] == {}
    assert app.state["steps"].get("regions", {}).get("status", "todo") == "todo"     # nothing saved by it
    assert not (Path(take["folder"]) / "regions.json").exists()
    with pytest.raises(urllib.error.HTTPError):                                    # no kept take: nothing to look at
        app.state["assessments"]["fma-ue"]["takes"][0]["status"] = "discarded"
        post(url, app, "auto_regions", {})


def test_another_board_needs_its_size(app_with_take):
    app, url, settings, take = app_with_take
    st = app.state
    st["recordings"]["calib-start"] = take["folder"]
    other = dict(name="charuco_5x4", squares_x=5, squares_y=4, dictionary="DICT_5X5_50", legacy=True, ours=False,
                 square_length_mm=None, marker_length_mm=None)
    ses.set_board(settings, st, other)
    assert "measure one square" in next(s for s in ses.steps(st) if s["id"] == "calibrate")["blocked"]
    with pytest.raises(urllib.error.HTTPError):
        post(url, app, "board_size", {"square_mm": 1})
    post(url, app, "board_size", {"square_mm": 40})
    assert not next(s for s in ses.steps(st) if s["id"] == "calibrate")["blocked"]
    cmd = ses.commands(settings, st, "calibrate", None)[0]
    path = Path(cmd["args"][cmd["args"].index("--board") + 1])
    import calibrate
    B = calibrate.load_board(path)
    assert (B["nx"], B["ny"], B["square"]) == (4, 3, 40.0) and B["board"].getLegacyPattern()
    assert B["board"].getMarkerLength() == pytest.approx(30.0)
    ses.set_board(settings, st, dict(other, squares_x=7, squares_y=5, dictionary="DICT_4X4_50", ours=True))
    assert st["board"] is None and "--board" not in ses.commands(settings, st, "calibrate", None)[0]["args"]


def test_live_options_need_the_token(app_with_take):
    app, url, settings, take = app_with_take
    with pytest.raises(urllib.error.HTTPError) as e:
        get(f"{url}api/live?token=nope")
    assert e.value.code == 403
    post(url, app, "live", {"skeleton": True, "model": "pose", "rate": 40})
    live = json.loads(get(f"{url}api/live?token={app.token}")[2])
    assert live["tracker"]["opts"] == dict(skeleton=True, board=False, model="pose", rate=15.0)
    assert live["tracker"]["state"] == "off" and live["cams"] == {}                  # waits for the cameras


def test_the_real_viewer_in_the_page(tmp_path, app_with_take):
    """A processed take's own viewer (with videos) inside the page: the videos load through the app."""
    sync_api = pytest.importorskip("playwright.sync_api")
    import shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("needs FFmpeg for the viewer's videos")
    sys.path.insert(0, str(ROOT / "tests"))
    from test_pipeline import make_case
    import process_recording
    app, url, settings, take = app_with_take
    rec, fmc, X, flex = make_case(tmp_path / "case", n_frames=90)
    out = process_recording.main([str(rec), "--calibration", str(tmp_path / "case" / "cal.toml"),
                                  "--from-freemocap", str(fmc), "--out", str(Path(take["folder"]) / "processed")])
    assert (out / "videos").is_dir()
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.click("[data-mode='process']")
        page.click(f".take-item[data-view-take='{take['id']}']")
        frame = page.wait_for_selector("#viewer-frame").content_frame()
        frame.wait_for_function("[...document.querySelectorAll('video')].length > 0 && "
                                "[...document.querySelectorAll('video')].every((v) => v.readyState >= 2)", timeout=20000)
        frame.evaluate("document.querySelector('video').currentTime = 2.0")         # seeking: byte ranges
        frame.wait_for_function("Math.abs(document.querySelector('video').currentTime - 2.0) < 0.1 && "
                                "!document.querySelector('video').seeking", timeout=10000)
        page.screenshot(path="/tmp/app_shots/viewer_in_page.png")
        browser.close()
    assert not errors
