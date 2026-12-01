"""Render a demo video of a processed recording: each camera with what MediaPipe found and
the 3D skeleton projected back onto it, a 3D view, and a timeline of tracking quality.

    python processing\\make_demo_video.py "<recording>\\processed" [--start S --end S]

(process_recording.py --demo runs this for you.) The viewer (viewer.html) is better for
exploring; this is for showing people: a 1920x1080 MP4 you can put in slides or email.

  top row        each camera. Coloured lines and dots: what MediaPipe found in that camera
                 (blue = right side, red = left side; hands brighter). White rings: the 3D
                 skeleton projected back into that camera. Rings on the dots = the cameras
                 agree. Rings drifting off = calibration or tracking disagreement. Dots with
                 no rings = that part couldn't be built in 3D.
  bottom left    the 3D skeleton (filtered), viewed from the front at an angle, with the last
                 second of each wrist's path; in grey behind it, the skeleton before filtering.
  bottom right   what each camera sees right now, the arm reprojection error, and a timeline
                 of the whole clip: green = hand seen by 2+ cameras, orange = only one, dark = none.

Saved as <processed>\\demo.mp4 (or demo_<start>-<end>s.mp4). Needs FFmpeg on the PATH.
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402
import triangulate as tri  # noqa: E402
from keypoints import BODY_LINKS, HAND_LINKS, LEG_LINKS, LH0, RH0  # noqa: E402

W, H = 1920, 1080
PW, PH = 960, 540
FPS = 30

RIGHT, LEFT, CENTER = (235, 150, 40), (70, 70, 235), (200, 200, 200)        # BGR
R_HAND, L_HAND = (255, 220, 80), (80, 170, 255)
GOOD, PART, NONE = (90, 190, 60), (40, 160, 245), (60, 60, 60)
INK, MUTED, BG = (235, 235, 235), (150, 150, 150), (24, 24, 24)

BODY, LEGS, HAND = BODY_LINKS, LEG_LINKS, HAND_LINKS
ARM = [11, 12, 13, 14, 15, 16]
BODY_SHOWN = sorted({p for a, b, _ in BODY for p in (a, b)})


def side_color(s):
    return {"r": RIGHT, "l": LEFT, "c": CENTER}[s]


def project(points, cam):
    return tri.project(np.asarray(points, float), cam)


def text(img, s, org, scale=0.6, color=INK, thick=1):
    cv2.putText(img, s, (org[0] + 1, org[1] + 1), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick, cv2.LINE_AA)
    cv2.putText(img, s, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def dot(img, center, color, r=7):
    cv2.circle(img, center, r, color, -1, cv2.LINE_AA)


def ok_pt(p):
    return np.isfinite(p).all()


def ip(p, s=1.0):
    return int(round(p[0] * s)), int(round(p[1] * s))


def draw_camera(frame, d2, reproj, scale):
    """Draw one camera's 2D detections (lines + dots) and the reprojected 3D (rings)."""
    for a, b, s in BODY:
        if ok_pt(d2[a]) and ok_pt(d2[b]):
            col = side_color(s) if (a, b) not in LEGS else tuple(int(c * 0.45) for c in side_color(s))
            cv2.line(frame, ip(d2[a], scale), ip(d2[b], scale), col, 2, cv2.LINE_AA)
    for h0, col in ((RH0, R_HAND), (LH0, L_HAND)):
        for a, b in HAND:
            if ok_pt(d2[h0 + a]) and ok_pt(d2[h0 + b]):
                cv2.line(frame, ip(d2[h0 + a], scale), ip(d2[h0 + b], scale), col, 1, cv2.LINE_AA)
    for i in BODY_SHOWN:
        if ok_pt(d2[i]):
            cv2.circle(frame, ip(d2[i], scale), 3, INK, -1, cv2.LINE_AA)
    for i in list(range(RH0, RH0 + 21)) + list(range(LH0, LH0 + 21)):
        if ok_pt(d2[i]):
            cv2.circle(frame, ip(d2[i], scale), 2, R_HAND if i < LH0 else L_HAND, -1, cv2.LINE_AA)
    for i in BODY_SHOWN + list(range(RH0, RH0 + 21)) + list(range(LH0, LH0 + 21)):
        if ok_pt(reproj[i]):
            cv2.circle(frame, ip(reproj[i], scale), 5 if i < RH0 else 3, (255, 255, 255), 1, cv2.LINE_AA)


