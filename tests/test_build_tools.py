"""The build-guide tools: filter cutoff, colour settings, encoder brace logging, LSL events,
OpenSim export, static validation, encoder comparison, camera movement, gait events,
hand labels and EMG alignment."""
import csv
import json
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "acquisition"))
sys.path.insert(0, str(ROOT / "processing"))

import color_settings  # noqa: E402
import trigger  # noqa: E402
from lsl_events import NoLSL, open_events  # noqa: E402


# ------------------------------------------------------------------ filter cutoff

def test_filtfilt_is_minus_3db_at_the_cutoff():
    from scipy.signal import butter, freqz
    import filtering
    for fc in (6.0, 8.0):
        b, a = butter(2, filtering.corrected_wn(fc, 30.0, 2))
        _, h = freqz(b, a, worN=[fc], fs=30.0)
        gain = abs(h[0]) ** 2                     # filtfilt applies the filter twice
        assert gain == pytest.approx(1 / np.sqrt(2), abs=0.01)


# ------------------------------------------------------------------ colour settings

class FakeOB:
    class OBPropertyID:
        OB_PROP_COLOR_AUTO_EXPOSURE_BOOL = "ae"
        OB_PROP_COLOR_EXPOSURE_INT = "exp"
        OB_PROP_COLOR_GAIN_INT = "gain"
        OB_PROP_COLOR_AUTO_WHITE_BALANCE_BOOL = "awb"
        OB_PROP_COLOR_WHITE_BALANCE_INT = "wb"


class FakeDevice:
    def __init__(self, refuse=()):
        self.props, self.refuse = {}, set(refuse)

    def set_bool_property(self, pid, v):
        if pid in self.refuse:
            raise RuntimeError("not supported")
        self.props[pid] = v

    def set_int_property(self, pid, v):
        if pid in self.refuse:
            raise RuntimeError("not supported")
        self.props[pid] = v

    def get_int_property(self, pid):
        return self.props[pid]


def test_orbbec_settings_fixed_and_refusals_reported():
    dev = FakeDevice(refuse={"gain"})
    s = {"auto": False, "exposure": 80, "gain": 0, "white_balance": 4600}
    applied = color_settings.apply_orbbec(dev, FakeOB, s)
    assert dev.props == {"ae": False, "exp": 80, "awb": False, "wb": 4600}
    assert applied["exposure"] == 80 and any("gain" in p for p in applied["problems"])


def test_orbbec_auto_turns_automatic_back_on():
    dev = FakeDevice()
    color_settings.apply_orbbec(dev, FakeOB, {"auto": True})
    assert dev.props == {"ae": True, "awb": True}


def test_kinect_settings_and_sync_exposure_fallback():
    class K:
        pass
    k = K()
    applied = color_settings.apply_kinect(k, {"auto": True}, sync_exposure_us=8330)
    assert k.exposure_mode_auto is False and k.exposure == 8330 and applied["exposure_us"] == 8330
    k2 = K()
    color_settings.apply_kinect(k2, {"auto": False, "exposure_us": 16670, "gain": 10, "white_balance": 4500})
    assert (k2.exposure, k2.gain, k2.whitebalance, k2.whitebalance_mode_auto) == (16670, 10, 4500, False)


def test_color_settings_cli_set_and_auto(tmp_path):
    path = tmp_path / "color.json"
    color_settings.main(["set", "--orbbec-exposure", "70", "--kinect-exposure", "8330"], path=path)
    saved = json.loads(path.read_text())
    assert saved["orbbec"] == {"auto": False, "exposure": 70, "gain": None, "white_balance": None}
    assert saved["kinect"]["exposure_us"] == 8330 and saved["kinect"]["auto"] is False
    color_settings.main(["auto"], path=path)
    assert json.loads(path.read_text())["orbbec"]["auto"] is True


# ------------------------------------------------------------------ encoder brace logging

