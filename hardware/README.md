# Hardware sync: the Arduino trigger box

An Arduino sends one 5 V pulse for every frame, 30 times a second. Every camera starts a frame on the pulse's rising edge, so frame k is the same instant in every camera (today the cameras free-run and are lined up afterwards to within half a frame, up to 17 ms). A third pin marks the EMG recording with the same clock.

```
                       ┌────────── pin 9 ──► RJ45 breakout ──► Sync Hub Pro "Primary In" ──► Femto Megas
  laptop ── USB ── Arduino ── pin 10 ──► 3.5 mm plug (tip) ──► Azure Kinect "Sync in"
                       ├────────── pin 8 ──► EMG trigger input (high while recording)
                       └────────── GND ──► breakout GND and the 3.5 mm plug's sleeve
```

The pulse: 5 V, 2 ms long, exactly 30 per second. The Femto Mega needs a rising edge, over 1 ms, at 1.8, 3.3 or 5 V and exactly 30, 25, 15 or 5 per second; the Azure Kinect needs active high, over 8 µs, 5 V, at least 8 mA of drive and exactly 30, 15 or 5 per second. An Arduino pin gives 5 V and up to 20 mA, so it meets both.

## Parts

- Arduino Uno (R3 or R4) or Nano, and its USB cable
- Orbbec Multi-Camera Sync Hub Pro, its USB-C 5 V supply, one Femto Mega 8-pin-to-RJ45 sync adapter per Femto, and T568B network cables (Cat5e or better)
- an RJ45 breakout board (screw terminals) for the hub's Primary In
- a 3.5 mm mono or stereo plug with screw terminals or a cut audio cable (the Azure Kinect ties the rings and sleeve together as ground; the tip is the signal)
- jumper wires

## Files

- `sync_trigger/sync_trigger.ino`: the Arduino program
- `acquisition/trigger.py`: talks to it, tests it, measures its clock
- `acquisition/configure_sync.py`: sets every camera's sync mode
- `record_session.py --trigger auto`: records with it

## Step by step

