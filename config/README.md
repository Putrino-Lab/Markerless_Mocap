# config

| File | What it holds |
|---|---|
| `cameras.toml` | Serial number, label and model of every camera. `check_devices.py --register` adds new ones |
| `orbbec_sync.json` | Sync mode for each Orbbec camera, read by `record_session.py` |

All Orbbec cameras are `STANDALONE` until hardware sync is wired. Then the camera
that receives the trigger first (or the Arduino) decides the modes: see
`docs/camera_setup.md`, "Sync".
