# Markerless_Mocap

Markerless upper-limb motion capture for ARAT and Fugl-Meyer sessions: multi-camera recording, MediaPipe tracking, 3D reconstruction and joint angles.

Putrino Lab, Abilities Research Center (ARC), Mount Sinai.

The goal is to measure arm, forearm and finger movement while a patient does the Action Research Arm Test (ARAT) or the Fugl-Meyer Upper Extremity assessment (FMA-UE) in clinic, with ordinary cameras and no markers on the body. Later the kinematics will be combined with EMG.

> **Data rule.** This repository is public. Never commit video, recordings, calibration recordings, keypoints, joint angles, or anything about a participant. The `.gitignore` blocks the common formats, but read `git status` before every commit. Recordings stay on Mount Sinai-approved storage.

## How it works

```
 cameras (Orbbec Femto Mega x2-3, Azure Kinect DK)
    │  acquisition/record_session.py     every camera's JPEG frames + a timestamp for every frame
    ▼
 recording folder  ──  acquisition/check_session.py   frame rate, dropped frames, camera alignment
    │
    │  calibration (ChArUco board, recorded at the start and end of every session)
    ▼
 2D keypoints per camera (MediaPipe: 33 body points, 21 per hand)
    ▼
 3D keypoints (processing/triangulate.py)  ──  filtering, joint angles, hand opening
    ▼
 demo video + summary  (both cameras with the tracking drawn on, a 3D view, a quality timeline)
```

We call MediaPipe directly instead of going through FreeMoCap. [docs/why_our_own_pipeline.md](docs/why_our_own_pipeline.md) explains why and shows that our triangulation reproduces FreeMoCap's 3D output exactly.

## What's here

| Folder | What it does |
|---|---|
| `acquisition/` | Find cameras, record from all of them at once, check a recording, export videos |
| `processing/` | Read recordings and line the cameras up in time; triangulate 2D points into 3D |
| `tools/` | Rescue a recording from a damaged flash drive |
| `config/` | Which camera is which (`cameras.toml`), Orbbec sync settings |
| `envs/` | The conda environment for recording |
| `docs/` | Camera setup, recording protocol, troubleshooting, design notes |
| `tests/` | Automated checks that run without any cameras |

## Getting started

### 1. Install (once per computer)

1. **Miniforge** (conda): https://conda-forge.org/download/ . Open the "Miniforge Prompt" for every command below.
2. **FFmpeg**, for exporting videos: `winget install Gyan.FFmpeg`, then close and reopen the prompt.
3. **Azure Kinect only:** Microsoft's Azure Kinect Sensor SDK 1.4.1 (Windows installer). It also installs the Azure Kinect Viewer.
4. This repository and its environment:
   ```bat
   cd %USERPROFILE%\Documents
   git clone https://github.com/Putrino-Lab/Markerless_Mocap
   cd Markerless_Mocap
   conda env create -f envs\capture.yml
   conda activate mocap-capture
   ```

### 2. Set up the cameras

Follow [docs/camera_setup.md](docs/camera_setup.md): where each camera goes, heights and angles, power and USB.

Then check that the computer sees every camera, and give any new one a label:
```bat
python acquisition\check_devices.py
python acquisition\check_devices.py --register
```
Write each label (cam1, cam2, ...) on tape on the camera.

### 3. Record a session

Follow [docs/recording_protocol.md](docs/recording_protocol.md). In short:
```bat
python acquisition\record_session.py --label calib-start --seconds 60
python acquisition\record_session.py --label arat
python acquisition\record_session.py --label calib-end --seconds 60
```
Press **q** in the preview window to stop. Recordings go to `Documents\mocap-work\recordings\` on the laptop's own drive. Never record straight to a flash drive (see [docs/troubleshooting.md](docs/troubleshooting.md)).

### 4. Check it
```bat
python acquisition\check_session.py "<recording folder>"
```
You want 30 fps, no dropped frames, and every camera within half a frame (16.7 ms) of the others.

### 5. Process it

Being built: calibration, MediaPipe 2D tracking, triangulation, joint angles and the demo video are moving over from the first working version. See the status below.

## Status

| Piece | State |
|---|---|
| Recording from Orbbec Femto Mega | Working (tested Nov 2026, 2 cameras, 1080p30) |
| Recording from Azure Kinect DK | Written; first test with the device pending |
| Recording check, video export, flash-drive rescue | Working |
| Triangulation | Working; matches FreeMoCap to 0.0000 mm on the same 2D points |
| Calibration for 3-4 mixed cameras | Next |
| MediaPipe 2D tracking without FreeMoCap | Next |
| Joint angles, hand opening, demo video | Moving over from the first version |
| Hardware sync (Arduino trigger) | Planned; cameras are lined up by computer timestamps until then |
| EMG | Later |

## Running the tests

```bat
conda activate mocap-capture
pip install pytest
python -m pytest tests
```
The tests use a simulated camera, so no hardware is needed.

## License

Apache License 2.0. See `LICENSE`.
