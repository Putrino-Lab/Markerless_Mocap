# Processing a recording, step by step

Everything runs on the ARC laptop. Recordings, results and calibrations stay in `Documents\mocap-work\` and `freemocap_data\`, outside the repository; nothing here is uploaded anywhere.

## Once: the processing environment

In the Miniforge Prompt:
```bat
cd %USERPROFILE%\Documents\Markerless_Mocap
set PYTHONNOUSERSITE=1
conda env create -f envs\process.yml
conda activate mocap-process
python -m pytest tests
```
About 10 minutes the first time. The tests should all pass.

If MediaPipe or matplotlib later "couldn't load" (for example `No module named 'dateutil'`), pip skipped packages it found in `%APPDATA%\Python` while building the environment. Fix it with:
```bat
conda activate mocap-process
python -m pip install python-dateutil six colorama pygments
python -m pip check
``` Use `conda activate mocap-process` for everything below (recording still uses `mocap-capture`).

Every command below takes a recording's full folder path, or just the label it was recorded with (`calib-start`, `arat`), which picks the newest recording with that label in `Documents\mocap-work\recordings`, or `latest`. The folder it picked is printed first.

## 1. Calibrate

Give it the calibration recording's folder:
```bat
python processing\calibrate.py "%USERPROFILE%\Documents\mocap-work\recordings\2026-11-24_160029_self-calib-end"
```
About 2 minutes. It saves `camera_calibration.toml` and `calibration_report.txt` in that folder. Read the report:

- **Leftover error** per camera: under 1 px is good, over 2 px means record the calibration again.
- **Board squares measured in 3D**: should be 80 mm, within 1%.
- **Shared views**: every camera should share at least 30 views with another camera.

Options: `--floor 57` if the board lay flat on the table 57 s in (gives a true vertical, see the recording protocol); `--compare "<older .toml>"` to see whether the cameras moved since another calibration.

## 2. Process

```bat
python processing\process_recording.py "<recording folder>" --calibration "<calibration recording folder>"
```

MediaPipe is the slow part: about 2-4 frames per second per camera, with both cameras running side by side. A 10-minute recording (18,000 frames) takes roughly 1.5-2.5 hours; leave the window open. If the window closes or the laptop sleeps, run the same command again and it carries on from the last saved point (every 300 frames). Everything after MediaPipe takes a minute or two, and re-running with different filter settings reuses the 2D points.

To try things quickly, process part of a recording: `--start 60 --end 180` (seconds). The results go to `processed_60-180s\` instead of `processed\`.

**A whole session day at once:** `python processing\process_all.py 2026-12-01` (or `latest`) processes every recording from that day with the day's calib-start calibration, skips calibration, test and already processed recordings, and lends the boxes from one recording's `regions.json` to the others, since the cameras didn't move. Calibrate the day first and draw the boxes for one recording. It ends with a table of each recording and how much of each arm it tracked, saved as `processing_<day>.csv` in the recordings folder. Other options (`--no-videos`, `--cutoff 6`) are passed on.

## 3. Look at the results

In `<recording>\processed\`:

| File | What it's for |
|---|---|
| `viewer.html` | **Start here.** Double-click; opens in Edge or Chrome. Camera videos with the tracking drawn on, the 3D skeleton (drag to turn, scroll to zoom), angles before and after filtering, and a timeline of the whole recording coloured by tracking quality. Space plays, arrow keys step a frame. Keep it with `viewer_data.js` and `videos\` |
| `summary.txt` | How often each camera saw the arms and each hand, reprojection error, what the cleaning removed, jitter before and after filtering, bone-length steadiness, angle ranges, claps |
| `angles.csv` | Every angle, every frame; opens in Excel |
| `quality.csv` | Every frame: what each camera saw, each camera's error |
| `overview.png` | Angles, hand coverage and error over the whole recording |
| `points_3d.csv` | The same final 3D points as a table: one row per frame, x, y, z in mm for every point; opens in Excel or pandas |
| `points_3d.npy` | The final 3D points for analysis in Python (frames x 75 points x 3, mm) |

For a video to show people: `python processing\make_demo_video.py "<recording>\processed" --start 60 --end 120` (or add `--demo` to `process_recording.py`).

## Last week's recordings

**Self-test (Nov 24, 15:48), in minutes, using the 2D points FreeMoCap already found:**
```bat
python processing\calibrate.py "%USERPROFILE%\Documents\mocap-work\recordings\2026-11-24_160029_self-calib-end" --compare "%USERPROFILE%\freemocap_data\calibrations\calibration_2026-11-24_1600_camera_calibration.toml"

