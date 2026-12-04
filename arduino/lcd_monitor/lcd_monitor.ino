/*
  LCD-монитор температуры и загрузки ПК.

  Принимает по Serial строки вида:
      C:45C 30%|G:60C 80%

  и выводит их на LCD 1602 (I2C):
      строка 0: C:45C 30%
      строка 1: G:60C 80%

  Подключение LCD 1602 (I2C) -> Arduino UNO/Nano:
      GND -> GND
      VCC -> 5V
      SDA -> A4
      SCL -> A5

  Библиотека: LiquidCrystal_I2C.
  Если в вашей версии библиотеки нет init(), используйте begin(16, 2).
*/

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// Адрес I2C: 0x27 или 0x3F (зависит от модуля)
LiquidCrystal_I2C lcd(0x27, 16, 2);

const unsigned long BAUD_RATE = 9600;
const unsigned long DATA_TIMEOUT_MS = 5000;

String incoming = "";
unsigned long lastDataMs = 0;
bool hasData = false;

// Выводит текст в указанную строку, дополняя пробелами до 16 символов
void printLine(uint8_t row, const String &text) {
  String line = text;
  if (line.length() > 16) {
    line = line.substring(0, 16);
  }
  while (line.length() < 16) {
    line += ' ';
  }
  lcd.setCursor(0, row);
  lcd.print(line);
}

void showMessage(const String &first, const String &second) {
  printLine(0, first);
  printLine(1, second);
}

void handleLine(String line) {
  line.trim();
  if (line.length() == 0) {
    return;
  }

  int separator = line.indexOf('|');
  if (separator < 0) {
    showMessage(line, "");
    return;
  }

  String cpuPart = line.substring(0, separator);
  String gpuPart = line.substring(separator + 1);
  showMessage(cpuPart, gpuPart);

  hasData = true;
  lastDataMs = millis();
}

void setup() {
  Serial.begin(BAUD_RATE);
  lcd.init();
  lcd.backlight();
  showMessage("PC Monitor", "Waiting...");
}

void loop() {
  while (Serial.available() > 0) {
    char c = Serial.read();
    if (c == '\n') {
      handleLine(incoming);
      incoming = "";
    } else if (c != '\r') {
      incoming += c;
      if (incoming.length() > 64) {  // защита от мусора
        incoming = "";
      }
    }
  }

  // Если данные давно не приходили — показываем, что связи нет
  if (hasData && millis() - lastDataMs > DATA_TIMEOUT_MS) {
    showMessage("PC Monitor", "No data...");
    hasData = false;
  }
}
