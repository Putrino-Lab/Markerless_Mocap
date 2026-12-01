"""Joint angles and hand measures from the 3D points, frame by frame.

These are simple vector angles measured on the body itself, so most don't need to know
which way is up:

  elbow flexion          0 = straight arm; 180 minus the angle between upper arm and forearm
  shoulder elevation     angle between the upper arm and the trunk (shoulders to hips);
                         0 = arm hanging by the side, 90 = arm out level
  wrist flexion          + flexion / - extension: forearm vs. the hand (wrist to middle
                         knuckle), measured about the knuckle line
  grip aperture          thumb tip to index tip, mm
  hand closure           average over the four fingers of the knuckle + middle + end joint
                         bend; about 0 = flat open hand
  wrist speed            mm/s
  trunk forward          how far the point between the shoulders is in front of (+) or
                         behind (-) its usual position, mm; a trunk-compensation measure
  trunk lean             trunk (hips to shoulders) from vertical, + = leaning forward.
                         Needs the vertical: exact when the calibration had the board
                         lying flat (calibrate.py --floor), otherwise estimated from the
                         cameras (within a few degrees).

They are not yet the ISB joint coordinate systems (that needs a fitted body model,
e.g. OpenSim through Pose2Sim). Good for following change within a person; check
against a goniometer before comparing with published norms.
"""
import numpy as np

from keypoints import (FINGERS, INDEX_MCP, INDEX_TIP, L_ELBOW, L_HIP, L_SHOULDER, L_WRIST, LH0, MIDDLE_MCP, PINKY_MCP,
                       R_ELBOW, R_HIP, R_SHOULDER, R_WRIST, RH0, THUMB_TIP, WRIST)

COLUMNS = ["R_elbow_flexion_deg", "L_elbow_flexion_deg", "R_shoulder_elevation_deg", "L_shoulder_elevation_deg",
           "R_wrist_flexion_deg", "L_wrist_flexion_deg", "R_grip_aperture_mm", "L_grip_aperture_mm",
           "R_hand_closure_deg", "L_hand_closure_deg", "R_wrist_speed_mm_s", "L_wrist_speed_mm_s",
           "trunk_forward_mm", "trunk_lean_deg"]


def angle_deg(u, v):
    with np.errstate(invalid="ignore", divide="ignore"):
        cos = np.sum(u * v, axis=-1) / (np.linalg.norm(u, axis=-1) * np.linalg.norm(v, axis=-1))
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))


def _unit(v):
    with np.errstate(invalid="ignore", divide="ignore"):
        return v / np.linalg.norm(v, axis=-1, keepdims=True)


def wrist_flexion(elbow, wrist, hand, right):
    """Signed flexion (+) / extension (-) in degrees. hand: (n, 21, 3) for one hand."""
    f = wrist - elbow                                     # forearm, pointing towards the hand
    h = hand[:, MIDDLE_MCP] - hand[:, WRIST]              # hand
    u = _unit(hand[:, INDEX_MCP] - hand[:, PINKY_MCP])    # knuckle line, the flexion axis
    fp = f - np.sum(f * u, -1, keepdims=True) * u
    hp = h - np.sum(h * u, -1, keepdims=True) * u
    s = np.sum(np.cross(fp, hp) * u, -1)
    c = np.sum(fp * hp, -1)
    a = np.degrees(np.arctan2(s, c))
    return a if right else -a


def hand_closure(hand):
    """Average over index..pinky of the summed knuckle, middle and end joint bend (deg)."""
    total = []
    for name, (mcp, pip, dip, tip) in FINGERS.items():
        if name == "thumb":
            continue
        segs = [hand[:, mcp] - hand[:, WRIST], hand[:, pip] - hand[:, mcp], hand[:, dip] - hand[:, pip],
                hand[:, tip] - hand[:, dip]]
        total.append(sum(angle_deg(segs[k], segs[k + 1]) for k in range(3)))
    return np.mean(total, axis=0)


def speed(x, fps):
    """Central-difference speed in units per second; NaN where a neighbour is missing."""
    v = np.full(len(x), np.nan)
    if len(x) >= 3:
        v[1:-1] = np.linalg.norm(x[2:] - x[:-2], axis=1) * fps / 2
    return v


