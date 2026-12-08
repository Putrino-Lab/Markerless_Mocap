# How the pipeline works: MediaPipe, calibration, triangulation and filtering

This is the technical walk-through: what every step does to the data, which function does it, the maths behind it, how it compares with FreeMoCap, and the checks that show it's right. For running it, see [processing_guide.md](processing_guide.md); for a session, [session_day.md](session_day.md).

## The short version

```
record_session.py      every camera's JPEG frames + a timestamp for each frame
      │
session_io.py          line the cameras up in time: frame k = the same moment in every camera
      │
calibrate.py           where every camera is, from a ChArUco board recording
      │                (lens values from the camera; positions by bundle adjustment)
detect_2d.py           MediaPipe Holistic on every frame of every camera: 75 points (x, y, confidence)
      │
triangulate.py         2D points from 2+ calibrated cameras -> 3D points (DLT, weighted by confidence)
      │
filtering.py           drop bad points -> fill short gaps -> zero-phase Butterworth low-pass
      │
angles.py              elbow, shoulder, wrist, grip aperture, hand closure, wrist speed, trunk
      │
process_recording.py   runs all of the above; summary.txt, angles.csv, quality.csv, viewer.html
```

Every step is a few hundred lines of plain Python using OpenCV, NumPy, SciPy and MediaPipe. Nothing is hidden behind a GUI.

## What FreeMoCap did, and what replaces it

