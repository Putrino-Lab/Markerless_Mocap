# ARCHIE, the mocap app

ARCHIE (ARC Human Insight & Enablement) is the app that runs a session.

The app runs a whole session with buttons, so anyone can do it: a PT, an RA, a student,
or whoever takes over this project. It does exactly what the command-line steps in
[session_day.md](session_day.md) do, in the same order, and checks each result.

The step-by-step guide for the person running a session is inside the app: the
**How this works** button (the same page is `app/static/guide.html`).

## Starting it

Double-click the **ARCHIE** shortcut on the desktop or in the Start menu (or **`Start ARCHIE.bat`** in
the repository folder). A black window opens, then
the app in the browser at http://127.0.0.1:8765. Keep the black window open; closing it
closes the app. Only this computer can reach the page.

**Shortcuts:** double-click `make_shortcuts.bat` once on each laptop. It puts **ARCHIE** on the
desktop and an ARCHIE folder in the Start menu (ARCHIE, **ARCHIE Practice**, **Update ARCHIE**);
practice mode isn't on the desktop, so nobody opens it for a real session by mistake (its page has
an amber PRACTICE badge and an amber line under the top bar);
right-click one there and **Pin to taskbar** to have it one click away. Run it again if the
repository folder moves.

**Getting the newest version:** **Update ARCHIE** (or `Update ARCHIE.bat`) downloads the newest code
for the branch the laptop is on from GitHub. It never uploads anything and never adds files.

**Practice mode:** `Practice ARCHIE.bat` (the **ARCHIE Practice** shortcut) runs the whole session with pretend cameras and quick
practice versions of calibration and processing (`app/practice/`). Its data goes to
`Documents\mocap-practice`, separate from real recordings. Use it to train someone new.

## What it needs

The same setup as the command line: Miniforge, the `mocap-capture` and `mocap-process`
environments, and the camera drivers ([README](../README.md), "Install"). The app itself uses
only Python's standard library (and OpenCV, which `mocap-capture` has, to show the boxes' pictures), so it
needs nothing extra. The live skeleton uses MediaPipe in `mocap-process`.

## The page

A dark single page with two parts, picked at the top.

**Capture**, while the participant is there:

- **Left:** the session's steps; **Cameras**: each camera's live frame rate, picture size,
  frame age, timing against the first camera and frames dropped in the last 3 s, the sync
  (hardware: how far apart the frames arrive; software: matched by time stamps in processing),
  and the exposure; **Live tracking**: the skeleton, the calibration board and centre lines on
  the pictures.
- **Middle:** the cameras' live pictures, about 15 a second each (`acquisition/camera_service.py`
  keeps every camera streaming; the page gets small copies through `/api/preview/<camera>.jpg`,
  which needs the page's token). Click one to make it bigger. Above them, the record bar: the take
  recording and its time, or the next task, ready to record.
- **Right:** what to do now, the calibration helper, or the FMA-UE/ARAT recorder.

**Process & Playback**, after the session: calibrating, the boxes around the participant (drawn on
a picture from each camera, on the page), processing with its progress, every take, and the
selected take's own viewer (`viewer.html`) inside the page. The page loads the viewer and its
videos through `/take/<token>/<test>/<take>/...`, which serves only files in that take's
`processed` folder, with byte ranges so the videos can seek.

### Live tracking

`processing/live_tracker.py` runs in `mocap-process` while the cameras are on and something is
asked of it. It takes each camera's newest small picture from the camera service a few times a
second (5 by default) and:

- **Skeleton:** MediaPipe at its lightest setting (Holistic with model complexity 0 for body and
  hands, or Pose for the body only). Colours as in the viewer: right side blue, left red, right
  hand cyan, left hand orange. In the recorder, a line under the record button says whether each
  camera sees the arm being tested. Nothing from it is saved: the recordings are processed
  afterwards with the full model (`detect_2d.py`).
