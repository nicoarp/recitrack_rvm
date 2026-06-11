// =============================================================================
//  ReciTrack Conveyor — Merged: AS5600 position control + HX711 weight sensor
//  Conveyor: AS5600 magnetic encoder + continuous servo (P-controller, stall detect)
//  Weight:   HX711 load cell (no-lib bit-bang driver, kg output)
// =============================================================================

#include <Wire.h>
#include <AS5600.h>
#include <Servo.h>
#include <math.h>

// ===================== HX711 (no-lib, bit-bang) ==============================

#define HX_DOUT 2
#define HX_SCK  3

class HX711NoLib {
public:
  HX711NoLib() : doutPin(0), sckPin(0) {}

  void begin(uint8_t dout, uint8_t sck) {
    doutPin = dout;
    sckPin  = sck;
    pinMode(doutPin, INPUT);
    pinMode(sckPin, OUTPUT);
    digitalWrite(sckPin, LOW);
  }

  bool is_ready() {
    return digitalRead(doutPin) == LOW;
  }

  long read_raw() {
    unsigned long start = millis();
    while (!is_ready()) {
      if (millis() - start > 5000) return 0x7FFFFFFF;  // timeout sentinel
    }
    unsigned long value = 0;
    for (byte i = 0; i < 24; i++) {
      digitalWrite(sckPin, HIGH);
      delayMicroseconds(1);
      value <<= 1;
      digitalWrite(sckPin, LOW);
      delayMicroseconds(1);
      if (digitalRead(doutPin)) value++;
    }
    // Pulse SCK a 25th time to set gain=128 for next reading
    digitalWrite(sckPin, HIGH);
    delayMicroseconds(1);
    digitalWrite(sckPin, LOW);
    delayMicroseconds(1);

    if (value & 0x800000) value |= 0xFF000000;  // sign-extend 24-bit
    return (long)value;
  }

  long read_average(byte times = 10) {
    long sum = 0;
    for (byte i = 0; i < times; i++) {
      long v = read_raw();
      if (v == 0x7FFFFFFF) return 0x7FFFFFFF;
      sum += v;
    }
    return sum / times;
  }

private:
  uint8_t doutPin;
  uint8_t sckPin;
};

// ===================== HX711 calibration =====================================

HX711NoLib scale;

const float CALIBRATION_FACTOR = 1729691.0f;
const long  ZERO_OFFSET        = 419207L;

// Weight is read non-blocking: we trigger a read and collect when ready
float   currentWeightKg = 0.0f;
bool    weightReadPending = false;
unsigned long lastWeightRequest = 0;
const unsigned long weightInterval = 500;  // ms between weight readings

// ===================== AS5600 + Servo ========================================

AS5600 as5600;
Servo  myServo;

// -------------------- Pins ---------------------------------------------------
const byte SERVO_PIN      = 9;
const byte AS5600_DIR_PIN = 4;

// -------------------- Servo settings -----------------------------------------
const int SERVO_STOP         = 90;
const int MAX_SERVO_OFFSET   = 20;
const int MIN_EFFECTIVE_OFFSET = 5;

// -------------------- Linear displacement ------------------------------------
const float RADIUS_MM    = 8.5f;
const float MM_PER_COUNT = (2.0f * PI * RADIUS_MM) / 4096.0f;

// -------------------- P controller -------------------------------------------
float Kp           = 4.0f;
float targetMM     = 0.0f;
bool  motionActive = false;
const float POSITION_TOL_MM = 0.5f;

// -------------------- Timing -------------------------------------------------
unsigned long lastControl  = 0;
const unsigned long controlInterval = 10;   // ms

unsigned long lastPrint    = 0;
const unsigned long printInterval   = 100;  // ms

// -------------------- Stall detection ----------------------------------------
unsigned long lastMotionCheck = 0;
const unsigned long motionCheckInterval = 200;
float lastMotionMM  = 0.0f;
unsigned long stallStart = 0;
const unsigned long stallTimeout = 1000;
const float minMotionPerCheckMM  = 0.10f;

// -------------------- Manual cumulative tracking -----------------------------
uint16_t prevRaw      = 0;
long     turnCount    = 0;
long     currentCumPos = 0;
float    currentCumMM  = 0.0f;

// -------------------- State --------------------------------------------------
int currentServoCmd = SERVO_STOP;

// -------------------- Serial parser ------------------------------------------
const byte CMD_BUF_LEN = 32;
char  cmdBuffer[CMD_BUF_LEN];
byte  cmdIndex = 0;

