"""Калібрування нуля обох каналів на всіх 9 діапазонах (прошивка u15+).

Запуск (програму openscope_gui.py закрити, входи осцилографа ВІЛЬНІ - нічого не підключено):
    python3 calibrate_zero.py [порт: COM5 або /dev/ttyACM0 - якщо не вказати, знайдеться сам]
Відкат до будь-якої збереженої таблиці:
    python3 calibrate_zero.py --restore журнали/калібрування/<файл>.json [порт: COM5 або /dev/ttyACM0 - якщо не вказати, знайдеться сам]

Що робить:
  1. Зберігає поточну таблицю калібрування (CAL?) у журнали/калібрування/. Найперша копія
     (перше-калібрування-до.json) ніколи не перезаписується.
  2. Запускає на приладі точний автонуль усіх діапазонів (CAL:ZERO) і стежить за ходом.
  3. Незалежно перевіряє результат: середнє на вільному вході на кожному діапазоні (SCOPE:ALL?,
     4 кадри) має бути в межах ±1 відліку.
  4. Пише звіт: було -> стало для кожного каналу й діапазону.
"""
import json
import os
import sys
import time

import openscope_link as L

args = [a for a in sys.argv[1:] if not a.startswith("--")]
restore = "--restore" in sys.argv
PORT = None
restore_file = None
if restore:
    restore_file = args[0] if args else None
    PORT = args[1] if len(args) > 1 else PORT
elif args:
    PORT = args[0]
PORT = PORT or L.auto_port()                             # Windows: COMx, Linux: /dev/ttyACMx

HERE = os.path.dirname(os.path.abspath(__file__))
CAL_DIR = os.path.join(HERE, "журнали", "калібрування")
os.makedirs(CAL_DIR, exist_ok=True)
stamp = time.strftime("%Y%m%d-%H%M%S")
RANGE_NAMES = ["20 мВ", "50 мВ", "100 мВ", "200 мВ", "500 мВ", "1 В", "2 В", "5 В", "10 В"]

d = L.Device(PORT)
print("Прилад:", d.idn(), d.version())


def save_table(table, name):
    path = os.path.join(CAL_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"прилад": d.version(), "час": time.strftime("%Y-%m-%d %H:%M:%S"), **table}, f,
                  ensure_ascii=False, indent=1)
    return path


if restore:
    if not restore_file:
        sys.exit("Вкажіть файл: --restore журнали/калібрування/<файл>.json")
    with open(restore_file, encoding="utf-8") as f:
        t = json.load(f)
    save_table(d.cal_get(), "калібрування-%s-перед-відкатом.json" % stamp)
    d.cal_set({"bias": t["bias"], "rate": t["rate"]})
    print("Таблицю з %s записано в прилад. Попередню збережено поруч (перед-відкатом)." % restore_file)
    sys.exit(0)

report_path = os.path.join(CAL_DIR, "калібрування-%s-звіт.txt" % stamp)
report = open(report_path, "w", encoding="utf-8")


def say(text=""):
    print(text)
    report.write(text + "\n")
    report.flush()


# 1. копія
before = d.cal_get()
first = os.path.join(CAL_DIR, "перше-калібрування-до.json")
if not os.path.exists(first):
    save_table(before, "перше-калібрування-до.json")
    say("Найперша копія таблиці: " + first)
say("Копія таблиці до калібрування: " + save_table(before, "калібрування-%s-до.json" % stamp))

# 2. калібрування
d.key("F2_LONG")                                         # осцилограф
time.sleep(1.2)
cfg_before = d.scope_cfg()["v"]
d.cal_zero_start()
say("Калібрування запущено (будь-яка кнопка на приладі - скасувати).")
t0 = time.time()
st = None
while time.time() - t0 < 240:
    time.sleep(1.0)
    st = d.cal_zero_status()
    print("\r  діапазон %d з 9 ...   " % min(st["range"] + 1, 9), end="", flush=True)
    if st["state"] != 1:
        break
print()
say("Стан: %s, %.0f с" % (d.CAL_STATES[st["state"]] if st["state"] < len(d.CAL_STATES) else st["state"],
                         time.time() - t0))
if st["state"] not in (2, 3):
    say("Калібрування не завершилось - таблицю не змінено або повернуто.")
    sys.exit(1)
after = d.cal_get()
say("Копія таблиці після: " + save_table(after, "калібрування-%s-після.json" % stamp))

say()
say("Середнє на вільному вході (відліків від центру) за даними приладу, і значення ЦАП:")
say("діапазон   CH1 до -> після   (ЦАП)            CH2 до -> після   (ЦАП)")
for r in range(9):
    cols = []
    for ch in range(2):
        cols.append("%+6.1f -> %+5.1f  (%4d -> %4d)" % (st["before"][ch][r], st["after"][ch][r],
                                                       before["bias"][ch][r], after["bias"][ch][r]))
    say("%-9s  %s    %s" % (RANGE_NAMES[r], cols[0], cols[1]))
if st["error_mask"]:
    say("УВАГА: на деяких діапазонах ЦАП не зсунув нуль (канали 0x%X) - там лишено старе значення." % st["error_mask"])

# 3. незалежна перевірка
say()
say("Перевірка (SCOPE:ALL?, 4 кадри на діапазон, DC, x1):")
worst = 0.0
fails = []
for r in range(9):
    v = list(cfg_before)
    v[0], v[1], v[4] = 13, 0, 128                       # 1 мс/под, AUTO, рівень 0
    for ch in range(2):
        v[6 + ch * 5:11 + ch * 5] = [1, 0, r, 1, v[10 + ch * 5]]
    d.set_scope_cfg(v)
    time.sleep(1.0)
    sums, n = [0.0, 0.0], 0
    for _ in range(4):
        a = d.scope_all()
        for ch in range(2):
            k = a["channels"][ch]["vdiv_mv"] / L.COUNTS_PER_DIV / 1000.0
            sums[ch] += sum(x / k for x in a["channels"][ch]["volts"]) / len(a["channels"][ch]["volts"])
        n += 1
        time.sleep(0.15)
    means = [s / n for s in sums]
    worst = max(worst, abs(means[0]), abs(means[1]))
    for ch in range(2):
        if abs(means[ch]) > 1.0:
            fails.append("CH%d %s: %+.1f" % (ch + 1, RANGE_NAMES[r], means[ch]))
    say("  %-9s CH1 %+5.2f   CH2 %+5.2f відліку" % (RANGE_NAMES[r], means[0], means[1]))
d.set_scope_cfg(cfg_before)
say()
if fails:
    say("Підсумок: НЕ ВСЕ в межах ±1 відліку: " + "; ".join(fails))
else:
    say("Підсумок: усі 18 значень у межах ±1 відліку (найбільше %.2f)." % worst)
say("Звіт: " + report_path)
say("Відкат: python3 calibrate_zero.py --restore " + os.path.join(CAL_DIR, "калібрування-%s-до.json" % stamp))
d.close()
