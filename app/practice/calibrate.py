import sys
from pathlib import Path
folder = Path(sys.argv[1])
floor = "--floor" in sys.argv
(folder / "camera_calibration.toml").write_text("[cam_0]\nname = \"cam1\"\n")
print(f"Calibrating 2 cameras (cam1, cam2) from {folder.name}, board charuco_7x5_80mm")
print("Leftover error per camera (pixels, RMS). Under 1 px is good, 1-2 px usable, over 2 px: record again.")
print("  cam1      0.91 px   board in 270 views")
print("  cam2      1.02 px   board in 240 views")
print("Board squares measured in 3D: 80.1 mm (SD 0.7 mm, 9000 pairs of corners); true size 80.0 mm.")
if floor:
    print("  coordinates: the table is the reference (board lying flat at 3.0 s, seen by cam2)")
    print("Camera positions (mm) and distances between cameras:")
    print("  cam1     at (   1423,   -1552,    1152)")
    print("  cam2     at (   -672,   -1544,    1164)")
if "--compare" in sys.argv:
    print("Compared with camera_calibration.toml (camera 1 as the reference in both):")
    print("  cam2: turned 0.07 deg, moved 2 mm")
print(f"Saved {folder / 'camera_calibration.toml'}")
