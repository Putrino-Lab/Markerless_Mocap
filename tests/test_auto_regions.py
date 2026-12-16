"""processing/auto_regions.py: the boxes suggested from where MediaPipe found the participant.
MediaPipe itself is replaced by a stand-in that reports a made-up body."""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "processing"))
sys.path.insert(0, str(ROOT / "tests"))
import auto_regions  # noqa: E402
from synth import write_recording  # noqa: E402


def body(cx, cy, sw=100.0, reach=0.0, vis=0.9):
    """A person facing the camera: shoulders sw apart around (cx, cy), the right hand reaching out by `reach`."""
    d = np.zeros((33, 3), np.float32)
    d[:, 2] = vis
    d[:, :2] = (cx, cy + 60)                       # anything not set: near the middle of the trunk
    d[0, :2] = (cx, cy - 70)                       # nose
    d[2, :2], d[5, :2] = (cx + 15, cy - 80), (cx - 15, cy - 80)                       # eyes
    d[11, :2], d[12, :2] = (cx + sw / 2, cy), (cx - sw / 2, cy)                         # shoulders
    d[13, :2], d[14, :2] = (cx + sw / 2 + 10, cy + 90), (cx - sw / 2 - 10 - reach / 2, cy + 90)
    d[15, :2], d[16, :2] = (cx + sw / 2 + 10, cy + 170), (cx - sw / 2 - 10 - reach, cy + 170)
    for i in (17, 19, 21):
        d[i, :2] = d[15, :2] + (0, 20)
    for i in (18, 20, 22):
        d[i, :2] = d[16, :2] + (-10, 20)
    d[23, :2], d[24, :2] = (cx + 40, cy + 220), (cx - 40, cy + 220)                     # hips
    d[25, :2], d[26, :2] = (cx + 45, cy + 330), (cx - 45, cy + 330)                     # knees
    d[27:, :2] = (cx, cy + 600)                                                         # feet: left out
    return d


def test_the_box_goes_round_the_farthest_reach_and_leaves_the_therapist_out():
    frames = [body(600, 300, reach=r) for r in (0, 40, 120, 260, 80)]
    frames += [body(1500, 280, sw=110)] * 2 + [None]           # MediaPipe followed the PT twice; nobody once
    keep, width = auto_regions.participant(frames)
    assert len(keep) == 5 and width == 100
    box = auto_regions.box_around(keep, width, (1920, 1080))
    x0, y0, x1, y1 = box
    far_right_hand = 600 - 50 - 10 - 260 - 10                     # the farthest reach, to the picture's left
    assert x0 == int(far_right_hand - 35) and x0 < far_right_hand   # past the reach by the margin
    assert y0 == int(300 - 80 - 60) and y1 == int(np.ceil(300 + 330 + 30))     # above the eyes, below the knees
    assert x1 < 1500 - 55                                          # the PT stays outside
    small = auto_regions.box_around([body(30, 40)], 100, (640, 360))
    assert small[0] == 0 and small[1] == 0                         # kept inside the picture
    assert auto_regions.participant([None, None]) == ([], None)


def test_spread():
    assert auto_regions.spread(100, 5) == [0, 25, 50, 74, 99]
    assert auto_regions.spread(3, 16) == [0, 1, 2] and auto_regions.spread(0, 4) == []


class StandIn:
    """Reports the made-up body; its right hand reaches farther in the brighter frames."""
    calls = 0

    def find(self, bgr):
        StandIn.calls += 1
        level = float(bgr.mean())
        if level < 5:
            return None                                            # a black frame: nobody there
        h, w = bgr.shape[:2]
        return body(w / 2, h / 3, sw=60, reach=level)

    def close(self):
        pass


def test_suggest_from_two_takes(tmp_path, monkeypatch, capsys):
    takes = []
    for t in range(2):
        frames = [[np.full((360, 640, 3), (0 if i == 0 else 20 + 10 * i + 40 * t), np.uint8) for i in range(10)]
                  for _ in range(2)]
        times = [[1_000_000 + 33_333 * i for i in range(10)] for _ in range(2)]
        takes.append(write_recording(tmp_path / f"take{t}", ["cam1", "cam2"], frames, times, [(640, 360)] * 2))
    listing = tmp_path / "takes.txt"
    listing.write_text("\n".join(map(str, takes)))
    monkeypatch.setattr(auto_regions, "PoseFinder", StandIn)
    assert auto_regions.main([str(takes[1]), "--takes-file", str(listing), "--per-take", "4"]) == 0
    out = capsys.readouterr().out
    assert StandIn.calls == 2 * 2 * 4
    lines = [ln for ln in out.splitlines() if ln.startswith("BOX ")]
    assert [ln.split()[1] for ln in lines] == ["cam1", "cam2"] and lines[0].endswith("from 6 of 8 frames")   # the black frames: nobody
    data = json.loads((takes[1] / "regions_suggested.json").read_text())
    box = data["regions"]["cam1"]
    farthest = 320 - 30 - 10 - (20 + 90 + 40) - 10                 # the brightest frame of take 2
    assert abs(box[0] - (farthest - 0.35 * 60)) <= 2 and box[2] <= 640 and box[3] == 360
    assert data["frames"]["cam1"] == [6, 8] and data["sizes"]["cam1"] == [640, 360] and data["takes"] == 2
    assert 0 < len(data["points"]["cam1"]) <= auto_regions.MAX_POINTS
    assert not (takes[0] / "regions_suggested.json").exists()      # written with the take given only
    assert not (takes[1] / "regions.json").exists()                # nothing used until saved in the app
