# processing

| File | What it does |
|---|---|
| `session_io.py` | Reads a recording and lines the cameras up in time: for each frame of the camera that started last, picks every other camera's nearest frame. Writes time-aligned videos without re-encoding |
| `triangulate.py` | 2D keypoints from calibrated cameras to 3D points (DLT), with optional per-camera confidence weights and the reprojection error in each camera |

Coming next: multi-camera calibration, MediaPipe 2D tracking, filtering, joint angles and the demo video.
