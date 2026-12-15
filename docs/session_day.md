# Session day: setup, calibration, recording and processing

Everything to do in the room, in order, with every command. This assumes the laptop is already set up (README, *Getting started*): both environments (`mocap-capture`, `mocap-process`), FFmpeg, the Azure Kinect SDK, and every camera registered (`cam1`, `cam2` Femto Mega, `cam3` Azure Kinect).

For a practice session on yourself it's the same, with you as the participant and the PT giving the test.

Commands go in the **Miniforge Prompt**, from the repository folder. Every command takes a recording's label (`calib-start`, `arat`) or `latest`, so you never type a folder name.

> **The easy way:** double-click the **ARCHIE** shortcut (`Start ARCHIE.bat`) and follow the buttons ([using_the_app.md](using_the_app.md)). The app runs exactly these steps, checks each result, and records which ARAT/FMA-UE item starts when. The commands below do the same by hand.

## What to bring

- [ ] Laptop and its charger
- [ ] ChArUco board (80 mm squares)
- [ ] Each camera's power supply and USB cable, tripods, floor tape, a pen
- [ ] The ARAT kit (and the FMA-UE kit if doing it)
- [ ] Paper, or a notes file, for item start times

## 1. Set up the room (about 15 minutes, before the participant arrives)

Seated participant, PT beside them; at a table for the ARAT, no table for the FMA-UE. Layout ([camera_setup.md](camera_setup.md) explains why):

| Camera | Where | Height and aim |
|---|---|---|
| cam1 (Femto Mega) | Front-left, about 45° off straight ahead, about 1.3 m from the chest | Lens about 1.7–1.8 m up, tilted down 20–30° |
| cam2 (Femto Mega) | Front-right, mirror of cam1 | Same |
| cam3 (Azure Kinect) | Straight across the table, facing the participant | Lens about 1.8 m up, tilted down about 30° |

- [ ] The camera on the PT's side: a little higher, and turned about 15° further to the front, so it looks over the PT's shoulder. **Nobody should sit or stand between a camera and the participant.**
- [ ] Each camera: power supply first, then USB into a USB 3 port **on the laptop**, not a hub.
- [ ] Aim with **Orbbec Viewer** (Femtos) and **Azure Kinect Viewer** (Kinect: depth off, colour 1080p MJPG 30 fps). Each picture should show the head and shoulders with room above for an arm raised overhead, the whole tabletop, and both hands at full reach. Then **close both viewers.** To check all cameras side by side afterwards: `python acquisition\record_session.py --aim` (live preview, records nothing; press q when done).
- [ ] Lock every tripod head and leg. Mark each tripod's feet with tape labelled with the camera's name.
- [ ] Clear tall objects (laptop screens, boxes) from between the cameras and the table.
- [ ] Laptop plugged in, Windows power mode **Best performance**, sleep off.

## 2. Check and calibrate (about 5 minutes, no participant needed)

```bat
conda activate mocap-capture
cd %USERPROFILE%\Documents\Markerless_Mocap
dir %USERPROFILE%\Documents | find "bytes free"
python acquisition\check_devices.py
```
- [ ] **Disk:** at least 25 GB free (three cameras use about 0.75 GB a minute).
- [ ] **Cameras:** `check_devices` lists cam1, cam2 and cam3, every one on USB 3.