// =============================================================================
//  Helper: read AS5600 raw angle
// =============================================================================

bool readAS5600RawSafe(uint16_t &angle) {
  angle = as5600.rawAngle();
  return true;
}

// =============================================================================
//  setup()
// =============================================================================

void setup() {
  Serial.begin(115200);
  Wire.begin();
#if defined(TWBR)
  Wire.setClock(100000);
#endif

  Serial.println(F("Starting ..."));
  // --- AS5600 ---
  Serial.println(F("AS5600 conf ..."));
  pinMode(AS5600_DIR_PIN, OUTPUT);
  digitalWrite(AS5600_DIR_PIN, LOW);
  as5600.begin(AS5600_DIR_PIN);
  as5600.setDirection(AS5600_CLOCK_WISE);
  Serial.println(F("Done!"));

  // --- Servo ---
  Serial.println(F("Servo conf ..."));
  myServo.attach(SERVO_PIN);
  myServo.write(SERVO_STOP);
  Serial.println(F("Done!"));


  // --- HX711 ---
  Serial.println(F("HX711 conf ..."));
  scale.begin(HX_DOUT, HX_SCK);

  delay(100);
  Serial.println(F("Done!"));

  // --- Init position tracking ---
  uint16_t firstRaw = 0;
  readAS5600RawSafe(firstRaw);
  prevRaw       = firstRaw;
  turnCount     = 0;
  currentCumPos = 0;
  currentCumMM  = 0.0f;
  targetMM      = 0.0f;
  lastMotionMM  = 0.0f;

  Serial.println(F("=== ReciTrack Conveyor — AS5600 + HX711 ==="));
  Serial.println(F("Commands:"));
  Serial.println(F("  z        -> zero cumulative position"));
  Serial.println(F("  g<mm>    -> go to absolute position (e.g. g10)"));
  Serial.println(F("  m<mm>    -> move relative (e.g. m-5)"));
  Serial.println(F("  kp<val>  -> set Kp (e.g. kp3.5)"));
  Serial.println(F("  stop     -> stop servo"));
  Serial.println();
  Serial.println(F("cumMM\tcumPos\tservoCmd\tweight_kg"));
}

// =============================================================================
//  loop()
// =============================================================================

void loop() {
  readSerialNonBlocking();
  runControlLoop();
  updateWeightNonBlocking();
  printStatus();
}

// =============================================================================
//  AS5600 cumulative position update
// =============================================================================

void updateSensorManual() {
  uint16_t raw = 0;
  readAS5600RawSafe(raw);

  int16_t delta = (int16_t)(raw - prevRaw);
  if      (delta >  2048) turnCount--;
  else if (delta < -2048) turnCount++;

  prevRaw       = raw;
  currentCumPos = turnCount * 4096L + raw;
  currentCumMM  = currentCumPos * MM_PER_COUNT;
}

// =============================================================================
//  HX711 non-blocking weight update
//  Avoids blocking the control loop with read_average(10) calls every cycle.
//  Strategy: trigger a read every `weightInterval` ms; collect when HX711 ready.
// =============================================================================

void updateWeightNonBlocking() {
  unsigned long now = millis();

  if (!weightReadPending) {
    // Start a new reading cycle
    if (now - lastWeightRequest >= weightInterval) {
      lastWeightRequest = now;
      weightReadPending = true;
    }
    return;
  }

  // Collect when chip signals ready (non-blocking check)
  if (scale.is_ready()) {
    long raw = scale.read_raw();
    weightReadPending = false;

    if (raw == 0x7FFFFFFF) {
      Serial.println(F("HX711 timeout"));
    } else {
      currentWeightKg = (raw - ZERO_OFFSET) / CALIBRATION_FACTOR;
    }
  }
}

// =============================================================================
//  Serial command parsing (non-blocking)
// =============================================================================

void readSerialNonBlocking() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      cmdBuffer[cmdIndex] = '\0';
      if (cmdIndex > 0) processCommand(cmdBuffer);
      cmdIndex = 0;
    } else {
      if (cmdIndex < CMD_BUF_LEN - 1) cmdBuffer[cmdIndex++] = c;
      else                             cmdIndex = 0;
    }
  }
}

void toLowerInPlace(char *s) {
  while (*s) { *s = tolower(*s); s++; }
}

// =============================================================================
//  Command processor
// =============================================================================

void stopServoMotion() {
  motionActive    = false;
  currentServoCmd = SERVO_STOP;
  myServo.write(currentServoCmd);
}

