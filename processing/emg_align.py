"""Put EMG on the video's frames, from a LabRecorder .xdf file.

During the session: LabRecorder records the EMG system's LSL stream and our
"ARC_Mocap_Events" stream (record_session.py --lsl) into one .xdf. Afterwards, in
mocap-process (pip install pyxdf once):

    python processing\\emg_align.py "<session>.xdf" "<recording>\\processed" --emg-stream "Trigno"

Optional, exact to one EMG sample: if the trigger box's pulses also went into an EMG
channel, name it:
    --pulse-channel 16 --pulse-kind frames   (pin 9: one pulse per frame)
    --pulse-channel 16 --pulse-kind run      (pin 8: high while the trigger runs)

Writes emg_per_frame.csv in the processed folder: each frame's time on the LSL clock and
each EMG channel's RMS envelope (50 ms window) at that moment, ready to plot against
angles.csv. Without a pulse channel the alignment rests on LSL's clock sync plus the
moment our recorder sent recording_start (a few milliseconds).
"""
import argparse
import csv
import json
from pathlib import Path

import numpy as np


def find_stream(streams, name=None, kind=None):
    for s in streams:
        info = s["info"]
        if name and name.lower() in info["name"][0].lower():
            return s
        if kind and info["type"][0].lower() == kind.lower():
            return s
    return None


def marker_time(events, text):
    for t, v in zip(events["time_stamps"], events["time_series"]):
        if str(v[0]).startswith(text):
            return float(t), str(v[0])
    raise SystemExit(f"No '{text}' marker in the ARC_Mocap_Events stream.")


def rising_edges(x, t):
    x = np.asarray(x, float)
    thr = (np.nanpercentile(x, 5) + np.nanpercentile(x, 95)) / 2
    hi = x > thr
    idx = np.flatnonzero(hi[1:] & ~hi[:-1]) + 1
    return t[idx]


def frame_zero_time(t_start, session, emg=None, chan=None, kind="frames"):
    """LSL time of the recording's frame 0."""
    if emg is None or chan is None:
        return t_start
    trig = session.get("trigger") or {}
    fps = float(trig.get("fps", 30))
    at_start = int(trig.get("pulses_at_start") or 0)
    edges = rising_edges(np.asarray(emg["time_series"])[:, chan], np.asarray(emg["time_stamps"]))
    if not len(edges):
        raise SystemExit(f"No pulses found on EMG channel {chan}.")
    if kind == "run":                                  # pin 8 rose with pulse 1
        return float(edges[0] + at_start / fps)
    first = edges[edges > t_start - 5.0]               # pin 9: pulse k is frame k
    if len(first) <= at_start:
        raise SystemExit("Fewer pulses on the EMG channel than the recording expects.")
    return float(first[at_start]) if abs(first[at_start] - t_start) < 1.0 else float(edges[at_start])


def envelope(x, fs, win_s=0.05):
    n = max(1, int(win_s * fs))
    k = np.ones(n) / n
    return np.sqrt(np.convolve(np.asarray(x, float) ** 2, k, mode="same"))


def align(xdf_path, processed, emg_stream=None, pulse_channel=None, pulse_kind="frames"):
    import pyxdf
    processed = Path(processed)
    session = json.loads((processed.parent / "session.json").read_text())
    streams, _ = pyxdf.load_xdf(str(xdf_path))
    events = find_stream(streams, name="ARC_Mocap_Events")
    if events is None:
        raise SystemExit("No ARC_Mocap_Events stream in this file: record with record_session.py --lsl and tick "
                         "it in LabRecorder.")
    emg = find_stream(streams, name=emg_stream) if emg_stream else find_stream(streams, kind="EMG")
    if emg is None:
        names = ", ".join(s["info"]["name"][0] for s in streams)
        raise SystemExit(f"Couldn't find the EMG stream; give --emg-stream with one of: {names}")
    t_start, text = marker_time(events, "recording_start")
    if processed.parent.name not in text:
        print(f"Note: the recording_start marker names {text.split()[1]}, not {processed.parent.name}.")
    t0 = frame_zero_time(t_start, session, emg, pulse_channel, pulse_kind)
    with open(processed / "frame_times.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    col = [k for k in rows[0] if k.endswith("_frame")][0]
    fps = float((session.get("trigger") or {}).get("fps") or json.loads((processed / "run_info.json").read_text())["fps"])
    t_frames = t0 + np.array([int(r[col]) for r in rows]) / fps
    x = np.asarray(emg["time_series"], float)
    te = np.asarray(emg["time_stamps"], float)
    fs = float(emg["info"]["nominal_srate"][0]) or 1 / np.median(np.diff(te))
    chans = [c for c in range(x.shape[1]) if c != pulse_channel]
    env = {c: np.interp(t_frames, te, envelope(x[:, c], fs)) for c in chans}
    with open(processed / "emg_per_frame.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "seconds", "lsl_time"] + [f"emg{c}_rms" for c in chans])
        for i, r in enumerate(rows):
            w.writerow([r["frame"], r["seconds"], f"{t_frames[i]:.5f}"] + [f"{env[c][i]:.6g}" for c in chans])
    print(f"Wrote {processed / 'emg_per_frame.csv'} ({len(rows)} frames, {len(chans)} EMG channels; "
          f"frame 0 at LSL {t0:.4f}, {'from the pulse channel' if pulse_channel is not None else 'from the marker'}).")
    return t0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("xdf")
    ap.add_argument("processed")
    ap.add_argument("--emg-stream", help="part of the EMG stream's name (default: the stream of type EMG)")
    ap.add_argument("--pulse-channel", type=int)
    ap.add_argument("--pulse-kind", choices=["frames", "run"], default="frames")
    a = ap.parse_args(argv)
    return align(a.xdf, a.processed, a.emg_stream, a.pulse_channel, a.pulse_kind)


if __name__ == "__main__":
    main()
