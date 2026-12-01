# Camera setup

How the cameras are placed, powered and connected for a seated ARAT or Fugl-Meyer session.

## The layout

The patient sits at the table. The PT sits beside the patient and doesn't move around. The cameras are on tripods.

| Camera | Where | Height and aim |
|---|---|---|
| Femto Mega 1 | Front-left, about 45° off straight ahead, about 1.3 m from the patient's chest | Lens about 1.7-1.8 m up, tilted down 20-30° |
| Femto Mega 2 | Front-right, mirror of Femto 1 | Same |
| Azure Kinect DK | Straight across the table, facing the patient | Lens about 1.8 m up, tilted down about 30° |
| Femto Mega 3 (when approved) | Above the table, looking down at the hands | About 2 m up |

On the PT's side, set that Femto a little higher and swing it about 15° more toward the front, so it looks over the PT's shoulder instead of at their back.

### Why this layout

From the first 10-minute test (Nov 24, 2026, two Femtos about 1.7 m away, in front-left and front-right):

- **Both cameras saw the arms in every frame**, with a typical reprojection error of about 5 pixels.
- **Each hand was seen by both cameras only about 84% of the time.** With two cameras, a hand that one camera misses has no 3D position. The misses came from:
  - the hand going out of the top of the frame when the arm was raised overhead (coverage fell to about 55% above 120° of shoulder elevation);
  - the body blocking the far camera's view (each camera lost the hand on the far side of the body most often);
  - objects between the camera and the hands (a laptop screen hid both hands from one camera).
- **The hands were small in the picture.** At 1.7 m a hand is about 100 pixels long in a 1080p image; at 1.2-1.3 m it's about 145.

So: cameras closer, higher and angled down (to see the hands on the table over objects and over the PT), and a third and fourth camera so a hand that one camera loses is still seen by two others.

### Framing

The Femto Mega's colour camera has a fixed 80° x 51° field of view; there's no optical zoom. "Zooming in" means moving the camera closer. Each camera's picture should show:

- the patient's head and shoulders, with room above for an arm raised straight up;
- the whole tabletop, including the ARAT shelf and both hands at full reach;
- as little else as possible.

At about 1.2 m, a camera on its side (portrait) covers about 1.1 m across and 2.0 m top to bottom, which fits a seated patient with an arm overhead. Calibration and tracking work the same either way up.

### Tripods

Tripods get bumped. In the first test one camera turned 0.58° between sessions without anyone noticing, which shifts everything it sees by about 13 pixels and makes 3D positions wrong by 1-3 cm.

- Mark each tripod's feet with floor tape, and label the tape with the camera's name.
- Lock every head and leg. Write down each lens height and tilt.
- Record a calibration at the start and at the end of every session (see `recording_protocol.md`). That way a bump during the session shows up and the data can still be used.

## Power and USB

- Each camera uses its own power supply. Plug the supply in before the USB cable.
- Each USB cable goes into a USB 3 port **on the laptop itself**, not a hub.
- `python acquisition\check_devices.py` must list every camera and say USB3. If it says "not on USB 3", try another port or cable.
- If Windows says "USB device not recognized", see `troubleshooting.md`.

## Azure Kinect DK

1. Plug in its power supply, then connect its USB-C cable to a USB 3 port on the laptop.
2. Install Microsoft's **Azure Kinect Sensor SDK 1.4.1** (Windows installer). It includes the **Azure Kinect Viewer**.
3. In the Viewer: open the device, turn **depth off**, set colour to 1080p, MJPG, 30 fps, and press Start. If it offers a firmware update, take it.
4. Aim it using the Viewer's picture, then **close the Viewer**: only one program can use a camera at a time.
5. In the Miniforge Prompt (`mocap-capture` environment, which includes the Kinect's Python package): `python acquisition\check_devices.py --register` to give it a label.

Depth stays off on every camera. The Femto Mega and Azure Kinect depth sensors both use 850 nm infrared and can disturb each other, and we only use colour.

## Sync

**Now:** every camera runs on its own (STANDALONE). Recordings are lined up afterwards from the time the computer received each frame. In the first tests the cameras matched to a median of 8.7 ms and within 16.4 ms 95% of the time (half a frame is 16.7 ms).

**Next:** an Arduino sends the same trigger pulse to every camera, so they expose at the same instant. The pulse requirements:

- Femto Mega: rising edge, pulse longer than 1 ms, 1.8, 3.3 or 5 V.
- Azure Kinect DK: 3.5 mm sync-in jack, active high, 5 V, pulse longer than 8 µs.

One 5 V, 2 ms pulse at exactly 30 per second meets both. The sketch, wiring and step-by-step setup are in [hardware/README.md](../hardware/README.md); `acquisition/configure_sync.py` sets the cameras' modes and `record_session.py --trigger auto` runs it. The same Arduino can later mark the EMG recording (pin 8).
