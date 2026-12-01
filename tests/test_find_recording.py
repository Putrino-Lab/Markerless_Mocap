"""Recordings can be named by their label ("calib-start", "arat") or "latest"."""
import pytest

import session_io


def make(base, name):
    d = base / name
    d.mkdir(parents=True)
    (d / "session.json").write_text("{}")
    return d


def test_labels_and_latest(tmp_path):
    a = make(tmp_path, "2026-12-01_091500_calib-start")
    b = make(tmp_path, "2026-12-01_093000_arat")
    c = make(tmp_path, "2026-12-01_101500_calib-start")      # calibrated again later the same day
    (tmp_path / "2026-12-01_110000_notes").mkdir()            # not a recording: no session.json
    assert session_io.find_recording("calib-start", tmp_path) == c
    assert session_io.find_recording("arat", tmp_path) == b
    assert session_io.find_recording("latest", tmp_path) == c
    assert session_io.find_recording(str(a), tmp_path) == a                 # a real path is used as is
    assert session_io.find_processed("arat", tmp_path) == b / "processed"
    with pytest.raises(SystemExit, match="No recording called fma"):
        session_io.find_recording("fma", tmp_path)