### 1. Program the Arduino
1. Open the Arduino IDE, File → Open → `hardware\sync_trigger\sync_trigger.ino`.
2. Tools → Board: your board; Tools → Port: the COM port that appears when you plug it in.
3. Upload. Open Tools → Serial Monitor at 115200 baud: it prints `READY sync_trigger 1.0`. Type `START` (the board's light turns on), then `STOP`. Close the Serial Monitor (only one program can use the port).

### 2. Check it from the laptop and correct its clock
```bat
conda activate mocap-capture
python acquisition\trigger.py
python acquisition\trigger.py --measure 300
```
The first runs it for 10 s. The second compares its pulses with the laptop's clock for 5 minutes and saves a correction on the board: Arduino clocks can be off by up to about 0.5%, and the cameras want exactly 30 per second. Run `--measure` a second time to confirm it now reads within about ±50 ppm.

### 3. The hub on its own first (no Arduino)
This is the standard Orbbec set-up and checks the hub, adapters and cables:
1. Each Femto's sync adapter to a network cable. cam1's cable into **Primary In**, the others into numbered ports. Hub powered from its USB-C supply, signal level set to **5 V**.
2. `python acquisition\configure_sync.py hub` (cam1 leads, the others follow).
3. Record 20 s while someone switches the room light off and on twice:
   ```bat
   python acquisition\record_session.py --label sync-test --seconds 20 --no-kinect
   python acquisition\check_session.py "<that folder>" --flash
   ```
   With hardware sync every camera sees the light change in the same frame.

### 4. The Arduino as the source
**Check this step with Orbbec first.** The hub datasheet gives the pin order of the camera adapter's network plug (RJ45 pin 1 TIMER_SYNC_OUT, 2 VSYNC_OUT, 3 TIMER_SYNC_IN, 4 SYNC_VCC, 5 GPIO_OUT, 6 VSYNC_IN, 7 RESET_IN, 8 ground), so a primary camera's trigger reaches Primary In on **pin 2**, with ground on **pin 8**. It doesn't describe feeding Primary In from anything other than a camera. Ask Orbbec (info@orbbec3d.com) to confirm that a 5 V, 2 ms pulse on pin 2 of Primary In, ground on pin 8, is safe at the hub's 5 V setting, before connecting.

Two ways to wire it:

- **A (simplest, once Orbbec confirms):** Arduino pin 9 → breakout pin 2, Arduino GND → breakout pin 8, breakout into the hub's Primary In with a network cable. Every Femto goes in a numbered port.
- **B (only uses connections Orbbec documents):** Orbbec's guide connects an external trigger to a camera's VSYNC_IN. Put two RJ45 breakouts between cam1's adapter and the hub's Primary In, passing every wire straight through except pin 6 (cam1's VSYNC_IN), which comes from Arduino pin 9 instead; ground (pin 8) shared. cam1 then follows the Arduino and relays each pulse to the hub on pin 2, as a primary would.

Then:
```bat
python acquisition\configure_sync.py arduino
python acquisition\record_session.py --label sync-test --seconds 20 --no-kinect --trigger auto
python acquisition\check_session.py "<that folder>" --flash
```
`check_session` now also shows the number of pulses and each camera's frames: they should match to within 1-2.

### 5. Add the Azure Kinect
1. Arduino pin 10 → 3.5 mm tip; Arduino GND → 3.5 mm sleeve. Plug into the Kinect's **Sync in** (not Sync out).
2. Fix its exposure (Microsoft recommends it for synced cameras); 8330 µs avoids flicker under 60 Hz lights:
   `python acquisition\configure_sync.py arduino --kinect-exposure 8330`
3. The light test again, with every camera:
   ```bat
   python acquisition\record_session.py --label sync-test --seconds 20 --trigger auto
   python acquisition\check_session.py "<that folder>" --flash
   ```

### 6. Recalibrate
Moving cables usually nudges a camera. Record a new calibration and run `processing\calibrate.py`.

## Everyday use
```bat
python acquisition\record_session.py --label arat --trigger auto
```
The cameras start first and wait; then the Arduino starts pulsing. At the end the script prints the pulse count next to each camera's frame count. To go back to free-running: `python acquisition\configure_sync.py standalone` and record without `--trigger`.

## Troubleshooting
- **"No frames from camX after 15 s"** with `--trigger`: that camera isn't getting pulses. Check its cable, the hub's power, and that `configure_sync.py show` lists it as SECONDARY (Femto) or SUBORDINATE (Kinect).
- **"nothing is plugged into its Sync in jack"**: the Kinect checks for the cable before starting. Plug the 3.5 mm into Sync in.
- **A camera has fewer frames than pulses**: a loose cable, or that camera is still STANDALONE.
- **"Can't open COMx"**: close the Arduino IDE's Serial Monitor.

## The encoder brace (ground truth for elbow and wrist angles)

A 3D-printed hinge worn on the outside of the joint, with an Adafruit AS5600 magnetic angle sensor on its axis and a diametric magnet in the shaft. The trigger box reads it once per frame (firmware 1.1), so every video frame has a measured angle.

Wiring: AS5600 boards → STEMMA QT cables → TCA9548A multiplexer (channel 0 = elbow, 1 = wrist) → the Arduino's SDA and SCL header pins, 5 V and GND (Adafruit's AS5600 and TCA9548A boards accept 3-5 V). For a cable longer than about 50 cm, put a pair of SparkFun Qwiic Differential I2C breakouts (PCA9615) in between, joined by a Cat5e/6 cable.

1. Print `prints/encoder_brace.scad` (forearm, upper and cap parts). Glue the magnet into the shaft end, its poles across the face (diametric).
2. Upload `sync_trigger.ino` (1.1). In the Serial Monitor: `ENC CHECK` should print `magnet=ok` for each channel. `weak`: the magnet is too far, `strong`: too close.
3. Record: `python acquisition\record_session.py --label brace-test --trigger auto --encoders`. The recording gets `encoders.csv`.
4. Compare: `python processing\encoder_compare.py "<recording>\processed" --measure R_elbow_flexion_deg --channel 0 --zero 0 3` (hold the arm straight for the first 3 s).

## Prints

`prints/` holds OpenSCAD files (free, openscad.org): open one, set the `part`/`which` value at the top, F6 to render, F7 to export an STL for the slicer.

| File | What | Print |
|---|---|---|
| `sync_box.scad` | Enclosure for the trigger box: Arduino, two RJ45 breakouts, two 3.5 mm jacks, LED | base and lid, PETG/PLA, 20% infill |
| `encoder_brace.scad` | The encoder brace: forearm part, upper part, sensor cap | PETG, 4 walls, 30% infill |
| `aperture_gauges.scad` | Cylinders of 20-100 mm for grip-aperture checks | PLA, measure each after printing |
| `wrist_wedges.scad` | 15-60° wedges for wrist-angle checks | PLA, check each with a goniometer |
