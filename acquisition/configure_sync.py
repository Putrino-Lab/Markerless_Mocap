"""Set how the cameras keep time with each other, in one step.

    python acquisition\\configure_sync.py show        what's set now
    python acquisition\\configure_sync.py standalone  each camera free-running (no sync cables)
    python acquisition\\configure_sync.py hub         Orbbec cameras on the Sync Hub Pro, cam1 leading
                                                      (add --primary cam2 to lead with another)
    python acquisition\\configure_sync.py arduino     everything follows the Arduino trigger box:
                                                      Orbbecs through the hub, the Azure Kinect
                                                      through its Sync in jack
    add --kinect-exposure 8330 to fix the Azure Kinect's exposure (microseconds; Microsoft
    recommends a fixed exposure when it's synced. 8330 or 16670 avoid flicker under 60 Hz lights)

Writes config/orbbec_sync.json (Orbbec sync modes) and config/kinect_sync.json, which
record_session.py reads. Then record with --trigger when using the Arduino.
"""
import argparse
import json

from cameras import CAMERAS_TOML, ORBBEC_SYNC, REPO_ROOT, load_cameras

KINECT_SYNC = REPO_ROOT / "config" / "kinect_sync.json"
KINECT_DEFAULT = {"mode": "STANDALONE", "exposure_us": None, "subordinate_delay_us": 0}


def load_kinect_sync(path=KINECT_SYNC):
    if path.exists():
        return {**KINECT_DEFAULT, **json.loads(path.read_text())}
    return dict(KINECT_DEFAULT)


def orbbec_entry(serial, mode):
    return {"serial_number": serial, "config": {
        "mode": mode, "depth_delay_us": 0, "color_delay_us": 0, "trigger_to_image_delay_us": 0,
        "trigger_out_enable": True, "trigger_out_delay_us": 0, "frames_per_trigger": 1}}


def configure(preset, primary="cam1", kinect_exposure=None, orbbec_path=ORBBEC_SYNC, kinect_path=KINECT_SYNC,
              cameras_path=CAMERAS_TOML):
    cams = load_cameras(cameras_path)
    orbbecs = {s: c["label"] for s, c in cams.items() if "orbbec" in c.get("model", "").lower() or "femto" in c.get("model", "").lower()}
    if preset == "hub" and primary not in orbbecs.values():
        raise SystemExit(f"{primary} isn't an Orbbec camera in {cameras_path.name} ({', '.join(orbbecs.values())}).")
    cfg = json.loads(orbbec_path.read_text()) if orbbec_path.exists() else {"devices": []}
    entries = {d["serial_number"]: d for d in cfg["devices"]}
    for serial, label in orbbecs.items():
        if preset == "standalone":
            mode = "STANDALONE"
        elif preset == "hub":
            mode = "PRIMARY" if label == primary else "SECONDARY"
        else:
            mode = "SECONDARY"
        entry = entries.get(serial) or orbbec_entry(serial, mode)
        entry["config"]["mode"] = mode
        entries[serial] = entry
    cfg["devices"] = list(entries.values())
    orbbec_path.write_text(json.dumps(cfg, indent=4) + "\n")

    kin = load_kinect_sync(kinect_path)
    kin["mode"] = "SUBORDINATE" if preset == "arduino" else "STANDALONE"
    if kinect_exposure is not None:
        kin["exposure_us"] = int(kinect_exposure) if kinect_exposure > 0 else None
    kinect_path.write_text(json.dumps(kin, indent=4) + "\n")
    return describe(orbbec_path, kinect_path, cameras_path)


def describe(orbbec_path=ORBBEC_SYNC, kinect_path=KINECT_SYNC, cameras_path=CAMERAS_TOML):
    cams = load_cameras(cameras_path)
    cfg = json.loads(orbbec_path.read_text()) if orbbec_path.exists() else {"devices": []}
    modes = {d["serial_number"]: d["config"]["mode"] for d in cfg["devices"]}
    kin = load_kinect_sync(kinect_path)
    lines = ["Camera sync settings:"]
    for serial, c in sorted(cams.items(), key=lambda kv: kv[1]["label"]):
        if serial in modes:
            lines.append(f"  {c['label']:6s} {c.get('model', ''):22s} {modes[serial]}")
        elif "kinect" in c.get("model", "").lower():
            exp = f", exposure fixed at {kin['exposure_us']} us" if kin.get("exposure_us") else ", automatic exposure"
            lines.append(f"  {c['label']:6s} {c.get('model', ''):22s} {kin['mode']}{exp}")
    values = set(modes.values()) | {kin["mode"]}
    if values <= {"STANDALONE"}:
        lines.append("Free-running: no cables needed. Frames are lined up afterwards by timestamp (within half a frame).")
    elif "PRIMARY" in values:
        lines.append("Hub: the PRIMARY camera's sync cable goes to the hub's Primary In port, every other Orbbec to a "
                     "numbered port. Record as usual (no --trigger).")
    else:
        lines.append("Arduino: the trigger box drives everything. Hub Primary In <- Arduino pin 9; Azure Kinect "
                     "Sync in <- Arduino pin 10. Record with --trigger (see hardware/README.md).")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("preset", choices=["show", "standalone", "hub", "arduino"])
    ap.add_argument("--primary", default="cam1", help="hub only: which Orbbec leads")
    ap.add_argument("--kinect-exposure", type=int, help="microseconds; 0 for automatic")
    a = ap.parse_args(argv)
    print(describe() if a.preset == "show" else configure(a.preset, a.primary, a.kinect_exposure))


if __name__ == "__main__":
    main()
