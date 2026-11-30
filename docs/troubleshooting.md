# Troubleshooting

## A camera doesn't show up, or Windows says "USB device not recognized"

Seen on Nov 24, 2026 with a Femto Mega after a USB drop-out: Device Manager showed "Unknown USB Device (Set Address Failed)" on every port. The fix was a full power-off:

1. Unplug the camera's power supply from the wall **and** its USB cable from the laptop. (A Femto Mega can run off USB power alone, so unplugging only one doesn't turn it off.) Wait 60 seconds.
2. Plug the power back in and wait a full minute. The Femto Mega has a small computer inside that has to boot.
3. Plug the USB into a port on the laptop itself and run `python acquisition\check_devices.py`.
4. If it still fails: in Device Manager, right-click the unknown device, choose **Uninstall device**, unplug the USB for 10 seconds, plug it back in.
5. Still failing: try a different USB 3 data cable (some USB-C cables only charge). If the same error persists with a known-good cable, the camera's USB port may be faulty.

When doing any of this, hold the camera steady and unplug at the laptop end where you can. A camera that moves needs recalibrating.

## "WARNING: not on USB 3"

The camera is connected at USB 2 speed. It may still record, but use a port directly on the laptop, or another cable. Usually a marginal cable or connector.

## The recording stopped with "writing failed"

The drive couldn't be written to (full, or unplugged). Frames recorded before that point are saved. Free space or reconnect the drive, then record again.

**Don't record straight to a flash drive.** On Nov 24, 2026 a flash drive dropped off USB mid-session and Windows then refused to read the files ("The file or directory is corrupted and unreadable"). `record_session.py` now refuses removable drives unless you add `--allow-removable`. Record to the laptop and copy afterwards.

## Rescuing a recording from a damaged flash drive

Leave the drive plugged in. Don't format it, don't click "Scan and fix", and don't run `chkdsk /f`: each of those can overwrite what you need.

1. **Try the gentle rescue first.** It reads every frame it can and skips unreadable ones. Use any other recording from the same cameras as the template, for its camera settings:
   ```bat
   python tools\salvage_recording.py "<damaged folder on the drive>" "<new folder on the laptop>" --template "<session.json of another recording>"
   ```
2. **If that gets 0 frames** (Windows refuses the whole file), read the drive directly. Open the Miniforge Prompt with right-click > **Run as administrator**, then:
   ```bat
   python tools\rescue_from_drive.py "<damaged folder on the drive>" "<new folder on the laptop>" --template "<session.json of another recording>"
   ```
   It only reads the drive. It follows the drive's own record of where each video is stored, checks every piece against the frame list, and searches for any pieces the record lost. On Nov 24 it recovered 100% of both cameras' frames (8,561 and 8,552).

## "disk falling behind" in the preview

The drive isn't keeping up. Close other programs, make sure you're recording to the laptop's internal drive, and check free space.

## A camera moved

Compare a frame from the start of the session with one from the end. If anything shifted by more than about 1 pixel, use the calibration recorded closest in time to each recording. The start and end calibrations exist for exactly this.
