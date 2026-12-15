"""Fix the colour cameras' exposure, gain and white balance instead of leaving them automatic.

Automatic exposure lets each camera change its shutter time on its own: fast hands blur
when the room gets darker, the cameras drift apart in timing, and colours shift between
views. Fixed settings, the same every session, avoid all three. Microsoft recommends a
fixed exposure for hardware-synced Azure Kinects.

In the Miniforge Prompt (mocap-capture environment), from the repository folder:

    python acquisition\\color_settings.py show        what is saved now
    python acquisition\\color_settings.py ranges      what each connected camera accepts (run this first)
    python acquisition\\color_settings.py set --orbbec-exposure 80 --orbbec-gain 0 --orbbec-white-balance 4600
                                          --kinect-exposure 8330 --kinect-gain 0 --kinect-white-balance 4600
    python acquisition\\color_settings.py auto        back to automatic for every camera

Units: the Azure Kinect's exposure is in microseconds (8330 or 16670 avoid flicker under
60 Hz room lights). The Femto Mega's exposure is in the camera's own units, which
`ranges` prints with the current automatic value: start from that value and go down
until a fast hand wave isn't blurred in `record_session.py --aim`, adding light if the
picture gets dark. White balance is in kelvin (about 4000-5000 under office LEDs).

Writes config/color_settings.json. record_session.py and the app apply it to every camera
at the start of each recording and save what each camera accepted in session.json.
"""
import argparse
import json

from cameras import REPO_ROOT

COLOR_SETTINGS = REPO_ROOT / "config" / "color_settings.json"
DEFAULT = {
    "orbbec": {"auto": True, "exposure": None, "gain": None, "white_balance": None},
    "kinect": {"auto": True, "exposure_us": None, "gain": None, "white_balance": None},
}

# pyorbbecsdk property names (OBPropertyID members)
ORBBEC_PROPS = {
    "auto_exposure": "OB_PROP_COLOR_AUTO_EXPOSURE_BOOL",
    "exposure": "OB_PROP_COLOR_EXPOSURE_INT",
    "gain": "OB_PROP_COLOR_GAIN_INT",
    "auto_white_balance": "OB_PROP_COLOR_AUTO_WHITE_BALANCE_BOOL",
    "white_balance": "OB_PROP_COLOR_WHITE_BALANCE_INT",
}


def load(path=COLOR_SETTINGS):
    out = {k: dict(v) for k, v in DEFAULT.items()}
    if path.exists():
        saved = json.loads(path.read_text())
        for kind in out:
            out[kind].update(saved.get(kind, {}))
    return out


def save(settings, path=COLOR_SETTINGS):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=4) + "\n")


def _prop(ob, key):
    return getattr(ob.OBPropertyID, ORBBEC_PROPS[key], None)


def apply_orbbec(device, ob, s):
    """Apply the Orbbec part of the settings to one camera. Returns what the camera accepted;
    a setting the camera refuses is reported, never fatal."""
    applied, problems = {}, []

    def set_bool(key, value):
        pid = _prop(ob, key)
        try:
            device.set_bool_property(pid, bool(value))
            applied[key] = bool(value)
        except Exception as e:                       # noqa: BLE001  (SDK raises its own types)
            problems.append(f"{key}: {e}")

    def set_int(key, value):
        pid = _prop(ob, key)
        try:
            device.set_int_property(pid, int(value))
            applied[key] = int(device.get_int_property(pid))
        except Exception as e:                       # noqa: BLE001
            problems.append(f"{key}: {e}")

    if s.get("auto", True):
        set_bool("auto_exposure", True)
        set_bool("auto_white_balance", True)
    else:
        if s.get("exposure") is not None:
            set_bool("auto_exposure", False)
            set_int("exposure", s["exposure"])
        if s.get("gain") is not None:
            set_int("gain", s["gain"])
        if s.get("white_balance") is not None:
            set_bool("auto_white_balance", False)
            set_int("white_balance", s["white_balance"])
    if problems:
        applied["problems"] = problems
    return applied


def orbbec_ranges(device, ob):
    """{setting: {min, max, step, default, current}} for the integer colour settings."""
    out = {}
    for key in ("exposure", "gain", "white_balance"):
        pid = _prop(ob, key)
        try:
            r = device.get_int_property_range(pid)
            out[key] = {"min": r.min, "max": r.max, "step": r.step, "default": r.default,
                        "current": device.get_int_property(pid)}
        except Exception as e:                       # noqa: BLE001
            out[key] = {"error": str(e)}
    for key in ("auto_exposure", "auto_white_balance"):
        try:
            out[key] = {"current": device.get_bool_property(_prop(ob, key))}
        except Exception as e:                       # noqa: BLE001
            out[key] = {"error": str(e)}
    return out


def apply_kinect(k4a, s, sync_exposure_us=None):
    """Apply the Kinect part (pyk4a). sync_exposure_us: the exposure configure_sync.py saved,
    used when these settings leave exposure automatic."""
    applied, problems = {}, []

    def put(attr, value, key):
        try:
            setattr(k4a, attr, value)
            applied[key] = value
        except Exception as e:                       # noqa: BLE001
            problems.append(f"{key}: {e}")

    exposure = None if s.get("auto", True) else s.get("exposure_us")
    exposure = exposure or sync_exposure_us
    if exposure:
        put("exposure_mode_auto", False, "auto_exposure")
        put("exposure", int(exposure), "exposure_us")
    elif s.get("auto", True):
        put("exposure_mode_auto", True, "auto_exposure")
    if not s.get("auto", True):
        if s.get("gain") is not None:
            put("gain", int(s["gain"]), "gain")
        if s.get("white_balance") is not None:
            put("whitebalance_mode_auto", False, "auto_white_balance")
            put("whitebalance", int(s["white_balance"]), "white_balance")
    else:
        put("whitebalance_mode_auto", True, "auto_white_balance")
    if problems:
        applied["problems"] = problems
    return applied