class FakeArduinoWithEncoders:
    def __init__(self):
        self.out = [b"READY sync_trigger 1.1 trim_ppm=0\n"]
        self.lock, self.pulse, self.running = threading.Lock(), 0, False

    def write(self, data):
        cmd = data.decode().strip().upper()
        replies = []
        if cmd == "ENC ON":
            replies = ["OK ENC n=2 mux=1"]
        elif cmd == "ENC CHECK":
            replies = ["ENCCHK ch=0 raw=1024 magnet=ok", "ENCCHK ch=1 raw=-1 magnet=missing"]
        elif cmd.startswith("START"):
            self.running = True
            replies = ["OK START fps=30 trim_ppm=0"] + [f"E {p} {1000 + p} {2000 + p}" for p in range(1, 6)]
            self.pulse = 5
        elif cmd == "STOP":
            self.running = False
            replies = [f"OK STOP pulses={self.pulse}"]
        elif cmd == "STATUS":
            replies = [f"STATUS running={int(self.running)} fps=30 pulses={self.pulse} trim_ppm=0 pulse_us=2000"]
        with self.lock:
            self.out += [(r + "\n").encode() for r in replies]

    def flush(self):
        pass

    def readline(self):
        with self.lock:
            if self.out:
                return self.out.pop(0)
        time.sleep(0.005)
        return b""

    def close(self):
        pass


def test_encoder_lines_go_to_csv_and_commands_still_work(tmp_path):
    box = trigger.TriggerBox(link=FakeArduinoWithEncoders())
    assert box.enable_encoders() == 2
    box.log_encoders(tmp_path / "encoders.csv")
    box.start(30)
    time.sleep(0.2)
    assert box.pulses() == 5                      # STATUS answered through the reader thread
    assert box.stop() == 5
    box.stop_logging()
    rows = list(csv.DictReader(open(tmp_path / "encoders.csv")))
    assert [int(r["pulse"]) for r in rows] == [1, 2, 3, 4, 5]
    assert float(rows[0]["deg0"]) == pytest.approx(1001 * 360 / 4096, abs=0.01)
    assert box.summary()["encoders"] == 2


def test_encoder_check_lines():
    box = trigger.TriggerBox(link=FakeArduinoWithEncoders())
    out = box.check_encoders()
    assert out[0].endswith("magnet=ok") and "missing" in out[1]


def test_lsl_off_records_events_locally():
    ev = open_events(False)
    assert isinstance(ev, NoLSL)
    ev.send("recording_start x")
    assert ev.sent[0][1] == "recording_start x"


# ------------------------------------------------------------------ OpenSim export

def test_halpe_export_writes_trc(tmp_path):
    import opensim_fit
    rng = np.random.default_rng(0)
    xyz = rng.normal(0, 300, (40, 75, 3))
    xyz[:, 23] = [0, 0, 900]
    xyz[:, 24] = [200, 0, 900]
    xyz[:, 11] = [0, 0, 1400]
    xyz[:, 12] = [300, 0, 1400]
    xyz[5, 14] = np.nan
    proc = tmp_path / "rec" / "processed"
    proc.mkdir(parents=True)
    np.save(proc / "points_3d.npy", xyz)
    (proc / "run_info.json").write_text(json.dumps({"fps": 30.0, "up": [0, 0, 1]}))
    trc = opensim_fit.export(proc, 1.75, 70)
    lines = trc.read_text().splitlines()
    assert lines[2].split("\t")[2:4] == ["40", "26"]
    assert "RElbow" in lines[3]
    halpe = opensim_fit.to_halpe(xyz)
    neck = halpe[0, opensim_fit.HALPE_26.index("Neck")]
    assert neck == pytest.approx([0.15, 0, 1.4])
    head = halpe[0, opensim_fit.HALPE_26.index("Head")]
    assert head[2] > ((xyz[0, 7, 2] + xyz[0, 8, 2]) / 2000)          # raised above the ears
    y_up = opensim_fit.z_up_to_y_up(np.array([[1.0, 2.0, 3.0]]))
    assert y_up[0] == pytest.approx([1, 3, -2])
    row6 = lines[6 + 5].split("\t")                                  # frame 6 (index 5) has a NaN elbow
    assert "NaN" in row6


# ------------------------------------------------------------------ static validation

def _angles_csv(path, t, cols):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "clock_time"] + list(cols))
        for i, ti in enumerate(t):
            w.writerow([i, f"{ti:.3f}", ""] + [f"{cols[c][i]:.3f}" for c in cols])