FreeMoCap 1.8 is a GUI around the same building blocks. We read its source (1.8.2) to see exactly what it does with our data, then rebuilt each step so we control it. None of its code is copied (it's AGPL-3.0; this repository is Apache 2.0).

| Step | FreeMoCap 1.8.2 | This repository | Evidence they agree |
|---|---|---|---|
| Recording | Webcam-oriented recorder | `acquisition/record_session.py`: Orbbec Femto Mega and Azure Kinect, a timestamp and byte position for every frame | n/a |
| Time alignment | Synchronises videos by frame count | `session_io.align()`: nearest frame by timestamp, reports the worst gap | n/a |
| Calibration | Anipose ChArUco calibration | `calibrate.py`: OpenCV ChArUco, factory lens values, bundle adjustment | Same camera positions as the Nov 24 calibration to 0.01° and under 1 mm |
| 2D keypoints | MediaPipe Holistic, model complexity 2, own smoothing on, 0.5 confidence | `detect_2d.py`: the same model and the same settings, called directly | Same model, same settings; `--from-freemocap` reads FreeMoCap's 2D output for side-by-side checks |
| 3D keypoints | DLT triangulation | `triangulate.py`: DLT, plus confidence weighting and dropping a disagreeing camera when there are 3+ | Raw 3D identical to FreeMoCap's to 0.0002 mm on the same 2D points |
| Smoothing | Gap fill, Butterworth low-pass | `filtering.py`: outlier removal first, then gap fill and a zero-phase Butterworth | After filtering, median 0.2 mm (arms) and 1.4 mm (hand) from FreeMoCap's |
| Outputs | CSV/NPY of 3D points, Blender add-on | Joint angles, quality report, interactive viewer, demo video | n/a |

So the answer to "do we need FreeMoCap?" is no. MediaPipe is a library you call on an image, and the rest is standard geometry. We keep FreeMoCap only as a cross-check. [why_our_own_pipeline.md](why_our_own_pipeline.md) has the longer comparison.

---

## 1. Lining the cameras up in time — `processing/session_io.py`

Until the hardware trigger is wired, each camera runs on its own clock, so frame 100 in one camera isn't frame 100 in another. `record_session.py` writes, for every frame, the moment the laptop received it (`system_timestamp_us`), and the cameras share that clock.

`align(cams)` takes the camera that started last as the reference. For each of its frames, it picks the frame from every other camera that is nearest in time. After this, frame *k* is the same moment in every camera, within half a frame (≤ 16.7 ms at 30 fps). The report says how big the worst gap was, and how often a camera had dropped a frame (that frame is used twice).

- `load_session(folder)`: reads `session.json` and each camera's `_frames.csv`.
- `clip(folder, start_s, end_s)`: the aligned frames in a time window, with each camera's frame numbers (`picks`).
- `FrameReader(cam).image(i)`: decodes frame *i* straight from the `.mjpeg` using its byte position (no intermediate video files).
- `find_recording("arat")`: lets every script take a recording's label instead of its folder path.

With the Arduino trigger (see `hardware/README.md`), every camera exposes on the same pulse, and this alignment becomes exact.

## 2. Calibration — `processing/calibrate.py`

Calibration answers two questions for each camera: how its lens maps directions to pixels (*intrinsics*), and where it is and which way it points (*extrinsics*).

**The camera model** (OpenCV's pinhole camera with lens distortion). A world point **X** (mm) is first moved into the camera's coordinates, **x** = R **X** + t. Then it's projected (*x/z, y/z*), bent by the lens distortion (radial k1…k6, tangential p1, p2), and scaled by the focal lengths and centre (fx, fy, cx, cy) into pixels.

**Steps:**

1. **Find the board** (`detect_all`). This runs OpenCV's ChArUco detector on every frame of every camera. The board in `config/charuco_board.toml` is 7×5 squares of 80 mm with ArUco 4×4 markers. Each detection gives the pixel position of up to 24 numbered inner corners, at sub-pixel accuracy.
2. **Lens values** (`factory_lens`). Femto Mega and Azure Kinect cameras store their factory lens calibration, and `record_session.py` saves it in `session.json`. We use it as is, which leaves fewer unknowns to fit. `--fit-lens` fits it from the board instead (Zhang's method, `cv2.calibrateCamera`).
3. **Correct for unsynced frames** (`corrected_view`). Each corner is moved to the reference camera's moment using its speed in the neighbouring frames. If the board moved too fast to correct (more than 1.5 px), that view is skipped. This step is skipped when the recording used the hardware trigger.
4. **Board pose in each camera** (`board_pose`). `cv2.solvePnP` (IPPE, then Levenberg–Marquardt) gives where the board was relative to that camera in that frame. Views with more than 3 px of error are rejected.
5. **A first guess of where each camera is** (`pair_poses`, `chain_cameras`). For two cameras that saw the board at the same moment, the board pose in each gives their relative position. The average over all shared views (outliers over 5° removed) is the estimate for that pair. Starting from camera 1, cameras are chained through the pairs that share the most views, so a camera only needs to overlap with one other camera, not with camera 1.
6. **Bundle adjustment** (`bundle_adjust`). Everything is refined together: every camera's pose and the board's pose in every view (up to 300 views). The goal is to minimise the pixel distance between where corners were seen and where the calibration says they should be. SciPy's `least_squares` does this with a robust (Huber) loss and a sparse Jacobian. Corner sightings over 5 px off are set aside and it's fitted again.
7. **Checks** (`square_check`). The leftover error is reported per camera; under 1 px is good. Then every corner is triangulated from the cameras and the spacing between neighbouring corners is measured in 3D. It should be 80.0 mm. This tests the whole calibration against something real.
8. **Optional floor** (`floor_frame`, `--floor SECONDS`). If the board lay flat on the table at that moment, the world is rotated so the table is the origin with z pointing up. This gives a true vertical for trunk lean.
9. **Write** `camera_calibration.toml`, in the anipose/FreeMoCap layout (so FreeMoCap can read ours and we can read theirs), and `calibration_report.txt`. `--compare` reports how far each camera moved compared with an earlier calibration.

Result on the Nov 24 end-of-session recording: 0.57 and 0.65 px leftover error, board squares 80.0 mm (SD 0.4 mm) in 3D, and the same camera positions as the calibration made that day to 0.01°.

## 3. 2D keypoints with MediaPipe — `processing/detect_2d.py`

### Calling MediaPipe

MediaPipe is a Python library. You give it an image, and it returns landmarks with *x* and *y* as fractions of the image width and height. This is the whole call, for one image:

```python
import cv2
import mediapipe as mp                       # mediapipe 0.10.21 (envs/process.yml)

holistic = mp.solutions.holistic.Holistic(
    static_image_mode=False,                 # video: track from frame to frame
    model_complexity=2,                      # the most accurate body model
    smooth_landmarks=True,                   # MediaPipe's own light smoothing (as FreeMoCap)
    min_detection_confidence=0.5,
    min_tracking_confidence=0.5,
    refine_face_landmarks=False)

bgr = cv2.imread("frame.jpg")
h, w = bgr.shape[:2]
result = holistic.process(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))   # MediaPipe wants RGB

if result.pose_landmarks:                     # 33 body points
    wrist = result.pose_landmarks.landmark[16]                     # 16 = right wrist
    print("right wrist at", wrist.x * w, wrist.y * h, "px, visibility", wrist.visibility)
if result.right_hand_landmarks:               # 21 points per hand
    tip = result.right_hand_landmarks.landmark[8]                  # 8 = index fingertip
    print("right index tip at", tip.x * w, tip.y * h, "px")
holistic.close()
```

`HolisticDetector.detect()` is exactly this, and it writes the result into one row of 75 points:

| Points | What | Confidence stored |
|---|---|---|
| 0–32 | MediaPipe body (nose, eyes, shoulders 11/12, elbows 13/14, wrists 15/16, hips 23/24, …) | MediaPipe's *visibility* (0–1) |
| 33–53 | Right hand (wrist, thumb ×4, index ×4, middle ×4, ring ×4, pinky ×4) | 1 when the hand was found |
| 54–74 | Left hand, same order | 1 when the hand was found |

The point names and connections are in `processing/keypoints.py`. This is the same order FreeMoCap uses, so its files can be read directly. Left and right are the person's own sides. Holistic finds each hand from the body's wrist on that side.

### Running it on a recording

`run(clip, out_dir, model, workers, regions)`:

- **One process per camera** (`detect_camera`), so two or three cameras take about as long as one. Each process reads its camera's frames in order with `FrameReader` and calls `detect()`.
- **Boxes around the patient** (`regions.json`, drawn with `pick_regions.py`). Each picture is cropped to its box before MediaPipe sees it, and the points are shifted back into whole-picture pixels. This stops MediaPipe following the therapist sitting beside the patient. It also gives the hands more pixels and speeds things up. On a clinic recording in November, one camera had locked onto the therapist: reprojection error was over 100 px, and with boxes it dropped to 3.7 px.
- **Resumable**: progress is saved every 300 frames to hidden `.partial` files. Running the same command again carries on.
- **Hand mix-ups** (`fix_hand_sides`): if both hands sit on the opposite arm's wrist in a frame, they're swapped back.
- Saves `keypoints_2d.npy`, shaped (cameras, frames, 75, 3) = x px, y px, confidence, with NaN where nothing was found. The settings and MediaPipe version go in `keypoints_2d.json`.

**Speed** on the ARC laptop: about 2 frames per second per camera on the whole picture, 3–4 inside boxes.

**Other sources of 2D points**:
- `load_freemocap()` reads FreeMoCap's `mediapipe_2dData…npy`, matching frames through its `frame_times.csv`. Used for checking against FreeMoCap and for older recordings.
- `--model tasks` uses MediaPipe's newer Pose Landmarker (heavy) and Hand Landmarker (`TasksDetector`). Newer MediaPipe releases dropped Holistic; the release in our test environment (0.10.32) has only the Pose, Hand and Face Landmarkers. The Tasks hand model labels hands as if the picture were mirrored, so `assign_hands()` gives each hand to the nearest body wrist instead. This path is experimental and hasn't been checked on our recordings yet.

## 4. Triangulation — `processing/triangulate.py`

Each camera that saw a point gives a ray from the camera through that pixel. The 3D point is where the rays come closest. We find it with the direct linear transform (DLT; Hartley & Zisserman, *Multiple View Geometry*, §12.2):

1. **Undistort** (`undistort`): pixels become *normalised* image coordinates (*x*, *y*) using the lens values (`cv2.undistortPoints`). After this, camera *i* is just the 3×4 matrix P = [R | t].
2. **Two equations per camera**: *x*·P₃ − P₁ and *y*·P₃ − P₂ (rows of P), each multiplied by that camera's confidence weight *w*. Stacked for all cameras that saw the point, they form a matrix A (2 rows per camera × 4 columns).
3. **Solve** A **X** = 0: **X** is the last right-singular vector of A (SVD), divided by its 4th element.
4. **Batching**: points seen by the same set of cameras have equations of the same shape. Each set is solved in one batched NumPy SVD, so 18,000 frames × 75 points take seconds.
5. **Reprojection error** (`reprojection_error`): the 3D point projected back into each camera (`project`, OpenCV's `projectPoints`), and its pixel distance from where MediaPipe put it. This is the main quality number throughout.
6. **3+ cameras** (`triangulate_robust`): where one camera disagrees by more than 15 px, the point is solved again without each camera in turn, and the best fit is kept.

A point needs at least two cameras. That's why coverage ("seen by 2+ cameras") matters so much with only two cameras.

A runnable miniature, to see the method work:

```python
import numpy as np, cv2, triangulate as tri          # from the processing folder
K = np.array([[1000, 0, 640], [0, 1000, 360], [0, 0, 1.0]])
def cam(angle_deg, x):                                # a camera turned about the vertical, x mm to the side
    R = cv2.Rodrigues(np.array([0, np.radians(angle_deg), 0]))[0]
    return dict(K=K, D=np.zeros(5), R=R, rvec=cv2.Rodrigues(R)[0].ravel(), t=np.array([x, 0, 1800.0]))
cams = [cam(20, -600), cam(-20, 600)]
X = np.array([[[100.0, -50, 200]]])                   # one 3D point (frames=1, points=1)
pts = np.stack([tri.project(X.reshape(-1, 3), c).reshape(1, 1, 2) for c in cams])   # what each camera sees
xyz, err = tri.triangulate(pts, cams)
print(xyz, err)                                       # -> [[[100. -50. 200.]]], error ~0 px
```

Our raw 3D points equal FreeMoCap's to 0.0002 mm on the same 2D points and calibration (Nov 17 recording, 1,350 frames). `tests/test_triangulate.py` checks the method on synthetic cameras.

## 5. Cleaning and jitter filtering — `processing/filtering.py`

MediaPipe's points wobble by a few pixels from frame to frame, occasionally jump to a wrong place, and sometimes go missing. Filtering alone would smear the bad points into their neighbours, so bad points come out first:

| Step | Function | What it removes or does | Default |
|---|---|---|---|
| 1 | `drop_bad_2d` | 2D points MediaPipe rates unsure (visibility < 0.5), or that lie outside the picture (MediaPipe guesses those) | 0.5, 2% margin |
| 2 | (triangulation) | Confidence weights each camera's equations | |
| 3 | `drop_bad_3d` | 3D points a camera disagrees with: reprojection error over 15 px **and** over 3× that point's own usual error (elbows are fuzzier than fingertips) | 15 px, 3× |
| 4 | `drop_spikes` | Excursions: the point jumps away by 3× its usual movement (and at least 25 mm, or 15 mm for hands) and comes back within 3 frames. Real movements, however fast, don't snap back. Also anything faster than 5 m/s in and out of a frame | |
| 5 | `fill_gaps` | Straight-line fill of gaps up to 10 frames (⅓ s). Longer gaps stay empty: better a gap than an invented hand | 10 frames |
| 6 | `lowpass` | Zero-phase Butterworth: 2nd order, run forwards and backwards (`scipy.signal.filtfilt`) so peaks don't shift in time. Each unbroken stretch is filtered on its own. The cutoff is corrected (Winter) so the stated value is the −3 dB point of the whole two-pass filter | 6 Hz body, 8 Hz hands |

- **Choosing the cutoff:** `residual_analysis` is Winter's method (*Biomechanics and Motor Control of Human Movement*). For each cutoff, it computes the RMS residual between the data and the filtered data. At high cutoffs only noise is removed, so the residual falls along a straight line; the suggested cutoff is where the residual curve meets that line's intercept. It's reported in `summary.txt`, and `--auto-cutoff` uses it. On our recordings it suggests 3–4 Hz. MediaPipe's noise isn't white (Holistic smooths itself), so we default to the higher 6/8 Hz to avoid rounding off fast movements.
- **Checking the result:** `segment_lengths` measures how much each bone "changes length" (a robust SD). Real bones don't, so this is a direct measure of tracking error. Filtering halves frame-to-frame jitter (self-test: wrist 1.4 → 0.5 mm per frame), but barely changes bone-length spread (about 10–25 mm). That spread is slow error in where MediaPipe puts the elbow and shoulder, which a low-pass filter can't remove. A body model fitted to the points (inverse kinematics, OpenSim) is the next step for that.

## 6. Joint angles — `processing/angles.py`

All computed from the filtered 3D points, frame by frame (`compute`):

| Measure | Definition |
|---|---|
| Elbow flexion | 180° − angle between upper arm (elbow→shoulder) and forearm (elbow→wrist); 0 = straight |
| Shoulder elevation | Angle between the upper arm and the trunk (shoulder midpoint → hip midpoint); 0 = arm by the side |
| Wrist flexion | Forearm vs. hand (wrist → middle knuckle), measured about the knuckle line (index → pinky knuckle); + flexion, − extension |
| Grip aperture | Thumb tip to index fingertip, mm |
| Hand closure | Mean over index…pinky of the summed knuckle, middle and end joint bend |
| Wrist speed | Central difference of the wrist position, mm/s |
| Trunk forward | Shoulder midpoint's movement along the person's facing direction, from its median position (trunk compensation) |
| Trunk lean | Trunk from vertical. Vertical comes from the calibration's floor (`--floor`), or is estimated from the cameras (`triangulate.estimate_up`: tripod cameras are level side to side, so up is at right angles to every camera's x axis) |

These are vector angles on the body itself, not yet the ISB joint coordinate systems. Those need a fitted body model, which is the same next step as above. They're right for following change within a person; they still need checking against a goniometer before comparing with published norms. `find_claps` finds claps (wrists meeting quickly), used to mark the start of items.

## 7. Quality checks

- **`summary.txt`**:
  - how often each camera saw each arm and hand;
  - reprojection error per camera;
  - what each cleaning step removed;
  - jitter before and after filtering;
  - bone-length spread;
  - angle ranges.
- **`check_tracking.py`**: when errors are large, it tells "a camera is following someone else" apart from "the calibration doesn't fit", using only 2D points. It uses epipolar geometry: a point in one camera must lie on a known line in the other. Per frame, it measures the distance from that line with the calibration (Sampson distance), and compares it with the best geometry the body itself supports (RANSAC essential matrix).
- **`viewer.html`** (`make_viewer.py`) shows:
  - each camera's video with MediaPipe's points, and the 3D skeleton projected back as rings;
  - a 3D view you can turn and zoom;
  - angles before and after filtering;
  - a timeline coloured by how many cameras saw each hand.
- **`make_demo_video.py`**: the same as a 1080p MP4 for slides.

## 8. Where we stand

| Check | Result |
|---|---|
| Triangulation vs FreeMoCap (same 2D, same calibration) | Identical to 0.0002 mm |
| Calibration vs the one made on the day | 0.01°, under 1 mm; 0.57/0.65 px; board squares 80.0 mm |
| Self-test, 10 min, 2 cameras | Arms seen by both cameras 97% of frames, each hand 83–85%; arm reprojection error 4.7 px median, hands 1.4–1.9 px |
| Jitter (self-test) | Halved by filtering (elbow 0.34 → 0.17°, wrist 1.4 → 0.5 mm per frame) |
| Clinic recording with a therapist present | Unusable until boxes were drawn round the patient; then 3.7 px |
| Automated tests (`python -m pytest tests`) | 31 tests: synthetic cameras, board, body, a stand-in for MediaPipe, a simulated Arduino |

**Known limits, and what's next:**

- **Coverage:** with two cameras, each arm is in 3D only about half the time in a clinic session. The fix is the third camera, then a fourth, placed so the therapist is never between a camera and the patient.
- **Sync:** cameras are up to 17 ms apart until the Arduino trigger is wired (sketch, software and tests are ready, in `hardware/`).
- **Accuracy of angles:**
  - bone-length spread of 10–25 mm, which a fitted body model (OpenSim inverse kinematics, through Pose2Sim) addresses;
  - a goniometer comparison to do.
- **Models:** MediaPipe Holistic is pinned at 0.10.21 (0.10.14, which FreeMoCap used, is no longer on PyPI). Next, compare the newer MediaPipe Tasks models and RTMPose on the same recordings.
- **Clinical outputs:** the app now records each FMA-UE/ARAT task as its own takes with the PT's scores, and writes one labelled joint-angle file per take (`processing/export_assessment.py`). Per-task movement measures (range, peak speed, smoothness) are next.

## Function reference

| File | Function | What it does |
|---|---|---|
| `session_io.py` | `load_session`, `align`, `clip` | Read a recording; line cameras up; pick a time window |
| | `FrameReader`, `encode_video` | Read a frame by number; write browser-playable H.264 |
| | `find_recording`, `find_processed` | Accept a label ("arat") or "latest" instead of a path |
| `calibrate.py` | `load_board`, `factory_lens` | Board geometry; camera's stored lens values |
| | `detect_all`, `corrected_view`, `board_pose`, `collect_views` | Find corners; correct for unsynced frames; board pose per view |
| | `pair_poses`, `chain_cameras` | First guess of camera positions |
| | `bundle_adjust`, `distort_project`, `rodrigues` | Joint refinement with the OpenCV lens model |
| | `square_check`, `floor_frame`, `compare` | 3D size check; table as the world; movement since an older calibration |
| `detect_2d.py` | `HolisticDetector`, `TasksDetector` | The MediaPipe calls |
| | `run`, `detect_camera` | All cameras in parallel, resumable, inside boxes |
| | `fix_hand_sides`, `assign_hands` | Left/right hand mix-ups |
| | `load_freemocap`, `load_regions`, `save_regions` | FreeMoCap's 2D output; the boxes |
| `triangulate.py` | `load_cameras`, `save_cameras` | Read/write calibration TOML |
| | `undistort`, `project`, `reprojection_error` | Lens model both ways; the quality number |
| | `triangulate`, `triangulate_robust` | DLT; leave out a disagreeing camera |
| | `camera_centers`, `estimate_up` | Camera positions; the vertical |
| `filtering.py` | `drop_bad_2d`, `drop_bad_3d`, `drop_spikes`, `fill_gaps`, `lowpass` | The cleaning steps in order |
| | `clean_and_smooth` | All of them |
| | `residual_analysis`, `segment_lengths` | Choosing the cutoff; checking the result |
| `angles.py` | `compute`, `wrist_flexion`, `hand_closure`, `speed` | Angles and hand measures |
| | `jitter`, `find_claps` | Wobble measure; clap events |
| `check_tracking.py` | `check`, `sampson_px`, `recording_E` | Camera agreement from 2D only |
| `process_recording.py` | `process`, `summarize`, `write_angles`, `write_quality` | The whole pipeline and its reports |
| `make_viewer.py`, `make_demo_video.py`, `pick_regions.py` | `build`, `make_demo`, `pick` | Viewer, demo video, boxes |
| `keypoints.py` | `NAMES`, `all_links`, `SEGMENTS` | The 75 points and how they connect |

## References

- Lugaresi et al., *MediaPipe: A Framework for Building Perception Pipelines*, 2019; Bazarevsky et al., *BlazePose*, 2020; Zhang et al., *MediaPipe Hands*, 2020.
- Hartley & Zisserman, *Multiple View Geometry in Computer Vision*, 2nd ed., 2004 (DLT §12.2; epipolar geometry ch. 9).
- Zhang, *A flexible new technique for camera calibration*, IEEE TPAMI, 2000.
- Triggs et al., *Bundle Adjustment — A Modern Synthesis*, 2000.
- Garrido-Jurado et al., *Automatic generation and detection of highly reliable fiducial markers under occlusion* (ArUco), Pattern Recognition, 2014.
- Winter, *Biomechanics and Motor Control of Human Movement*, 4th ed., 2009 (filtering and residual analysis, ch. 3).
- Wu et al., *ISB recommendation on definitions of joint coordinate systems … Part II: shoulder, elbow, wrist and hand*, J Biomech, 2005 (for the next step on angles).
