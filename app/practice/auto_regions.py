"""Practice stand-in for processing/auto_regions.py: the pretend cameras show no person, so
this suggests a box in the middle of each picture (with dots where hands would have been)."""
import json
import sys
import time
from pathlib import Path

folder = Path(sys.argv[1])
meta = json.loads((folder / "session.json").read_text())
regions, frames, sizes, points = {}, {}, {}, {}
for i, cam in enumerate(meta["cameras"]):
    w, h = cam["profile"]["width"], cam["profile"]["height"]
    box = [int(w * (0.18 + 0.03 * i)), int(h * 0.04), int(w * (0.80 + 0.03 * i)), int(h * 0.97)]
    regions[cam["label"]], frames[cam["label"]], sizes[cam["label"]] = box, [15, 16], [w, h]
    points[cam["label"]] = [[int(box[0] + (box[2] - box[0]) * (0.1 + 0.08 * k)), int(h * (0.35 + 0.02 * (k % 5)))]
                            for k in range(11)]
    print("BOX %s %d %d %d %d from 15 of 16 frames" % ((cam["label"],) + tuple(box)))
(folder / "regions_suggested.json").write_text(json.dumps(
    {"regions": regions, "frames": frames, "sizes": sizes, "points": points, "takes": 1,
     "made": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": "practice: made up, no MediaPipe"}, indent=1))
print(f"Suggested boxes written to {folder / 'regions_suggested.json'} (practice). Check them, then Save boxes.")
