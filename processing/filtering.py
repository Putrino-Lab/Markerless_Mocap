"""Remove jitter from the 3D points: throw out bad points, fill short gaps, then smooth.

The order matters. A low-pass filter smears a bad point into its neighbours, so bad
points come out first:

 1. drop_bad_2d    2D points MediaPipe wasn't sure of (visibility under 0.5) or that lie
                   outside the picture (MediaPipe guesses those).
 2. (triangulate.py builds the 3D points, leaving out a disagreeing camera if there are 3+)
 3. drop_bad_3d    3D points where a camera disagrees about where the point is: reprojection
                   error over 15 px and over 3 times that point's usual error (elbows and
                   wrists are fuzzier than fingertips, so each point is judged by its own
                   typical error).
 4. drop_spikes    excursions: a point jumps away and comes back within 3 frames, with a
                   jump much bigger than its usual frame-to-frame movement (real movements
                   don't snap back like that, however fast they are); and movements faster
                   than an arm can move.
 5. fill_gaps      straight-line fill of gaps up to 10 frames (a third of a second).
                   Longer gaps stay empty: better a gap than an invented hand.
 6. lowpass        zero-phase Butterworth filter, run forwards and backwards (filtfilt)
                   so peaks don't shift in time. Each unbroken stretch is filtered on its
                   own because the filter can't cross a gap. The cutoff given is the
                   -3 dB point of the whole forward-backward filter (Winter's correction).
                   Defaults: 6 Hz for the body, 8 Hz for the hands.

residual_analysis() is Winter's method for choosing the cutoff from the data itself, and
segment_lengths() measures how much bone lengths wobble, a simple check of jitter.
All lengths are in millimetres.
"""
import warnings

import numpy as np
from scipy.signal import butter, filtfilt

from keypoints import N_POINTS, RH0, SEGMENTS

DEFAULTS = dict(
    min_confidence=0.5,       # MediaPipe visibility below this: drop the 2D point
    image_margin=0.02,        # points further than 2% of the width outside the picture: drop
    max_reprojection_px=15.0, # 3D point disagrees with a camera by more than this...
    reprojection_factor=3.0,  # ...and by more than 3x that point's median error: drop
    spike_factor=3.0,         # a jump 3x the point's usual movement around then...
    spike_min_mm_body=25.0,   # ...and at least this big (mm in one frame)...
    spike_min_mm_hand=15.0,
    spike_max_frames=3,       # ...that comes back within this many frames: a spike
    max_speed_mm_s=5000.0,    # faster than 5 m/s into and out of a frame: a spike
    max_gap=10,               # fill gaps up to this many frames
    cutoff_body_hz=6.0,
    cutoff_hand_hz=8.0,
    order=2,                  # Butterworth order; run twice by filtfilt
)


def runs(mask):
    """[(start, stop), ...] for each stretch where mask is True (stop exclusive)."""
    m = np.concatenate([[False], np.asarray(mask, bool), [False]])
    d = np.diff(m.astype(np.int8))
    return list(zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]))


# ------------------------------------------------------------------ 2D

def drop_bad_2d(keypoints, image_sizes, min_confidence=0.5, image_margin=0.02):
    """keypoints (n_cams, n_frames, n_points, 3): x px, y px, confidence.
    Returns (points2d with NaN where dropped, weights, counts)."""
    pts = np.array(keypoints[..., :2], float)
    conf = np.array(keypoints[..., 2], float)
    present = np.isfinite(pts).all(-1)
    low = present & (conf < min_confidence)
    outside = np.zeros_like(present)
    for c, (w, h) in enumerate(image_sizes):
        m = image_margin * w
        x, y = pts[c, ..., 0], pts[c, ..., 1]
        with np.errstate(invalid="ignore"):
            outside[c] = present[c] & ((x < -m) | (x > w + m) | (y < -m) | (y > h + m))
    drop = low | outside
    pts[drop] = np.nan
    weights = np.where(np.isfinite(pts).all(-1), np.clip(np.nan_to_num(conf, nan=1.0), 0.05, 1.0), 0.0)
    counts = {"2d_present": int(present.sum()), "2d_low_confidence": int(low.sum()),
              "2d_outside_picture": int((outside & ~low).sum())}
    return pts, weights, counts


# ------------------------------------------------------------------ 3D cleaning

