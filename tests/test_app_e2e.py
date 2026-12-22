"""Click through a whole session in a real (headless) browser: simulated cameras for the
recordings, the practice stand-ins (app/practice) for check_devices, calibration, boxes and processing."""
import csv
import json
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
    page.wait_for_selector(f".steps .step.{status}[data-select='{step}']", timeout=timeout)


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
        page.wait_for_selector("#flow .step")
        chip = page.inner_text("#session-chip")
        assert "P001" in chip and "Jane Doe" in chip and "Stroke" in chip
        assert not page.query_selector("[data-select='record-arat']")   # the ARAT is optional: off by default
        page.click("button[data-add-test='arat']")
        page.wait_for_selector("[data-select='record-arat']")

        page.click("#flow button[data-run='cameras']")
        wait_done(page, "cameras")

        page.click("#flow button[data-run='aim']")                     # the live pictures, in the page
        page.wait_for_selector(".tile img[src^='blob:']", timeout=30000)
        page.click("label.toggle:has(#ov-skeleton)")                   # the live skeleton
        page.wait_for_selector("#badges-cam1 .badge.ok:has-text('person')", timeout=20000)
        page.click(".tile[data-tile='cam1']")
        page.wait_for_selector("#grid.has-big .tile.big[data-tile='cam1']")
        page.screenshot(path=str(SHOTS / "aim.png"))
        page.click(".tile[data-tile='cam1']")
        page.click("#cams [data-cam-toggle='cam2']")                    # a camera's details and exposure
        page.wait_for_selector(".cam-row.open[data-cam='cam2'] .kv")
        page.click("button[data-exposure='lock']")
        page.wait_for_selector("button[data-exposure='auto']", timeout=15000)
        assert "fixed at 156" in page.inner_text(".cam-row[data-cam='cam2']")
        page.click("#rec-bar button[data-stop]")                       # done aiming
        wait_done(page, "aim")

        page.click("#flow [data-select='calib-start']")
        page.click("#ctx button[data-run='calib-start']")
        page.wait_for_selector("#ctx .board-card.found:has-text('Our board')", timeout=30000)   # found by itself
        page.wait_for_selector(".cue.flat", timeout=30000)        # the lay-it-flat cue
        assert "rec" in page.get_attribute("#rec-bar", "class")
        assert page.inner_text("#coach .pairs")                    # views shared by the cameras
        page.screenshot(path=str(SHOTS / "calibration.png"))
        wait_done(page, "calib-start")
        assert page.input_value("#floor") == "3"
        assert app.state.get("board") is None                     # our usual board: nothing to measure

        page.click("#flow [data-select='record-fma-ue']")
        page.click("#ctx .task-cell[data-task='a2-flexor-synergy']")
        page.click("#ctx button[data-take-start='a2-flexor-synergy']")
        page.wait_for_selector("#rec-bar button.stop-btn")
        page.wait_for_selector("#inview .badge", timeout=10000)                  # live badges changing under the panel
        page.hover("button[data-score='a2-elbow-flexion'][data-value='1']")      # scored while recording, with a slow
        page.mouse.down()                                                        # press: the panel redraws meanwhile
        page.wait_for_selector("button.opt.on[data-score='a2-elbow-flexion'][data-value='1']", timeout=1000)
        for _ in range(3):                         # what flickering live badges did: the panel rebuilt mid-press
            page.evaluate("() => { delete lastHTML.ctx; render(); }")
            page.wait_for_timeout(300)
        page.mouse.up()
        page.wait_for_timeout(800)
        assert page.locator("button.opt.on[data-score='a2-elbow-flexion'][data-value='1']").count() == 1   # once, not toggled
        page.wait_for_selector("#inview .badge.ok", timeout=10000)               # the arm is in view
        page.screenshot(path=str(SHOTS / "recording_take.png"))
        page.click("#rec-bar button[data-take-stop]")
        page.wait_for_selector("#ctx button.rec-btn:has-text('Record take 2')")
        page.fill("#score-comment", "Elbow flexion 1: only partway to the ear.\nShoulder hiked.")
        page.wait_for_selector("#comment-state:has-text('Saved')", timeout=5000)
        page.click("button[data-score='a2-supination'][data-value='2']")
        page.keyboard.press(" ")                                                 # Space: record take 2
        page.wait_for_selector("#rec-bar button.stop-btn")
        page.wait_for_timeout(800)
        page.keyboard.press(" ")                                                 # and stop it
        page.wait_for_selector("#ctx button.rec-btn:has-text('Record take 3')")
        page.click("button[data-score='a2-elbow-flexion'][data-value='2']")      # take 2 is better
        page.wait_for_selector(".total.main:has-text('Motor A-D 4/66')")
        page.click("button[data-discard='R_a2-flexor-synergy_t2']")             # a bad take after all
        page.wait_for_selector(".total.main:has-text('Motor A-D 3/66')")
        page.screenshot(path=str(SHOTS / "two_takes.png"))
        page.keyboard.press("ArrowLeft")                                         # the reflexes: no recording
        page.wait_for_selector(".task-name:has-text('Reflexes')")
        page.keyboard.press("2")                                                 # scores the keyed item
        page.wait_for_selector(".total.main:has-text('Motor A-D 5/66')")
        page.click("button[data-goto-task]:has-text('Next')")
        page.wait_for_selector(".task-name:has-text('Flexor synergy')")

        page.click("#flow [data-select='record-arat']")
        page.click("#ctx button[data-take-start='grasp-1']")
        page.wait_for_selector("#rec-bar button.stop-btn")
        page.wait_for_timeout(500)
        page.click("#rec-bar button[data-take-stop]")
        page.wait_for_selector("#ctx button.rec-btn:has-text('Record take 2')")
        page.click("button[data-score='grasp-1'][data-value='3']")
        page.wait_for_selector(".total.main:has-text('Total 3/57')")

        page.click("#flow button[data-run='calib-end']")
        page.click("#ctx details.out-toggle summary")                     # the program's output stays open
        page.wait_for_timeout(2500)                                       # while the panel redraws each second
        assert page.locator("#ctx details.out-toggle[open]").count() == 1
        page.click("#ctx details.out-toggle summary")                     # and closes when asked
        page.wait_for_timeout(1200)
        assert page.locator("#ctx details.out-toggle[open]").count() == 0
        wait_done(page, "calib-end")

        page.click("[data-mode='process']")
        page.click("#after button[data-run='calibrate']")
        wait_done(page, "calibrate")
        assert app.cams.state == "off" and app.tracker.state == "off"   # off for the heavy steps
        page.click("#after button[data-boxes]")                         # the boxes, drawn on the page
        page.wait_for_selector("#boxes [data-boxpic='cam2'] img", timeout=10000)
        page.wait_for_function("[...document.querySelectorAll('#boxes img')].every((i) => i.naturalWidth > 0)")
        page.click("button[data-auto-boxes]")                           # MediaPipe's boxes (its practice stand-in)
        page.wait_for_selector(".result.ok:has-text('Boxes suggested for 2 cameras')", timeout=20000)
        page.wait_for_selector("#boxinfo-cam2:has-text('not saved yet')")
        page.click("button[data-whole='cam2']")                         # cam2: the whole picture after all
        page.eval_on_selector("#box-at", "(r) => { r.value = r.max; r.dispatchEvent(new Event('input', {bubbles: true})); }")
        page.wait_for_function("[...document.querySelectorAll('#boxes img')].every((i) => "
                               "i.src.includes('at=1.0000') && i.complete && !i.dataset.busy)")    # the end of the take
        other = page.eval_on_selector("#box-take", "(s) => s.options[1].value").split("|")[1]
        page.select_option("#box-take", index=1)                         # another take
        page.wait_for_function(f"[...document.querySelectorAll('#boxes img')].every((i) => "
                               f"i.src.includes('take={other}') && i.complete && i.naturalWidth > 0)")
        box = page.locator("[data-boxpic='cam1']").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.15, box["y"] + box["height"] * 0.1)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.8, box["y"] + box["height"] * 0.95, steps=5)
        page.mouse.up()
        page.wait_for_selector("#boxinfo-cam1:has-text('box')")
        page.screenshot(path=str(SHOTS / "boxes.png"))
        page.click("button[data-save-boxes]")
        wait_done(page, "regions", "check")                         # no box for cam2: a warning, not a stop
        page.click("#after button[data-run='process']")
        page.wait_for_selector(".progress-row", timeout=30000)
        page.screenshot(path=str(SHOTS / "processing.png"))
        wait_done(page, "process", timeout=90000)
        page.click(".take-item[data-view-test='fma-ue'][data-view-take='R_a2-flexor-synergy_t1']")
        frame = page.wait_for_selector("#viewer-frame").content_frame()
        frame.wait_for_selector("h1:has-text('Practice mode')")              # the viewer, inside the page
        page.click("button[data-open='index'][data-test='fma-ue']")
        page.screenshot(path=str(SHOTS / "results.png"))

        page.reload()                                              # the session survives a reload
        page.wait_for_selector("#flow .step.ok[data-select='calib-end']")
        page.click("[data-mode='process']")
        page.wait_for_selector("#after .step.ok[data-select='process']")
        browser.close()
    assert not errors

    st = app.state
    fma = ses.takes(st, "fma-ue")
    assert [(k["id"], k["status"]) for k in fma] == [("R_a2-flexor-synergy_t1", "kept"),
                                                    ("R_a2-flexor-synergy_t2", "discarded"),
                                                    ("R_a1-reflexes_scores", "kept")]
    assert fma[0]["scores"] == {"a2-elbow-flexion": 1, "a2-supination": 2}
    assert fma[0]["comment"] == "Elbow flexion 1: only partway to the ear.\nShoulder hiked." and fma[1]["comment"] == ""
    assert fma[2]["scores"] == {"a1-flexors": 2}
    folder = Path(st["assessments"]["fma-ue"]["folder"])
    index = list(csv.DictReader(open(folder / "export" / "takes_index.csv", encoding="utf-8")))
    assert [r["take_id"] for r in index] == ["R_a2-flexor-synergy_t1"]
    assert index[0]["comment"].startswith("Elbow flexion 1: only partway")
    assert (folder / "export" / "fma-ue_right_a2-flexor-synergy_take1_angles.csv").exists()
    arat = Path(st["assessments"]["arat"]["folder"])
    assert (arat / "export" / "arat_right_grasp-1_take1_angles.csv").exists()
    assert (Path(fma[1]["folder"]) / "regions.json").exists() is False             # discarded: not processed
    boxes = json.loads((Path(fma[0]["folder"]) / "regions.json").read_text())["regions"]
    assert set(boxes) == {"cam1"} and 80 <= boxes["cam1"][0] < boxes["cam1"][2] <= 640      # cam2: whole picture
    assert st["steps"]["regions"]["status"] == "check"
    assert st["calibration_used"] == st["recordings"]["calib-start"]
    assert app.opened[-1].endswith("takes_index.csv")
    assert "2 takes processed now" in st["steps"]["process"]["summary"]
    log = ses.log_path(settings, st).read_text()
    assert "camera_service.py" in log and "[take]" in log and "[score]" in log and "process_recording.py" in log
    assert "live_tracker.py" in log and "[exposure]" in log and "[regions]" in log
    assert "Jane" not in log and "[comment] R_a2-flexor-synergy_t1" in log and "partway" not in log