class View3D:
    """A fixed virtual camera in front of the person, a little to the side and above."""

    def __init__(self, xyz, up, size):
        self.W, self.H = size
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            mid_sh = np.nanmedian((xyz[:, 11] + xyz[:, 12]) / 2, axis=0)
            lat = np.nanmedian(xyz[:, 11] - xyz[:, 12], axis=0)         # person's right -> left
        up = up / np.linalg.norm(up)
        lat = lat - up * lat.dot(up)
        lat /= np.linalg.norm(lat)
        fwd = np.cross(lat, up)                                          # the way the person faces
        self.center = mid_sh - up * 200
        yaw, dist = np.radians(35), 2400.0
        eye = self.center + dist * (np.cos(yaw) * fwd + np.sin(yaw) * lat) + up * dist * 0.3
        f = self.center - eye
        self.f = f / np.linalg.norm(f)
        self.r = np.cross(self.f, up)
        self.r /= np.linalg.norm(self.r)
        self.d = np.cross(self.f, self.r)
        self.eye, self.focal = eye, 1.25 * self.H * 540 / 540

    def __call__(self, P):
        v = np.atleast_2d(P) - self.eye
        z = v @ self.f
        return np.c_[self.focal * (v @ self.r) / z + self.W / 2, self.focal * (v @ self.d) / z + self.H / 2 + 20]

    def scale_bar(self, img):
        px = int(self.focal * 500 / np.linalg.norm(self.center - self.eye))
        y = self.H - 30
        cv2.line(img, (30, y), (30 + px, y), MUTED, 2)
        text(img, "50 cm", (30, y - 8), 0.5, MUTED)


def draw_3d(panel, view, pts, r_ok, l_ok, trails, ghost=None):
    if ghost is not None:
        for a, b, s in BODY:
            if (a, b) in LEGS or a < 11:
                continue
            pa, pb = view(ghost[a])[0], view(ghost[b])[0]
            if ok_pt(pa) and ok_pt(pb):
                cv2.line(panel, ip(pa), ip(pb), (110, 110, 110), 1, cv2.LINE_AA)
    for a, b, s in BODY:
        if (a, b) in LEGS or a < 11:
            continue
        pa, pb = view(pts[a])[0], view(pts[b])[0]
        if ok_pt(pa) and ok_pt(pb):
            cv2.line(panel, ip(pa), ip(pb), side_color(s), 4, cv2.LINE_AA)
    head = view(pts[0])[0]
    if ok_pt(head):
        cv2.circle(panel, ip(head), 22, CENTER, 2, cv2.LINE_AA)
    for h0, ok, col in ((RH0, r_ok, R_HAND), (LH0, l_ok, L_HAND)):
        if not ok:
            continue
        p = view(pts[h0:h0 + 21])
        for a, b in HAND:
            if ok_pt(p[a]) and ok_pt(p[b]):
                cv2.line(panel, ip(p[a]), ip(p[b]), col, 2, cv2.LINE_AA)
    for trail, col in ((trails[0], RIGHT), (trails[1], LEFT)):
        q = [ip(v) for v in view(np.array(trail)) if ok_pt(v)] if trail else []
        for k in range(1, len(q)):
            cv2.line(panel, q[k - 1], q[k], tuple(int(c * (0.3 + 0.7 * k / len(q))) for c in col), 2, cv2.LINE_AA)
    for i in (11, 12, 13, 14, 15, 16, 23, 24):
        v = view(pts[i])[0]
        if ok_pt(v):
            cv2.circle(panel, ip(v), 5, INK, -1, cv2.LINE_AA)


def timeline_image(r_state, l_state, arm_err, width, cams):
    """Whole-clip strip: two hand rows (both / one / no camera) and arm error per camera."""
    n, ww = len(r_state), width - 80
    img = np.full((190, width, 3), BG, np.uint8)
    spans = [(int(x * n / ww), max(int((x + 1) * n / ww), int(x * n / ww) + 1)) for x in range(ww)]
    for row, (state, label) in enumerate(((r_state, "R hand"), (l_state, "L hand"))):
        y0 = 22 + row * 34
        text(img, label, (0, y0 + 18), 0.5, MUTED)
        for x, (a, b) in enumerate(spans):
            v = np.bincount(state[a:b], minlength=3).argmax()
            cv2.line(img, (80 + x, y0), (80 + x, y0 + 24), (NONE, PART, GOOD)[v], 1)
    y_top, y_bot = 96, 180
    text(img, "arm err", (0, y_top + 30), 0.5, MUTED)
    text(img, "0-20 px", (0, y_top + 50), 0.4, MUTED)
    cv2.rectangle(img, (80, y_top), (width - 1, y_bot), (50, 50, 50), 1)
    colors = [(200, 200, 200), (120, 220, 120), (220, 130, 220), (120, 180, 230)]
    for c in range(arm_err.shape[0]):
        pts = []
        for x, (a, b) in enumerate(spans):
            seg = arm_err[c, a:b]
            if np.isfinite(seg).any():
                v = np.nanmedian(seg)
                pts.append((80 + x, int(y_bot - min(v, 20) / 20 * (y_bot - y_top))))
        for k in range(1, len(pts)):
            cv2.line(img, pts[k - 1], pts[k], colors[c % 4], 1, cv2.LINE_AA)
        text(img, cams[c], (width - 70, y_top + 16 + 16 * c), 0.4, colors[c % 4])
    return img


