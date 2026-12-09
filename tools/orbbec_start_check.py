"""Try every Orbbec camera on its own, in a few modes, to see what starts.

    conda activate mocap-capture
    python tools\\orbbec_start_check.py

One camera failing points at that camera or its cable; every camera failing the
same way (and the Windows Camera app failing too) points at Windows: see
docs/troubleshooting.md, "Every camera fails to start".

Each camera is tested in its own Python process, so one camera failing can't
affect the next. Records nothing and saves nothing.
"""
import subprocess
import sys
import time

MODES = [  # (sensor, width, height, format, fps)
    ("COLOR", 1920, 1080, "MJPG", 30),
    ("COLOR", 1280, 720, "MJPG", 30),
    ("COLOR", 1920, 1080, "MJPG", 15),
    ("COLOR", 1280, 720, "YUYV", 30),
    ("DEPTH", 0, 0, "", 0),           # the camera's default depth mode
]


def serials():
    import pyorbbecsdk as ob
    ctx = ob.Context()
    devs = ctx.query_devices()
    out = []
    for i in range(devs.get_count()):
        info = devs.get_device_by_index(i).get_device_info()
        out.append((info.get_serial_number(), str(info.get_connection_type()), info.get_firmware_version()))
    return out


def test_one(serial):
    import pyorbbecsdk as ob
    ctx = ob.Context()
    devs = ctx.query_devices()
    dev = None
    for i in range(devs.get_count()):
        d = devs.get_device_by_index(i)
        if d.get_device_info().get_serial_number() == serial:
            dev = d
    if dev is None:
        print("  not found")
        return
    for sensor, w, h, fmt, fps in MODES:
        name = "depth (default mode)" if sensor == "DEPTH" else f"colour {w}x{h} {fmt} {fps} fps"
        pipe = ob.Pipeline(dev)
        try:
            plist = pipe.get_stream_profile_list(getattr(ob.OBSensorType, sensor + "_SENSOR"))
            if sensor == "DEPTH":
                prof = plist.get_default_video_stream_profile()
            else:
                prof = plist.get_video_stream_profile(w, h, getattr(ob.OBFormat, fmt), fps)
        except Exception:
            print(f"  {name:<32} not offered by this camera")
            continue
        cfg = ob.Config()
        cfg.enable_stream(prof)
        try:
            pipe.start(cfg)
        except Exception as e:
            print(f"  {name:<32} FAILED to start: {str(e)[:110]}")
            continue
        got, t0 = 0, time.time()
        while time.time() - t0 < 3:
            fs = pipe.wait_for_frames(500)
            if fs is not None:
                f = fs.get_depth_frame() if sensor == "DEPTH" else fs.get_color_frame()
                got += f is not None
        try:
            pipe.stop()
        except Exception:
            pass
        print(f"  {name:<32} {'OK' if got else 'started but NO FRAMES'}: {got} frames in 3 s")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        test_one(sys.argv[1])
        sys.exit(0)
    cams = serials()
    print(f"{len(cams)} Orbbec camera(s) found")
    for serial, conn, fw in sorted(cams, key=lambda c: c[0].endswith("0052")):   # cam1 last
        print(f"\n{serial}  connection {conn}  firmware {fw}")
        subprocess.run([sys.executable, __file__, serial], timeout=120)
