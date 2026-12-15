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
    │  processing/calibrate.py           where every camera is (ChArUco board, bundle adjustment)
    ▼
 2D keypoints per camera (processing/detect_2d.py: MediaPipe, 33 body points, 21 per hand)
    ▼
 3D keypoints (triangulate.py) ── cleaning and jitter filtering (filtering.py) ── joint angles (angles.py)
    ▼
 viewer.html (videos with tracking, 3D skeleton you can turn, angles, quality timeline),
 summary.txt, angles.csv, points_3d.csv, demo.mp4
                                         all run by processing/process_recording.py
                                         (processing/process_all.py: every recording of a day)
```

We call MediaPipe directly instead of going through FreeMoCap. [docs/how_it_works.md](docs/how_it_works.md) walks through every step: how MediaPipe is called, calibration, triangulation, filtering and angles, with the checks against FreeMoCap. [docs/why_our_own_pipeline.md](docs/why_our_own_pipeline.md) explains why we moved away from FreeMoCap.

**On session day,** double-click the **ARCHIE** shortcut (or **`Start ARCHIE.bat`**): [ARCHIE](docs/using_the_app.md), the ARC Holistic Impairment Evaluator, runs every step with buttons, from checking the cameras to the results: a dark page with **Capture** (live pictures with the skeleton and the calibration board drawn on them, each camera's timing and exposure, the FMA-UE/ARAT recorder) and **Process & Playback** (calibration, boxes, processing, and each take's viewer inside the page). It records the FMA-UE (and the ARAT) task by task, with as many takes per task as needed and the PT's scores for each take, and writes one labelled joint-angle file per take. It saves the session as it goes so anyone can pick it up. [docs/session_day.md](docs/session_day.md) has the same steps as commands.

## What's here

| Folder | What it does |
|---|---|
| `app/` | The mocap app: a button for every step of a session (`Start ARCHIE.bat`, `Practice ARCHIE.bat`; `make_shortcuts.bat` puts them on the desktop and in the Start menu; `Update ARCHIE.bat` gets the newest code) |
| `acquisition/` | Find cameras, record from all of them at once, check a recording, export videos |
| `processing/` | Calibrate, run MediaPipe, build and filter the 3D skeleton, joint angles, viewer and demo video |
| `hardware/` | The Arduino trigger box for hardware sync (sketch and wiring) |
| `tools/` | Rescue a recording from a damaged flash drive; check which Orbbec cameras and modes will start |
| `config/` | Which camera is which (`cameras.toml`), Orbbec sync settings |
| `envs/` | Conda environments: `capture.yml` for recording, `process.yml` for processing |
| `docs/` | How it works, session-day checklist, camera setup, recording protocol, processing guide, troubleshooting |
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
   set PYTHONNOUSERSITE=1
   conda env create -f envs\capture.yml
   conda env create -f envs\process.yml
   conda activate mocap-capture
   ```
   `mocap-capture` is for recording, `mocap-process` for processing (it has MediaPipe 0.10.21, the last release with Holistic). `set PYTHONNOUSERSITE=1` keeps pip from skipping packages it finds in `%APPDATA%\Python`, which the environments can't see once active.

   Run these in **Miniforge Prompt** (Start menu). On a managed laptop where PowerShell scripts are blocked, `conda` won't work in PowerShell; Miniforge Prompt and the app's .bat launchers aren't affected.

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
```bat
conda activate mocap-process
python processing\calibrate.py "<calibration recording folder>"
python processing\process_recording.py "<recording folder>" --calibration "<calibration recording folder>"
```
Then open `<recording folder>\processed\viewer.html`. MediaPipe takes 1.5-2.5 hours for a 10-minute recording; try `--start 60 --end 180` first. Everything about processing, including how to run last week's recordings: [docs/processing_guide.md](docs/processing_guide.md).

## Status

| Piece | State |
|---|---|
| Recording from Orbbec Femto Mega | Working (tested Nov 2026, 2 cameras, 1080p30) |
| Recording from Azure Kinect DK | Found and labelled cam3 (Dec 2026); first recording pending |
| Mocap app: task-by-task FMA-UE/ARAT takes, PT scores, live view | Working with simulated cameras (tests); first real session pending |
| App, Dec 2026 page: live 2D skeleton and board finder, camera timing, exposure button, boxes and viewer in the page | Working with simulated cameras (tests); not yet tried on the Femtos and Kinect |
| Recording check, video export, flash-drive rescue | Working |
| Triangulation | Working; matches FreeMoCap to 0.0002 mm on the same 2D points |
| Calibration for 2-4 mixed cameras | Working; on the Nov 24 recording it matches the calibration made then to 0.01° and under 1 mm. Tested on 3 synthetic cameras |
| MediaPipe 2D step without FreeMoCap | Written and tested with a stand-in detector; first run on a real recording pending |
| RTMPose as a second detector, MediaPipe vs RTMPose comparison | Written and tested with stand-in models; first run on the Dec 2 FMA-UE recording pending |
| Cleaning and jitter filtering, joint angles, hand measures | Working on the Nov 17 recording (FreeMoCap's 2D points) |
| Viewer and demo video | Working |
| Hardware sync (Arduino trigger) | Sketch and software written and tested against a simulated Arduino; waiting for the hub and parts |
| Azure Kinect, third Femto Mega | Supported in the code; waiting for set-up |
| EMG | Later |

## Running the tests

```bat
conda activate mocap-process
python -m pytest tests
```
The tests use simulated cameras, a synthetic person and a stand-in for MediaPipe, so no hardware or recordings are needed.

## License

Apache License 2.0. See `LICENSE`.
