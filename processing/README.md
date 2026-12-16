# processing

From a recording to 3D joint positions, joint angles and a viewer. Step-by-step instructions are in [docs/processing_guide.md](../docs/processing_guide.md).

```
calibration recording ──► calibrate.py ──► camera_calibration.toml
                                                   │
recording ──► session_io.py (line cameras up) ──► detect_2d.py (MediaPipe) ──► keypoints_2d.npy
                                                   │
                                                   ▼
                     triangulate.py ──► filtering.py ──► angles.py ──► summary, CSVs
                                                   │
                                                   ▼
                                  make_viewer.py (viewer.html), make_demo_video.py (demo.mp4)
```
`process_recording.py` runs the whole chain; the other scripts can also run on their own.

| File | What it does |
|---|---|
| `process_recording.py` | The whole pipeline on one recording (or part of it) → `<recording>\processed\` |
| `process_all.py` | Every recording from one session day with that day's calibration, then a table of arm coverage |
| `calibrate.py` | Camera positions from a ChArUco recording, for 2-4 cameras of any mix; factory lens values; corrects for the cameras not being synced; bundle adjustment; checks the board's size in 3D |
| `detect_2d.py` | MediaPipe on every camera (Holistic, MediaPipe 0.10.21, by default, or the newer Tasks models), one process per camera, resumable. Or reads FreeMoCap's 2D output |
| `triangulate.py` | 2D → 3D (DLT), weighted by MediaPipe's confidence; with 3+ cameras leaves out a camera that disagrees. Also reads and writes calibration files |
| `filtering.py` | Jitter removal: drop unsure and disagreeing points and spikes, fill gaps up to 10 frames, zero-phase Butterworth (6 Hz body, 8 Hz hands); Winter's residual analysis; bone-length check |
| `angles.py` | Elbow flexion, shoulder elevation, wrist flexion, grip aperture, hand closure, wrist speed, trunk forward movement and lean; clap detection |
| `make_viewer.py` + `viewer_template.html` | The interactive viewer: camera videos with 2D points and the 3D skeleton projected back, a 3D view you can turn and zoom, angles before and after filtering, a quality timeline |
| `make_demo_video.py` | The same as a 1080p MP4 for slides |
| `rtmpose_detector.py` | RTMPose as a second 2D detector (`--model rtmpose`): body with feet plus a hand model on a box around each wrist, in the same 75-point layout |
| `compare_detectors.py` | MediaPipe vs RTMPose on one recording (or any two processed folders, `--folders`): 2D and 3D coverage, reprojection error, jitter, segment-length spread, and how far apart the joint angles are |
| `camera_moved.py` | Did a camera move since the calibration? Compares the still background; `process_recording.py` runs it by itself |
| `opensim_fit.py` | Skeleton fit: `export` writes a Pose2Sim project (HALPE_26 .trc); `run`, in the Pose2Sim environment, scales an OpenSim model and runs inverse kinematics |
| `validate_static.py` | Our angles and hand measures against goniometer readings, gauges and wedges held during a staff session |
| `encoder_compare.py` | Our elbow or wrist angle against the encoder brace, frame by frame (hardware-triggered recordings) |
| `gait_events.py` | Heel strikes, toe offs, stride, step and stance times, step length and symmetry from a walking recording |
| `emg_align.py` | EMG from a LabRecorder .xdf onto the video's frames (RMS envelope per frame) |
| `export_hand_labels.py` | Hand-keypoint training labels from frames where 3+ cameras agree (multiview bootstrapping), COCO format. A hand model fine-tuned on them is used with `process_recording.py ... --model rtmpose --rtm-hand-model <file.onnx>` |
| `check_tracking.py` | When the 3D looks wrong: tells a camera following someone else apart from a calibration that doesn't fit, from the 2D points alone |
| `pick_regions.py` | Draw a box around the patient in each camera so MediaPipe ignores the therapist (`regions.json`) |
| `auto_regions.py` | Suggest those boxes from MediaPipe Pose: frames from every take, the person in the middle of most of them, a box round the farthest points reached (`regions_suggested.json`, shown in the app until saved) |
| `live_tracker.py` | For the app: the skeleton (MediaPipe, lightest setting) and the board on the cameras' live pictures, a few times a second; nothing saved |
| `board_detect.py` | Recognises the ChArUco board (ours first, else any by its dictionary and size), finds its corners, says whether it's held still |
| `session_io.py` | Reads a recording, lines the cameras up in time, reads frames by number, writes videos |
| `keypoints.py` | The 75 points (33 body, 21 per hand) and how they connect |

All units are millimetres, degrees and seconds. Coordinates follow the calibration: camera 1 at the origin, or the table if the calibration used `--floor`.