def body_directions(xyz, up):
    """(forward, left) unit vectors for the person, from the median shoulder line and up."""
    lat = np.nanmedian(xyz[:, L_SHOULDER] - xyz[:, R_SHOULDER], axis=0)
    lat = lat - up * (lat @ up)
    lat /= np.linalg.norm(lat)
    return np.cross(lat, up), lat


def compute(xyz, fps, up):
    """{column: (n_frames,) array} for COLUMNS. xyz in mm; up: unit vector (world)."""
    out = {}
    S = {"R": xyz[:, R_SHOULDER], "L": xyz[:, L_SHOULDER]}
    E = {"R": xyz[:, R_ELBOW], "L": xyz[:, L_ELBOW]}
    W = {"R": xyz[:, R_WRIST], "L": xyz[:, L_WRIST]}
    hand = {"R": xyz[:, RH0:RH0 + 21], "L": xyz[:, LH0:LH0 + 21]}
    mid_sh = (S["R"] + S["L"]) / 2
    mid_hip = (xyz[:, R_HIP] + xyz[:, L_HIP]) / 2
    trunk_down = mid_hip - mid_sh
    for s in "RL":
        out[f"{s}_elbow_flexion_deg"] = 180 - angle_deg(S[s] - E[s], W[s] - E[s])
        out[f"{s}_shoulder_elevation_deg"] = angle_deg(E[s] - S[s], trunk_down)
    for s in "RL":
        out[f"{s}_wrist_flexion_deg"] = wrist_flexion(E[s], W[s], hand[s], right=(s == "R"))
    for s in "RL":
        out[f"{s}_grip_aperture_mm"] = np.linalg.norm(hand[s][:, THUMB_TIP] - hand[s][:, INDEX_TIP], axis=1)
    for s in "RL":
        out[f"{s}_hand_closure_deg"] = hand_closure(hand[s])
    for s in "RL":
        out[f"{s}_wrist_speed_mm_s"] = speed(W[s], fps)
    if np.isfinite(mid_sh).all(1).sum() >= 10:
        fwd, _ = body_directions(xyz, up)
        out["trunk_forward_mm"] = (mid_sh - np.nanmedian(mid_sh, axis=0)) @ fwd
        t = -trunk_down
        out["trunk_lean_deg"] = np.degrees(np.arctan2(t @ fwd, t @ up))
    else:
        out["trunk_forward_mm"] = out["trunk_lean_deg"] = np.full(len(xyz), np.nan)
    return {k: out[k] for k in COLUMNS}


def jitter(x):
    """Median absolute second difference: how much a signal wobbles from frame to frame
    beyond smooth movement (same units per frame squared)."""
    d2 = np.abs(np.diff(x, 2))
    d2 = d2[np.isfinite(d2)]
    return float(np.median(d2)) if len(d2) else np.nan


def find_claps(xyz, fps):
    """Clap times as groups of frame numbers: wrists under 15 cm apart, at least 12 cm
    further apart half a second before and after. Claps a second apart form one group
    (e.g. a double clap to mark the start of an ARAT item)."""
    d = np.linalg.norm(xyz[:, L_WRIST] - xyz[:, R_WRIST], axis=1)
    w = int(fps / 2)
    claps = []
    with np.errstate(invalid="ignore"):
        for i in range(w, len(d) - w):
            if not np.isfinite(d[i]) or d[i] > 150 or d[i] > np.nanmin(d[i - 2:i + 3]):
                continue
            before, after = d[i - w:i], d[i + 1:i + w + 1]
            if not (np.isfinite(before).any() and np.isfinite(after).any()):
                continue
            if np.nanmax(before) > d[i] + 120 and np.nanmax(after) > d[i] + 120:
                if not claps or i - claps[-1] > fps * 0.3:
                    claps.append(i)
    groups, i = [], 0
    while i < len(claps):
        j = i
        while j + 1 < len(claps) and claps[j + 1] - claps[j] < 1.5 * fps:
            j += 1
        groups.append(claps[i:j + 1])
        i = j + 1
    return groups
