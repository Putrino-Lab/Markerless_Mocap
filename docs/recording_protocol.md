# Recording protocol

What to do before, during and after a session. Commands run in the Miniforge Prompt from the repository folder:

```bat
conda activate mocap-capture
cd %USERPROFILE%\Documents\Markerless_Mocap
```

## Before the patient arrives

1. **Laptop:** plugged in, and sleep turned off while plugged in (Settings > System > Power). Recording to the laptop's own drive needs about 0.24 GB per camera per minute; `record_session.py` tells you how many minutes fit.
2. **Cameras:** tripods on their tape marks, heads locked. Close Orbbec Viewer and Azure Kinect Viewer.
3. **Check them:**
   ```bat
   python acquisition\check_devices.py
   ```
   Every camera listed, every one on USB3.
4. **Room:** as few other people in the cameras' views as possible (the tracker follows one person per camera and can jump to the wrong one). The therapist beside the patient can't be avoided: after the session, draw a box around the patient in each camera with `processing\pick_regions.py` before processing. Clear tall objects (laptop screens, boxes) from between the cameras and the table.
5. **Calibration at the start:** one person moves the ChArUco board slowly through the space where the patient's arms and hands will be, tilting it in every direction, for 60 seconds. Slowly matters: until the cameras are hardware-synced, each camera's frame can be up to 17 ms apart, and `calibrate.py` skips moments when the board moves too fast. For the last 5 seconds, lay the board flat on the table where at least one camera can see it, and note the time on the preview (it gives the calibration a true "up", used for trunk lean):
   ```bat
   python acquisition\record_session.py --label calib-start --seconds 60
   ```
   Then, any time before processing (it takes about 2 minutes):
   ```bat
   conda activate mocap-process
   python processing\calibrate.py calib-start --floor 57
   ```
   `--floor 57` = the board was lying flat 57 s into the recording. Read `calibration_report.txt`: under 1 px per camera and board squares within 1% of 80 mm is good.

## The session

Patient seated, sleeves above the elbows, no watch or bracelets.

Record each test as its own recording, so they're easy to find later:
```bat
python acquisition\record_session.py --label arat
python acquisition\record_session.py --label fma-ue
```
Press **q** in the preview window to stop. Wait for "Saved" before starting the next one.

At the start of every recording:

1. The patient (or the PT, if the patient can't) **claps once** in front of the chest, where every camera can see it. Software uses the clap to check the cameras are lined up.
2. The patient sits still with **arms resting on the table for 3 seconds**: a reference pose.

During the recording, write down the clock time when each item starts. The recordings keep the computer's clock, so these times find each item later.

### ARAT order (standard)

| Subtest | Items |
|---|---|
| Grasp | 10 cm block, 2.5 cm block, 5 cm block, 7.5 cm block, cricket ball, sharpening stone (each onto the shelf) |
| Grip | Pour water cup to cup, 2.25 cm tube, 1 cm tube, washer over bolt |
| Pinch | Ball bearing and marble, each with ring finger, index finger and middle finger against the thumb (6 items) |
| Gross movement | Hand behind head, hand on top of head, hand to mouth |

### Watch the preview

- **"WARNING: disk falling behind"** that keeps climbing: stop with q and free up space.
- **"STOPPED: writing failed"**: the drive failed. Everything recorded up to that point is saved. Fix the drive problem and record again.

## After the patient leaves

1. **Calibration at the end**, without touching the cameras first:
   ```bat
   python acquisition\record_session.py --label calib-end --seconds 60
   ```
2. **Check every recording** (right after each one is quickest: `latest` is the one just recorded):
   ```bat
   python acquisition\check_session.py latest
   ```
   Want: 30 fps, no dropped frames, every camera within half a frame of the others.
3. **Copy** the recording folders to Mount Sinai-approved storage, then delete them from the laptop once the copy is checked. Never commit recordings to this repository.