def test_static_validation_scores_holds(tmp_path):
    import validate_static
    t = np.arange(0, 20, 1 / 30)
    elbow = np.where(t < 10, 92.0, 47.0)
    _angles_csv(tmp_path / "angles.csv", t, {"R_elbow_flexion_deg": elbow})
    validate_static.template(tmp_path)
    with open(tmp_path / "validation_trials.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["start_s", "end_s", "measure", "reference", "note"])
        w.writerow([1, 9, "R_elbow_flexion_deg", 90, "goniometer"])
        w.writerow([11, 19, "R_elbow_flexion_deg", 45, "goniometer"])
    s = validate_static.score(tmp_path)["R_elbow_flexion_deg"]
    assert s["holds"] == 2 and s["bias"] == pytest.approx(2.0) and s["mae"] == pytest.approx(2.0)


# ------------------------------------------------------------------ encoder comparison

def test_encoder_compare_finds_sign_lag_and_zero(tmp_path):
    import encoder_compare
    rec = tmp_path / "rec"
    proc = rec / "processed"
    proc.mkdir(parents=True)
    n, at_start = 600, 90
    t = np.arange(n) / 30
    truth = np.where(t < 3, 0.0, 60 + 50 * np.sin(2 * np.pi * 0.4 * t))
    _angles_csv(proc / "angles.csv", t, {"R_elbow_flexion_deg": truth + 1.5})
    with open(proc / "frame_times.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "clock_time", "cam1_frame", "cam2_frame"])
        for i in range(n):
            w.writerow([i, f"{t[i]:.3f}", "", i, i])
    (rec / "session.json").write_text(json.dumps({"trigger": {"fps": 30, "pulses_at_start": at_start}}))
    with open(rec / "encoders.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pulse", "raw0", "raw1", "deg0", "deg1", "host_time_s"])
        for i in range(n):
            deg = (200.0 - truth[i]) % 360                   # mounted reversed, zero at 200 deg
            pulse = i + at_start + 1 + 1                     # one frame late
            w.writerow([pulse, int(round(deg * 4096 / 360)), -1, "", "", ""])
    res = encoder_compare.compare(proc, "R_elbow_flexion_deg", zero=(0.5, 2.5))
    assert res["r"] > 0.999 and res["lag_frames"] == 1
    assert res["bias"] == pytest.approx(1.5, abs=0.2) and res["rmse"] < 2.0


# ------------------------------------------------------------------ camera movement

def test_background_shift_measures_a_nudged_camera():
    import cv2
    import camera_moved
    rng = np.random.default_rng(1)
    base = (rng.random((540, 960)) * 255).astype(np.uint8)
    base = cv2.GaussianBlur(base, (0, 0), 2)
    M = np.float32([[1, 0, 3], [0, 1, 2]])
    moved = cv2.warpAffine(base, M, (960, 540), borderMode=cv2.BORDER_REFLECT)
    shift, rot, n = camera_moved.background_shift(base, moved)
    assert n > 50 and shift == pytest.approx(np.hypot(3, 2), abs=0.3) and abs(rot) < 0.2
    same, _, _ = camera_moved.background_shift(base, base.copy())
    assert same < 0.2


# ------------------------------------------------------------------ gait events

def test_gait_events_on_a_synthetic_treadmill_walk(tmp_path):
    import gait_events
    fps, stride = 30.0, 1.1
    t = np.arange(0, 12, 1 / fps)
    xyz = np.zeros((len(t), 75, 3))
    xyz[:, 23] = [0, -100, 950]
    xyz[:, 24] = [0, 100, 950]
    for heel, toe, phase in ((29, 31, 0.0), (30, 32, 0.5)):
        x = 350 * np.sin(2 * np.pi * (t / stride + phase))          # foot swings fore-aft around the pelvis
        xyz[:, heel, 0] = x
        xyz[:, toe, 0] = x + 200
        xyz[:, heel, 1] = -100 if heel == 29 else 100
        xyz[:, toe, 1] = xyz[:, heel, 1]
    proc = tmp_path / "processed"
    proc.mkdir()
    np.save(proc / "points_3d.npy", xyz)
    (proc / "run_info.json").write_text(json.dumps({"fps": fps, "up": [0, 0, 1]}))
    rows = gait_events.analyse(proc, treadmill_speed=0.8)
    strides = [r["stride_time_s"] for r in rows]
    assert np.median(strides) == pytest.approx(stride, abs=0.05)
    steps = [r["step_time_s"] for r in rows if np.isfinite(r["step_time_s"])]
    assert np.median(steps) == pytest.approx(stride / 2, abs=0.05)
    assert (proc / "gait_summary.txt").exists()


# ------------------------------------------------------------------ hand labels

def test_hand_label_frame_selection_and_crops():
    import export_hand_labels as ehl
    n = 100
    xyz = np.zeros((n, 75, 3))
    xyz[40:60, 33:54] = np.nan                                   # right hand missing for a while
    kp = np.zeros((3, n, 75, 3))
    kp[..., 2] = 0.9
    kp[2, :, 33:54, 2] = 0.1                                     # third camera never sees the right hand
    err = np.full((3, n, 75), 2.0)
    assert ehl.select_frames(xyz, kp, err, 33, min_views=3) == []
    got = ehl.select_frames(xyz, kp, err, 33, min_views=2, every=15)
    assert got[0] == 0 and all(not 40 <= f < 60 for f in got)
    assert ehl.crop_box(np.array([[100.0, 100], [140, 160]]), 1920, 1080) is not None
    assert ehl.crop_box(np.array([[0.0, 0], [40, 60]]), 1920, 1080) is None


# ------------------------------------------------------------------ EMG alignment

def test_pulse_edges_put_frame_zero_on_the_right_pulse():
    import emg_align
    fs, fps, at_start = 2000.0, 30.0, 45
    te = np.arange(0, 10, 1 / fs) + 1000.0
    pulse_times = 1000.5 + np.arange(250) / fps
    x = np.zeros((len(te), 2))
    for p in pulse_times:
        x[(te >= p) & (te < p + 0.002), 1] = 5.0
    emg = {"time_series": x, "time_stamps": te}
    session = {"trigger": {"fps": fps, "pulses_at_start": at_start}}
    t0 = emg_align.frame_zero_time(pulse_times[at_start] + 0.003, session, emg, 1, "frames")
    assert t0 == pytest.approx(pulse_times[at_start], abs=1 / fs)
    t_run = emg_align.frame_zero_time(0, session, emg, 1, "run")
    assert t_run == pytest.approx(pulse_times[0] + at_start / fps, abs=1 / fs)


# ------------------------------------------------------------------ MediaPipe version

def test_mediapipe_version_warning(monkeypatch):
    import detect_2d
    monkeypatch.setattr(detect_2d, "_mp_version", lambda: "0.10.14")
    assert "0.10.21" in detect_2d.check_mediapipe_version("holistic")
    assert detect_2d.check_mediapipe_version("rtmpose") == ""
    monkeypatch.setattr(detect_2d, "_mp_version", lambda: "0.10.21")
    assert detect_2d.check_mediapipe_version("holistic") == ""


# ------------------------------------------------------------------ the app starts the trigger box

def test_app_uses_trigger_box_only_when_cameras_follow_it(tmp_path):
    sys.path.insert(0, str(ROOT / "app"))
    import mocap_app
    cfg = tmp_path / "config"
    cfg.mkdir()
    assert not mocap_app.trigger_box_in_use(tmp_path)
    (cfg / "orbbec_sync.json").write_text(json.dumps({"devices": [{"config": {"mode": "PRIMARY"}},
                                                                   {"config": {"mode": "SECONDARY"}}]}))
    assert not mocap_app.trigger_box_in_use(tmp_path)          # hub only: the primary camera leads
    (cfg / "kinect_sync.json").write_text(json.dumps({"mode": "SUBORDINATE"}))
    assert mocap_app.trigger_box_in_use(tmp_path)


def test_rtmpose_hand_model_option_only_when_given():
    import detect_2d
    assert detect_2d.model_options("rtmpose") == {"mode": "balanced", "backend": "onnxruntime"}
    opts = detect_2d.model_options("rtmpose", rtm_hand_model="models/arc_hand.onnx")
    assert opts["hand_model"].endswith("arc_hand.onnx")
    assert "hand_model" not in detect_2d.model_options("holistic", rtm_hand_model="x.onnx")
