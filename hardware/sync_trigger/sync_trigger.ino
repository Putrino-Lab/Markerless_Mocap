// sync_trigger: one trigger pulse for every camera frame, from an Arduino.
//
// Every camera starts each frame on the rising edge of this pulse, so frame k is the
// same moment in every camera (and on the EMG, through the marker pin).
//
//   pin 9   -> Orbbec Sync Hub Pro, "Primary In" port, through an RJ45 breakout
//              (signal on the pin the primary camera's VSYNC_OUT would use; see
//              hardware/README.md before wiring)
//   pin 10  -> Azure Kinect "Sync in" jack, 3.5 mm plug: tip = signal, sleeve = ground
//   pin 8   -> marker for other equipment (EMG): HIGH while the trigger runs
//   GND     -> ground of the hub breakout and the 3.5 mm plug
//   LED     -> on while the trigger runs
//
// The pulse is 5 V, 2 ms long (Femto Mega needs over 1 ms, Azure Kinect over 8 us),
// at exactly 30, 25, 15 or 5 per second. Works on any Arduino (Uno R3, Uno R4, Nano...).
//
// Serial at 115200 baud, one command per line (acquisition/trigger.py sends these):
//   ID            -> "sync_trigger 1.0"
//   START [fps]   start pulsing (default 30)          -> "OK START fps=30 ..."
//   STOP          stop after the current pulse         -> "OK STOP pulses=1234"
//   STATUS        -> "STATUS running=1 fps=30 pulses=1234 trim_ppm=0 pulse_us=2000"
//   TRIM <ppm>    correct this board's clock (saved)   -> "OK TRIM ppm=-120"
//   PULSE <us>    pulse length, 10-10000 us            -> "OK PULSE us=2000"
//   ENC ON        look for AS5600 angle encoders (the encoder brace) -> "OK ENC n=2 mux=1"
//   ENC OFF       stop reading them                    -> "OK ENC off"
//   ENC CHECK     one reading per encoder, with its magnet's state, for assembly
//                 -> "ENCCHK ch=0 raw=1234 magnet=ok" (none / weak / strong / ok / missing)
//
// While running with encoders on, after every pulse it prints one line:
//   "E <pulse> <raw0> <raw1>"   raw angle 0-4095 (360 deg), -1 where no encoder answered.
// Pulse k is camera frame k, so each encoder reading belongs to one video frame.
//
// Encoders: Adafruit AS5600 boards on I2C (SDA, SCL, 5V or 3.3V, GND). Two share one
// address, so with two use a TCA9548A multiplexer (address 0x70), encoders on its
// channels 0 and 1. Over a long cable put a differential I2C pair (PCA9615) in between.
//
// Clock accuracy: Arduino clocks can be off by up to about 0.5%, and the cameras want
// "exactly 30". `python acquisition\trigger.py --measure 120` compares the pulses with
// the computer's clock and saves the correction (TRIM) on the board.

#include <EEPROM.h>
#include <Wire.h>

const uint8_t AS5600_ADDR = 0x36;
const uint8_t MUX_ADDR = 0x70;
bool encOn = false;
bool haveMux = false;
bool encPresent[2] = {false, false};
bool readPending = false;
uint32_t pendingPulse = 0;

const uint8_t PIN_HUB = 9;
const uint8_t PIN_KINECT = 10;
const uint8_t PIN_MARK = 8;
const char VERSION[] = "sync_trigger 1.1";
const uint16_t EE_MAGIC = 0x5354;      // "ST": marks a saved trim value

uint16_t fps = 30;
long trimPpm = 0;
uint32_t pulseUs = 2000;

bool running = false;
bool pulseHigh = false;
uint32_t pulses = 0;
uint32_t nextRise = 0;                  // micros() of the next rising edge
uint32_t riseAt = 0;
uint32_t periodWhole = 33333;           // period in microseconds...
uint32_t periodFrac = 341;              // ...plus this many 1/1024 microseconds
uint32_t fracAcc = 0;

char line[40];
uint8_t lineLen = 0;

void outputs(bool level) {
#if defined(__AVR_ATmega328P__)
  // Uno R3 / Nano: pins 9 and 10 are PB1 and PB2; switch both in the same instruction
  if (level) PORTB |= _BV(PB1) | _BV(PB2); else PORTB &= ~(_BV(PB1) | _BV(PB2));
#else
  digitalWrite(PIN_HUB, level ? HIGH : LOW);
  digitalWrite(PIN_KINECT, level ? HIGH : LOW);
#endif
}


