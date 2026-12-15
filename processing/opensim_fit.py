"""Fit an OpenSim skeleton to a processed recording, through Pose2Sim's kinematics step.

Triangulated points move independently, so bone lengths wobble and the elbow can bend
sideways. A skeleton fit (scaling, then inverse kinematics) holds bone lengths fixed and
keeps joints anatomical, and gives standard OpenSim joint angles (.mot).

Two steps, in two environments:

1. In mocap-process, turn our 3D points into a Pose2Sim project:

       python processing\\opensim_fit.py export "<recording>\\processed" --height 1.78 --mass 75

   This writes <recording>\\opensim\\ with pose-3d\\<name>.trc (Pose2Sim's HALPE_26 marker names,
   metres, Y up) and fit_settings.json.

2. In the Pose2Sim environment (it has OpenSim), run the fit:

       python processing\\opensim_fit.py run "<recording>\\opensim"

   Results land in <recording>\\opensim\\kinematics\\: <name>_scaled.osim (the participant's
   model) and <name>.mot (joint angles over time; open both in the OpenSim app).

Our MediaPipe layout has no top-of-head, neck, pelvis-centre or small-toe points, so the
export makes them: Neck = mid-shoulders, Hip = mid-hips, Head = mid-ears raised 12 cm along
the trunk, small toes = the toe-tip point. Wrist and forearm rotation are not fitted: the
HALPE_26 skeleton has no hand markers.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

HALPE_26 = ["Nose", "LEye", "REye", "LEar", "REar", "LShoulder", "RShoulder", "LElbow", "RElbow", "LWrist",
            "RWrist", "LHip", "RHip", "LKnee", "RKnee", "LAnkle", "RAnkle", "Head", "Neck", "Hip", "LBigToe",
            "RBigToe", "LSmallToe", "RSmallToe", "LHeel", "RHeel"]
# MediaPipe body index for each HALPE_26 marker that exists in our layout
FROM_MP = {"Nose": 0, "LEye": 2, "REye": 5, "LEar": 7, "REar": 8, "LShoulder": 11, "RShoulder": 12,
           "LElbow": 13, "RElbow": 14, "LWrist": 15, "RWrist": 16, "LHip": 23, "RHip": 24, "LKnee": 25,
           "RKnee": 26, "LAnkle": 27, "RAnkle": 28, "LHeel": 29, "RHeel": 30, "LBigToe": 31, "RBigToe": 32,
           "LSmallToe": 31, "RSmallToe": 32}
HEAD_ABOVE_EARS_M = 0.12


def to_halpe(xyz_mm, up=(0, 0, 1)):
    """(frames, 75, 3) mm, calibration frame -> (frames, 26, 3) metres, still calibration frame."""
    p = np.asarray(xyz_mm, float) / 1000.0
    out = np.full((len(p), len(HALPE_26), 3), np.nan)
    for i, name in enumerate(HALPE_26):
        if name in FROM_MP:
            out[:, i] = p[:, FROM_MP[name]]
    mid_sh = (p[:, 11] + p[:, 12]) / 2
    mid_hip = (p[:, 23] + p[:, 24]) / 2
    mid_ear = (p[:, 7] + p[:, 8]) / 2
    out[:, HALPE_26.index("Neck")] = mid_sh
    out[:, HALPE_26.index("Hip")] = mid_hip
    trunk = mid_sh - mid_hip
    norm = np.linalg.norm(trunk, axis=1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        trunk_up = np.where(norm > 0.05, trunk / norm, np.asarray(up, float))
    out[:, HALPE_26.index("Head")] = mid_ear + HEAD_ABOVE_EARS_M * trunk_up
    return out


def z_up_to_y_up(xyz):
    """OpenSim's ground has Y up: (x, y, z) -> (x, z, -y), a proper rotation of a Z-up frame."""
    return np.stack([xyz[..., 0], xyz[..., 2], -xyz[..., 1]], axis=-1)