def open_writer(path):
    if not shutil.which("ffmpeg"):
        raise SystemExit("FFmpeg not found on the PATH. Install it (README, Getting started), reopen the prompt and try again.")
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    codec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p"] if "libx264" in encoders \
        else ["-c:v", "mpeg4", "-q:v", "3"]
    return subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", *codec, "-movflags", "+faststart", str(path)],
                            stdin=subprocess.PIPE)


def make_demo(processed, recording=None, start=None, end=None, out=None, ghost=True):
    processed = Path(processed)
    info = json.loads((processed / "run_info.json").read_text())
    recording = Path(recording or info["recording"])
    d2 = np.load(processed / "keypoints_2d.npy", mmap_mode="r")
    X = np.load(processed / "points_3d.npy").astype(float)
    Xraw = np.load(processed / "points_3d_raw.npy").astype(float) if ghost else None
    rep = np.load(processed / "reprojection_error.npy", mmap_mode="r")
    cal = tri.load_cameras(processed / "calibration.toml")
    names = info["cameras"]
    n_cams, n = d2.shape[0], d2.shape[1]
    with open(processed / "frame_times.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    secs = np.array([float(r["seconds"]) for r in rows])
    clocks = [r["clock_time"][:8] for r in rows]
    picks = {lb: [int(r[f"{lb}_frame"]) for r in rows] for lb in names}
    meta, cams = session_io.load_session(recording)
    cams = {c["label"]: c for c in cams}
    up = np.array(info.get("up") or tri.estimate_up(cal), float)

    i0 = 0 if start is None else int(np.searchsorted(secs, start))
    i1 = n if end is None else int(np.searchsorted(secs, end))
    if i1 <= i0:
        raise SystemExit(f"Nothing between {start} and {end} s (this run covers {secs[0]:.0f}-{secs[-1]:.0f} s).")

    seen = ~np.isnan(np.asarray(d2[:, i0:i1, :75, 0]))
    r_cnt = seen[:, :, RH0:RH0 + 21].any(2).sum(0)
    l_cnt = seen[:, :, LH0:LH0 + 21].any(2).sum(0)
    r_state = np.where(r_cnt >= 2, 2, np.where(r_cnt > 0, 1, 0))
    l_state = np.where(l_cnt >= 2, 2, np.where(l_cnt > 0, 1, 0))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        arm_err = np.nanmedian(np.asarray(rep[:, i0:i1][:, :, ARM]), axis=2)
    r3 = np.isfinite(X[i0:i1, RH0:RH0 + 21]).all(-1).mean(1) > 0.5
    l3 = np.isfinite(X[i0:i1, LH0:LH0 + 21]).all(-1).mean(1) > 0.5
    strip = timeline_image(r_state, l_state, arm_err, PW - 40, names)

    # layout: cameras across the top half, 3D bottom left, information bottom right
    tile_w = W // max(n_cams, 2)
    tile_h = min(PH, tile_w * 9 // 16)
    view = View3D(X, up, (PW, PH))

    if out is None:
        part = "" if start is None and end is None else f"_{secs[i0]:.0f}-{secs[i1 - 1]:.0f}s"
        out = processed / f"demo{part}.mp4"
    out = Path(out)
    readers = [session_io.FrameReader(cams[lb]) for lb in names]
    writer = open_writer(out)
    trails = ([], [])
    print(f"Rendering {i1 - i0} frames ({(i1 - i0) / FPS:.0f} s) -> {out}")
    try:
        for k, i in enumerate(range(i0, i1)):
            canvas = np.full((H, W, 3), BG, np.uint8)
            for c, lb in enumerate(names):
                frame = readers[c].image(picks[lb][i], reduce=2 if tile_w <= 960 else 1)
                if frame is None:
                    frame = np.zeros((540, 960, 3), np.uint8)
                s = tile_w / frame.shape[1]
                frame = cv2.resize(frame, (tile_w, int(round(frame.shape[0] * s))), interpolation=cv2.INTER_AREA)
                frame = cv2.addWeighted(frame, 0.8, np.zeros_like(frame), 0.2, 0)
                full = tile_w / cal[c]["size"][0]
                draw_camera(frame, np.asarray(d2[c, i, :75, :2]), project(X[i, :75], cal[c]), full)
                arms_c, r_c, l_c = seen[c, k, ARM].all(), seen[c, k, RH0:RH0 + 21].any(), seen[c, k, LH0:LH0 + 21].any()
                cv2.rectangle(frame, (0, 0), (tile_w, 34), (0, 0, 0), -1)
                text(frame, lb, (10, 24), 0.7, INK, 2)
                x = 90
                for label, ok_ in (("arms", arms_c), ("R hand", r_c), ("L hand", l_c)):
                    dot(frame, (x, 17), GOOD if ok_ else (60, 60, 200))
                    text(frame, label, (x + 12, 23), 0.55)
                    x += 30 + 11 * len(label)
                e = arm_err[c, k]
                if tile_w >= 900:
                    text(frame, f"arm error {e:4.1f} px" if np.isfinite(e) else "arm error  --", (tile_w - 190, 23), 0.55)
                h = min(frame.shape[0], tile_h)
                y = (PH - h) // 2
                canvas[y:y + h, c * tile_w:c * tile_w + tile_w] = frame[:h]

            panel = np.full((PH, PW, 3), (32, 32, 32), np.uint8)
            for side, j in ((0, 16), (1, 15)):
                trails[side].append(X[i, j].copy())
                del trails[side][:-FPS]
            draw_3d(panel, view, X[i], r3[k], l3[k], trails, None if Xraw is None else Xraw[i])
            text(panel, "3D skeleton (filtered)" + ("; grey: before filtering" if ghost else ""), (14, 28), 0.65, INK, 2)
            text(panel, "hands drawn when they could be built in 3D", (14, 52), 0.5, MUTED)
            view.scale_bar(panel)
            canvas[PH:H, 0:PW] = panel

            panel = np.full((PH, PW, 3), BG, np.uint8)
            text(panel, recording.name, (20, 32), 0.6, INK, 2)
            text(panel, f"t = {secs[i]:6.1f} s   {clocks[i]}", (20, 64), 0.8, INK, 2)
            text(panel, "Seen by 2+ cameras (needed for 3D):", (20, 104), 0.55, MUTED)
            x = 30
            for label, st in (("arms", 2 if seen[:, k, ARM].all(1).sum() >= 2 else (1 if seen[:, k, ARM].all(1).any() else 0)),
                              ("right hand", r_state[k]), ("left hand", l_state[k])):
                dot(panel, (x, 132), (NONE, PART, GOOD)[st], 9)
                text(panel, label + ("" if st == 2 else " (one camera)" if st == 1 else " (none)"), (x + 16, 139), 0.6)
                x += 270
            text(panel, "Rings on the camera views = 3D skeleton projected back;", (20, 186), 0.5, MUTED)
            text(panel, "rings on the dots = the cameras agree.", (20, 208), 0.5, MUTED)
            y0 = PH - strip.shape[0] - 30
            panel[y0:y0 + strip.shape[0], 20:20 + strip.shape[1]] = strip
            cx = 20 + 80 + int(k / max(1, i1 - i0 - 1) * (strip.shape[1] - 81))
            cv2.line(panel, (cx, y0 + 16), (cx, y0 + strip.shape[0] - 6), (255, 255, 255), 1)
            text(panel, "timeline: green 2+ cameras, orange one, dark none", (20, y0 - 8), 0.5, MUTED)
            canvas[PH:H, PW:W] = panel
            cv2.line(canvas, (PW, PH), (PW, H), (60, 60, 60), 1)
            cv2.line(canvas, (0, PH), (W, PH), (60, 60, 60), 1)

            writer.stdin.write(canvas.tobytes())
            if k % 900 == 0 and k:
                print(f"  {k}/{i1 - i0} frames", flush=True)
    finally:
        writer.stdin.close()
        writer.wait()
        for r in readers:
            r.close()
    if writer.returncode:
        raise SystemExit("FFmpeg failed to write the video.")
    print(f"Done: {out}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("processed", help="the processed folder made by process_recording.py, or the recording's label")
    ap.add_argument("--recording", type=Path, help="the recording folder, if it has moved")
    ap.add_argument("--start", type=float, help="seconds from the start of the recording")
    ap.add_argument("--end", type=float)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--no-ghost", action="store_true", help="don't draw the unfiltered skeleton in grey")
    a = ap.parse_args(argv)
    make_demo(session_io.find_processed(a.processed), a.recording, a.start, a.end, a.out, ghost=not a.no_ghost)


if __name__ == "__main__":
    main()