- **Board:** `processing/board_detect.py` finds the ChArUco board by itself: our board
  (`config/charuco_board.toml`) first, otherwise any ChArUco board by its marker dictionary and
  number of squares. It is outlined green when held still and yellow while it moves. It turns on
  by itself during a calibration recording, when the right-hand panel counts the still views per
  camera and the still views two cameras share, and marks on the pictures where the board has
  been. A board that isn't ours has no known size: the app asks for one square's size in mm,
  and calibration waits for it, then runs `calibrate.py --board <that board>`.
- In practice mode the skeleton is a pretend one around the practice cameras' dot, and the
  practice cameras show a pretend board that holds still and moves.

### Exposure

**Auto-set exposure for this room** (Cameras): every camera goes to automatic exposure and white
balance for 2.5 s, then each kind of camera (Femto, Kinect) is fixed at the median of what its
cameras picked, so cameras of a kind keep the same shutter time. It's saved in
`config/color_settings.json` and applied at every start, like `acquisition/color_settings.py set`.
**Fix** on a camera sets a value by hand for its kind; **Back to automatic** undoes it. Never
during a take. The camera service does it (`POST /exposure`), so the cameras keep streaming.

### Keys

In Capture, recording a test: **Space** starts and stops a take, **←/→** go to the previous or
next task, **0-3** score the item marked with the keys (the first one not scored yet), **S** and
**B** turn the skeleton and the board on and off, **Alt+1…** makes a camera's picture big, **?**
lists them.

## What it does at each step

