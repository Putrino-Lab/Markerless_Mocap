"""Orbbec Femto Mega cameras through pyorbbecsdk (colour only, MJPG)."""
import json

import numpy as np

import color_settings
from camera_base import CameraBase, CameraStartError
from cameras import ORBBEC_SYNC, label_for, load_cameras


def safe_call(obj, name):
    """Call obj.name() if this SDK version has it; return '' otherwise."""
    fn = getattr(obj, name, None)
    if fn is None:
        return ""
    try:
        return fn()
    except Exception:
        return ""


def load_sync_config():
    with open(ORBBEC_SYNC) as f:
        cfg = json.load(f)
    return {d["serial_number"]: d["config"] for d in cfg["devices"]}


def add_to_sync_config(serial):
    """Add a STANDALONE entry for a newly registered Orbbec camera."""
    cfg = json.loads(ORBBEC_SYNC.read_text())
    if any(d["serial_number"] == serial for d in cfg["devices"]):
        return
    cfg["devices"].append({"serial_number": serial, "config": {
        "mode": "STANDALONE", "depth_delay_us": 0, "color_delay_us": 0, "trigger_to_image_delay_us": 0,
        "trigger_out_enable": True, "trigger_out_delay_us": 0, "frames_per_trigger": 1}})
    ORBBEC_SYNC.write_text(json.dumps(cfg, indent=4) + "\n")


class OrbbecContext:
    """Keeps the SDK context alive: if it is garbage-collected, every device handle becomes invalid."""

    def __init__(self):
        import pyorbbecsdk as ob
        self.ob = ob
        self.ctx = ob.Context()
        self.devices = self.ctx.query_devices()

    def count(self):
        return self.devices.get_count()

    def device(self, i):
        return self.devices.get_device_by_index(i)

    def enable_timestamp_sync(self):
        try:
            self.ctx.enable_multi_device_sync(60000)   # keep camera clocks aligned to the computer's
        except Exception as e:
            print(f"Note: could not enable Orbbec timestamp sync ({e})")


def describe(device):
    """(serial, name, firmware, connection) for check_devices.py."""
    info = device.get_device_info()
    return info.get_serial_number(), info.get_name(), info.get_firmware_version(), str(info.get_connection_type())


class OrbbecCamera(CameraBase):
    kind = "orbbec"

    def __init__(self, octx, index, width, height, fps):
        ob = octx.ob
        self._ob = ob
        self.device = octx.device(index)               # keep a reference so the device stays valid
        info = self.device.get_device_info()
        serial = info.get_serial_number()
        super().__init__(serial, label_for(serial), load_cameras().get(serial, {}).get("model", info.get_name()))
        self.firmware = info.get_firmware_version()
        self.connection = str(info.get_connection_type())

        sync_configs = load_sync_config()
        entry = sync_configs.get(serial)
        if entry is None:
            raise SystemExit(f"Camera {serial} is not in {ORBBEC_SYNC}. Run acquisition\\check_devices.py --register first.")
        sync = self.device.get_multi_device_sync_config()
        self.sync_mode = entry["mode"].upper()
        sync.mode = getattr(ob.OBMultiDeviceSyncMode, self.sync_mode)
        sync.color_delay_us = entry["color_delay_us"]
        sync.depth_delay_us = entry["depth_delay_us"]
        sync.trigger_out_enable = entry["trigger_out_enable"]
        sync.trigger_out_delay_us = entry["trigger_out_delay_us"]
        sync.frames_per_trigger = entry["frames_per_trigger"]
        self.device.set_multi_device_sync_config(sync)
        self.color_settings = color_settings.apply_orbbec(self.device, ob, color_settings.load()["orbbec"])

        self.pipeline = ob.Pipeline(self.device)
        profiles = self.pipeline.get_stream_profile_list(ob.OBSensorType.COLOR_SENSOR)
        try:
            profile = profiles.get_video_stream_profile(width, height, ob.OBFormat.MJPG, fps)
        except ob.OBError as e:
            raise SystemExit(f"{self.label}: no {width}x{height} MJPG {fps} fps colour mode ({e}). "
                             "Run record_session.py --list-profiles to see the options.")
        self.profile = {"width": profile.get_width(), "height": profile.get_height(),
                        "fps": profile.get_fps(), "format": "MJPG"}
        self.config = ob.Config()
        self.config.enable_stream(profile)

    def _on_frames(self, frame_set):
        """Called by the SDK on its own thread for every new frame."""
        if frame_set is None:
            return
        frame = frame_set.get_color_frame()
        if frame is None:
            return
        data = np.asarray(frame.get_data(), dtype=np.uint8).reshape(-1)
        size = safe_call(frame, "get_data_size")
        self.put_frame((data[:size] if size else data).tobytes(),
                       safe_call(frame, "get_index"), safe_call(frame, "get_timestamp_us"),
                       safe_call(frame, "get_system_timestamp_us"), safe_call(frame, "get_global_timestamp_us"))

    def start(self):
        try:
            self.pipeline.start(self.config, self._on_frames)
        except Exception as e:
            raise CameraStartError(self, e) from e

    def summary(self):
        out = super().summary()
        out["color_settings"] = self.color_settings
        return out

    def read_color(self):
        return color_settings.read_orbbec(self.device, self._ob)

    def apply_color(self, settings):
        self.color_settings = color_settings.apply_orbbec(self.device, self._ob, settings)
        return self.color_settings

    def stop(self):
        try:
            self.pipeline.stop()
        except Exception:
            pass

    def read_factory_intrinsics(self):
        try:
            param = self.pipeline.get_camera_param()
            i, d = param.rgb_intrinsic, param.rgb_distortion
            self.factory_intrinsics = {
                "width": i.width, "height": i.height, "fx": i.fx, "fy": i.fy, "cx": i.cx, "cy": i.cy,
                "distortion": {k: getattr(d, k) for k in ("k1", "k2", "k3", "k4", "k5", "k6", "p1", "p2") if hasattr(d, k)},
            }
        except Exception:
            self.factory_intrinsics = None


def list_profiles(octx):
    ob = octx.ob
    for i in range(octx.count()):
        device = octx.device(i)
        serial = device.get_device_info().get_serial_number()
        print(f"{label_for(serial)} ({serial}) colour modes:")
        profiles = ob.Pipeline(device).get_stream_profile_list(ob.OBSensorType.COLOR_SENSOR)
        for j in range(profiles.get_count()):
            p = profiles.get_stream_profile_by_index(j).as_video_stream_profile()
            print(f"  {p.get_width()}x{p.get_height()} @ {p.get_fps()} fps  {p.get_format()}")