// ------------------------------------------------------------------ encoders

bool i2cPresent(uint8_t addr) {
  Wire.beginTransmission(addr);
  return Wire.endTransmission() == 0;
}

void muxSelect(uint8_t ch) {
  if (!haveMux) return;
  Wire.beginTransmission(MUX_ADDR);
  Wire.write((uint8_t)(1 << ch));
  Wire.endTransmission();
}

int readReg16(uint8_t reg) {            // 12-bit value from reg (high) and reg+1 (low)
  Wire.beginTransmission(AS5600_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom(AS5600_ADDR, (uint8_t)2) != 2) return -1;
  int hi = Wire.read();
  int lo = Wire.read();
  return ((hi & 0x0F) << 8) | lo;
}

int readReg8(uint8_t reg) {
  Wire.beginTransmission(AS5600_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom(AS5600_ADDR, (uint8_t)1) != 1) return -1;
  return Wire.read();
}

int readEncoder(uint8_t ch) {
  if (!encPresent[ch]) return -1;
  muxSelect(ch);
  return readReg16(0x0C);               // RAW ANGLE
}

void encDetect() {
  Wire.begin();
  Wire.setClock(100000);                // 100 kHz: tolerant of longer leads
  haveMux = i2cPresent(MUX_ADDR);
  for (uint8_t ch = 0; ch < 2; ch++) {
    if (haveMux) { muxSelect(ch); encPresent[ch] = i2cPresent(AS5600_ADDR); }
    else encPresent[ch] = (ch == 0) && i2cPresent(AS5600_ADDR);
  }
}

void encCheck() {
  for (uint8_t ch = 0; ch < 2; ch++) {
    Serial.print(F("ENCCHK ch="));
    Serial.print(ch);
    if (!encPresent[ch]) { Serial.println(F(" raw=-1 magnet=missing")); continue; }
    muxSelect(ch);
    int st = readReg8(0x0B);            // STATUS: bit5 MD magnet detected, bit4 ML too weak, bit3 MH too strong
    Serial.print(F(" raw="));
    Serial.print(readReg16(0x0C));
    Serial.print(F(" magnet="));
    if (st < 0) Serial.println(F("missing"));
    else if (!(st & 0x20)) Serial.println(F("none"));
    else if (st & 0x10) Serial.println(F("weak"));
    else if (st & 0x08) Serial.println(F("strong"));
    else Serial.println(F("ok"));
  }
}

void encReport() {
  Serial.print(F("E "));
  Serial.print(pendingPulse);
  Serial.print(' ');
  Serial.print(readEncoder(0));
  Serial.print(' ');
  Serial.println(readEncoder(1));
}

void setPeriod() {
  // the board's microsecond is (1 + error) real microseconds; TRIM cancels the error
  double p = 1000000.0 / fps * (1.0 + trimPpm / 1000000.0);
  periodWhole = (uint32_t)p;
  periodFrac = (uint32_t)((p - periodWhole) * 1024.0 + 0.5);
}

void loadTrim() {
  uint16_t magic = 0;
  EEPROM.get(0, magic);
  if (magic == EE_MAGIC) {
    EEPROM.get(2, trimPpm);
    if (trimPpm < -20000 || trimPpm > 20000) trimPpm = 0;
  }
}

void saveTrim() {
  EEPROM.put(0, EE_MAGIC);
  EEPROM.put(2, trimPpm);
}

void startTrigger(uint16_t rate) {
  fps = rate;
  setPeriod();
  pulses = 0;
  fracAcc = 0;
  pulseHigh = false;
  nextRise = micros() + 1000;           // first pulse in 1 ms
  running = true;
  digitalWrite(PIN_MARK, HIGH);
  digitalWrite(LED_BUILTIN, HIGH);
}

void stopTrigger() {
  if (pulseHigh) {                      // let the current pulse finish
    while ((uint32_t)(micros() - riseAt) < pulseUs) {}
  }
  outputs(false);
  pulseHigh = false;
  running = false;
  digitalWrite(PIN_MARK, LOW);
  digitalWrite(LED_BUILTIN, LOW);
}

void status() {
  Serial.print(F("STATUS running="));
  Serial.print(running ? 1 : 0);
  Serial.print(F(" fps="));
  Serial.print(fps);
  Serial.print(F(" pulses="));
  Serial.print(pulses);
  Serial.print(F(" trim_ppm="));
  Serial.print(trimPpm);
  Serial.print(F(" pulse_us="));
  Serial.println(pulseUs);
}