def write_trc(path, xyz_m, fps, names=HALPE_26):
    """OpenSim .trc: one row per frame, X Y Z per marker, metres; NaN for missing."""
    n, m = xyz_m.shape[:2]
    head = ["PathFileType\t4\t(X/Y/Z)\t" + Path(path).name,
            "DataRate\tCameraRate\tNumFrames\tNumMarkers\tUnits\tOrigDataRate\tOrigDataStartFrame\tOrigNumFrames",
            "\t".join(map(str, [fps, fps, n, m, "m", fps, 1, n])),
            "Frame#\tTime\t" + "\t\t\t".join(names) + "\t\t",
            "\t\t" + "\t".join(f"X{i + 1}\tY{i + 1}\tZ{i + 1}" for i in range(m))]
    with open(path, "w", newline="") as f:
        f.write("\n".join(head) + "\n\n")
        for k in range(n):
            vals = ["NaN" if not np.isfinite(v) else f"{v:.5f}" for v in xyz_m[k].reshape(-1)]
            f.write(f"{k + 1}\t{k / fps:.5f}\t" + "\t".join(vals) + "\n")


def export(processed, height, mass, out=None):
    processed = Path(processed)
    info = json.loads((processed / "run_info.json").read_text())
    xyz = np.load(processed / "points_3d.npy")
    fps = float(info.get("fps", 30))
    up = info.get("up", [0, 0, 1])
    if not np.allclose(up, [0, 0, 1], atol=0.05):
        print("Note: this calibration has no floor (up isn't +Z); the skeleton may start tilted. "
              "Calibrate with the board on the floor for the best fit.")
    out = Path(out) if out else processed.parent / "opensim"
    (out / "pose-3d").mkdir(parents=True, exist_ok=True)
    name = f"{processed.parent.name}_{processed.name}"
    trc = out / "pose-3d" / f"{name}.trc"
    write_trc(trc, z_up_to_y_up(to_halpe(xyz, up)), fps)
    settings = {"name": name, "fps": fps, "height_m": height, "mass_kg": mass, "pose_model": "HALPE_26",
                "source": str(processed), "frames": int(len(xyz))}
    (out / "fit_settings.json").write_text(json.dumps(settings, indent=2))
    print(f"Wrote {trc}\nNext, in the Pose2Sim environment:\n  python processing\\opensim_fit.py run \"{out}\"")
    return trc


def pose2sim_config(project, settings):
    """Pose2Sim's own demo Config.toml with our settings, so every key it expects is there."""
    import toml
    import Pose2Sim
    root = Path(Pose2Sim.__file__).parent
    demos = sorted(root.glob("Demo_SinglePerson/Config.toml")) or sorted(root.rglob("Config.toml"))
    if not demos:
        raise SystemExit(f"Couldn't find a Config.toml inside {root}; is Pose2Sim installed properly?")
    cfg = toml.load(demos[0])
    cfg.setdefault("project", {})
    cfg["project"]["project_dir"] = str(Path(project).resolve())
    cfg["project"]["frame_rate"] = settings["fps"]
    cfg["project"]["participant_height"] = settings["height_m"]
    cfg["project"]["participant_mass"] = settings["mass_kg"]
    cfg["project"]["multi_person"] = False
    cfg.setdefault("pose", {})["pose_model"] = settings["pose_model"]
    kin = cfg.setdefault("kinematics", {})
    kin["use_augmentation"] = False
    kin["use_simple_model"] = kin.get("use_simple_model", True)
    return cfg


def run(project):
    project = Path(project)
    settings = json.loads((project / "fit_settings.json").read_text())
    try:
        import opensim  # noqa: F401
    except ImportError:
        raise SystemExit("This environment has no OpenSim. Use the Pose2Sim environment (see the build guide: "
                         "conda create -n pose2sim python=3.11, conda install -c opensim-org opensim, "
                         "pip install pose2sim).")
    from Pose2Sim import Pose2Sim
    import toml
    cfg = pose2sim_config(project, settings)
    (project / "Config.toml").write_text(toml.dumps(cfg))
    Pose2Sim.kinematics(cfg)
    print(f"Done. Open {project / 'kinematics'} in the OpenSim app: the *_scaled.osim model and the .mot motion.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("processed")
    e.add_argument("--height", type=float, required=True, help="participant height in metres")
    e.add_argument("--mass", type=float, default=70.0, help="kg (only matters for forces)")
    e.add_argument("--out")
    r = sub.add_parser("run")
    r.add_argument("project")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        return export(a.processed, a.height, a.mass, a.out)
    return run(a.project)


if __name__ == "__main__":
    sys.exit(main() and 0)
