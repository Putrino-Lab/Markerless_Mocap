"""Work out which ChArUco board is in the pictures, and find its corners.

The app's live calibration helper uses this to recognise the board by itself (like
FreeMoCap's newer interface does) and to colour it green when it is held still and yellow
while it moves. Our own board (config\\charuco_board.toml) is tried first; any other
ChArUco board is recognised by its marker dictionary and its number of squares. A board
that isn't ours has no known printed size: measure one square with a ruler and give it
before calibrating (every 3D distance scales with it).

    python processing\\board_detect.py picture.jpg [picture2.jpg ...]

prints what it finds, for checking a new board. Only OpenCV is needed.
"""
import sys
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BOARD = REPO / "config" / "charuco_board.toml"

# Dictionaries tried, in order, until one finds markers. A board printed from a smaller
# dictionary of the same marker size (DICT_4X4_50 is the first 50 of DICT_4X4_250) is found by
# the larger one too.
DICTIONARIES = ["DICT_4X4_250", "DICT_5X5_250", "DICT_6X6_250", "DICT_7X7_250", "DICT_ARUCO_ORIGINAL"]
# Board sizes (squares across, down) tried once the dictionary is known; both ways round.
SIZES = [(7, 5), (5, 3), (5, 4), (6, 4), (7, 4), (8, 5), (8, 6), (9, 6), (9, 7), (10, 7), (11, 8), (12, 9),
         (12, 8), (14, 10), (5, 7), (3, 5), (4, 5), (4, 6), (4, 7), (5, 8), (6, 8), (6, 9), (7, 9), (7, 10),
         (8, 11), (9, 12), (8, 12), (10, 14)]
MIN_CORNERS = 4             # fewer charuco corners than this is not counted as seeing the board
VOTES_TO_DECIDE = 3         # pictures that must agree before the board counts as recognised
STILL_SPEED = 0.02          # the board is "still" below this speed (picture widths per second)


def _aruco():
    return cv2.aruco


def load_toml(path):
    import tomllib
    with open(path, "rb") as f:
        return tomllib.load(f)


def ours(path=DEFAULT_BOARD):
    """Our board's description, from config/charuco_board.toml."""
    b = load_toml(path)
    return dict(name=b.get("name", "our board"), squares_x=int(b["squares_x"]), squares_y=int(b["squares_y"]),
                dictionary=b["dictionary"], square_length_mm=float(b["square_length_mm"]),
                marker_length_mm=float(b["marker_length_mm"]), legacy=bool(b.get("legacy_pattern", False)),
                ours=True)


def make_board(desc):
    """An OpenCV CharucoBoard from a description. Without a known size it uses 1 and 0.75."""
    a = _aruco()
    sq = desc.get("square_length_mm") or 1.0
    mk = desc.get("marker_length_mm") or 0.75 * sq
    board = a.CharucoBoard((desc["squares_x"], desc["squares_y"]), float(sq), float(mk),
                           a.getPredefinedDictionary(getattr(a, desc["dictionary"])))
    if hasattr(board, "setLegacyPattern"):
        board.setLegacyPattern(bool(desc.get("legacy")))
    return board


def n_markers(sx, sy):
    return (sx * sy) // 2


def smallest_dictionary(family, max_id):
    """DICT_4X4_250 + highest id 16 -> DICT_4X4_50: the name a printed board most likely used."""
    if family == "DICT_ARUCO_ORIGINAL":
        return family
    stem = family.rsplit("_", 1)[0]
    for n in (50, 100, 250, 1000):
        if max_id < n:
            return f"{stem}_{n}"
    return family


def to_toml(desc):
    """The description as a charuco_board.toml, for calibrate.py --board."""
    size = desc.get("square_length_mm")
    lines = [f"# Found by the app's board detection on {time.strftime('%Y-%m-%d %H:%M')}.",
             "# square_length_mm sets the scale of everything in 3D: it must be the printed size, measured."]
    lines += [f'name = "{desc["name"]}"', f'squares_x = {desc["squares_x"]}', f'squares_y = {desc["squares_y"]}',
              f'dictionary = "{desc["dictionary"]}"']
    if size:
        lines += [f"square_length_mm = {float(size):g}",
                  f"marker_length_mm = {float(desc.get('marker_length_mm') or 0.75 * size):g}"]
    else:
        lines += ["# not known: measure a square and fill these in", "# square_length_mm = ", "# marker_length_mm = "]
    lines.append(f"legacy_pattern = {'true' if desc.get('legacy') else 'false'}")
    return "\n".join(lines) + "\n"


class _Detector:
    """A CharucoDetector for one board description, reused across pictures."""

    def __init__(self, desc):
        a = _aruco()
        self.desc = desc
        self.board = make_board(desc)
        self.n = n_markers(desc["squares_x"], desc["squares_y"])
        self.charuco = a.CharucoDetector(self.board)
        self.markers = a.ArucoDetector(a.getPredefinedDictionary(getattr(a, desc["dictionary"])),
                                       a.DetectorParameters())

    def corners(self, gray, marker_corners=None, marker_ids=None):
        """(charuco corners Nx2, their ids, markers used) or (None, None, n markers)."""
        if marker_ids is None:
            marker_corners, marker_ids, _ = self.markers.detectMarkers(gray)
        self.foreign = 0
        if marker_ids is None or len(marker_ids) == 0:
            return None, None, 0
        ids = np.asarray(marker_ids).reshape(-1)
        keep = ids < self.n
        self.foreign = int((~keep).sum())      # markers this board doesn't have: another board?
        if keep.sum() < 2:
            return None, None, int(keep.sum())
        mc = tuple(c for c, k in zip(marker_corners, keep) if k)
        mi = ids[keep].reshape(-1, 1).astype(np.int32)
        cc, ci, _, _ = self.charuco.detectBoard(gray, markerCorners=mc, markerIds=mi)
        if ci is None or len(ci) < MIN_CORNERS:
            return None, None, int(keep.sum())
        return np.asarray(cc, np.float32).reshape(-1, 2), np.asarray(ci).reshape(-1), int(keep.sum())


