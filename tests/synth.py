"""Synthetic recordings, cameras and movement for the tests (no hardware, no real data)."""
import csv
import json
from pathlib import Path

import cv2
import numpy as np

CSV_FIELDS = ["frame", "device_index", "timestamp_us", "system_timestamp_us", "global_timestamp_us",
              "host_time_ns", "byte_offset", "byte_length"]


def look_at_cameras(n=3, radius=1800.0, height=-400.0, f=600.0, size=(640, 360), seed=0, spread=110):
    """n cameras on an arc in front of the origin, looking at it (mm; y is down, like OpenCV)."""
    rng = np.random.default_rng(seed)
    cams = []
    for i in range(n):
        a = np.radians(-spread / 2 + spread * i / max(n - 1, 1))
        C = np.array([radius * np.sin(a), height - 100 * (i % 2), -radius * np.cos(a)])
        z = -C / np.linalg.norm(C)
        x = np.cross([0, 1, 0], z)
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        R = np.stack([x, y, z])
        t = -R @ C
        K = np.array([[f + 10 * i, 0, size[0] / 2 + 3 * i], [0, f + 10 * i, size[1] / 2 - 2 * i], [0, 0, 1.0]])
        D = np.array([0.02 * rng.uniform(-1, 1), -0.01, 0.0, 0.0, 0.0])
        cams.append(dict(name=f"cam{i + 1}", K=K, D=D, R=R, rvec=cv2.Rodrigues(R)[0].ravel(), t=t, size=list(size)))
    return cams


def write_recording(folder, labels, frames, times_us, sizes, intrinsics=None, fps=30):
    """A recording folder in record_session.py's format. frames[c] is a list of BGR images or JPEG bytes."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    meta = {"label": "synthetic", "started_at": "2026-11-30T12:00:00", "duration_s": len(times_us[0]) / fps,
            "stop_reason": "finished", "cameras": []}
    for c, label in enumerate(labels):
        name = f"{label}_SYN{c:04d}"
        offset = 0
        with open(folder / f"{name}.mjpeg", "wb") as v, open(folder / f"{name}_frames.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(CSV_FIELDS)
            for i, img in enumerate(frames[c]):
                jpg = img if isinstance(img, bytes) else cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
                v.write(jpg)
                w.writerow([i, i, times_us[c][i], times_us[c][i], "", times_us[c][i] * 1000, offset, len(jpg)])
                offset += len(jpg)
        cam = {"label": label, "serial": f"SYN{c:04d}", "kind": "simulated", "model": "synthetic", "sync_mode": "STANDALONE",
               "profile": {"width": sizes[c][0], "height": sizes[c][1], "fps": fps, "format": "MJPG"},
               "frames_written": len(frames[c]), "video_file": f"{name}.mjpeg", "frames_csv": f"{name}_frames.csv",
               "factory_color_intrinsics": None}
        if intrinsics is not None:
            K, D = intrinsics[c]
            cam["factory_color_intrinsics"] = {
                "width": sizes[c][0], "height": sizes[c][1], "fx": K[0, 0], "fy": K[1, 1], "cx": K[0, 2], "cy": K[1, 2],
                "distortion": dict(zip(("k1", "k2", "p1", "p2", "k3"), map(float, D)))}
        meta["cameras"].append(cam)
    (folder / "session.json").write_text(json.dumps(meta, indent=2))
    return folder


def blank_jpeg(size=(64, 36)):
    return cv2.imencode(".jpg", np.zeros((size[1], size[0], 3), np.uint8))[1].tobytes()


def moving_body(n_frames, fps=30, seed=0):
    """(n_frames, 75, 3) mm: a seated person facing the cameras (towards -z), reaching with the
    right arm (elbow bending 30-110 deg at 0.5 Hz) and opening and closing the right hand.
    Returns (xyz, true right elbow flexion in degrees)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n_frames) / fps
    X = np.full((n_frames, 75, 3), np.nan)
    up = np.array([0, -1.0, 0])                       # y is down
    left = np.array([1.0, 0, 0])                      # the person's left is +x when facing -z
    fwd = np.array([0, 0, -1.0])
    R_sh, L_sh = np.array([-190.0, -300, 0]), np.array([190.0, -300, 0])
    R_hip, L_hip = np.array([-150.0, 200, 30]), np.array([150.0, 200, 30])
    flex = 70 + 40 * np.sin(2 * np.pi * 0.5 * t)       # right elbow flexion, deg
    upper, fore = 280.0, 260.0
    X[:, 12], X[:, 11], X[:, 24], X[:, 23] = R_sh, L_sh, R_hip, L_hip
    # right arm: upper arm hangs forward-down at 40 deg from the trunk, forearm bends in the sagittal plane
    a = np.radians(40)
    u_dir = -up * np.cos(a) + fwd * np.sin(a)
    X[:, 14] = R_sh + upper * u_dir
    rad = np.radians(flex)
    # forearm: rotate u_dir towards +fwd/+up by the flexion angle within the plane of u_dir and fwd
    perp = np.cross(left, u_dir)                       # in the sagittal plane, at right angles to u_dir
    perp = perp if perp @ fwd > 0 else -perp
    f_dir = np.cos(rad)[:, None] * u_dir + np.sin(rad)[:, None] * perp
    X[:, 16] = X[:, 14] + fore * f_dir
    # left arm resting
    X[:, 13] = L_sh + upper * (-up)
    X[:, 15] = X[:, 13] + fore * fwd
    # head and other body points: fixed offsets
    for p in list(range(0, 11)):
        X[:, p] = np.array([rng.uniform(-60, 60), -480 + rng.uniform(-40, 40), rng.uniform(-80, -20)])
    for p, base in ((17, 15), (19, 15), (21, 15), (18, 16), (20, 16), (22, 16)):
        X[:, p] = X[:, base] + rng.uniform(-40, 40, 3)
    for p in range(25, 33):
        X[:, p] = np.array([0, 450.0, -200]) + rng.uniform(-150, 150, 3)
    # hands: a flat hand in front of each wrist, fingers curling with a 1 Hz rhythm (right)
    for first, wrist, curl in ((33, 16, 0.5 + 0.5 * np.sin(2 * np.pi * t)), (54, 15, np.zeros(n_frames))):
        d = f_dir if first == 33 else fwd[None].repeat(n_frames, 0)
        side = np.cross(d, up)
        side /= np.linalg.norm(side, axis=1, keepdims=True)
        X[:, first] = X[:, wrist]
        for finger, k0 in enumerate((1, 5, 9, 13, 17)):
            off = (finger - 2) * 18.0
            base = X[:, wrist] + d * 80 + side * off
            if finger == 0:
                base = X[:, wrist] + d * 30 + side * -35
            X[:, first + k0] = base
            seg = d
            for j in range(1, 4):
                bend = np.radians(30 * curl)[:, None] * j
                seg = np.cos(bend) * d + np.sin(bend) * (-up)[None]
                X[:, first + k0 + j] = X[:, first + k0 + j - 1] + seg * 25
    return X, flex
