"""RTMPose as a second 2D detector, for comparing with MediaPipe.

Top-down, like the models that did best in the published comparisons: find the person,
then place the points inside a box around them.

  body   RTMPose with feet (the 26-point Halpe set Pose2Sim calls body_with_feet),
         inside a YOLOX person box (re-found every few frames, otherwise taken from the
         last frame's points)
  hands  RTMPose's 21-point hand model, inside a box around each wrist that reaches
         along the forearm, so each hand gets its own crop at full resolution

The points are put into the same 75-point layout MediaPipe uses (keypoints.py), so
triangulation, filtering, angles and the viewer work unchanged. MediaPipe's eye corners
and mouth have no RTMPose match and stay empty; its pinky, index and thumb body points
are taken from the hand model (knuckles and thumb IP joint).

Needs rtmlib and ONNX Runtime in mocap-process (once):
    python -m pip install onnxruntime==1.20.1 tqdm
    python -m pip install --no-deps rtmlib==0.0.16
--no-deps keeps pip from adding a second OpenCV and a NumPy that MediaPipe can't use.
The models download once to %USERPROFILE%\\.cache\\rtmlib (Pose2Sim's are reused).
--rtm-hand-model swaps in a hand model fine-tuned on our own recordings (an .onnx file
exported from MMPose, 256x256 input like the original).
rtmlib and the RTMPose models are Apache-2.0.
"""
from pathlib import Path

import numpy as np

from keypoints import LH0, N_POINTS, RH0

# Halpe26 point -> MediaPipe body point (keypoints.BODY_NAMES)
HALPE_TO_MP = {0: 0, 1: 2, 2: 5, 3: 7, 4: 8, 5: 11, 6: 12, 7: 13, 8: 14, 9: 15, 10: 16, 11: 23, 12: 24,
               13: 25, 14: 26, 15: 27, 16: 28, 24: 29, 25: 30, 20: 31, 21: 32}
# Halpe26 points used to place the hand boxes: (elbow, wrist) per side
H_ELBOW = {"R": 8, "L": 7}
H_WRIST = {"R": 10, "L": 9}
# MediaPipe body points filled from the hand model: (body point, hand point)
FROM_HAND = {"L": [(17, 17), (19, 5), (21, 3)], "R": [(18, 17), (20, 5), (22, 3)]}

MIN_SCORE = 0.3          # a body point this sure (RTMPose's own scale) can place a box


def hand_box(elbow, wrist, img_w, img_h):
    """A square around the hand: centred a third of a forearm past the wrist, 1.2 forearms
    wide (RTMPose adds another 25% around it). None if the forearm is too short to trust."""
    v = np.asarray(wrist, float) - np.asarray(elbow, float)
    length = float(np.hypot(*v))
    if not np.isfinite(length) or length < 15:
        return None
    cx, cy = np.asarray(wrist, float) + 0.35 * v
    half = 0.6 * length
    x0, y0, x1, y1 = cx - half, cy - half, cx + half, cy + half
    if x1 < 0 or y1 < 0 or x0 > img_w or y0 > img_h:
        return None
    return [x0, y0, x1, y1]


def box_from_points(pts, scores, img_w, img_h, pad=0.15, min_points=6):
    """Person box from last frame's confident body points, or None if there were too few."""
    ok = np.isfinite(pts).all(-1) & (scores >= MIN_SCORE)
    if ok.sum() < min_points:
        return None
    (x0, y0), (x1, y1) = pts[ok].min(0), pts[ok].max(0)
    w, h = x1 - x0, y1 - y0
    return [max(0.0, x0 - pad * w), max(0.0, y0 - pad * h), min(img_w, x1 + pad * w), min(img_h, y1 + pad * h)]


def biggest(boxes):
    """The largest box (the person filling the region), or None."""
    boxes = np.asarray(boxes, float).reshape(-1, 4)
    if not len(boxes):
        return None
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    return boxes[int(np.argmax(areas))].tolist()


def to_layout(body, body_scores, hands):
    """Halpe26 body (26, 2) + scores (26,) and hands {"R"/"L": (pts (21, 2), scores (21,))}
    -> (75, 3) in MediaPipe's layout: x, y, confidence (scores clipped to 0-1)."""
    out = np.full((N_POINTS, 3), np.nan, np.float32)
    for h, m in HALPE_TO_MP.items():
        out[m] = (*body[h], min(max(float(body_scores[h]), 0.0), 1.0))
    for side, (pts, sc) in hands.items():
        first = RH0 if side == "R" else LH0
        out[first:first + 21, :2] = pts
        out[first:first + 21, 2] = np.clip(sc, 0.0, 1.0)
        for body_pt, hand_pt in FROM_HAND[side]:
            out[body_pt] = out[first + hand_pt]
    return out


class RTMPoseDetector:
    """detect(bgr, t_ms) -> (75, 3) like the MediaPipe detectors in detect_2d.py."""

    def __init__(self, mode="balanced", backend="onnxruntime", device="cpu", det_every=5, hand_model=None):
        try:
            from rtmlib import RTMPose, YOLOX, BodyWithFeet, Hand
        except ImportError as e:
            raise SystemExit(f"RTMPose needs rtmlib and ONNX Runtime ({e}). In the Miniforge Prompt:\n"
                             "    conda activate mocap-process\n"
                             "    python -m pip install onnxruntime==1.20.1 tqdm\n"
                             "    python -m pip install --no-deps rtmlib==0.0.16") from None
        body = BodyWithFeet.MODE[mode]
        hand = Hand.MODE["lightweight"]
        self.det = YOLOX(body["det"], model_input_size=body["det_input_size"], backend=backend, device=device)
        self.body = RTMPose(body["pose"], model_input_size=body["pose_input_size"], backend=backend, device=device)
        if hand_model:                   # our own fine-tuned hand model (.onnx), see export_hand_labels.py
            if not Path(hand_model).is_file():
                raise SystemExit(f"Hand model not found: {hand_model}")
            hand = {"pose": str(hand_model), "pose_input_size": hand["pose_input_size"]}
        self.hand = RTMPose(hand["pose"], model_input_size=hand["pose_input_size"], backend=backend, device=device)
        self.det_every = max(1, int(det_every))
        self.n = 0
        self.last = None                 # (body points, scores) from the previous frame

    def person_box(self, bgr):
        h, w = bgr.shape[:2]
        box = None
        if self.last is not None and self.n % self.det_every:
            box = box_from_points(*self.last, w, h)
        if box is None:
            box = biggest(self.det(bgr))
        return box or [0, 0, w, h]

    def detect(self, bgr, t_ms):
        h, w = bgr.shape[:2]
        box = self.person_box(bgr)
        self.n += 1
        kp, sc = self.body(bgr, bboxes=[box])
        body, body_scores = kp[0], sc[0]
        self.last = (body, body_scores)
        hands = {}
        for side in ("R", "L"):
            e, wr = H_ELBOW[side], H_WRIST[side]
            if min(body_scores[e], body_scores[wr]) < MIN_SCORE:
                continue
            hb = hand_box(body[e], body[wr], w, h)
            if hb is not None:
                hk, hs = self.hand(bgr, bboxes=[hb])
                hands[side] = (hk[0], hs[0])
        return to_layout(body, body_scores, hands)

    def close(self):
        pass


def version():
    try:
        from rtmlib.version import __version__
        return f"rtmlib {__version__}"
    except Exception:
        return ""