class BoardFinder:
    """Recognises the board over a few pictures, then finds it in each new one.

    find(gray, key) -> dict(found, corners (normalised 0-1), ids, markers, still, speed, board)
    key keeps each camera's last sighting apart, for still/moving."""

    def __init__(self, preferred=None):
        self.ours = preferred or ours()
        self.locked = None                  # the recognised board's _Detector
        self.votes = Counter()
        self.found_by = {}                  # vote key -> description
        self.last = {}                      # key -> (time, {id: xy})
        self._ours = _Detector(self.ours)
        self._family = {}

    @property
    def board(self):
        return self.locked.desc if self.locked else None

    def reset(self):
        self.locked, self.votes, self.found_by, self.last = None, Counter(), {}, {}

    def _identify(self, gray):
        """The board in this picture, trying ours first, then other dictionaries and sizes."""
        cc, ci, nm = self._ours.corners(gray)
        if cc is not None and len(cc) >= MIN_CORNERS and self._ours.foreign <= 1:
            return self.ours, (cc, ci, nm)
        a = _aruco()
        for fam in DICTIONARIES:
            det = self._family.get(fam)
            if det is None:
                det = self._family[fam] = a.ArucoDetector(a.getPredefinedDictionary(getattr(a, fam)),
                                                          a.DetectorParameters())
            mc, mi, _ = det.detectMarkers(gray)
            if mi is None or len(mi) < 3:
                continue
            ids = np.asarray(mi).reshape(-1)
            best = None
            for sx, sy in SIZES:
                if n_markers(sx, sy) <= ids.max():
                    continue
                for legacy in ((False, True) if sy % 2 == 0 else (False,)):
                    desc = dict(name=f"charuco_{sx}x{sy}", squares_x=sx, squares_y=sy,
                                dictionary=smallest_dictionary(fam, n_markers(sx, sy) - 1), square_length_mm=None,
                                marker_length_mm=None, legacy=legacy, ours=False)
                    d = _Detector(dict(desc, dictionary=fam))
                    cc, ci, nm = d.corners(gray, mc, mi)
                    score = 0 if cc is None else len(cc)
                    # more corners wins; on a tie the smaller board (fewer squares) wins
                    if score >= MIN_CORNERS and (best is None or score > best[0]):
                        best = (score, desc, (cc, ci, nm))
            if best is not None:
                return best[1], best[2]
            return None, (None, None, len(ids))
        return None, (None, None, 0)

    def find(self, gray, key="cam", now=None):
        now = time.monotonic() if now is None else now
        h, w = gray.shape[:2]
        if self.locked is not None:
            cc, ci, nm = self.locked.corners(gray)
        else:
            desc, (cc, ci, nm) = self._identify(gray)
            if desc is not None:
                vkey = (desc["squares_x"], desc["squares_y"], desc["dictionary"], desc["legacy"])
                self.votes[vkey] += 1
                self.found_by[vkey] = desc
                top, n = self.votes.most_common(1)[0]
                runner_up = self.votes.most_common(2)[1][1] if len(self.votes) > 1 else 0
                if n >= VOTES_TO_DECIDE and n > runner_up:
                    d = self.found_by[top]
                    self.locked = self._ours if d.get("ours") else _Detector(d)
        out = dict(found=cc is not None, markers=nm, corners=[], ids=[], still=False, speed=None,
                   board=self.board["name"] if self.board else None)
        if cc is None:
            self.last.pop(key, None)
            return out
        pts = {int(i): (float(x) / w, float(y) / h) for i, (x, y) in zip(ci, cc)}
        prev = self.last.get(key)
        if prev is not None:
            common = [i for i in pts if i in prev[1]]
            dt = now - prev[0]
            if len(common) >= MIN_CORNERS and dt > 0:
                d = np.median([np.hypot(pts[i][0] - prev[1][i][0], (pts[i][1] - prev[1][i][1]) * h / w)
                               for i in common])
                out["speed"] = round(float(d / dt), 4)
                out["still"] = bool(d / dt < STILL_SPEED)
        self.last[key] = (now, pts)
        out["corners"] = [[round(x, 4), round(y, 4)] for x, y in pts.values()]
        out["ids"] = list(pts)
        return out


def main(argv=None):
    paths = (argv if argv is not None else sys.argv[1:])
    if not paths:
        print(__doc__)
        return
    finder = BoardFinder()
    for p in paths:
        img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if img is None:
            print(f"{p}: can't read it")
            continue
        r = finder.find(img, key=str(p))
        print(f"{p}: {'board' if r['found'] else 'no board'}, {r['markers']} markers, {len(r['ids'])} corners")
    if finder.board:
        print("Board:", finder.board["name"], finder.board["dictionary"],
              "(ours)" if finder.board.get("ours") else "(not ours: measure a square)")
    elif finder.votes:
        print("Probably:", finder.found_by[finder.votes.most_common(1)[0][0]]["name"], "(need more pictures)")


if __name__ == "__main__":
    main()