void handle(char *cmd) {
  char *arg = strchr(cmd, ' ');
  if (arg) { *arg = 0; arg++; }
  for (char *c = cmd; *c; c++) *c = toupper(*c);

  if (!strcmp(cmd, "ID")) {
    Serial.println(VERSION);
  } else if (!strcmp(cmd, "START")) {
    long rate = arg ? atol(arg) : 30;
    if (rate != 30 && rate != 25 && rate != 15 && rate != 5) {
      Serial.println(F("ERR fps must be 30, 25, 15 or 5"));
    } else if (running) {
      Serial.println(F("ERR already running; send STOP first"));
    } else {
      startTrigger((uint16_t)rate);
      Serial.print(F("OK START fps="));
      Serial.print(fps);
      Serial.print(F(" trim_ppm="));
      Serial.println(trimPpm);
    }
  } else if (!strcmp(cmd, "STOP")) {
    stopTrigger();
    Serial.print(F("OK STOP pulses="));
    Serial.println(pulses);
  } else if (!strcmp(cmd, "STATUS")) {
    status();
  } else if (!strcmp(cmd, "TRIM")) {
    long ppm = arg ? atol(arg) : 0;
    if (ppm < -20000 || ppm > 20000) {
      Serial.println(F("ERR trim must be between -20000 and 20000 ppm"));
    } else {
      trimPpm = ppm;
      saveTrim();
      setPeriod();                      // takes effect from the next period
      Serial.print(F("OK TRIM ppm="));
      Serial.println(trimPpm);
    }
  } else if (!strcmp(cmd, "PULSE")) {
    long us = arg ? atol(arg) : 2000;
    if (us < 10 || us > 10000) {
      Serial.println(F("ERR pulse must be 10-10000 us"));
    } else {
      pulseUs = (uint32_t)us;
      Serial.print(F("OK PULSE us="));
      Serial.println(pulseUs);
    }
  } else if (!strcmp(cmd, "ENC")) {
    for (char *c = arg; arg && *c; c++) *c = toupper(*c);
    if (arg && !strcmp(arg, "ON")) {
      encDetect();
      encOn = encPresent[0] || encPresent[1];
      Serial.print(F("OK ENC n="));
      Serial.print((encPresent[0] ? 1 : 0) + (encPresent[1] ? 1 : 0));
      Serial.print(F(" mux="));
      Serial.println(haveMux ? 1 : 0);
    } else if (arg && !strcmp(arg, "OFF")) {
      encOn = false;
      Serial.println(F("OK ENC off"));
    } else if (arg && !strcmp(arg, "CHECK")) {
      encDetect();
      encCheck();
    } else {
      Serial.println(F("ERR ENC ON, ENC OFF or ENC CHECK"));
    }
  } else if (cmd[0]) {
    Serial.print(F("ERR unknown command: "));
    Serial.println(cmd);
  }
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      line[lineLen] = 0;
      handle(line);
      lineLen = 0;
    } else if (lineLen < sizeof(line) - 1) {
      line[lineLen++] = c;
    }
  }
}

void setup() {
  pinMode(PIN_HUB, OUTPUT);
  pinMode(PIN_KINECT, OUTPUT);
  pinMode(PIN_MARK, OUTPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  outputs(false);
  digitalWrite(PIN_MARK, LOW);
  digitalWrite(LED_BUILTIN, LOW);
  loadTrim();
  setPeriod();
  Serial.begin(115200);
  Serial.print(F("READY "));
  Serial.print(VERSION);
  Serial.print(F(" trim_ppm="));
  Serial.println(trimPpm);
}

void loop() {
  if (running) {
    uint32_t now = micros();
    if (!pulseHigh && (int32_t)(now - nextRise) >= 0) {
      outputs(true);
      pulseHigh = true;
      riseAt = nextRise;
      pulses++;
      nextRise += periodWhole;          // schedule from the planned time, so errors don't add up
      fracAcc += periodFrac;
      if (fracAcc >= 1024) { nextRise += 1; fracAcc -= 1024; }
    } else if (pulseHigh && (uint32_t)(now - riseAt) >= pulseUs) {
      outputs(false);
      pulseHigh = false;
      if (encOn) { readPending = true; pendingPulse = pulses; }
    }
  }
  if (readPending && !pulseHigh) {      // read after the pulse ends, so I2C never stretches a pulse
    readPending = false;
    encReport();
  }
  readSerial();
}
