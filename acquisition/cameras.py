"""Camera labels and default paths, shared by the acquisition scripts.

Labels live in config/cameras.toml (serial -> cam1, cam2, ...), so adding a
camera never means editing code.
"""
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CAMERAS_TOML = REPO_ROOT / "config" / "cameras.toml"
ORBBEC_SYNC = REPO_ROOT / "config" / "orbbec_sync.json"

# Recordings go on the laptop's own drive, outside the repository.
DEFAULT_RECORDINGS_DIR = Path.home() / "Documents" / "mocap-work" / "recordings"


def load_cameras(path=CAMERAS_TOML):
    """{serial: {"label": ..., "model": ...}} from config/cameras.toml."""
    if not Path(path).exists():
        return {}
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return {c["serial"]: {"label": c["label"], "model": c.get("model", "")} for c in data.get("camera", [])}


def label_for(serial, path=CAMERAS_TOML):
    entry = load_cameras(path).get(serial)
    return entry["label"] if entry else f"cam-{serial}"


def next_label(used):
    n = 1
    while f"cam{n}" in used:
        n += 1
    return f"cam{n}"


def register(serial, model, path=CAMERAS_TOML):
    """Give a new camera the next free camN label and add it to config/cameras.toml. Returns the label."""
    known = load_cameras(path)
    if serial in known:
        return known[serial]["label"]
    label = next_label({c["label"] for c in known.values()})
    text = Path(path).read_text() if Path(path).exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    text += f'\n[[camera]]\nserial = "{serial}"\nlabel = "{label}"\nmodel = "{model}"\n'
    Path(path).write_text(text)
    return label
