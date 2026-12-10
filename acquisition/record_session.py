"""Record colour video from every connected camera at the same time.

Works with Orbbec Femto Mega and Azure Kinect DK cameras together. Each camera's
JPEG frames are saved exactly as the camera sends them (no re-encoding, so no
quality loss and little CPU), with a CSV of every frame's timestamps. Check a
recording with check_session.py.

Run from the repo root in the Miniforge Prompt:
    conda activate mocap-capture
    python acquisition\\record_session.py --label arat
    python acquisition\\record_session.py --label calib-start --seconds 60

Press q or Esc in the preview window to stop (Ctrl+C works too).

Options:
    --aim              live preview of every camera for aiming them; records nothing
    --seconds N        stop after N seconds (default: until you press q)
    --width/--height/--fps   colour mode, default 1920x1080 at 30 fps
    --no-kinect / --no-orbbec   leave one camera type out
    --simulate N       N pretend cameras, for testing without hardware
    --stop-file PATH   stop cleanly when this file appears (the app's Stop button)
    --list-profiles    show each Orbbec camera's colour modes
    --trigger auto     hardware sync from the Arduino trigger box (or --trigger COM5).
                       Set the cameras to follow it first: configure_sync.py arduino.
                       The cameras start first and wait; then the Arduino starts pulsing,
                       so every camera's frame k is the same moment.

Recordings go to Documents\\mocap-work\\recordings\\<date>_<time>_<label>\\ on the
laptop's own drive. Recording to a flash drive is refused unless you add
--allow-removable: a USB drive that drops out mid-session loses the recording.
"""
import argparse
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from camera_base import CameraStartError, slow_usb
from cameras import DEFAULT_RECORDINGS_DIR

WINDOW = "Recording preview (q or Esc to stop)"
MB_PER_SECOND_PER_CAMERA = 4.0          # 1080p MJPG measured on Femto Mega: about 3.5-4 MB/s


def find_cameras(args):
    """Open every camera that's connected. Returns (cameras, things to keep alive)."""
    cams, keep = [], []
    if args.simulate:
        from simulated_camera import SimulatedCamera
        cams += [SimulatedCamera(i + 1, fps=args.fps, start_delay_s=0.05 * i) for i in range(args.simulate)]
        return cams, keep

    if not args.no_orbbec:
        try:
            from orbbec_camera import OrbbecCamera, OrbbecContext, list_profiles
        except ImportError:
            print("Note: pyorbbecsdk isn't installed in this environment, so no Orbbec cameras.")
        else:
            octx = OrbbecContext()
            keep.append(octx)
            if args.list_profiles:
                list_profiles(octx)
                raise SystemExit(0)
            cams += [OrbbecCamera(octx, i, args.width, args.height, args.fps) for i in range(octx.count())]

    if not args.no_kinect:
        import kinect_camera
        n = kinect_camera.count()
        cams += [kinect_camera.KinectCamera(i, args.width, args.height, args.fps) for i in range(n)]
    return cams, keep


def open_cameras(args):
    """Find every camera, put them in label order, print each one's mode and check the drive."""
    cameras, keep = find_cameras(args)
    if not cameras:
        raise SystemExit("No cameras found. Run acquisition\\check_devices.py, and close Orbbec Viewer and "
                         "Azure Kinect Viewer if they're open.")
    cameras.sort(key=lambda c: (int("".join(ch for ch in c.label if ch.isdigit()) or 999), c.label))
    labels = [c.label for c in cameras]
    if len(set(labels)) != len(labels):
        raise SystemExit(f"Two cameras share a label ({labels}). Fix config/cameras.toml.")
    for cam in cameras:
        p = cam.profile
        print(f"{cam.label} {cam.serial} ({cam.model}): {p['width']}x{p['height']} @ {p['fps']} fps {p['format']}, "
              f"sync {cam.sync_mode}")
        if slow_usb(getattr(cam, "connection", "")):
            print(f"WARNING: {cam.label} is connected at {cam.connection}, not USB 3. Use a USB 3 port on the laptop "
                  "itself, or another cable.")
    check_drive(args.out, len(cameras), args.allow_removable)
    return cameras, keep


def start_all(cameras):
    """Start every camera; if one won't, stop the ones already running and say which camera it was."""
    started = []
    try:
        for cam in cameras:
            cam.start()
            started.append(cam)
    except CameraStartError as e:
        for cam in started:
            try:
                cam.stop()
            except Exception:
                pass
        raise SystemExit(str(e)) from None


