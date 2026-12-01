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
//
// Clock accuracy: Arduino clocks can be off by up to about 0.5%, and the cameras want
// "exactly 30". `python acquisition\trigger.py --measure 120` compares the pulses with
// the computer's clock and saves the correction (TRIM) on the board.

#include <EEPROM.h>

const uint8_t PIN_HUB = 9;
const uint8_t PIN_KINECT = 10;
const uint8_t PIN_MARK = 8;
const char VERSION[] = "sync_trigger 1.0";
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
    }
  }
  readSerial();
}