void zeroCumulativeHere() {
  uint16_t raw = 0;
  readAS5600RawSafe(raw);
  prevRaw       = raw;
  turnCount     = 0;
  currentCumPos = 0;
  currentCumMM  = 0.0f;
  targetMM      = 0.0f;
  lastMotionMM  = 0.0f;
}

void processCommand(char *cmd) {
  toLowerInPlace(cmd);

  if (strcmp(cmd, "z") == 0) {
    zeroCumulativeHere();
    stopServoMotion();
    stallStart = 0;
    Serial.println(F("Zeroed cumulative position"));
    return;
  }

  if (strcmp(cmd, "stop") == 0) {
    stopServoMotion();
    stallStart = 0;
    Serial.println(F("Stopped"));
    return;
  }

  if (strncmp(cmd, "kp", 2) == 0) {
    float newKp = atof(cmd + 2);
    if (newKp > 0.0f) {
      Kp = newKp;
      Serial.print(F("Kp set to: "));
      Serial.println(Kp, 3);
    } else {
      Serial.println(F("Invalid Kp"));
    }
    return;
  }

  if (cmd[0] == 'g') {
    targetMM      = atof(cmd + 1);
    motionActive  = true;
    stallStart    = 0;
    lastMotionMM  = currentCumMM;
    Serial.print(F("Absolute target: "));
    Serial.print(targetMM, 3);
    Serial.println(F(" mm"));
    return;
  }

  if (cmd[0] == 'm') {
    float deltaMM = atof(cmd + 1);
    targetMM      = currentCumMM + deltaMM;
    motionActive  = true;
    stallStart    = 0;
    lastMotionMM  = currentCumMM;
    Serial.print(F("Relative move: "));
    Serial.print(deltaMM, 3);
    Serial.print(F(" mm, target: "));
    Serial.print(targetMM, 3);
    Serial.println(F(" mm"));
    return;
  }

  Serial.println(F("Unknown command"));
}

// =============================================================================
//  P-controller + stall detection
// =============================================================================

void runControlLoop() {
  unsigned long now = millis();
  if (now - lastControl < controlInterval) return;
  lastControl = now;

  updateSensorManual();

  if (!motionActive) {
    currentServoCmd = SERVO_STOP;
    myServo.write(currentServoCmd);
    return;
  }

  float errorMM = targetMM - currentCumMM;

  if (fabs(errorMM) <= POSITION_TOL_MM) {
    stopServoMotion();
    stallStart = 0;
    return;
  }

  int servoOffset = (int)(Kp * errorMM);
  servoOffset = constrain(servoOffset, -MAX_SERVO_OFFSET, MAX_SERVO_OFFSET);

  if      (servoOffset > 0 && servoOffset <  MIN_EFFECTIVE_OFFSET) servoOffset =  MIN_EFFECTIVE_OFFSET;
  else if (servoOffset < 0 && servoOffset > -MIN_EFFECTIVE_OFFSET) servoOffset = -MIN_EFFECTIVE_OFFSET;

  currentServoCmd = constrain(SERVO_STOP + servoOffset, 0, 180);
  myServo.write(currentServoCmd);

  checkForStall(now);
}

void checkForStall(unsigned long now) {
  if (now - lastMotionCheck < motionCheckInterval) return;
  lastMotionCheck = now;

  float moved = fabs(currentCumMM - lastMotionMM);
  lastMotionMM = currentCumMM;

  bool commandingMotion = abs(currentServoCmd - SERVO_STOP) >= MIN_EFFECTIVE_OFFSET;

  if (motionActive && commandingMotion && moved < minMotionPerCheckMM) {
    if (stallStart == 0) {
      stallStart = now;
    } else if (now - stallStart >= stallTimeout) {
      stopServoMotion();
      Serial.println(F("STALL detected: servo stopped"));
      stallStart = 0;
    }
  } else {
    stallStart = 0;
  }
}

// =============================================================================
//  Status printout: cumMM | cumPos | servoCmd | weight_kg
// =============================================================================

void printStatus() {
  unsigned long now = millis();
  if (now - lastPrint < printInterval) return;
  lastPrint = now;

  Serial.print(currentCumMM, 3);
  Serial.print('\t');
  Serial.print(currentCumPos);
  Serial.print('\t');
  Serial.print(currentServoCmd);
  Serial.print('\t');
  Serial.print(currentWeightKg, 4);
  Serial.println(F(" kg"));
}