| Step | Runs | Checks |
|---|---|---|
| Check the cameras | `acquisition/check_devices.py` (the cameras turn off first: it needs them to itself) | Every camera found, all on USB 3 |
| Aim the cameras | Turns the cameras on (with the skeleton, if it's on) | Nothing recorded |
| Start / end calibration | A 90-second take through the camera service into `<date>_<time>_<ID>-v<visit>_calib-start`, with the board finder on, then `check_session.py` | 30 fps, few dropped frames, cameras within half a frame |
| Record the FMA-UE / ARAT | Task by task: each Start/Stop is one take through the camera service | Each take's frame rate and dropped frames, straight away |
| Calibrate the cameras | `processing/calibrate.py` on the end calibration, then on the start one with `--floor` and `--compare` (and `--board` for a board that isn't ours) | Leftover error, board square size, cameras not moved, camera heights |
| Draw boxes | On the page: pick any kept take and slide through it to see the participant's farthest reach, then drag a box in each camera. **Find the participant with MediaPipe** (`processing/auto_regions.py`) looks at 16 frames per camera in every take, keeps the person in the middle of most frames (not the PT) and suggests a box round the farthest points the body reached, with a margin; it shows them dashed, with dots where the hands went, and puts them in the editor to check. Nothing is used until **Save boxes**: they go into the longest take's `regions.json` and are copied to every take. (`processing/pick_regions.py`, the older window per camera, is still there: **Use the separate window**) | A box in every camera |
| Process | `processing/process_recording.py` for every kept take not processed yet, then `processing/export_assessment.py` and `processing/check_tracking.py` (on the longest take) for each test | Each take processed; arm coverage; the cameras agree |
| See the results | Each take's viewer in the page; Files opens the export folder, `takes_index.csv` and the tracking check | |

Calibration, the camera check, processing and the live tracking run as programs in
`mocap-capture` or `mocap-process`, by activating the environment exactly as you would in a
Miniforge Prompt. The camera service runs in `mocap-capture` too; it stops when the app closes.

Green means fine, amber means fine but read the note, red means redo it. The rules are in
`app/session.py` (`parse_*`) and `acquisition/camera_service.py` (`verdict`), with the same
thresholds the docs use: under 1.5 px leftover error is green and 1.5-2 px amber; under 1%
dropped frames is green.

## Tasks, takes and scores

The tests are in `app/protocols.py` as **tasks** (what the participant does in front of the
cameras) and **items** (what's scored). Most tasks score one item; some score several from one
movement, e.g. the FMA-UE flexor synergy scores six joints and finger-to-nose scores tremor,
dysmetria and time.

- **FMA-UE** (University of Gothenburg protocol, 2015): 26 tasks. Motor part A-D: 33 items,
  max 66, scored 0/1/2 (the reflexes in A.I are 0 or 2). Sensation (H), passive joint motion and
  joint pain (J) are listed too and are usually scored without a recording. The score buttons
  carry short paraphrases of the protocol's descriptions; the protocol is the reference.
- **ARAT** (Yozbatiran et al. 2008): 19 tasks of one item each, scored 0-3, max 57. Optional:
  tick it on the start screen, or press **+ Add the ARAT** during the session.

Each Start/Stop of a task is one **take**. A task can have any number of takes; each has its
own scores (so every recording carries its own label), and any take can be discarded (its files
are kept, but it's left out of processing, the export and the totals). Scores can also be given
without a recording. The **totals** use each item's best score among the kept takes; part A.V
counts only when part A.IV scored the full 6.

Everything is written as it changes:

```
recordings\<date>_<ID>-v<visit>_fma-ue\
    assessment.json        participant details (no name), every take, its scores, the totals
    scores.csv             one row per take and item: arm, task, take, item, score
    takes\<date>_<time>_R_a2-flexor-synergy_t1\
        session.json, cam*.mjpeg, cam*_frames.csv     the recording (as record_session.py makes)
        take.json          the take's labels: test, arm, task, take number, kept, scores
        processed\         after processing: angles.csv, points_3d.csv, viewer.html, ...
    export\                after processing (processing/export_assessment.py):
        fma-ue_right_a2-flexor-synergy_take1_angles.csv   one per kept take, labels on every row
        all_takes_angles.csv                              every kept take in one table
        takes_index.csv    one row per kept take: arm, section, task, take, duration, each item's
                           score, the task's score and maximum, participant age, sex, condition
```

`processing/process_all.py` finds takes inside test folders too, skips discarded ones, and
writes each test's export at the end.

## Participant details and names

The start screen asks for the name (optional), study ID, visit, age, sex, condition and
affected side. The **name** is kept only in `Documents\mocap-work\participant_key.csv`, which
links names to study IDs: typing a known name fills in its study ID and the next visit. It never
goes into a folder name, a recording, the session file, the log or the export. Age, sex,
condition and side go into `assessment.json`, `take.json` files and the export, with ages over 89
written as 90+. Keep the key file on this laptop; never copy it with recordings or exports.

## Reproducibility

- **Saved as it goes.** Each session is `Documents\mocap-work\sessions\<date>_<ID>-v<visit>.json`:
  its calibrations, every take and score, every step's result, the calibration used, and the git
  version of the code. Reopen the app, pick the session, and carry on. Sessions saved by the older
  app (one continuous recording per test) open too: each recording becomes one take of a task
  called "whole".
- **A full log.** `<session>.log` next to it holds every command the app ran, exactly as run,
  with all of its output, every take started and stopped, and every score.
- **Nothing deleted.** Recording a calibration again keeps the earlier folder (listed under
  `previous_recordings`); a discarded take keeps its files.
- **Study IDs only in file names.** The app refuses anything that isn't a study-ID-like code,
  and anything that looks like an MRN.

## For developers

- `app/mocap_app.py`: the local web server (127.0.0.1 only, with a per-run token), the job
  runner, and `Cameras`, which starts and talks to the camera service. One step runs at a time.
- `acquisition/camera_service.py`: keeps the cameras running, records takes on request
  (`/start`, `/stop`, optionally timed), serves small live pictures (`/frame/<camera>`). It
  listens on 127.0.0.1 with a token the app gives it, and stops when the app closes.
- `app/session.py`: the session record, takes and scores, the steps, their commands and the
  output checks. No web code, so it's tested directly (`tests/test_app.py`).
- `app/protocols.py`: the tasks, items, score choices and totals. To add a test, add it here.
- `processing/export_assessment.py`: the labelled joint-angle files.
- `app/static/`: the page (plain HTML, CSS and JavaScript; nothing loaded from the internet).
- `tests/test_app_e2e.py` clicks through a whole session in a headless browser with pretend
  cameras (needs Playwright; skipped without it); `tests/test_camera_service.py` and
  `tests/test_export_assessment.py` test the service and the export.
