# PCTemperatureAndLoadTestingDevice

Консольное приложение для Windows, которое считывает температуру и загрузку
процессора и видеокарты и выводит их на LCD-дисплей 1602 (I2C) через Arduino.

Данные собираются на ПК и раз в секунду отправляются в Arduino по USB (Serial),
а Arduino отображает две строки на дисплее.

```
┌──────────────┐   USB (Serial, 9600)   ┌─────────┐   I2C    ┌────────────┐
│  ПК (Python) │ ─────────────────────► │ Arduino │ ───────► │ LCD 1602   │
│  CPU / GPU   │   "C:..|G:..\n"        │         │ SDA/SCL  │ (I2C)      │
└──────────────┘                        └─────────┘          └────────────┘
```

## Возможности

- **Автоопределение COM-порта** Arduino (Arduino, CH340, CH341, FTDI, USB-Serial).
- Если портов несколько — покажет список и даст выбрать; при необходимости порт
  можно задать вручную.
- **Автопереподключение** при обрыве связи с Arduino.
- Несколько источников температуры:
  - **MSI Afterburner** (через общую память `MAHMSharedMemory`) — приоритетный;
  - **NVIDIA NVML** (`nvidia-ml-py`) и запасной `nvidia-smi` — для видеокарты;
  - **psutil**, **LibreHardwareMonitor / OpenHardwareMonitor** (WMI) и **ACPI** —
    для процессора.
- **Тихий режим**: в консоль не выводятся значения температуры каждую секунду.
- Встроенная **диагностика датчиков** (`--diag`).
- Сборка в один `.exe` через PyInstaller.

## Формат обмена

ПК отправляет в Arduino строку (до перевода строки `\n`):

```
C:<temp>C <load>%|G:<temp>C <load>%
```

Пример:

```
C:45C 30%|G:60C 80%
```

- `C:` — процессор, `G:` — видеокарта;
- `<temp>` — температура в °C;
- `<load>` — загрузка в процентах;
- разделитель строк `|`, каждая часть укладывается в 16 символов LCD.

## Требования

- Windows 10/11;
- Python 3.9+;
- Arduino UNO/Nano (или совместимая плата);
- LCD 1602 с I2C-модулем (адрес обычно `0x27` или `0x3F`);
- драйвер USB-UART (например, CH340 для клонов Arduino).

## Установка

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Запуск

```powershell
# Автоопределение порта
python main.py

# Порт вручную
python main.py --port COM3

# Диагностика: какие датчики реально читаются
python main.py --diag
```

## Сборка .exe

```powershell
pip install pyinstaller
pyinstaller --onefile --console --name LCDTemperaturePC main.py
```

Готовый файл появится в `dist\LCDTemperaturePC.exe`.

## Источники температуры

### Видеокарта (NVIDIA)

Используется NVML (`nvidia-ml-py`). Если он недоступен — вызывается `nvidia-smi`.
Для RTX 2060 и других карт NVIDIA дополнительных настроек обычно не требуется.

### Процессор (в т.ч. Ryzen)

Windows не отдаёт температуру Ryzen стандартными средствами, поэтому приложение
пробует несколько источников по очереди. Самый надёжный — **MSI Afterburner**
или **LibreHardwareMonitor**, запущенные с правами администратора.

**Настройка MSI Afterburner:**

1. Запустите MSI Afterburner и оставьте его работать (можно свернуть в трей).
2. Настройки → **Monitoring** → «Active hardware monitoring graphs»:
   - включите **CPU temperature**;
   - для Ryzen включите плагины **CPU.dll** и **HwInfo.dll**.
3. Включите **Shared Memory Support** (вкладка General / User Interface).
4. **Apply → OK**.

Проверка:

```powershell
.\dist\LCDTemperaturePC.exe --diag
```

В выводе должно быть:

```
MSI Afterburner: обнаружен (MAHMSharedMemory)
  CPU temp = ... C
  GPU temp = ... C, GPU load = ...%
```

## Схема подключения LCD 1602 (I2C) к Arduino

| LCD 1602 (I2C) | Arduino UNO/Nano |
|----------------|------------------|
| GND            | GND              |
| VCC            | 5V               |
| SDA            | A4               |
| SCL            | A5               |

Адрес I2C по умолчанию `0x27`; если дисплей не инициализируется — попробуйте `0x3F`.

## Прошивка Arduino

Прошивка находится в
`arduino/PCTemperatureAndLoadTestingDeviceArduino/PCTemperatureAndLoadTestingDeviceArduino.ino`.

Скетч принимает из Serial строки вида `C:45C 30%|G:60C 80%` и выводит части
до и после `|` на первую и вторую строки LCD. Скорость Serial — `9600`, адрес
LCD — `0x27` (при необходимости замените на `0x3F`). Если в вашей версии
библиотеки `LiquidCrystal_I2C` нет метода `init()`, используйте `begin(16, 2)`.

## Устранение неполадок

| Проблема | Что проверить |
|----------|---------------|
| Порт не найден | Драйвер CH340/USB-UART, диспетчер устройств, запуск с `--port COMx` |
| Температура CPU = 0 | Запустить MSI Afterburner / LibreHardwareMonitor от администратора |
| Температура GPU = 0 | Драйвер NVIDIA, запуск от имени администратора |
| «Кракозябры» на LCD | Совпадение скорости `9600`, общий GND |
| LCD пустой/не инициализируется | Адрес I2C `0x27` / `0x3F`, подключение SDA(A4)/SCL(A5) |
| Нет данных после переподключения | Приложение само ищет порт заново; проверьте кабель |

## Структура проекта

```
PCTemperatureAndLoadTestingDevice/
├── main.py                     # приложение для ПК
├── requirements.txt            # зависимости Python
├── README.md
└── arduino/
    └── PCTemperatureAndLoadTestingDeviceArduino/
        └── PCTemperatureAndLoadTestingDeviceArduino.ino   # прошивка Arduino
```
