"""Record from simulated cameras and run the whole recording chain on the result."""
import csv
import json
import shutil

import pytest

import camera_base
import record_session
import session_io


def record(tmp_path, *extra):
    return record_session.main(["--simulate", "3", "--seconds", "2", "--warmup", "0.3", "--no-preview",
                                "--label", "test", "--out", str(tmp_path), *extra])


def test_simulated_recording(tmp_path):
    session = record(tmp_path)
    meta = json.loads((session / "session.json").read_text())
    assert meta["stop_reason"] == "finished"
    assert [c["label"] for c in meta["cameras"]] == ["cam1", "cam2", "cam3"]
    for cam in meta["cameras"]:
        rows = list(csv.DictReader(open(session / cam["frames_csv"])))
        assert len(rows) == cam["frames_written"]
        assert 50 <= len(rows) <= 70                      # 2 s at 30 fps
        video = session / cam["video_file"]
        assert video.stat().st_size == sum(int(r["byte_length"]) for r in rows)
        with open(video, "rb") as f:                       # every frame is a whole JPEG at its logged position
            for r in rows:
                f.seek(int(r["byte_offset"]))
                data = f.read(int(r["byte_length"]))
                assert data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"
        assert cam["factory_color_intrinsics"]["fx"] > 0


def test_alignment_and_check(tmp_path, capsys):
    session = record(tmp_path)
    meta, cams = session_io.load_session(session)
    assert meta["clock"] == "system"
    ref_times, picks, report = session_io.align(cams)
    assert len(ref_times) > 40
    for c in cams:                                         # every pick is within half a frame
        gaps = [abs(c["t"][i] - t) for i, t in zip(picks[c["label"]], ref_times)]
        assert max(gaps) < 1e6 / 30 / 2 + 3000             # 16.7 ms plus scheduling jitter

    import check_session
    import sys
    sys.argv = ["check_session.py", str(session)]
    check_session.main()
    out = capsys.readouterr().out
    assert "cam3 vs cam1" in out and "Overall:" in out


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs FFmpeg")
def test_export_videos(tmp_path, capsys):
    session = record(tmp_path)
    import export_videos
    import sys
    sys.argv = ["export_videos.py", str(session)]
    export_videos.main()
    out = capsys.readouterr().out
    assert "MISMATCH" not in out and out.count("matches the recording") == 3


def test_writer_failure_stops_recording(tmp_path, monkeypatch, capsys):
    """If a camera's drive fails mid-recording (like the flash drive on Nov 24), the
    recording stops with a clear message and everything saved so far is kept."""
    import builtins

    class FailingFile:
        def __init__(self, f):
            self.f, self.writes = f, 0

        def write(self, data):
            self.writes += 1
            if self.writes > 20:
                raise OSError(22, "Invalid argument")     # what Windows raised when the drive dropped
            return self.f.write(data)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

    def fake_open(path, mode="r", *a, **k):
        f = builtins.open(path, mode, *a, **k)
        return FailingFile(f) if "cam2" in str(path) and str(path).endswith(".mjpeg") else f

    monkeypatch.setattr(camera_base, "open", fake_open, raising=False)
    session = record(tmp_path, "--seconds", "5")
    meta = json.loads((session / "session.json").read_text())
    assert meta["stop_reason"].startswith("writing failed for cam2")
    assert meta["duration_s"] < 4
    assert "STOPPED" in capsys.readouterr().out
    cams = {c["label"]: c for c in meta["cameras"]}
    assert cams["cam2"]["frames_written"] == 20 and cams["cam2"]["writer_error"]
    assert cams["cam1"]["frames_written"] >= 20             # the other cameras' frames are kept
    rows = list(csv.DictReader(open(session / cams["cam1"]["frames_csv"])))
    assert len(rows) == cams["cam1"]["frames_written"]


def test_register_labels(tmp_path):
    import cameras
    cfg = tmp_path / "cameras.toml"
    cfg.write_text('[[camera]]\nserial = "A"\nlabel = "cam1"\nmodel = "x"\n')
    assert cameras.register("B", "Azure Kinect DK", cfg) == "cam2"
    assert cameras.register("B", "Azure Kinect DK", cfg) == "cam2"          # registering twice changes nothing
    assert cameras.label_for("B", cfg) == "cam2"
    assert cameras.label_for("C", cfg) == "cam-C"


def test_stop_file_ends_recording(tmp_path):
    """The app's Stop button creates a file; the recording ends cleanly and is saved."""
    import threading
    import time
    stop = tmp_path / "stop"
    threading.Thread(target=lambda: (time.sleep(1.5), stop.write_text("stop")), daemon=True).start()
    session = record_session.main(["--simulate", "2", "--warmup", "0.3", "--no-preview", "--label", "task",
                                   "--out", str(tmp_path / "rec"), "--stop-file", str(stop)])
    meta = json.loads((session / "session.json").read_text())
    assert meta["stop_reason"] == "stopped from the app"
    assert all(c["frames_written"] > 10 for c in meta["cameras"])
