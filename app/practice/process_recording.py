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
(out / "viewer.html").write_text("<html><body style='background:#111315;color:#e6e8ec;font-family:Segoe UI,sans-serif;padding:24px'>"
                                  "<h1>Practice mode</h1><p>A real session shows the camera videos with tracking, the 3D skeleton "
                                  "and the joint angles here.</p></body></html>")
(out / "summary.txt").write_text("summary\n")
rows = ["frame,R_arm_3d,L_arm_3d"] + [f"{i},{int(i % 10 != 0)},{int(i % 4 != 0)}" for i in range(100)]
(out / "quality.csv").write_text("\n".join(rows) + "\n")
cols = ["R_elbow_flexion_deg", "L_elbow_flexion_deg", "R_shoulder_elevation_deg", "L_shoulder_elevation_deg"]
lines = ["frame,seconds,clock_time," + ",".join(cols)]
for i in range(30):
    lines.append(f"{i},{i / 30:.3f},practice," + ",".join(f"{40 + 30 * (i / 30) + 5 * j:.1f}" for j in range(len(cols))))
(out / "angles.csv").write_text("\n".join(lines) + "\n")
(out / "run_info.json").write_text('{"practice": true}')
print(f"Saved {out}")
