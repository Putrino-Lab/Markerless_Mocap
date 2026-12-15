# acquisition

Finding cameras, recording, and checking recordings. Run from the repository folder in the `mocap-capture` environment.

| File | What it does |
|---|---|
| `check_devices.py` | Lists every Orbbec and Azure Kinect camera with its label, serial and USB connection. `--register` labels new cameras |
| `record_session.py` | Records colour video from every camera at once, with a timestamp for every frame |
| `check_session.py` | Checks a recording: frame rate, dropped frames, how closely the cameras line up. `--flash` runs the light-switch sync test |
| `export_videos.py` | Turns a recording into `.mkv` videos without re-encoding (needs FFmpeg) |
| `cameras.py` | Reads `config/cameras.toml` (which serial is cam1, cam2, ...) and default paths |
| `camera_base.py` | What every camera type shares: the frame queue, the file writer, the summary |
| `orbbec_camera.py` | Orbbec Femto Mega, through `pyorbbecsdk` |
| `kinect_camera.py` | Azure Kinect DK, through `pyk4a` (needs the Azure Kinect SDK) |
| `simulated_camera.py` | Pretend cameras for testing without hardware (`record_session.py --simulate 3`): a moving dot and the calibration board, held still then moved |
| `camera_service.py` | For the app: keeps every camera streaming, records one take at a time, hands out live pictures and each camera's frame timing, and sets the exposure while streaming (`POST /exposure`) |
| `color_settings.py` | Fixed exposure, gain and white balance for every camera (`ranges`, `set`, `auto`), applied at the start of each recording; the app's **Auto-set exposure for this room** writes it too |
| `configure_sync.py`, `trigger.py` | Hardware sync with the Orbbec hub and the Arduino trigger box (see `hardware/README.md`); `--encoders` logs the encoder brace |
| `lsl_events.py` | `record_session.py --lsl`: recording start and stop on Lab Streaming Layer, for lining up EMG |

## What a recording contains

`Documents\mocap-work\recordings\<date>_<time>_<label>\`:

| File | Contents |
|---|---|
| `cam1_<serial>.mjpeg` | The camera's JPEG frames exactly as sent, one after another |
| `cam1_<serial>_frames.csv` | One row per frame: camera counter, camera / computer / synced timestamps, position in the .mjpeg |
| `session.json` | Cameras, models, serials, firmware, sync mode, colour mode, frame counts, factory lens values, why it stopped |

At 1080p each camera writes about 4 MB per second (0.24 GB per minute).
