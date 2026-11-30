# tools

Recovery tools for a recording on a damaged drive. Full instructions: `docs/troubleshooting.md`.

| Script | Use it when |
|---|---|
| `salvage_recording.py` | Some frames can't be read. Copies every readable, complete frame to a new folder and rebuilds `session.json` from another recording's |
| `rescue_from_drive.py` | Windows refuses to read the files at all ("corrupted and unreadable"). Reads the exFAT drive directly (needs an administrator prompt), follows the drive's own record of each file's pieces, checks every piece against the frame list, and searches for pieces the record lost. Only reads the drive |

Both write a new recording folder that works with `check_session.py` and the processing scripts.
