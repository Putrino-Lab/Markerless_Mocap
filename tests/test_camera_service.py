"""The camera service with pretend cameras: takes one after another without restarting the
cameras, a timed take, live pictures, and the locks (token, folder)."""
import csv
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def service(tmp_path):
    env = dict(os.environ, MOCAP_SERVICE_TOKEN="t0ken", PYTHONUNBUFFERED="1")
    proc = subprocess.Popen([sys.executable, "-u", str(ROOT / "acquisition" / "camera_service.py"), "--simulate", "2",
                             "--out", str(tmp_path), "--exit-with-app"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env)
    port, lines = None, []
    end = time.time() + 30
    while time.time() < end:
        line = proc.stdout.readline().decode()
        lines.append(line)
        m = re.search(r"ready on 127\.0\.0\.1:(\d+)", line)
        if m:
            port = int(m.group(1))
            break
    assert port, "".join(lines)

    def call(method, path, body=None, token="t0ken"):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                     data=json.dumps(body or {}).encode() if method == "POST" else None,
                                     headers={"X-Service-Token": token})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
        return data if path.startswith("/frame") else json.loads(data)

    yield call, proc, tmp_path
    proc.stdin.close()                       # like the app closing
    out = proc.communicate(timeout=20)[0].decode()
    assert "Cameras stopped." in out


def test_takes_without_restarting(service):
    call, proc, out = service
    status = call("GET", "/status")
    assert [c["label"] for c in status["cameras"]] == ["cam1", "cam2"] and status["take"] is None
    jpg = call("GET", "/frame/cam1?w=320")
    assert jpg[:2] == b"\xff\xd8"
    folders = []
    for i in range(2):
        folder = out / "2026-12-08_P001-v1_fma-ue" / "takes" / f"2026-12-08_10000{i}_R_a3-lumbar_t{i + 1}"
        call("POST", "/start", {"folder": str(folder)})
        assert call("GET", "/status")["take"]["folder"] == str(folder)
        time.sleep(1.0)
        res = call("POST", "/stop")
        assert res["status"] == "ok" and all(25 <= c["frames"] <= 36 for c in res["cameras"])
        folders.append(folder)
    for folder in folders:
        meta = json.loads((folder / "session.json").read_text())
        for cam in meta["cameras"]:
            rows = list(csv.DictReader(open(folder / cam["frames_csv"])))
            assert len(rows) == cam["frames_written"] and rows[0]["frame"] == "0"    # each take counts from 0

    timed = out / "calib" / "2026-12-08_101000_P001-v1_calib-start"
    call("POST", "/start", {"folder": str(timed), "seconds": 1.0})
    time.sleep(1.8)
    s = call("GET", "/status")
    assert s["take"] is None and s["last"]["stop_reason"] == "finished" and (timed / "session.json").exists()


def test_refuses_what_it_should(service):
    call, proc, out = service
    with pytest.raises(urllib.error.HTTPError) as e:
        call("GET", "/status", token="wrong")
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        call("POST", "/start", {"folder": str(out.parent / "elsewhere")})          # outside the recordings folder
    assert e.value.code == 400
    folder = out / "t1"
    call("POST", "/start", {"folder": str(folder)})
    with pytest.raises(urllib.error.HTTPError):
        call("POST", "/start", {"folder": str(out / "t2")})                        # one take at a time
    with pytest.raises(urllib.error.HTTPError):
        call("POST", "/start", {"folder": str(folder)})
    time.sleep(0.5)
    proc.stdin.close()                       # the app closes mid-take: the take is saved
    proc.wait(timeout=20)
    meta = json.loads((folder / "session.json").read_text())
    assert meta["stop_reason"] == "the app closed" and meta["cameras"][0]["frames_written"] > 0
    proc.stdin = open(os.devnull, "wb")      # the fixture closes it again
