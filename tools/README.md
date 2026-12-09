# tools

Recovery tools for a recording on a damaged drive, and a camera start check. Full instructions: `docs/troubleshooting.md`.

| Script | Use it when |
|---|---|
| `salvage_recording.py` | Some frames can't be read. Copies every readable, complete frame to a new folder and rebuilds `session.json` from another recording's |
| `rescue_from_drive.py` | Windows refuses to read the files at all ("corrupted and unreadable"). Reads the exFAT drive directly (needs an administrator prompt), follows the drive's own record of each file's pieces, checks every piece against the frame list, and searches for pieces the record lost. Only reads the drive |
| `orbbec_start_check.py` | The cameras are found but won't start. Tries each Femto Mega alone (1080p and 720p, 30 and 15 fps, MJPG and YUYV, depth), each in its own process, so you can tell one bad camera or cable from a Windows problem. Records nothing |

The two recovery tools write a new recording folder that works with `check_session.py` and the processing scripts.
