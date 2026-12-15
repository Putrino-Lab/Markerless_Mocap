"""RTMPose detector: Halpe26 + hand points into MediaPipe's 75-point layout, the hand boxes,
the person box, and the whole detector with stand-in rtmlib models (no download, no ONNX)."""
import sys
import types

import numpy as np
import pytest

import detect_2d
import rtmpose_detector as rd
from keypoints import L_ELBOW, L_WRIST, LH0, N_POINTS, R_ELBOW, R_SHOULDER, R_WRIST, RH0


def halpe(scale=1.0):
    """26 Halpe points at known places: point i at (100 + 10 i, 200 + 5 i)."""
    i = np.arange(26)
    return np.stack([100 + 10 * i, 200 + 5 * i], -1).astype(float) * scale, np.full(26, 0.9)


def test_layout_maps_body_and_hands():
    body, sc = halpe()
    hand_pts = np.stack([np.arange(21) + 1000.0, np.arange(21) + 2000.0], -1)
    out = rd.to_layout(body, sc, {"R": (hand_pts, np.full(21, 1.4))})
    assert out.shape == (N_POINTS, 3)
    assert np.allclose(out[R_SHOULDER, :2], body[6]) and np.allclose(out[L_ELBOW, :2], body[7])
    assert np.allclose(out[R_WRIST, :2], body[10]) and np.allclose(out[29, :2], body[24])   # left heel
    assert np.isnan(out[1]).all() and np.isnan(out[9]).all()           # eye corner, mouth: no match
    assert np.allclose(out[RH0:RH0 + 21, :2], hand_pts) and (out[RH0:RH0 + 21, 2] == 1.0).all()   # clipped
    assert np.allclose(out[20, :2], hand_pts[5]) and np.allclose(out[18, :2], hand_pts[17])      # right index, pinky
    assert np.isnan(out[LH0:LH0 + 21]).all() and np.isnan(out[17]).all()   # no left hand found


def test_hand_box_reaches_along_the_forearm():
    box = rd.hand_box((100, 100), (200, 100), 1920, 1080)        # forearm 100 px pointing right
    x0, y0, x1, y1 = box
    assert x1 - x0 == pytest.approx(120) and y1 - y0 == pytest.approx(120)
    assert (x0 + x1) / 2 == pytest.approx(235) and (y0 + y1) / 2 == pytest.approx(100)
    assert x0 < 200 < x1                                          # the wrist is inside
    assert rd.hand_box((100, 100), (105, 100), 1920, 1080) is None            # too short to trust
    assert rd.hand_box((-500, -500), (-400, -400), 1920, 1080) is None        # off the picture


def test_person_box_from_points_and_detector():
    body, sc = halpe()
    box = rd.box_from_points(body, sc, 1920, 1080)
    assert box[0] < body[:, 0].min() and box[2] > body[:, 0].max()
    sc_low = sc.copy()
    sc_low[:] = 0.1
    assert rd.box_from_points(body, sc_low, 1920, 1080) is None
    assert rd.biggest([[0, 0, 10, 10], [0, 0, 100, 50], [5, 5, 20, 20]]) == [0, 0, 100, 50]
    assert rd.biggest(np.zeros((0, 4))) is None


@pytest.fixture
def fake_rtmlib(monkeypatch):
    """rtmlib with stand-in models: the person detector returns one box; the body model puts
    Halpe point i at a fixed place; the hand model puts hand point j along its box's diagonal."""
    calls = {"det": 0, "hand_boxes": []}

    class YOLOX:
        def __init__(self, *a, **k):
            pass

        def __call__(self, img):
            calls["det"] += 1
            return np.array([[50.0, 50.0, 900.0, 700.0]])

    class RTMPose:
        def __init__(self, model, model_input_size=None, **k):
            self.hand = "hand" in model

        def __call__(self, img, bboxes=()):
            x0, y0, x1, y1 = bboxes[0]
            if self.hand:
                calls["hand_boxes"].append(bboxes[0])
                t = np.linspace(0, 1, 21)[:, None]
                return (np.array([x0, y0]) + t * np.array([x1 - x0, y1 - y0]))[None], np.full((1, 21), 0.8)
            body, sc = halpe(scale=1.0)
            body[8], body[10] = (300, 300), (400, 300)      # right elbow, wrist: forearm 100 px
            body[7], body[9] = (600, 300), (500, 300)       # left elbow, wrist
            return body[None], sc[None]

    class BodyWithFeet:
        MODE = {"balanced": {"det": "yolox.zip", "det_input_size": (640, 640),
                             "pose": "rtmpose-m_halpe26.zip", "pose_input_size": (192, 256)}}

    class Hand:
        MODE = {"lightweight": {"pose": "rtmpose-m_hand5.zip", "pose_input_size": (256, 256)}}

    mod = types.ModuleType("rtmlib")
    mod.YOLOX, mod.RTMPose, mod.BodyWithFeet, mod.Hand = YOLOX, RTMPose, BodyWithFeet, Hand
    monkeypatch.setitem(sys.modules, "rtmlib", mod)
    return calls


def test_detector_end_to_end_with_stand_in_models(fake_rtmlib):
    det = detect_2d.make_detector("rtmpose", **detect_2d.model_options("rtmpose"))
    img = np.zeros((720, 1280, 3), np.uint8)
    outs = [det.detect(img, k * 33.3) for k in range(7)]
    out = outs[0]
    assert out.shape == (N_POINTS, 3)
    assert np.allclose(out[R_WRIST, :2], (400, 300)) and np.allclose(out[L_WRIST, :2], (500, 300))
    assert np.isfinite(out[RH0:RH0 + 21]).all() and np.isfinite(out[LH0:LH0 + 21]).all()
    rbox = fake_rtmlib["hand_boxes"][0]                # right hand: past the wrist, away from the elbow
    assert (rbox[0] + rbox[2]) / 2 > 400
    lbox = fake_rtmlib["hand_boxes"][1]                # left hand points the other way
    assert (lbox[0] + lbox[2]) / 2 < 500
    assert fake_rtmlib["det"] == 2                     # person detector on frames 0 and 5 only (det_every 5)


def test_model_options_and_confidence():
    assert detect_2d.model_options("rtmpose") == {"mode": "balanced", "backend": "onnxruntime"}
    assert detect_2d.model_options("holistic", complexity=2, smoothing=False) == {"complexity": 2, "smoothing": False}
    assert detect_2d.default_min_confidence("rtmpose") == 0.3
    assert detect_2d.default_min_confidence("holistic") == 0.5


def test_missing_rtmlib_says_how_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "rtmlib", None)
    with pytest.raises(SystemExit) as e:
        rd.RTMPoseDetector()
    assert "pip install --no-deps rtmlib" in str(e.value)