def read_orbbec(device, ob):
    """What one Orbbec camera is using now: {auto_exposure, exposure, gain, auto_white_balance,
    white_balance}. With automatic exposure on, exposure is the value the camera picked."""
    out = {}
    for key in ("auto_exposure", "auto_white_balance"):
        try:
            out[key] = bool(device.get_bool_property(_prop(ob, key)))
        except Exception:                            # noqa: BLE001
            pass
    for key in ("exposure", "gain", "white_balance"):
        try:
            out[key] = int(device.get_int_property(_prop(ob, key)))
        except Exception:                            # noqa: BLE001
            pass
    return out


KINECT_ATTRS = (("exposure_mode_auto", "auto_exposure"), ("exposure", "exposure_us"), ("gain", "gain"),
                ("whitebalance_mode_auto", "auto_white_balance"), ("whitebalance", "white_balance"))


def read_kinect(k4a):
    """The same for an Azure Kinect (pyk4a); exposure in microseconds."""
    out = {}
    for attr, key in KINECT_ATTRS:
        try:
            v = getattr(k4a, attr)
            out[key] = bool(v) if key.startswith("auto") else int(v)
        except Exception:                            # noqa: BLE001
            pass
    return out


def locked(kind, readings):
    """The fixed settings for every camera of one kind, from what each picked on automatic: the
    median, so the cameras of a kind keep the same shutter time (and stay in step)."""
    def med(key):
        vals = sorted(r[key] for r in readings if r.get(key) is not None)
        return vals[len(vals) // 2] if vals else None

    if kind == "kinect":
        wb = med("white_balance")
        return {"auto": False, "exposure_us": med("exposure_us"), "gain": med("gain"),
                "white_balance": None if wb is None else int(round(wb / 10.0) * 10)}   # the Kinect wants tens
    return {"auto": False, "exposure": med("exposure"), "gain": med("gain"), "white_balance": med("white_balance")}


def describe(s):
    o, k = s["orbbec"], s["kinect"]
    lines = ["Colour settings applied at the start of every recording:"]
    if o.get("auto", True):
        lines.append("  Femto Mega / Femto Bolt: automatic exposure and white balance")
    else:
        lines.append(f"  Femto Mega / Femto Bolt: exposure {o.get('exposure')} (camera units), gain {o.get('gain')}, "
                     f"white balance {o.get('white_balance')} K")
    if k.get("auto", True):
        lines.append("  Azure Kinect: automatic (unless configure_sync.py fixed its exposure)")
    else:
        lines.append(f"  Azure Kinect: exposure {k.get('exposure_us')} us, gain {k.get('gain')}, "
                     f"white balance {k.get('white_balance')} K")
    return "\n".join(lines)


def print_ranges():
    """Open every connected camera briefly and print what it accepts."""
    try:
        from orbbec_camera import OrbbecContext, describe as ob_describe
        octx = OrbbecContext()
        for i in range(octx.count()):
            dev = octx.device(i)
            serial = ob_describe(dev)[0]
            print(f"Orbbec {serial}:")
            for key, r in orbbec_ranges(dev, octx.ob).items():
                print(f"  {key:20s} {r}")
    except SystemExit:
        raise
    except Exception as e:                           # noqa: BLE001
        print(f"Orbbec cameras: couldn't read ({e})")
    try:
        import pyk4a
        n = pyk4a.connected_device_count()
        for i in range(n):
            k = pyk4a.PyK4A(device_id=i)
            k.open()
            try:
                print(f"Azure Kinect {k.serial}:")
                for attr in ("exposure_mode_auto", "exposure", "gain", "whitebalance_mode_auto", "whitebalance"):
                    try:
                        print(f"  {attr:20s} {getattr(k, attr)}")
                    except Exception as e:           # noqa: BLE001
                        print(f"  {attr:20s} (couldn't read: {e})")
                print("  exposure is in microseconds; 8330 or 16670 avoid 60 Hz flicker")
            finally:
                k.close()
    except ImportError:
        print("Azure Kinect: pyk4a isn't installed in this environment")
    except Exception as e:                           # noqa: BLE001
        print(f"Azure Kinect: couldn't read ({e})")


def main(argv=None, path=COLOR_SETTINGS):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["show", "ranges", "set", "auto"])
    ap.add_argument("--orbbec-exposure", type=int)
    ap.add_argument("--orbbec-gain", type=int)
    ap.add_argument("--orbbec-white-balance", type=int)
    ap.add_argument("--kinect-exposure", type=int, help="microseconds")
    ap.add_argument("--kinect-gain", type=int)
    ap.add_argument("--kinect-white-balance", type=int)
    a = ap.parse_args(argv)
    s = load(path)
    if a.action == "ranges":
        print_ranges()
        return s
    if a.action == "auto":
        s = {k: dict(v) for k, v in DEFAULT.items()}
        save(s, path)
    elif a.action == "set":
        o, k = s["orbbec"], s["kinect"]
        for key, val in (("exposure", a.orbbec_exposure), ("gain", a.orbbec_gain),
                         ("white_balance", a.orbbec_white_balance)):
            if val is not None:
                o[key], o["auto"] = val, False
        for key, val in (("exposure_us", a.kinect_exposure), ("gain", a.kinect_gain),
                         ("white_balance", a.kinect_white_balance)):
            if val is not None:
                k[key], k["auto"] = val, False
        save(s, path)
    print(describe(s))
    return s


if __name__ == "__main__":
    main()
