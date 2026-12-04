import argparse
import ctypes
import struct
import subprocess
import time
import os
from ctypes import wintypes

import psutil
import serial
from serial.tools import list_ports

try:
    import pynvml  # из пакета nvidia-ml-py
except Exception:
    pynvml = None

# --- НАСТРОЙКИ ---
BAUD_RATE = 9600
# Ключевые слова для автоопределения Arduino в описании COM-порта
ARDUINO_HINTS = (
    "arduino",
    "ch340",
    "ch341",
    "usb-serial",
    "usb serial",
    "ftdi",
    "wchusbserial",
    "usb2.0-serial",
)


def _run_command(command):
    """Запускает команду и возвращает stdout или None."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None


def _run_ps(script):
    """Выполняет PowerShell-скрипт и возвращает stdout или None."""
    return _run_command(["powershell", "-NoProfile", "-Command", script])


def _parse_int(value):
    try:
        return int(float(str(value).strip().replace(",", ".")))
    except Exception:
        return None


# --- ТЕМПЕРАТУРА CPU ---

def _cpu_temp_psutil():
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None
    if not temps:
        return None
    for name in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
        if name in temps and temps[name]:
            current = getattr(temps[name][0], "current", None)
            if current:
                return int(current)
    for entries in temps.values():
        if entries:
            current = getattr(entries[0], "current", None)
            if current:
                return int(current)
    return None


def _cpu_temp_lhm():
    """Температура через WMI LibreHardwareMonitor/OpenHardwareMonitor."""
    for namespace in ("root\\LibreHardwareMonitor", "root\\OpenHardwareMonitor"):
        output = _run_ps(
            f"Get-CimInstance -Namespace {namespace} -ClassName Sensor "
            "| Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -match 'CPU|Tctl|Tdie|Package' } "
            "| Select-Object -First 1 -ExpandProperty Value"
        )
        value = _parse_int(output) if output else None
        if value:
            return value
    return None


def _cpu_temp_acpi():
    """Температура через ACPI (работает не на всех ПК, иногда нужен админ)."""
    output = _run_ps(
        "(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
        "| Select-Object -First 1 -ExpandProperty CurrentTemperature)"
    )
    value = _parse_int(output) if output else None
    if value:
        temp_c = int(value / 10 - 273.15)
        if 0 < temp_c < 150:
            return temp_c
    return None


CPU_TEMP_READERS = (_cpu_temp_psutil, _cpu_temp_lhm, _cpu_temp_acpi)


def detect_cpu_temp_reader():
    """Один раз проверяет, какой способ чтения температуры CPU работает."""
    for reader in CPU_TEMP_READERS:
        try:
            if reader():
                return reader
        except Exception:
            continue
    return None


# --- GPU NVIDIA ---

class NvidiaGpu:
    """Чтение температуры/загрузки NVIDIA через NVML."""

    def __init__(self):
        self.handle = None
        self.ready = False
        if pynvml is None:
            return
        try:
            pynvml.nvmlInit()
            self.handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            self.ready = True
        except Exception:
            self.ready = False

    def read(self):
        """Возвращает (temp, load) или (0, 0)."""
        if self.ready:
            try:
                temp = pynvml.nvmlDeviceGetTemperature(
                    self.handle, pynvml.NVML_TEMPERATURE_GPU
                )
                load = pynvml.nvmlDeviceGetUtilizationRates(self.handle).gpu
                return int(temp), int(load)
            except Exception:
                self.ready = False
        return self._read_smi()

    def _read_smi(self):
        output = _run_command(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ]
        )
        if not output:
            return 0, 0
        first_line = output.splitlines()[0].strip()
        parts = [p.strip() for p in first_line.split(",")]
        if len(parts) >= 2:
            return _parse_int(parts[0]) or 0, _parse_int(parts[1]) or 0
        return 0, 0


# --- MSI AFTERBURNER (MAHM shared memory) ---

_MAHM_MAPPING_NAMES = (
    "MAHMSharedMemory",
    "Global\\MAHMSharedMemory",
    "Local\\MAHMSharedMemory",
)
_MAHM_SIGNATURE = 0x4D41484D
_MAHM_HEADER = struct.Struct("<8I")
_MAHM_ENTRY = struct.Struct("<260s260s260s260s260sfffIII")

# Идентификаторы датчиков MAHM -> понятные имена
_MAHM_SOURCE_IDS = {
    0x00000000: "gpu_temperature",
    0x00000030: "gpu_usage",
    0x00000080: "cpu_temperature",
    0x00000090: "cpu_usage",
}


class AfterburnerMahm:
    """Читает датчики из общей памяти MSI Afterburner (MAHMSharedMemory)."""

    def __init__(self):
        self.available = False
        self._address = None
        self._header = None
        self._kernel32 = None
        self._handle = None
        self._open()

    def _open(self):
        if os.name != "nt":
            return
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            open_mapping = kernel32.OpenFileMappingW
            open_mapping.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
            open_mapping.restype = wintypes.HANDLE

            map_view = kernel32.MapViewOfFile
            map_view.argtypes = (
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.c_size_t,
            )
            map_view.restype = ctypes.c_void_p

            file_map_read = 0x0004
            handle = None
            for name in _MAHM_MAPPING_NAMES:
                handle = open_mapping(file_map_read, False, name)
                if handle:
                    break
            if not handle:
                return

            address = map_view(handle, file_map_read, 0, 0, 0)
            if not address:
                kernel32.CloseHandle(handle)
                return

            header = _MAHM_HEADER.unpack_from(
                ctypes.string_at(address, _MAHM_HEADER.size)
            )
            signature = header[0]
            _, _, header_size, entry_count, entry_size = header[:5]
            valid = (
                signature == _MAHM_SIGNATURE
                and header_size >= _MAHM_HEADER.size
                and 0 < entry_count <= 10000
                and entry_size >= _MAHM_ENTRY.size
            )
            if not valid:
                kernel32.UnmapViewOfFile(address)
                kernel32.CloseHandle(handle)
                return

            self._kernel32 = kernel32
            self._handle = handle
            self._address = address
            self._header = header
            self.available = True
        except Exception:
            self.available = False

    def read(self):
        """Возвращает {имя_датчика: значение} из текущего снимка Afterburner."""
        if not self.available:
            return {}
        try:
            (
                _sig,
                _ver,
                header_size,
                entry_count,
                entry_size,
            ) = self._header[:5]

            result = {}
            for index in range(entry_count):
                offset = header_size + index * entry_size
                data = ctypes.string_at(self._address + offset, entry_size)
                unpacked = _MAHM_ENTRY.unpack_from(data)
                value = unpacked[5]
                source_id = unpacked[10]
                key = _MAHM_SOURCE_IDS.get(source_id)
                if key is None:
                    continue
                try:
                    number = float(value)
                except Exception:
                    continue
                if number == number and abs(number) < 3.4e38:  # не NaN/inf
                    result[key] = int(round(number))
            return result
        except Exception:
            self.available = False
            return {}

    def close(self):
        try:
            if self._address:
                self._kernel32.UnmapViewOfFile(self._address)
            if self._handle:
                self._kernel32.CloseHandle(self._handle)
        except Exception:
            pass
        self.available = False


def list_serial_ports():
    """Возвращает список доступных последовательных портов."""
    return list(list_ports.comports())


def port_matches_arduino(port):
    """Эвристика: похоже ли описание порта на Arduino/USB-UART."""
    text = f"{port.description} {port.manufacturer or ''}".lower()
    return any(hint in text for hint in ARDUINO_HINTS)


def find_arduino_port():
    """
    Автоматически определяет порт Arduino.
    - Если найден один порт, похожий на Arduino/USB-UART — берём его.
    - Если таких портов несколько — берём первый и показываем список.
    - Если по имени не распознано, но порт всего один — берём его.
    - Если портов несколько и ни один не распознан — просим выбрать вручную.
    """
    ports = list_serial_ports()
    if not ports:
        return None

    matches = [p for p in ports if port_matches_arduino(p)]

    if len(matches) == 1:
        port = matches[0]
        print(f"Найдено устройство: {port.device} ({port.description})")
        return port.device

    if len(matches) > 1:
        print("Найдено несколько подходящих устройств:")
        for i, port in enumerate(matches, start=1):
            print(f"  {i}. {port.device} ({port.description})")
        # Берём первый подходящий автоматически
        chosen = matches[0]
        print(f"Выбран: {chosen.device}")
        return chosen.device

    # По имени не распознали — если порт один, используем его
    if len(ports) == 1:
        port = ports[0]
        print(f"Найден единственный COM-порт: {port.device} ({port.description})")
        return port.device

    # Несколько портов, ни один не похож на Arduino — просим выбрать
    print("Не удалось однозначно определить Arduino. Доступные порты:")
    for i, port in enumerate(ports, start=1):
        print(f"  {i}. {port.device} ({port.description})")
    try:
        choice = input("Введите номер порта: ").strip()
        idx = int(choice) - 1
        if 0 <= idx < len(ports):
            return ports[idx].device
    except (ValueError, EOFError):
        pass
    return None


def select_port(explicit_port):
    """Выбирает порт: явно указанный или автоопределённый."""
    if explicit_port:
        return explicit_port

    print("Поиск Arduino...")
    port = find_arduino_port()
    if not port:
        print("Не удалось автоматически определить порт. Доступные порты:")
        for p in list_serial_ports():
            print(f"  {p.device}: {p.description}")
        return None
    print(f"Arduino найден на {port}")
    return port


def connect(port, baud_rate):
    ser = serial.Serial(port, baud_rate, timeout=1)
    time.sleep(2)  # Даём Arduino время на перезагрузку после открытия порта
    return ser


def run_diagnostics():
    """Разовая диагностика: какие датчики удалось прочитать."""
    print("Диагностика датчиков:")

    afterburner = AfterburnerMahm()
    if afterburner.available:
        ab = afterburner.read()
        print("  MSI Afterburner: обнаружен (MAHMSharedMemory)")
        print(f"    CPU temp = {ab.get('cpu_temperature')} C")
        print(
            f"    GPU temp = {ab.get('gpu_temperature')} C, "
            f"GPU load = {ab.get('gpu_usage')}%"
        )
    else:
        print("  MSI Afterburner: не запущен (shared memory недоступна)")

    cpu_reader = detect_cpu_temp_reader()
    if cpu_reader:
        print(f"  CPU (резервный метод): {cpu_reader.__name__}, температура = {cpu_reader()} C")
    else:
        print("  CPU (резервный метод): температура недоступна")

    gpu = NvidiaGpu()
    gpu_temp, gpu_load = gpu.read()
    print(f"  GPU (резервный метод): температура = {gpu_temp} C, загрузка = {gpu_load}%")

    afterburner.close()


def main():
    parser = argparse.ArgumentParser(description="Мониторинг ЦП/ГП -> LCD через Arduino")
    parser.add_argument("--port", help="COM-порт вручную (например, COM3)")
    parser.add_argument(
        "--diag",
        action="store_true",
        help="Показать диагностику датчиков и выйти",
    )
    args = parser.parse_args()

    if args.diag:
        run_diagnostics()
        return

    com_port = select_port(args.port)
    if not com_port:
        print("Укажите порт вручную: python main.py --port COM3")
        return

    try:
        ser = connect(com_port, BAUD_RATE)
        print(f"Подключено к {com_port}. Нажмите Ctrl+C для выхода.")
    except Exception as e:
        print(f"Ошибка подключения к {com_port}: {e}")
        return

    # MSI Afterburner — приоритетный источник температур
    afterburner = AfterburnerMahm()
    # Резервные методы
    cpu_temp_reader = detect_cpu_temp_reader()
    gpu = NvidiaGpu()

    if afterburner.available:
        print("MSI Afterburner обнаружен: температуры берутся из него.")
    else:
        if cpu_temp_reader is None:
            print(
                "MSI Afterburner не запущен. Для температуры CPU запустите "
                "MSI Afterburner или LibreHardwareMonitor (от администратора)."
            )
        if gpu.read()[0] == 0:
            print(
                "Температура GPU не читается. Запустите MSI Afterburner, "
                "проверьте драйвер NVIDIA или запустите приложение от администратора."
            )

    # Температуру CPU (если читается через WMI) обновляем реже — раз в 2 секунды
    last_cpu_temp = 0
    last_cpu_temp_time = 0.0

    while True:
        try:
            # 1. Сбор данных
            cpu_load = psutil.cpu_percent()

            ab = afterburner.read() if afterburner.available else {}

            # Температура CPU: сначала Afterburner, затем резервные методы
            cpu_temp = ab.get("cpu_temperature")
            if cpu_temp is None:
                now = time.monotonic()
                if cpu_temp_reader and now - last_cpu_temp_time >= 2:
                    value = cpu_temp_reader()
                    if value:
                        last_cpu_temp = value
                    last_cpu_temp_time = now
                cpu_temp = last_cpu_temp

            # Температура/загрузка GPU: сначала Afterburner, затем NVML/nvidia-smi
            gpu_temp = ab.get("gpu_temperature")
            gpu_load = ab.get("gpu_usage")
            if gpu_temp is None or gpu_load is None:
                nv_temp, nv_load = gpu.read()
                if gpu_temp is None:
                    gpu_temp = nv_temp
                if gpu_load is None:
                    gpu_load = nv_load

            # 2. Формирование строки для LCD (макс 16 символов на строку)
            # Формат: "C:45C 30% | G:60C 80%"
            line_cpu = f"C:{cpu_temp}C {int(cpu_load)}%"
            line_gpu = f"G:{gpu_temp}C {gpu_load}%"

            # Объединяем в одну строку для отправки
            payload = f"{line_cpu}|{line_gpu}\n"

            # 3. Отправка (в консоль данные о температуре не выводим)
            ser.write(payload.encode("utf-8"))

            time.sleep(1)  # Обновление раз в секунду

        except KeyboardInterrupt:
            print("\nВыход.")
            try:
                ser.close()
            except Exception:
                pass
            afterburner.close()
            break
        except (serial.SerialException, OSError) as e:
            print(f"Потеря связи с портом: {e}")
            try:
                ser.close()
            except Exception:
                pass
            # Пробуем найти устройство заново
            print("Пробую переподключиться...")
            time.sleep(2)
            new_port = args.port or find_arduino_port()
            if not new_port:
                print("Устройство не найдено. Повтор через 3 сек...")
                time.sleep(3)
                continue
            try:
                ser = connect(new_port, BAUD_RATE)
                com_port = new_port
                print(f"Переподключено к {com_port}.")
            except Exception as reconnect_err:
                print(f"Не удалось переподключиться: {reconnect_err}")
                time.sleep(3)
        except Exception as e:
            print(f"Ошибка в цикле: {e}")
            time.sleep(1)


if __name__ == "__main__":
    main()