python processing\process_recording.py "%USERPROFILE%\Documents\mocap-work\recordings\2026-11-24_154807_self-arat-fm" --calibration "%USERPROFILE%\Documents\mocap-work\recordings\2026-11-24_160029_self-calib-end" --from-freemocap "%USERPROFILE%\freemocap_data\recording_sessions\2026-11-24_154807_self-arat-fm"
```
The first command should report that the cameras haven't moved compared with the 16:00 calibration. The second takes about 5-10 minutes, most of it making the viewer's videos.

**Self-test with our own MediaPipe step**, two minutes of it first (about 30-45 minutes):
```bat
python processing\process_recording.py "%USERPROFILE%\Documents\mocap-work\recordings\2026-11-24_154807_self-arat-fm" --calibration "%USERPROFILE%\Documents\mocap-work\recordings\2026-11-24_160029_self-calib-end" --start 60 --end 180
```
Compare its `summary.txt` with the FreeMoCap-based one for the same minutes: they should be close.

**Recordings with a participant** use the same commands, with the calibration made for that session (if the cameras moved between the session and a calibration, that calibration doesn't fit). Their results stay on the laptop or approved storage: the viewer, videos and demo video show the participant, so they are never shared outside the study team or put on GitHub.

## If the 3D looks wrong

Signs: reprojection errors in `summary.txt` far above 5 px (tens or hundreds), or bone lengths that make no sense (shoulders much narrower than the person's, segments whose SD is 50+ mm). Two different problems cause this, and they need different fixes. Find out which:
```bat
python processing\check_tracking.py "<recording>\processed"
```
It takes a few seconds and needs no 3D. It reports one of:

- **The cameras agree with each other and with the calibration**: the problem is elsewhere (look at the viewer).
- **A camera follows someone else** (or no consistent body at all): with the therapist beside the patient, MediaPipe can lock on to the therapist in one camera. It lists the times; check them in the viewer. Fix: draw a box around the patient in each camera, then process again (MediaPipe runs again, inside the boxes):
  ```bat
  python processing\pick_regions.py "<recording>"
  python processing\process_recording.py "<recording>" --calibration "<calibration>"
  ```
  Make each box generous: head to knees, both arms at full reach, and the table where the hands work, if there is one.
- **The calibration doesn't fit**: both cameras follow the same body, but a camera was moved or turned after the board was recorded. The 3D can't be trusted with that calibration. Use a calibration recorded with the cameras exactly as they were; this is why the protocol records the board at the start and the end of every session.

## Comparing MediaPipe with RTMPose

RTMPose is a top-down detector (find the person, then place the points in a box around them); a top-down detector did better than bottom-up OpenPose in a published rehab-hospital comparison, and Pose2Sim uses RTMPose. To try it on a recording MediaPipe has already processed, install it into the processing environment once:
```bat
conda activate mocap-process
python -m pip install onnxruntime==1.20.1 tqdm
python -m pip install --no-deps rtmlib==0.0.16
```
`--no-deps` matters: without it pip adds a second OpenCV and a NumPy that MediaPipe can't use. The models download once, to `%USERPROFILE%\.cache\rtmlib` (Pose2Sim's downloads are reused).

Then, with the calibration MediaPipe's run used:
```bat
python processing\compare_detectors.py "<recording>" --calibration "<recording>\processed\calibration.toml" --start 60 --end 240
```
It reuses MediaPipe's `processed` folder, runs RTMPose on the same stretch into `processed_rtmpose_60-240s`, and writes `compare_holistic_vs_rtmpose_60-240s\summary.txt`, `metrics.csv`, `angles.csv` and `angles.png`. Start with a few minutes; RTMPose runs at a few frames per second per camera on a laptop CPU. Leave out `--start` and `--end` for the whole recording. Neither model is ground truth: the report shows which is more self-consistent across the cameras and how much the angles change with the detector.

## Settings worth knowing

| Option | Default | When to change it |
|---|---|---|
| `--cutoff` / `--hand-cutoff` | 6 / 8 Hz | Lower = smoother but slower movements get rounded off. `summary.txt` shows what Winter's residual analysis suggests; `--auto-cutoff` uses that |
| `--max-error` | 15 px | 3D points disagreeing with a camera by more than this (and 3x that point's usual error) are dropped |
| `--max-gap` | 10 frames | Gaps up to a third of a second are filled with a straight line; longer ones stay empty |
| `--min-confidence` | 0.5 | MediaPipe body points it rates less visible than this are left out |
| `--model tasks` | holistic | MediaPipe's newer models (experimental) |
| `--no-videos` | | Viewer without camera videos: much faster |

## What the numbers mean

- **Reprojection error**: take a 3D point, project it back into a camera, measure how far it lands from where MediaPipe put it. Under about 5 px is good. With two cameras, a bad calibration and a bad detection look the same, so compare calibrations on the same 2D points.
- **Jitter**: how much a value wobbles from frame to frame beyond smooth movement. Filtering should cut it to a half or less.
- **Segment-length spread**: real bones don't change length, so how much the upper arm "changes length" is a direct measure of tracking noise. Low-pass filtering barely changes it: most of it is slow error in where MediaPipe puts the elbow and shoulder, not frame-to-frame jitter. That's what a fitted body model (inverse kinematics, OpenSim) fixes next.
