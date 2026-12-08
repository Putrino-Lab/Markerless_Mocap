# Why our own pipeline (and where FreeMoCap fits)

We started with [FreeMoCap](https://freemocap.org) 1.8, which records, calibrates, runs MediaPipe and triangulates through a GUI. It worked: our first 10-minute two-camera test came out of it. But for this project it's a thin layer over parts we can call directly, and it's missing parts we need.

## What FreeMoCap did for us

We read its code (version 1.8.2) to see exactly what happens to our data:

| Step | What FreeMoCap does | Our replacement |
|---|---|---|
| 2D keypoints | Runs MediaPipe Holistic on each video | Call MediaPipe directly: a few lines |
| 3D keypoints | DLT triangulation on undistorted points | `processing/triangulate.py`, about 60 lines from the textbook method |
| Smoothing | Fills gaps up to 10 frames, then a 7 Hz low-pass Butterworth filter | A few dozen lines with SciPy |
| Calibration | Anipose ChArUco calibration | OpenCV ChArUco calibration that keeps each camera's factory lens values fixed. On Nov 24, 2026 it fit the board to 0.63 px RMS across two cameras |

### The check

From the same MediaPipe 2D points (FreeMoCap's own output for a 45-second, 1,350-frame recording) and the same calibration, `processing/triangulate.py` reproduces FreeMoCap's 3D points to within 0.0000 mm on all 66,684 triangulated points, with identical reprojection error (4.164 and 4.414 px median in the two cameras). It takes 1.5 seconds.

## What we need that FreeMoCap doesn't do

Done in this repository (details in [how_it_works.md](how_it_works.md)):

- Recording from Orbbec and Azure Kinect cameras with a timestamp for every frame, and lining unsynced cameras up in time.
- Using MediaPipe's confidence for each point. FreeMoCap throws it away, so a camera that's guessing counts as much as one that sees clearly.
- Dropping a bad camera's view when there are three or more cameras.
- Looking only inside a box around the patient, so the therapist beside them isn't tracked by mistake.
- Joint angles and hand measures, and a quality report, viewer and demo video showing where tracking fails and why.

Still to come: ARAT and Fugl-Meyer item segments, hardware sync (ready, waiting for parts), syncing with EMG.

## What FreeMoCap costs

- A 3+ GB install (PyTorch, Qt and more).
- About 2 hours to process 10 minutes of two-camera video on our laptop, and about 14 GB of output.
- Its license is AGPL-3.0. None of its code can be copied into this repository, which is Apache 2.0, without changing the whole repository's license. We only call it from outside, if at all.

## How we use it now

As a cross-check. Run FreeMoCap and our pipeline on the same recording and compare the 3D points. They should agree; if they don't, one of them has a bug.

`process_recording.py --from-freemocap` reads the 2D points FreeMoCap already found, which also saves re-running MediaPipe on older recordings. On the Nov 17 grasp recording (same 2D points, same calibration) our raw 3D points match FreeMoCap's to 0.0002 mm; after cleaning and filtering, the two agree to a median of 0.2 mm for the arms and 1.4 mm for the right hand (the differences are the filtering choices). Our own calibration of the Nov 24 end-of-session recording matches the calibration made then to 0.01° and under 1 mm, with 0.55 and 0.64 px leftover error and the board's squares measuring 80.0 mm in 3D.

## MediaPipe versions

MediaPipe has two ways to run the body and hand models:

- **Holistic** (the "solutions" API): body, both hands and face in one call, with the hands found from the body's wrist positions. FreeMoCap uses this. MediaPipe 0.10.21 is the last release that has it: releases from 0.10.30 on dropped it, and FreeMoCap's 0.10.14 is no longer on PyPI.
- **Pose Landmarker and Hand Landmarker** (the "tasks" API): current and supported, with separate model files.

We pin MediaPipe 0.10.21 and use Holistic first, so our results can be compared with FreeMoCap's (the same Holistic API, a later release). Then we try the tasks API, and later stronger whole-body models such as RTMPose (through Pose2Sim), on the same recordings.
