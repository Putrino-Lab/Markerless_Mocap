"""List every connected camera (Orbbec Femto Mega and Azure Kinect DK) with its label.

Run from the repo root:
    python acquisition\\check_devices.py
    python acquisition\\check_devices.py --register

--register gives any camera without a label the next free one (cam3, cam4, ...)
and adds it to config\\cameras.toml (Orbbec cameras also to config\\orbbec_sync.json,
in STANDALONE mode). Write the new label on tape on the camera.

Close Orbbec Viewer and Azure Kinect Viewer first: a camera that's open in
another program won't show up.
"""
import argparse

from cameras import load_cameras, register


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--register", action="store_true", help="label any new camera and add it to the config")
    args = ap.parse_args()

    found = []          # (kind, serial, name, firmware, connection)
    try:
        import orbbec_camera
        octx = orbbec_camera.OrbbecContext()           # keep a reference while the devices are used
        for i in range(octx.count()):
            found.append(("orbbec",) + orbbec_camera.describe(octx.device(i)))
    except ImportError:
        print("Note: pyorbbecsdk isn't installed in this environment (Orbbec cameras skipped).")

    import kinect_camera
    try:
        import pyk4a  # noqa: F401
        for i in range(kinect_camera.count()):
            try:
                found.append(("kinect",) + kinect_camera.describe(i))
            except Exception as e:
                print(f"Azure Kinect #{i}: found but couldn't open it ({e}). Close Azure Kinect Viewer and try again.")
    except ImportError:
        print("Note: pyk4a isn't installed (Azure Kinect skipped). Use the mocap-capture environment "
              "(envs\\capture.yml), or: python -m pip install pyk4a-bundle==1.5.0")

    print(f"Cameras found: {len(found)}")
    known = load_cameras()
    for kind, serial, name, firmware, connection in found:
        label = known.get(serial, {}).get("label", "UNLABELED")
        print(f"  {label:<10} {name} | SN {serial}" + (f" | FW {firmware}" if firmware else "") + f" | {connection}")
        conn = connection.upper()
        if conn.startswith("USB") and conn not in ("USB",) and not conn.startswith("USB3"):
            print("             WARNING: not on USB 3. Use a port directly on the laptop, or another cable.")
        if label == "UNLABELED":
            if args.register:
                model = "Azure Kinect DK" if kind == "kinect" else name
                new = register(serial, model)
                if kind == "orbbec":
                    import orbbec_camera
                    orbbec_camera.add_to_sync_config(serial)
                known = load_cameras()
                print(f"             Registered as {new}. Put a '{new}' label on the camera.")
            else:
                print("             New camera: run this again with --register to label it.")

    if not found:
        print("No cameras found. Check that each camera's power supply is plugged in, its USB cable goes into a "
              "USB 3 port on the laptop, and no viewer program is open. If Windows says 'USB device not "
              "recognized', see docs/troubleshooting.md.")


if __name__ == "__main__":
    main()
