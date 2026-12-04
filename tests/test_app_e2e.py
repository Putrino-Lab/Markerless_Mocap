"""Click through a whole session in a real (headless) browser: simulated cameras for the
recordings, the practice stand-ins (app/practice) for check_devices, calibration, boxes and processing."""
import csv
import socket
import sys
import threading
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import mocap_app  # noqa: E402
import session as ses  # noqa: E402

FAKES = Path(__file__).resolve().parents[1] / "app" / "practice"
SHOTS = Path("/tmp/app_shots")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def app_url(tmp_path):
    settings = ses.Settings(tmp_path / "mocap-work", simulate=2, fake_dir=FAKES, direct=True,
                            calibration_seconds=6, preview=False)
    server, app, url = mocap_app.serve(settings, free_port(), open_browser=False, open_files=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield url, app, settings
    server.shutdown()


def wait_done(page, step, status="ok", timeout=60000):
    page.wait_for_selector(f"#steps .step.{status}[data-select='{step}']", timeout=timeout)


def test_whole_session(app_url):
    url, app, settings = app_url
    SHOTS.mkdir(exist_ok=True)
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        page.goto(url)
        page.fill("#f-id", "John Smith")
        page.click("#f-go")
        page.wait_for_selector("#toast.show")
        assert "study ID" in page.inner_text("#toast")
        page.fill("#f-id", "P001")
        page.fill("#f-op", "OG")
        page.click("#f-go")
        page.wait_for_selector("#steps .step")
        assert "P001" in page.inner_text("#session-chip")
        assert not page.query_selector("[data-select='record-arat']")   # the ARAT is optional: off by default
        page.click("button[data-add-test='arat']")
        page.wait_for_selector("[data-select='record-arat']")
        page.click("button[data-remove-test='arat']")                   # take it out again
        page.wait_for_selector("button[data-add-test='arat']")
        page.click("button[data-add-test='arat']")
        page.wait_for_selector("[data-select='record-arat']")

        page.click("#steps button[data-run='cameras']")
        wait_done(page, "cameras")

        page.click("#steps button[data-run='calib-start']")
        page.wait_for_selector(".cue.flat", timeout=30000)        # the lay-it-flat cue
        page.screenshot(path=str(SHOTS / "calibration.png"))
        wait_done(page, "calib-start")
        assert page.input_value("#floor") == "3"

        page.click("#steps button[data-run='record-arat']")
        page.wait_for_selector("button.primary.big[data-mark]:not([disabled])", timeout=30000)
        page.click("button[data-arm='right']")
        page.keyboard.press("Space")                               # grasp-1
        page.wait_for_selector("button.item.current[data-mark='grasp-1']")
        page.keyboard.press("Space")                               # grasp-2
        page.click("button[data-mark='grip-1']")                   # items can be skipped
        page.click("button[data-mark='break']")
        page.click("button[data-undo='arat']")
        page.wait_for_selector("button.item.current[data-mark='grip-1']")
        page.screenshot(path=str(SHOTS / "arat_marking.png"))
        page.click("button[data-arm='left']")                     # the other arm: the list starts again
        page.wait_for_selector("button.primary.big[data-mark='grasp-1']")
        page.keyboard.press("Space")
        page.wait_for_selector("button.item.current[data-mark='grasp-1']")
        page.click("button.danger[data-stop]")
        wait_done(page, "record-arat")
        page.screenshot(path=str(SHOTS / "arat_done.png"))

        page.click("#steps button[data-run='record-fma-ue']")
        page.wait_for_selector("button.item[data-mark='a1-flexors']:not([disabled])", timeout=30000)
        page.click("button[data-mark='a2-flexor-synergy']")
        page.click("button.danger[data-stop]")
        wait_done(page, "record-fma-ue")

        page.click("#steps button[data-run='calib-end']")
        wait_done(page, "calib-end")
        page.click("#steps button[data-run='calibrate']")
        wait_done(page, "calibrate")
        page.click("#steps button[data-run='regions']")
        wait_done(page, "regions")
        page.click("#steps button[data-run='process']")
        page.wait_for_selector(".progress-row", timeout=30000)
        page.screenshot(path=str(SHOTS / "processing.png"))
        wait_done(page, "process")
        page.click("button[data-open='viewer'][data-test='arat']")
        page.screenshot(path=str(SHOTS / "results.png"), full_page=True)

        page.reload()                                              # the session survives a reload
        page.wait_for_selector("#steps .step.ok[data-select='process']")
        browser.close()

    st = app.state
    rec = st["recordings"]
    assert Path(rec["arat"]).name.endswith("_P001-v1_arat") and Path(rec["fma-ue"]).name.endswith("_P001-v1_fma-ue")
    marks = list(csv.DictReader(open(Path(rec["arat"]) / "item_marks.csv", encoding="utf-8")))
    assert [(m["item_id"], m["arm"]) for m in marks] == [("grasp-1", "right"), ("grasp-2", "right"),
                                                          ("grip-1", "right"), ("grasp-1", "left")]
    assert 0 < float(marks[0]["seconds_from_start"]) < float(marks[2]["seconds_from_start"])
    fma = list(csv.DictReader(open(Path(rec["fma-ue"]) / "item_marks.csv", encoding="utf-8")))
    assert [m["test"] for m in fma] == ["FMA-UE"]
    assert (Path(rec["fma-ue"]) / "regions.json").exists()          # boxes shared from the ARAT recording
    assert st["calibration_used"] == rec["calib-start"]
    assert app.opened and app.opened[-1].endswith("viewer.html")
    assert "right arm in 3D 90%" in st["steps"]["process"]["summary"]
    log = ses.log_path(settings, st).read_text()
    assert "record_session.py" in log and "[mark] " in log and "process_recording.py" in log
