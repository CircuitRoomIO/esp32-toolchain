// SPDX-FileCopyrightText: 2026 CircuitRoom contributors
// SPDX-License-Identifier: GPL-3.0-or-later
// Link probe for the SDK subset. The probe itself stays out of the SDK.
#include <Arduino.h>

void setup() {
  pinMode(34, INPUT);
  pinMode(23, OUTPUT);
  ledcSetClockSource(LEDC_USE_APB_CLK);  // 50 Hz at 14 bits
  ledcAttachChannel(18, 50, 14, 0);
}

void loop() {
  digitalWrite(23, digitalRead(34));
  ledcWrite(18, 900 + millis() % 600);
  delay(1);
}
