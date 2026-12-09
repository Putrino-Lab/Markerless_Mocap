# Notes for Anyone working in this repo

## The one hard rule
This repository is public. Never add video, recordings, `session.json`, frame logs, calibration
recordings, keypoints, joint angles, or anything about a participant. Check `git status` before every
commit. Test data is generated on the fly (see `tests/`).

## How the code is organised
- Scripts are run from the repository root on Windows, in a Miniforge Prompt:
  `python acquisition\record_session.py ...`. Folders are plain script folders, not packages;
  scripts import their neighbours by name.
- Recording environment: `envs/capture.yml` (Python 3.11, pyorbbecsdk2, pyk4a, OpenCV, NumPy, pyserial).
  Processing environment: `envs/process.yml` (MediaPipe 0.10.21, the last release with Holistic; OpenCV contrib, SciPy, matplotlib).
  Code must run on Python 3.11 with NumPy 1.26 (no f-strings that reuse their own quote character).
- Camera labels come from `config/cameras.toml`; Orbbec sync modes from `config/orbbec_sync.json`.
- A recording is a folder of `<label>_<serial>.mjpeg` + `<label>_<serial>_frames.csv` per camera and a
  `session.json`. `processing/session_io.py` reads it; keep the CSV columns stable.
- Processing writes to `<recording>\processed\` (see processing/README.md); keep that layout stable,
  the viewer and demo video read it.
- Calibration files use the anipose/FreeMoCap TOML layout (`[cam_N]` with matrix, distortions,
  rotation, translation in mm). `processing/triangulate.py` reads them.

## Conventions
- Messages the scripts print are for clinicians and coordinators: plain words, say what to do next.
- New behaviour gets a test in `tests/` that runs without hardware (use `simulated_camera.py`).
  Run `python -m pytest tests` before committing.
- Don't copy code from FreeMoCap (AGPL-3.0); this repo is Apache 2.0. Calling it from outside is fine.
