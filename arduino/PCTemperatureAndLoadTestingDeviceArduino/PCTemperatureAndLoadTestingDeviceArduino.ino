#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// Адрес LCD: 0x27 или 0x3F (подобрать под свой модуль)
LiquidCrystal_I2C lcd(0x27, 16, 2);

void setup() {
  lcd.init();
  lcd.backlight();
  Serial.begin(9600);  // Должно совпадать с BAUD_RATE в Python
  lcd.print("Waiting for PC...");
}

void loop() {
  if (Serial.available() > 0) {
    String data = Serial.readStringUntil('\n');
    int sep = data.indexOf('|');

    if (sep != -1) {
      String cpuPart = data.substring(0, sep);
      String gpuPart = data.substring(sep + 1);

      lcd.clear();
      lcd.setCursor(0, 0);
      lcd.print(cpuPart);
      lcd.setCursor(0, 1);
      lcd.print(gpuPart);
    }
  }
}
