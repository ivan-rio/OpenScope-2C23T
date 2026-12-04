"""Приклад керування OpenScope 2C23T командами SCPI через віртуальний COM-порт (прошивка u10+).

Запуск (програму openscope_gui.py перед цим закрити - вона тримає порт):
    python3 scpi_demo.py [порт: COM5 або /dev/ttyACM0 - якщо не вказати, знайдеться сам]
Прилад має бути в режимі осцилографа (для вимірювань і осцилограми).
"""
import sys

import serial

import openscope_link as L

PORT = sys.argv[1] if len(sys.argv) > 1 else L.auto_port()     # Windows: COMx, Linux: /dev/ttyACMx
s = serial.Serial(PORT, 115200, timeout=2)
s.reset_input_buffer()


def write(cmd):
    s.write((cmd + "\n").encode())


def query(cmd):
    write(cmd)
    line = s.readline().decode(errors="replace").strip()
    print("%-28s -> %s" % (cmd, line))
    return line


def query_block(cmd):
    """IEEE 488.2: #<к-сть цифр><довжина><байти>\\n"""
    write(cmd)
    if s.read(1) != b"#":
        raise RuntimeError("немає блоку даних")
    ndig = int(s.read(1))
    size = int(s.read(ndig))
    data = s.read(size)
    s.read(1)                                   # завершальний \n
    print("%-28s -> блок %d байтів" % (cmd, len(data)))
    return data


query("*IDN?")
query(":SYST:ERR?")

print("\n--- осцилограф ---")
query(":TIM:SCAL?")
query(":CHAN1:SCAL?")
query(":CHAN1:COUP?")
query(":MEAS:VPP? CHAN1")
query(":MEAS:VAVG? CHAN1")
query(":MEAS:FREQ? CHAN1")
write(":WAV:SOUR CHAN1")
pre = query(":WAV:PRE?").split(",")
data = query_block(":WAV:DATA?")
if data and len(pre) >= 10:
    xinc, xorig, yinc, yref = float(pre[4]), float(pre[5]), float(pre[7]), float(pre[9])
    volts = [(b - yref) * yinc for b in data]
    print("  %d точок, крок %.3g с, від %.4g до %.4g с" % (len(volts), xinc, xorig, xorig + xinc * (len(volts) - 1)))
    print("  мін %.3f В, макс %.3f В, середнє %.3f В" % (min(volts), max(volts), sum(volts) / len(volts)))

print("\n--- генератор ---")
query(":SOUR:FUNC?")
query(":SOUR:FREQ?")
write(":SOUR:FREQ 1500")
query(":SOUR:FREQ?")
write(":SOUR:FREQ 5E6")                         # поза межами - має бути помилка -222
query(":SYST:ERR?")
query(":SYST:ERR?")                             # друге читання - черга вже порожня

print("\n--- мультиметр ---")
query(":DMM:READ?")
query(":DMM:UNIT?")
s.close()