def drop_bad_3d(xyz, err, used, max_reprojection_px=15.0, reprojection_factor=3.0):
    """NaN out 3D points where a camera that was used disagrees by more than
    max(max_reprojection_px, reprojection_factor x that point's median error).
    used: (n_cams, n_frames, n_points) True where that camera's 2D point went into the 3D point."""
    worst = np.where(used, err, 0.0).max(0)
    have = np.isfinite(xyz).all(-1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        typical = np.nanmedian(np.where(have, worst, np.nan), axis=0)
    limit = np.maximum(max_reprojection_px, reprojection_factor * np.nan_to_num(typical))
    bad = have & (worst > limit)
    out = xyz.copy()
    out[bad] = np.nan
    return out, int(bad.sum())


def _rolling_nanmedian(x, w):
    """Median over frames i-w..i+w, ignoring NaN. x: (n_frames, ...)."""
    pad = np.full((w,) + x.shape[1:], np.nan)
    xp = np.concatenate([pad, x, pad])
    win = np.lib.stride_tricks.sliding_window_view(xp, 2 * w + 1, axis=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(win, axis=-1)


def drop_spikes(xyz, fps, spike_factor=3.0, spike_min_mm_body=25.0, spike_min_mm_hand=15.0, spike_max_frames=3,
                max_speed_mm_s=5000.0):
    """NaN out excursions (jump away, come back within spike_max_frames) and impossible speeds.
    Returns (xyz, count)."""
    out = xyz.copy()
    total = 0
    for p in range(xyz.shape[1]):
        x = out[:, p]
        idx = np.nonzero(np.isfinite(x).all(1))[0]
        if len(idx) < 8:
            continue
        v = np.diff(x[idx], axis=0) / np.diff(idx)[:, None]           # mm per frame, into frame idx[i + 1]
        speed = np.linalg.norm(v, axis=1)
        usual = _rolling_nanmedian(speed[:, None], 7)[:, 0]
        floor = spike_min_mm_hand if p >= RH0 else spike_min_mm_body
        big = speed > np.maximum(floor, spike_factor * usual)
        spike = np.zeros(len(x), bool)
        for i in np.nonzero(big)[0]:
            for j in range(i + 1, min(i + 1 + spike_max_frames, len(v))):
                if big[j] and np.linalg.norm(v[i:j + 1].sum(0)) < 0.5 * speed[i]:   # came back
                    spike[idx[i + 1:j + 1]] = True
                    break
        # impossible speed into and out of a frame
        fast = speed * fps > max_speed_mm_s
        both = np.zeros(len(idx), bool)
        both[1:-1] = fast[:-1] & fast[1:]
        spike[idx[both]] = True
        out[spike, p] = np.nan
        total += int(spike.sum())
    return out, total


def fill_gaps(xyz, max_gap=10):
    """Straight-line fill of gaps up to max_gap frames with data on both sides.
    Returns (filled, mask of filled values (n_frames, n_points))."""
    out = xyz.copy()
    filled = np.zeros(xyz.shape[:2], bool)
    for p in range(xyz.shape[1]):
        ok = np.isfinite(xyz[:, p]).all(1)
        for a, b in runs(~ok):
            if a == 0 or b == len(ok) or b - a > max_gap:
                continue
            t = (np.arange(a, b) - (a - 1)) / (b - (a - 1))
            out[a:b, p] = xyz[a - 1, p] + t[:, None] * (xyz[b, p] - xyz[a - 1, p])
            filled[a:b, p] = True
    return out, filled


# ------------------------------------------------------------------ smoothing

def corrected_wn(cutoff_hz, fps, order, passes=2):
    """Normalized cutoff (0-1, 1 = Nyquist) for scipy's butter() so that running the filter
    `passes` times (filtfilt = 2) gives -3 dB at cutoff_hz. The double pass's correction is
    applied to the analogue (prewarped) frequency, then mapped back: correcting the digital
    frequency directly, as before, put the real cutoff about 7% too high at 30 fps
    (6.4 Hz for 6 Hz, 9.0 for 8)."""
    correction = (2 ** (1 / passes) - 1) ** (1 / (2 * order))
    warped = np.tan(np.pi * cutoff_hz / fps) / correction
    return min(2 / np.pi * np.arctan(warped), 0.99)


def _design(cutoff_hz, fps, order):
    return butter(order, corrected_wn(cutoff_hz, fps, order))


def lowpass(xyz, fps, cutoff_hz, order=2):
    """Zero-phase Butterworth per point, per unbroken stretch. cutoff_hz: a number or one per point.
    Stretches too short to filter are left as they are."""
    cut = np.broadcast_to(np.asarray(cutoff_hz, float), (xyz.shape[1],))
    out = xyz.copy()
    designs = {}
    for p in range(xyz.shape[1]):
        if cut[p] not in designs:
            designs[cut[p]] = _design(cut[p], fps, order)
        b, a = designs[cut[p]]
        padlen = 3 * max(len(a), len(b))
        ok = np.isfinite(xyz[:, p]).all(1)
        for s, e in runs(ok):
            if e - s > padlen:
                out[s:e, p] = filtfilt(b, a, xyz[s:e, p], axis=0, padlen=padlen)
    return out


def cutoffs_per_point(body_hz, hand_hz, n_points=N_POINTS):
    return np.array([hand_hz if p >= RH0 else body_hz for p in range(n_points)])


def residual_analysis(xyz, fps, points, cutoffs=None, order=2):
    """Winter's residual analysis (Biomechanics and Motor Control of Human Movement, ch. 3).
    For each cutoff, the RMS difference between the data and the filtered data. At high
    cutoffs only noise is removed, so the residual falls on a straight line; the cutoff
    where the residual curve meets that line's intercept removes about as much signal as
    noise. Returns (suggested cutoff in Hz or None, cutoffs, residuals in mm)."""
    nyq = fps / 2
    if cutoffs is None:
        cutoffs = np.arange(1.0, 0.95 * nyq, 0.5)
    sub = xyz[:, points]
    if np.isfinite(sub).all(-1).sum() < 10 * fps:
        return None, cutoffs, np.full(len(cutoffs), np.nan)
    res = []
    for fc in cutoffs:
        f = lowpass(sub, fps, fc, order)
        d = (sub - f)[np.isfinite(sub).all(-1)]
        res.append(np.sqrt(np.mean(d ** 2)))
    res = np.array(res)
    tail = cutoffs >= 0.6 * nyq
    if tail.sum() < 3:
        return None, cutoffs, res
    slope, intercept = np.polyfit(cutoffs[tail], res[tail], 1)
    below = np.nonzero(res <= intercept)[0]
    return (float(cutoffs[below[0]]) if len(below) else None), cutoffs, res


# ------------------------------------------------------------------ checks

def segment_lengths(xyz):
    """{segment: (median mm, spread mm, frames)} for segments whose length shouldn't change.
    The spread is a robust SD (1.4826 x median absolute deviation), so a few wild frames
    don't swamp it."""
    out = {}
    for name, (a, b) in SEGMENTS.items():
        L = np.linalg.norm(xyz[:, b] - xyz[:, a], axis=1)
        L = L[np.isfinite(L)]
        if len(L) >= 10:
            med = float(np.median(L))
            out[name] = (med, float(1.4826 * np.median(np.abs(L - med))), len(L))
        else:
            out[name] = (np.nan, np.nan, len(L))
    return out


# ------------------------------------------------------------------ all of it

def clean_and_smooth(xyz_raw, err, used, fps, **settings):
    """Steps 3-6 on triangulated points. Returns (xyz, info) where info has the counts of
    what each step removed or filled, and the intermediate arrays for checking."""
    s = {**DEFAULTS, **settings}
    xyz, n_reproj = drop_bad_3d(xyz_raw, err, used, s["max_reprojection_px"], s["reprojection_factor"])
    xyz, n_spikes = drop_spikes(xyz, fps, s["spike_factor"], s["spike_min_mm_body"], s["spike_min_mm_hand"],
                                s["spike_max_frames"], s["max_speed_mm_s"])
    cleaned = xyz
    xyz, filled = fill_gaps(xyz, s["max_gap"])
    cut = cutoffs_per_point(s["cutoff_body_hz"], s["cutoff_hand_hz"], xyz.shape[1])
    smoothed = lowpass(xyz, fps, cut, s["order"])
    info = {
        "settings": s,
        "points_3d_raw": int(np.isfinite(xyz_raw).all(-1).sum()),
        "dropped_reprojection": n_reproj,
        "dropped_spikes": n_spikes,
        "filled": int(filled.sum()),
        "points_3d_final": int(np.isfinite(smoothed).all(-1).sum()),
        "cleaned": cleaned,
        "filled_mask": filled,
    }
    return smoothed, info