def is_removable(path):
    """True if path is on a removable drive (Windows). False when unsure."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        root = str(Path(path).resolve().anchor)
        return ctypes.windll.kernel32.GetDriveTypeW(root) == 2      # DRIVE_REMOVABLE
    except Exception:
        return False


def check_drive(out, n_cams, allow_removable):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if is_removable(out) and not allow_removable:
        raise SystemExit(f"{out} is on a removable drive. Record to the laptop's own drive and copy afterwards "
                         "(a flash drive that drops out loses the recording). Add --allow-removable to override.")
    free_gb = shutil.disk_usage(out).free / 1e9
    minutes = free_gb * 1000 / (MB_PER_SECOND_PER_CAMERA * max(n_cams, 1)) / 60
    print(f"Free space: {free_gb:.0f} GB, enough for about {minutes:.0f} minutes with {n_cams} camera(s).")
    if minutes < 20:
        print("WARNING: less than 20 minutes of space left. Free some up before a session.")


def compose_preview(cameras, text, tile_width=480):
    tiles = []
    for cam in cameras:
        img = None
        if cam.latest is not None:
            img = cv2.imdecode(np.frombuffer(cam.latest, np.uint8), cv2.IMREAD_REDUCED_COLOR_4)
        if img is None:
            img = np.zeros((tile_width * 9 // 16, tile_width, 3), np.uint8)
        img = cv2.resize(img, (tile_width, max(1, round(tile_width * img.shape[0] / img.shape[1]))))
        cv2.putText(img, cam.label, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        tiles.append(img)
    per_row = 2 if len(tiles) == 4 else min(len(tiles), 3)
    rows = []
    for r in range(0, len(tiles), per_row):
        row = tiles[r:r + per_row]
        height = max(t.shape[0] for t in row)
        row = [cv2.copyMakeBorder(t, 0, height - t.shape[0], 0, 0, cv2.BORDER_CONSTANT) for t in row]
        row += [np.zeros((height, tile_width, 3), np.uint8)] * (per_row - len(row))
        rows.append(np.hstack(row))
    view = np.vstack(rows)
    view = cv2.copyMakeBorder(view, 0, 36, 0, 0, cv2.BORDER_CONSTANT)
    cv2.putText(view, text, (10, view.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    return view


def show(cameras, text, enabled):
    """Update the preview. Returns True if q or Esc was pressed."""
    if not enabled:
        time.sleep(0.03)
        return False
    cv2.imshow(WINDOW, compose_preview(cameras, text))
    return (cv2.waitKey(30) & 0xFF) in (ord("q"), 27)


def stop_requested(args):
    """True once the file named by --stop-file exists (the app's Stop button creates it)."""
    return bool(args.stop_file) and Path(args.stop_file).exists()


def make_session_dir(out, label):
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    session_dir = Path(out) / f"{stamp}_{label}"
    session_dir.mkdir(parents=True, exist_ok=False)
    return session_dir


def record(args):
    if args.aim and args.no_preview:
        raise SystemExit("--aim needs the preview window, so leave out --no-preview.")
    cameras, keep = open_cameras(args)

    if args.encoders and not args.trigger:
        raise SystemExit("--encoders needs --trigger: the brace is read by the trigger box.")
    from lsl_events import open_events
    events = open_events(args.lsl)
    trigger, pulses_at_start = None, None
    if args.trigger:
        from trigger import open_trigger
        trigger = open_trigger(args.trigger)
        print(f"Trigger: {trigger.version} on {trigger.port}")
        if args.encoders:
            n = trigger.enable_encoders()
            print(f"Encoder brace: {n} encoder(s) found" + ("" if n else " - check the brace cable"))
    start_all(cameras)
    for k in keep:
        if hasattr(k, "enable_timestamp_sync"):
            k.enable_timestamp_sync()
    if trigger is not None:
        trigger.start(args.fps)          # the cameras are already waiting for pulses

    preview = not args.no_preview
    session_dir, started_at, duration, stop_reason = None, None, 0.0, "finished"
    try:
        start = time.monotonic()
        while args.aim or time.monotonic() - start < args.warmup or any(c.latest is None for c in cameras):
            missing = [c.label for c in cameras if c.latest is None]
            if missing and time.monotonic() - start > 15:
                raise SystemExit(f"No frames from {', '.join(missing)} after 15 s. Check power and cables, and "
                                 "close the camera viewer programs.")
            if args.aim:
                text = "AIMING, nothing is recorded. Press q or Esc when done."
            else:
                text = f"Starting in {max(0, args.warmup - (time.monotonic() - start)):.0f} s"
            if show(cameras, text, preview) or stop_requested(args):
                raise SystemExit("Aiming done. Nothing was recorded." if args.aim
                                 else "Stopped before recording started.")
        for cam in cameras:
            cam.read_factory_intrinsics()

        session_dir = make_session_dir(args.out, args.label)
        for cam in cameras:
            cam.start_writer(session_dir)
        started_at = datetime.now().isoformat(timespec="seconds")
        pulses_at_start = trigger.pulses() if trigger is not None else None
        if trigger is not None and args.encoders:
            trigger.log_encoders(session_dir / "encoders.csv", pulses_at_start)
        for cam in cameras:
            cam.recording = True
        t0 = time.monotonic()
        events.send(f"recording_start {session_dir.name} pulses_at_start={pulses_at_start}")
        print(f"Recording to {session_dir}")
        try:
            while True:
                elapsed = time.monotonic() - t0
                if args.seconds and elapsed >= args.seconds:
                    break
                failed = [c for c in cameras if c.error is not None]
                if failed:
                    stop_reason = f"writing failed for {', '.join(c.label for c in failed)}: {failed[0].error}"
                    print(f"\nSTOPPED: {stop_reason}")
                    print("The frames saved so far are kept. Check the drive, then record again.")
                    break
                backlog = max(c.queue.qsize() for c in cameras)
                text = f"REC {int(elapsed // 60):02d}:{elapsed % 60:04.1f}"
                if backlog > 30:
                    text += f"  WARNING: disk falling behind ({backlog} frames waiting)"
                if show(cameras, text, preview):
                    break
                if stop_requested(args):
                    stop_reason = "stopped from the app"
                    break
        except KeyboardInterrupt:
            stop_reason = "stopped with Ctrl+C"
        duration = time.monotonic() - t0
    finally:
        for cam in cameras:
            cam.recording = False
        pulses_during = None
        if trigger is not None:
            try:
                total = trigger.stop()
                trigger.stop_logging()
                if session_dir is not None and pulses_at_start is not None:
                    pulses_during = total - pulses_at_start
            except Exception as e:
                print(f"Note: couldn't read the trigger box at the end ({e}).")
            trigger.close()
        if session_dir is not None:
            events.send(f"recording_stop {session_dir.name} pulses={pulses_during} reason={stop_reason}")
        events.close()
        for cam in cameras:
            cam.stop()
        if preview:
            cv2.destroyAllWindows()

    for cam in cameras:
        cam.finish_writer()

    session = {
        "label": args.label,
        "started_at": started_at,
        "duration_s": round(duration, 2),
        "stop_reason": stop_reason,
        "clock_note": ("Cameras hardware-triggered by the Arduino trigger box: each pulse is one frame in every "
                       "camera." if trigger is not None else
                       "Cameras are not hardware-synced; align them with system_timestamp_us "
                       "(when the computer received each frame)."),
        "cameras": [cam.summary() for cam in cameras],
    }
    if trigger is not None:
        session["trigger"] = {**trigger.summary(), "fps": args.fps, "pulses_during_recording": pulses_during,
                              "pulses_at_start": pulses_at_start}
    with open(session_dir / "session.json", "w") as f:
        json.dump(session, f, indent=2)

    print(f"\nSaved {session_dir}")
    for cam in cameras:
        rate = cam.frames_written / duration if duration else 0
        print(f"  {cam.label}: {cam.frames_written} frames in {duration:.1f} s ({rate:.1f} fps)")
    if trigger is not None and pulses_during is not None:
        print(f"  trigger: {pulses_during} pulses while recording")
        short = [c.label for c in cameras if abs(c.frames_written - pulses_during) > 2]
        if short:
            print(f"  WARNING: {', '.join(short)} saved a different number of frames than pulses sent. Check its "
                  "sync cable and that configure_sync.py arduino was run.")
    print(f'\nCheck it with:  python acquisition\\check_session.py "{session_dir}"')
    return session_dir


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="test", help="short name added to the folder name, e.g. arat or calib-start")
    ap.add_argument("--seconds", type=float, default=0, help="stop after this many seconds (0 = until q or Esc)")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--warmup", type=float, default=3, help="seconds of streaming before recording starts")
    ap.add_argument("--out", default=str(DEFAULT_RECORDINGS_DIR), help="folder that holds the recording folders")
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--aim", action="store_true", help="live preview of every camera for aiming; records nothing")
    ap.add_argument("--no-kinect", action="store_true")
    ap.add_argument("--no-orbbec", action="store_true")
    ap.add_argument("--stop-file", help="stop cleanly as soon as this file exists (used by the app's Stop button)")
    ap.add_argument("--simulate", type=int, default=0, help="record from N simulated cameras (testing)")
    ap.add_argument("--allow-removable", action="store_true", help="allow recording to a flash drive")
    ap.add_argument("--list-profiles", action="store_true")
    ap.add_argument("--encoders", action="store_true",
                    help="with --trigger: log the encoder brace's angles, one per frame, to encoders.csv")
    ap.add_argument("--lsl", action="store_true",
                    help="send recording start/stop events on Lab Streaming Layer (for EMG alignment)")
    ap.add_argument("--trigger", help="'auto' or a COM port: hardware sync from the Arduino trigger box "
                                      "('sim' for a pretend one)")
    return record(ap.parse_args(argv))


if __name__ == "__main__":
    main()
