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
        page = browser.new_page(viewport={"width": 1536, "height": 864})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.fill("#f-name", "Jane Doe")
        page.press("#f-name", "Tab")
        page.wait_for_function("document.querySelector('#f-id').value === 'P001'")   # suggested
        page.fill("#f-id", "John Smith")
        page.click("#f-go")
        page.wait_for_selector("#toast.show")
        assert "study ID" in page.inner_text("#toast")
        page.fill("#f-id", "P001")
        page.fill("#f-age", "54")
        page.select_option("#f-sex", "female")
        page.fill("#f-cond", "Stroke")
        page.select_option("#f-side", "right")
        page.fill("#f-op", "OG")
        page.click("#f-go")
        page.wait_for_selector("#steps .step")
        chip = page.inner_text("#session-chip")
        assert "P001" in chip and "Jane Doe" in chip and "Stroke" in chip
        assert not page.query_selector("[data-select='record-arat']")   # the ARAT is optional: off by default
        page.click("button[data-add-test='arat']")
        page.wait_for_selector("[data-select='record-arat']")

        page.click("#steps button[data-run='cameras']")
        wait_done(page, "cameras")

        page.click("#steps button[data-run='aim']")                    # the live view, in the page
        page.wait_for_selector(".tile img[src^='blob:']", timeout=30000)
        page.click(".tile[data-tile='cam1']")
        page.wait_for_selector(".tile.big[data-tile='cam1']")
        page.screenshot(path=str(SHOTS / "aim.png"))
        page.click("button[data-stop]")
        wait_done(page, "aim")

        page.click("#steps button[data-run='calib-start']")
        page.wait_for_selector(".cue.flat", timeout=30000)        # the lay-it-flat cue
        assert page.is_visible("#rec-banner")
        page.screenshot(path=str(SHOTS / "calibration.png"))
        wait_done(page, "calib-start")
        assert page.input_value("#floor") == "3"

        page.click("#steps [data-select='record-fma-ue']")
        page.click("button.task-row[data-task='a2-flexor-synergy']")
        page.click("button[data-take-start='a2-flexor-synergy']")
        page.wait_for_selector("button.stop-btn")
        page.click("button[data-score='a2-elbow-flexion'][data-value='1']")      # scored while recording
        page.wait_for_selector("button.opt.on[data-score='a2-elbow-flexion'][data-value='1']")
        page.screenshot(path=str(SHOTS / "recording_take.png"))
        page.click("button[data-take-stop]")
        page.wait_for_selector("button.rec-btn:has-text('Record take 2')")
        page.click("button[data-score='a2-supination'][data-value='2']")
        page.click("button[data-take-start='a2-flexor-synergy']")
        page.wait_for_selector("button.stop-btn")
        page.wait_for_timeout(800)
        page.click("button[data-take-stop]")
        page.wait_for_selector("button.rec-btn:has-text('Record take 3')")
        page.click("button[data-score='a2-elbow-flexion'][data-value='2']")      # take 2 is better
        page.wait_for_selector(".total.main:has-text('Motor A-D 4/66')")
        page.click("button[data-discard='R_a2-flexor-synergy_t2']")             # a bad take after all
        page.wait_for_selector(".total.main:has-text('Motor A-D 3/66')")
        page.screenshot(path=str(SHOTS / "two_takes.png"))
        page.click("button.task-row[data-task='a1-reflexes']")                # scored without a recording
        page.click("button[data-score='a1-flexors'][data-value='2']")
        page.wait_for_selector(".total.main:has-text('Motor A-D 5/66')")
        page.click("button[data-goto-task]:has-text('Next')")
        page.wait_for_selector(".task-name:has-text('Flexor synergy')")

        page.click("#steps [data-select='record-arat']")
        page.click("button[data-take-start='grasp-1']")
        page.wait_for_selector("button.stop-btn")
        page.wait_for_timeout(500)
        page.click("button[data-take-stop]")
        page.wait_for_selector("button.rec-btn:has-text('Record take 2')")
        page.click("button[data-score='grasp-1'][data-value='3']")
        page.wait_for_selector(".total.main:has-text('Total 3/57')")

        page.click("#steps button[data-run='calib-end']")
        wait_done(page, "calib-end")
        page.click("#steps button[data-run='calibrate']")
        wait_done(page, "calibrate")
        assert page.inner_text("#live-head").find("Off") >= 0              # off for the heavy steps
        page.click("#steps button[data-run='regions']")
        wait_done(page, "regions")
        page.click("#steps button[data-run='process']")
        page.wait_for_selector(".progress-row", timeout=30000)
        page.screenshot(path=str(SHOTS / "processing.png"))
        wait_done(page, "process", timeout=90000)
        page.click("button[data-open='viewer'][data-test='fma-ue'][data-take='R_a2-flexor-synergy_t1']")
        page.click("button[data-open='index'][data-test='fma-ue']")
        page.screenshot(path=str(SHOTS / "results.png"), full_page=True)

        page.reload()                                              # the session survives a reload
        page.wait_for_selector("#steps .step.ok[data-select='process']")
        browser.close()
    assert not errors

    st = app.state
    fma = ses.takes(st, "fma-ue")
    assert [(k["id"], k["status"]) for k in fma] == [("R_a2-flexor-synergy_t1", "kept"),
                                                    ("R_a2-flexor-synergy_t2", "discarded"),
                                                    ("R_a1-reflexes_scores", "kept")]
    assert fma[0]["scores"] == {"a2-elbow-flexion": 1, "a2-supination": 2}
    folder = Path(st["assessments"]["fma-ue"]["folder"])
    index = list(csv.DictReader(open(folder / "export" / "takes_index.csv", encoding="utf-8")))
    assert [r["take_id"] for r in index] == ["R_a2-flexor-synergy_t1"]
    assert (folder / "export" / "fma-ue_right_a2-flexor-synergy_take1_angles.csv").exists()
    arat = Path(st["assessments"]["arat"]["folder"])
    assert (arat / "export" / "arat_right_grasp-1_take1_angles.csv").exists()
    assert (Path(fma[1]["folder"]) / "regions.json").exists() is False             # discarded: not processed
    assert (Path(fma[0]["folder"]) / "regions.json").exists()
    assert st["calibration_used"] == st["recordings"]["calib-start"]
    assert app.opened[-2].endswith("viewer.html") and app.opened[-1].endswith("takes_index.csv")
    assert "2 takes processed now" in st["steps"]["process"]["summary"]
    log = ses.log_path(settings, st).read_text()
    assert "camera_service.py" in log and "[take]" in log and "[score]" in log and "process_recording.py" in log
    assert "Jane" not in log