```bat
python acquisition\record_session.py --label calib-start --seconds 60
python acquisition\check_session.py latest
```
- [ ] **For 55 seconds:** move the board slowly through the space where the arms and hands will be (above the table, near the participant's chest, out to full reach). Tilt it in every direction and keep it facing the cameras. Slowly matters: the cameras aren't hardware-synced yet.
- [ ] **For the last 5 seconds:** lay it flat on the table where at least one camera sees it (no table, as for an FMA-UE-only session: on the seat of the empty chair or the floor). Note the second it went flat (for example 56).
- [ ] `check_session` ends with **Overall: OK** (about 30 fps per camera, no dropped frames).
- [ ] **From now on, don't touch the cameras or tripods.**

## 3. Record (with the participant)

Participant seated, sleeves above the elbows, no watch or bracelets.

```bat
python acquisition\record_session.py --label arat
```
- [ ] At the start: **one clap** in front of the chest, then **3 seconds with both arms at rest**: hands palms down on the table for the ARAT, hands on the thighs for the FMA-UE.
- [ ] Write down the clock time when each item starts (the recording keeps the laptop's clock).
- [ ] Press **q** in the preview window to stop. Wait for "Saved".

Check it straight away (about 10 seconds), so a dropped camera is caught before the next test:
```bat
python acquisition\check_session.py latest
```

If doing the Fugl-Meyer too:
```bat
python acquisition\record_session.py --label fma-ue
python acquisition\check_session.py latest
```

Watch the preview:
- **"WARNING: disk falling behind"** that keeps climbing: stop with q and free up space.
- **"STOPPED: writing failed"**: everything up to that point is saved. Fix the drive and record again.

## 4. After the participant leaves

Without touching the cameras first, record the end calibration the same way (board flat for the last 5 seconds):
```bat
python acquisition\record_session.py --label calib-end --seconds 60
python acquisition\check_session.py latest
```

## 5. Process (later the same day; leave the laptop plugged in)

```bat
conda activate mocap-process
cd %USERPROFILE%\Documents\Markerless_Mocap
python processing\calibrate.py calib-end
python processing\calibrate.py calib-start --floor 56 --compare calib-end
```
- [ ] Use the second you noted for `--floor`.
- [ ] Read the report: leftover error **under 1 px** per camera, board squares **80 mm within 1%**.
- [ ] `--compare` should say the cameras moved under about 1° and 20 mm during the session. If they moved more, use `calib-end` for recordings made after the bump.

```bat
python processing\pick_regions.py arat
python processing\process_recording.py arat --calibration calib-start
python processing\check_tracking.py arat
```
- [ ] **`pick_regions`:** for each camera, drag a generous box around the participant (head to knees, both arms at full reach, and the table where the hands work, if there is one), then press Enter. It keeps MediaPipe from following the PT.
- [ ] **`process_recording`:** MediaPipe takes roughly 1–1.5 hours for 10 minutes of three cameras. If the window closes, run the same command again and it carries on.
- [ ] **`check_tracking`:** should say the cameras agree with each other and with the calibration most of the time.

Then open `Documents\mocap-work\recordings\<date>_arat\processed\viewer.html` in Edge or Chrome, and read `summary.txt` in the same folder. [processing_guide.md](processing_guide.md) explains every number.

For `fma-ue`, run the same three commands with `fma-ue` in place of `arat`. If the cameras didn't move between recordings, copy `regions.json` from the arat recording folder to the fma-ue one instead of drawing the boxes again.

Or do every recording of the day in one go, after calibrating and drawing the boxes for one recording: `python processing\process_all.py latest`. Leave it running; it lists each recording's arm coverage at the end.

## 6. Data

- [ ] Recordings and results stay on the laptop's own drive, then go to Mount Sinai-approved storage. Delete them from the laptop once the copy is checked.
- [ ] Never put recordings, videos, keypoints or results from a participant in this repository, in email, or in personal cloud or AI tools. Footage of yourself can be shared within the team.

## If something goes wrong

| Problem | What to do |
|---|---|
| The Kinect is found but "couldn't be opened" | Close Azure Kinect Viewer (Task Manager: `k4aviewer.exe`); unplug its power and USB for 10 s, power first; try another USB 3 port on the laptop. If the Viewer can't open it either, it's the port, cable or driver. With the participant waiting: add `--no-kinect` to every `record_session` command and carry on with the two Femtos |
| A Femto is missing, or "USB device not recognized" | Unplug its power and USB for 60 s, plug the power back in first, wait a minute, then plug in the USB ([troubleshooting.md](troubleshooting.md)) |
| `check_session`: under 29 fps or dropped frames | Move that camera to a different USB port on the laptop before the next recording |
| The Kinect records at about 21 fps (a third of its frames missing), even on its own | Its automatic exposure is too long for the room's light. Fix it: `python acquisition\configure_sync.py standalone --kinect-exposure 16670`, then add light if its picture looks darker than the Femtos'. The setting stays for later sessions (`--kinect-exposure 0` undoes it) |
| The Kinect isn't found at all, or only its microphones show up | It's only connecting at USB 2. Try another laptop port (it may work in only one of them; mark that port) and a USB-C to USB-C cable rated 10 Gbps |
| "No frames from camX" | That camera is open in a viewer, or its cable is loose |
| Calibration error over 2 px, or squares off by more than 1% | Record the calibration again, more slowly, and keep the board facing the cameras |
| `summary.txt` errors far above 5 px | Run `check_tracking.py`: it says whether a camera followed someone else (draw the boxes again) or the calibration doesn't fit (use the other calibration) |
