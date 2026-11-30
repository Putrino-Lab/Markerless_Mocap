"""The 75 points the pipeline tracks, and how they connect.

Points 0-32 are MediaPipe's body points, 33-53 the right hand and 54-74 the left hand
(the same order FreeMoCap uses, so its 2D output can be read directly). Left and right
are the person's own sides.
"""
N_BODY = 33
RH0 = 33                    # first right-hand point
LH0 = 54                    # first left-hand point
N_POINTS = 75

BODY_NAMES = [
    "nose", "left_eye_inner", "left_eye", "left_eye_outer", "right_eye_inner", "right_eye", "right_eye_outer",
    "left_ear", "right_ear", "mouth_left", "mouth_right", "left_shoulder", "right_shoulder", "left_elbow",
    "right_elbow", "left_wrist", "right_wrist", "left_pinky", "right_pinky", "left_index", "right_index",
    "left_thumb", "right_thumb", "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
    "left_heel", "right_heel", "left_foot_index", "right_foot_index"]
HAND_NAMES = [
    "wrist", "thumb_cmc", "thumb_mcp", "thumb_ip", "thumb_tip", "index_mcp", "index_pip", "index_dip", "index_tip",
    "middle_mcp", "middle_pip", "middle_dip", "middle_tip", "ring_mcp", "ring_pip", "ring_dip", "ring_tip",
    "pinky_mcp", "pinky_pip", "pinky_dip", "pinky_tip"]
NAMES = BODY_NAMES + [f"right_hand_{n}" for n in HAND_NAMES] + [f"left_hand_{n}" for n in HAND_NAMES]

# body points by name
NOSE = 0
L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST = 11, 12, 13, 14, 15, 16
L_HIP, R_HIP = 23, 24
# hand points, counted from the hand's first point
WRIST, THUMB_TIP, INDEX_MCP, INDEX_PIP, INDEX_TIP, MIDDLE_MCP, PINKY_MCP = 0, 4, 5, 6, 8, 9, 17
FINGERS = {"thumb": (1, 2, 3, 4), "index": (5, 6, 7, 8), "middle": (9, 10, 11, 12),
           "ring": (13, 14, 15, 16), "pinky": (17, 18, 19, 20)}

# (a, b, side) with side "r", "l" or "c"; legs are listed but drawn faintly (seated patients)
BODY_LINKS = [(11, 12, "c"), (11, 23, "l"), (12, 24, "r"), (23, 24, "c"),
              (11, 13, "l"), (13, 15, "l"), (12, 14, "r"), (14, 16, "r"),
              (15, 17, "l"), (15, 19, "l"), (17, 19, "l"), (15, 21, "l"),
              (16, 18, "r"), (16, 20, "r"), (18, 20, "r"), (16, 22, "r"),
              (23, 25, "l"), (25, 27, "l"), (24, 26, "r"), (26, 28, "r"),
              (0, 7, "c"), (0, 8, "c"), (9, 10, "c")]
LEG_LINKS = {(23, 25), (25, 27), (24, 26), (26, 28)}
HAND_LINKS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11),
              (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (0, 17), (17, 18), (18, 19), (19, 20)]


def all_links():
    """Every link as (a, b, kind) over the 75 points; kind is r/l/c for the body, rh/lh for the hands."""
    links = [(a, b, s) for a, b, s in BODY_LINKS]
    links += [(RH0 + a, RH0 + b, "rh") for a, b in HAND_LINKS]
    links += [(LH0 + a, LH0 + b, "lh") for a, b in HAND_LINKS]
    return links


ARMS = [L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST]
RIGHT_HAND = list(range(RH0, RH0 + 21))
LEFT_HAND = list(range(LH0, LH0 + 21))
GROUPS = {"arms": ARMS, "right_hand": RIGHT_HAND, "left_hand": LEFT_HAND,
          "trunk": [L_SHOULDER, R_SHOULDER, L_HIP, R_HIP], "head": list(range(0, 11))}

# Segments whose length should not change; their spread is a quality check.
SEGMENTS = {
    "R upper arm": (R_SHOULDER, R_ELBOW), "L upper arm": (L_SHOULDER, L_ELBOW),
    "R forearm": (R_ELBOW, R_WRIST), "L forearm": (L_ELBOW, L_WRIST),
    "shoulder width": (L_SHOULDER, R_SHOULDER),
    "R hand (wrist-middle knuckle)": (RH0 + WRIST, RH0 + MIDDLE_MCP),
    "L hand (wrist-middle knuckle)": (LH0 + WRIST, LH0 + MIDDLE_MCP),
    "R index finger (knuckle-tip)": (RH0 + INDEX_MCP, RH0 + INDEX_TIP),
    "L index finger (knuckle-tip)": (LH0 + INDEX_MCP, LH0 + INDEX_TIP),
}


def point_group(i):
    """'hand' for hand points, 'body' otherwise (they get different filter settings)."""
    return "hand" if i >= RH0 else "body"
