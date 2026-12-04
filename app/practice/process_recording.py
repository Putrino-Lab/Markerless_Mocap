import sys, time
from pathlib import Path
folder = Path(sys.argv[1])
assert sys.argv[2] == "--calibration" and Path(sys.argv[3]).exists(), sys.argv
assert (folder / "regions.json").exists(), "no boxes"
out = folder / "processed"
out.mkdir(exist_ok=True)
print("[1/6] Lining up the cameras in time")
print("[2/6] 2D points in each camera")
for k in (100, 500, 1000):
    print(f"  cam1: {k}/1000 frames (6.4 per s, about {3 - k // 400} min left)")
    print(f"  cam2: {k}/1000 frames (6.3 per s, about {3 - k // 400} min left)")
    time.sleep(0.3)
print("[3/6] 3D points")
(out / "viewer.html").write_text("<html><body><h1>Practice mode</h1><p>A real session shows the camera videos with tracking, the 3D skeleton and the joint angles here.</p></body></html>")
(out / "summary.txt").write_text("summary\n")
rows = ["frame,R_arm_3d,L_arm_3d"] + [f"{i},{int(i % 10 != 0)},{int(i % 4 != 0)}" for i in range(100)]
(out / "quality.csv").write_text("\n".join(rows) + "\n")
print(f"Saved {out}")
