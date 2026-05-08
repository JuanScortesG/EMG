#include <Arduino.h>
#include <Wire.h>
#include <math.h>

// ===========================
// CONFIGURACION GENERAL
// ===========================
const int EMG_PIN = A0;          // Pin analógico para EMG
const long SERIAL_BAUD = 115200; // Velocidad de comunicacion serial con la PC

// Direcciones I2C de los MPU6050
// MPU 1: AD0 a GND -> 0x68
// MPU 2: AD0 a 5V  -> 0x69
const uint8_t MPU_THIGH = 0x68; // muslo
const uint8_t MPU_SHANK = 0x69; // tibia

// Escala del acelerometro +/-2g
const float ACCEL_SCALE = 16384.0;

// Ajustes EMG
float emgBaseline = 512.0;      // seguimiento lento de offset
float emgEnvelope = 0.0;        // envolvente filtrada
float emgEnvelopeMax = 120.0;   // referencia inicial para porcentaje
const float BASELINE_ALPHA = 0.0015;
const float ENVELOPE_ALPHA = 0.18;

// Ajustes rodilla
float kneeZeroOffset = 0.0;
float thighPitchZero = 0.0;
float shankPitchZero = 0.0;

unsigned long lastPrint = 0;
const unsigned long PRINT_INTERVAL_MS = 20; // ~50 Hz

struct AccelData {
  float ax;
  float ay;
  float az;
};

bool writeMPURegister(uint8_t address, uint8_t reg, uint8_t value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  Wire.write(value);
  return (Wire.endTransmission() == 0);
}

bool readMPUAccel(uint8_t address, AccelData &data) {
  Wire.beginTransmission(address);
  Wire.write(0x3B); // ACCEL_XOUT_H
  if (Wire.endTransmission(false) != 0) {
    return false;
  }

  uint8_t bytesToRead = 6;
  uint8_t received = Wire.requestFrom((uint8_t)address, bytesToRead, true);
  if (received != bytesToRead) {
    return false;
  }

  int16_t rawAx = (Wire.read() << 8) | Wire.read();
  int16_t rawAy = (Wire.read() << 8) | Wire.read();
  int16_t rawAz = (Wire.read() << 8) | Wire.read();

  data.ax = rawAx / ACCEL_SCALE;
  data.ay = rawAy / ACCEL_SCALE;
  data.az = rawAz / ACCEL_SCALE;
  return true;
}

float computeSegmentPitchDeg(const AccelData &a) {
  // Ajusta esta formula si cambias la orientacion fisica del sensor.
  // Para sentadilla en plano sagital suele funcionar bien usar X vs Z.
  float pitch = atan2(a.ax, a.az) * 180.0 / PI;
  return pitch;
}

float readKneeAngle() {
  AccelData thigh;
  AccelData shank;

  bool okThigh = readMPUAccel(MPU_THIGH, thigh);
  bool okShank = readMPUAccel(MPU_SHANK, shank);

  if (!okThigh || !okShank) {
    return NAN;
  }

  float thighPitch = computeSegmentPitchDeg(thigh) - thighPitchZero;
  float shankPitch = computeSegmentPitchDeg(shank) - shankPitchZero;

  float kneeAngle = fabs(thighPitch - shankPitch) - kneeZeroOffset;
  if (kneeAngle < 0) kneeAngle = 0;
  return kneeAngle;
}

void calibrateKneeZero() {
  const int samples = 100;
  float thighSum = 0.0;
  float shankSum = 0.0;
  int valid = 0;

  for (int i = 0; i < samples; i++) {
    AccelData thigh;
    AccelData shank;
    if (readMPUAccel(MPU_THIGH, thigh) && readMPUAccel(MPU_SHANK, shank)) {
      thighSum += computeSegmentPitchDeg(thigh);
      shankSum += computeSegmentPitchDeg(shank);
      valid++;
    }
    delay(5);
  }

  if (valid > 0) {
    thighPitchZero = thighSum / valid;
    shankPitchZero = shankSum / valid;
    kneeZeroOffset = 0.0;
  }
}

void setupMPU(uint8_t address) {
  // Wake up device
  writeMPURegister(address, 0x6B, 0x00);
  delay(20);
  // Accelerometer +/-2g
  writeMPURegister(address, 0x1C, 0x00);
  delay(5);
  // Gyro +/-250 deg/s (aunque en este ejemplo no lo usamos)
  writeMPURegister(address, 0x1B, 0x00);
  delay(5);
  // Filtro digital simple
  writeMPURegister(address, 0x1A, 0x03);
  delay(5);
}

void processSerialCommands() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 'c' || c == 'C') {
      calibrateKneeZero();
      Serial.println("EVENT,CALIBRATED");
    } else if (c == 'r' || c == 'R') {
      emgEnvelopeMax = 120.0;
      Serial.println("EVENT,EMG_RESET");
    }
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  Wire.begin();
  analogReference(DEFAULT); // 0-5V
  pinMode(EMG_PIN, INPUT);

  delay(300);
  setupMPU(MPU_THIGH);
  setupMPU(MPU_SHANK);
  delay(300);
  calibrateKneeZero();

  Serial.println("INFO,RODILLA_BIOFEEDBACK_READY");
  Serial.println("INFO,FORMATO:millis,emg_raw,emg_env,emg_pct,knee_deg");
}

void loop() {
  processSerialCommands();

  int emgRaw = analogRead(EMG_PIN);
  emgBaseline = (1.0 - BASELINE_ALPHA) * emgBaseline + BASELINE_ALPHA * emgRaw;
  float emgAC = emgRaw - emgBaseline;
  float rectified = fabs(emgAC);
  emgEnvelope = (1.0 - ENVELOPE_ALPHA) * emgEnvelope + ENVELOPE_ALPHA * rectified;

  if (emgEnvelope > emgEnvelopeMax) {
    emgEnvelopeMax = emgEnvelope;
  }

  float emgPct = 0.0;
  if (emgEnvelopeMax > 1.0) {
    emgPct = (emgEnvelope / emgEnvelopeMax) * 100.0;
  }
  if (emgPct > 100.0) emgPct = 100.0;

  float kneeAngle = readKneeAngle();

  unsigned long now = millis();
  if (now - lastPrint >= PRINT_INTERVAL_MS) {
    lastPrint = now;

    Serial.print(now);
    Serial.print(',');
    Serial.print(emgRaw);
    Serial.print(',');
    Serial.print(emgEnvelope, 2);
    Serial.print(',');
    Serial.print(emgPct, 2);
    Serial.print(',');

    if (isnan(kneeAngle)) {
      Serial.println("-1.00");
    } else {
      Serial.println(kneeAngle, 2);
    }
  }
}
