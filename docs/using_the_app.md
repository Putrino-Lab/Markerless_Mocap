# The mocap app

The app runs a whole session with buttons, so anyone can do it: a PT, an RA, a student,
or whoever takes over this project. It does exactly what the command-line steps in
[session_day.md](session_day.md) do, in the same order, and checks each result.

The step-by-step guide for the person running a session is inside the app: the
**How this works** button (the same page is `app/static/guide.html`).

## Starting it

Double-click **`Start Mocap.bat`** in the repository folder. A black window opens, then
the app in the browser at http://127.0.0.1:8765. Keep the black window open; closing it
closes the app. Only this computer can reach the page.

For a desktop shortcut: right-click `Start Mocap.bat`, **Send to**, **Desktop (create shortcut)**,
and rename the shortcut "Start Mocap".

**Practice mode:** `Practice Mocap.bat` runs the whole session with pretend cameras and quick
practice versions of calibration and processing (`app/practice/`). Its data goes to
`Documents\mocap-practice`, separate from real recordings. Use it to train someone new.

## What it needs

The same setup as the command line: Miniforge, the `mocap-capture` and `mocap-process`
environments, and the camera drivers ([README](../README.md), "Install"). The app itself uses
only Python's standard library, so it needs nothing extra.

## What it does at each step

| Step | Runs | Checks |
|---|---|---|
| Check the cameras | `acquisition/check_devices.py` | Every camera found, all on USB 3 |
| Aim the cameras | `acquisition/record_session.py --aim` | Nothing recorded |
| Start / end calibration | `record_session.py --label <ID>-v<visit>_calib-start --seconds 90`, then `check_session.py` | 30 fps, few dropped frames, cameras within half a frame |
| Record the ARAT / FMA-UE | `record_session.py --label <ID>-v<visit>_arat` (or `_fma-ue`), then `check_session.py` | The same; plus item times saved |
| Calibrate the cameras | `processing/calibrate.py` on the end calibration, then on the start one with `--floor` and `--compare` | Leftover error, board square size, cameras not moved, camera heights |
| Draw boxes | `processing/pick_regions.py` on the first test; the boxes are copied to the other tests | A box in every camera |
| Process | `processing/process_recording.py` for each test with the chosen calibration, then `processing/check_tracking.py` | Each test processed; arm coverage; the cameras agree |
| See the results | Opens `viewer.html`, `summary.txt`, `tracking_check.txt`, `item_marks.csv` | |

Each recording runs in `mocap-capture` and each processing step in `mocap-process`, by
activating the environment exactly as you would in a Miniforge Prompt.

Green means fine, amber means fine but read the note, red means redo it. The rules are in
`app/session.py` (`parse_*`), with the same thresholds the docs use: under 1.5 px leftover
error is green and 1.5-2 px amber; under 1% dropped frames is green.

## ARAT and FMA-UE

Each test is its own recording (`..._arat`, `..._fma-ue`) with its own item list
(`app/protocols.py`). The FMA-UE is ticked by default and the ARAT is optional: tick it on the
start screen, or press **+ Add the ARAT** in the step list during the session. A test that
hasn't been recorded can be taken out again from its step.

- **ARAT**: the 19 items of the standardized test (Yozbatiran et al. 2008): grasp 6, grip 4,
  pinch 6, gross movement 3.
- **FMA-UE**: the motor items A-D of the University of Gothenburg protocol, item by item
  (24), then sensation, passive motion and joint pain (H-J) as one mark each.

While a test records, the operator clicks each item as it starts (or presses the space bar
for the next one), with the arm being tested. Skipped items stay unmarked. The times are
saved to `item_marks.csv` in the recording folder:

| Column | |
|---|---|
| `test` | ARAT or FMA-UE |
| `arm` | left, right or both |
| `item_id`, `section`, `item` | e.g. `grasp-3`, Grasp, Block, 5 cm cube; `break` for pauses |
| `seconds_from_start` | from the start of the recording |
| `clock_time`, `unix_time` | when it was clicked; matches the frames' system timestamps |

An item runs from its mark to the next mark. This is what lets each item's movement be
analysed on its own.

## Reproducibility

- **Saved as it goes.** Each session is `Documents\mocap-work\sessions\<date>_<ID>-v<visit>.json`:
  which recordings belong to it, every step's result, the calibration used, the item marks,
  and the git version of the code. Reopen the app, pick the session, and carry on.
- **A full log.** `<session>.log` next to it holds every command the app ran, exactly as run,
  with all of its output and the item marks as they were clicked.
- **Recordings replaced, not lost.** Recording a test again keeps the earlier folder and lists
  it under `previous_recordings` in the session file.
- **Study IDs only.** The app refuses anything that isn't a study-ID-like code, and anything that
  looks like an MRN, because folder names use it.

## For developers

- `app/mocap_app.py`: the local web server (127.0.0.1 only, with a per-run token) and the job
  runner. One step runs at a time; Stop ends a recording cleanly through `record_session.py
  --stop-file`, and ends other steps by stopping the process.
- `app/session.py`: the session record, the steps, their commands and the output checks. No web
  code, so it's tested directly (`tests/test_app.py`, with output from real sessions).
- `app/protocols.py`: the ARAT and FMA-UE items. To add a test, add it here.
- `app/static/`: the page (plain HTML, CSS and JavaScript; nothing loaded from the internet).
- `tests/test_app_e2e.py` clicks through a whole session in a headless browser with pretend
  cameras (needs Playwright; skipped without it).
