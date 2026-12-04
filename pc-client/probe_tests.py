"""Тести зі щупами (прошивка u15+): напівавтоматично - скрипт каже, що куди підключити, і чекає Enter,
а вимірює, рахує й пише звіт сам.

Запуск (програму openscope_gui.py закрити):
    python probe_tests.py              (Windows)      python3 probe_tests.py   (Linux)
    python probe_tests.py COM5         - якщо порт не знайдеться сам
    python probe_tests.py --only 3,4   - лише вибрані тести
На кожному кроці: Enter - виконати, s + Enter - пропустити, q + Enter - завершити.
Звіт - журнали/щупи-<дата-час>/звіт.txt (+ CSV). Наприкінці налаштування приладу повертаються.

Тести:
  1  Самоперевірка генератором приладу, CH1 (частота, Vpp на кількох В/под, меандр, стабільність тригера)
  2  Те саме для CH2
  3  Нуль із ЗАКОРОЧЕНИМ входом (кінчик щупа на його землю): карта нуля, дрейф 20 мВ, за бажанням калібрування
  4  Еталон напруги: батарейка 1,5 В - мультиметр приладу, потім CH1 x1 і x10 на всіх придатних діапазонах
  5  Рецепт «Самоперевірка: генератор приладу на CH1» - перевірка ✔/✘ як у програмі
"""
import math
import os
import sys
import time

import openscope_link as L
import presets as P

args = [a for a in sys.argv[1:] if not a.startswith("--")]
only = None
if "--only" in sys.argv:
    i = sys.argv.index("--only")
    only = {int(x) for x in sys.argv[i + 1].split(",")}
    args = [a for a in args if a != sys.argv[i + 1]]
PORT = args[0] if args else L.auto_port()

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "журнали", "щупи-" + time.strftime("%Y%m%d-%H%M%S"))
os.makedirs(OUT, exist_ok=True)
report = open(os.path.join(OUT, "звіт.txt"), "w", encoding="utf-8")
results = []


def say(text=""):
    print(text)
    report.write(text + "\n")
    report.flush()


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    say("%s  %s%s" % ("ТАК " if ok else "НІ  ", name, ("  [" + detail + "]") if detail else ""))


class Skip(Exception):
    pass


class Quit(Exception):
    pass


def ask(text):
    say()
    say(">>> " + text)
    a = input("    Enter - далі, s - пропустити тест, q - завершити: ").strip().lower()
    report.write("    відповідь: %r\n" % a)
    if a == "q":
        raise Quit()
    if a == "s":
        raise Skip()


d = L.Device(PORT)
say("Прилад: %s %s, порт %s" % (d.idn(), d.version(), PORT))
start_state = d.state()
gen_before = d.gen()


def go_scope():
    st = d.state()
    if st["mode"] != 1 or st["overlay"] != 0:
        d.key("F2_LONG")
        time.sleep(1.0)


cfg_before = None
go_scope()
cfg_before = d.scope_cfg()["v"]


def scope(**kw):
    """Налаштування в «людських» одиницях (як у рецептах) -> прилад."""
    s = {"timebase": kw.get("tb", "200US"), "trigger": kw.get("trig", "AUTO"), "source": kw.get("src", 1),
         "edge": kw.get("edge", "rise"), "level_mv": kw.get("level_mv", 0)}
    for n in (1, 2):
        c = kw.get("ch%d" % n)
        s["ch%d" % n] = c if c else {"on": False}
    v = P.to_cfg(s)[0]
    d.set_scope_cfg(v)
    time.sleep(kw.get("settle", 0.8))
    return v


def frames(n=4):
    out = []
    for _ in range(n):
        out.append(d.scope_all())
        time.sleep(0.1)
    return out


def stats(volts):
    n = len(volts)
    mean = sum(volts) / n
    return {"mean": mean, "vpp": max(volts) - min(volts), "min": min(volts), "max": max(volts)}


def crossings(volts, level, hyst):
    """Індекси перетину рівня вгору (з гістерезисом)."""
    out, low = [], None
    for i, v in enumerate(volts):
        if low is None:
            low = v < level
        elif low and v > level + hyst:
            out.append(i)
            low = False
        elif not low and v < level - hyst:
            low = True
    return out


def freq_of(fr, ch):
    vol = fr["channels"][ch]["volts"]
    st = stats(vol)
    cr = crossings(vol, (st["max"] + st["min"]) / 2, st["vpp"] * 0.1)
    if len(cr) < 2:
        return 0.0
    return 1e9 / ((cr[-1] - cr[0]) * fr["period_ns"] / (len(cr) - 1))


def duty_of(fr, ch):
    vol = fr["channels"][ch]["volts"]
    st = stats(vol)
    mid = (st["max"] + st["min"]) / 2
    return 100.0 * sum(1 for v in vol if v > mid) / len(vol)


def chan(n, vdiv_mv, coupling="DC", probe=1):
    return {"on": True, "probe": probe, "vdiv_mv": vdiv_mv, "coupling": coupling}


# --------------------------------------------------------------------- тести
def t_generator(ch):
    n = ch + 1
    ask("Підключіть щуп CH%d (перемикач на щупі x1) до виходу ГЕНЕРАТОРА приладу, землю щупа - до землі "
        "генератора. Інший щуп від'єднайте." % n)
    d.set_gen(True, 0, 1000, 50, 2.0)                    # синус 1 кГц, 2,0 В
    rows = []
    vpps = []
    for vd in (500, 1000, 2000):
        kw = {"tb": "200US", "src": n, "ch%d" % n: chan(n, vd)}
        scope(**kw)
        fr = frames(4)
        vpp = sum(stats(f["channels"][ch]["volts"])["vpp"] for f in fr) / len(fr)
        f = sum(freq_of(x, ch) for x in fr) / len(fr)
        vpps.append(vpp)
        rows.append("    %5g мВ/под: Vpp %.3f В, частота %.1f Гц" % (vd, vpp, f))
    for r in rows:
        say(r)
    check("CH%d: частота генератора 1 кГц ±1 %%" % n, abs(f - 1000) <= 10, "%.1f Гц" % f)
    spread = (max(vpps) - min(vpps)) / max(vpps) * 100 if max(vpps) else 100
    check("CH%d: Vpp однаковий на 500 мВ/1 В/2 В на поділку (розкид <= 5 %%)" % n, spread <= 5,
          "розкид %.1f %% - різниця масштабу між діапазонами" % spread)
    say("    Встановлена амплітуда генератора 2,0 В; виміряно Vpp %.3f В (чи 2,0 - це Vpp, чи амплітуда, "
        "з'ясуємо за цим числом)." % vpps[1])
    # меандр: шпаруватість і стабільність тригера
    d.set_gen(True, 1, 1000, 50, 2.0)
    scope(tb="200US", src=n, **{"ch%d" % n: chan(n, 1000)})          # спершу AUTO - знайти середину сигналу
    st0 = stats(frames(2)[-1]["channels"][ch]["volts"])
    mid_mv = (st0["max"] + st0["min"]) / 2 * 1000                  # генератор може бути 0...+2 В, а не ±1 В
    say("    меандр: від %.2f до %.2f В, тригер NORMAL на %.0f мВ" % (st0["min"], st0["max"], mid_mv))
    scope(tb="200US", trig="NORMAL", src=n, level_mv=mid_mv, **{"ch%d" % n: chan(n, 1000)})
    fr = frames(8)
    duty = sum(duty_of(f, ch) for f in fr) / len(fr)
    check("CH%d: меандр - шпаруватість 50 ±3 %%" % n, abs(duty - 50) <= 3, "%.1f %%" % duty)
    offs = []
    for f in fr:
        vol = f["channels"][ch]["volts"]
        st = stats(vol)
        cr = crossings(vol, (st["max"] + st["min"]) / 2, st["vpp"] * 0.1)
        near = [c - f["trig"] for c in cr if abs(c - f["trig"]) < 40]
        if near:
            offs.append(min(near, key=abs))
    jitter = (max(offs) - min(offs)) if offs else 999
    check("CH%d: тригер NORMAL стабільний (фронт у точці тригера, розкид <= 3 відліки)" % n,
          len(offs) >= 6 and jitter <= 3, "кадрів з фронтом %d з %d, розкид %s відл." % (len(offs), len(fr), jitter))
    d.set_gen(False, 0, 1000, 50, 2.0)


def t_zero_shorted():
    ask("Закоротіть ОБИДВА входи: кінчик кожного щупа (x1) - на його ж затискач землі. Більше нічого не підключайте.")
    rows = ["В/под;CH1 відліків;CH2 відліків"]
    worst = 0.0
    for idx, base in enumerate(L.VDIV_BASE_MV):
        scope(tb="1MS", ch1=chan(1, base), ch2=chan(2, base), settle=1.2)
        fr = frames(4)
        m = []
        for c in range(2):
            k = base / L.COUNTS_PER_DIV / 1000.0
            m.append(sum(stats(f["channels"][c]["volts"])["mean"] for f in fr) / len(fr) / k)
        worst = max(worst, abs(m[0]), abs(m[1]))
        rows.append("%g;%.2f;%.2f" % (base / 1000.0, m[0], m[1]))
        say("    %6g мВ/под: CH1 %+5.2f  CH2 %+5.2f відліку" % (base, m[0], m[1]))
    with open(os.path.join(OUT, "нуль-закорочено.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    check("нуль із закороченими входами в межах ±1 відліку на всіх діапазонах", worst <= 1.0,
          "найбільше %.2f" % worst)
    say("    Дрейф на 20 мВ/под протягом 60 с (закорочено):")
    scope(tb="1MS", ch1=chan(1, 20), ch2=chan(2, 20), settle=1.0)
    first = last = None
    for i in range(7):
        fr = frames(3)
        k = 20 / L.COUNTS_PER_DIV / 1000.0
        m = [sum(stats(f["channels"][c]["volts"])["mean"] for f in fr) / len(fr) / k for c in range(2)]
        say("      %3d с: CH1 %+5.2f  CH2 %+5.2f" % (i * 10, m[0], m[1]))
        first = first or m
        last = m
        if i < 6:
            time.sleep(10)
    drift = max(abs(last[0] - first[0]), abs(last[1] - first[1]))
    check("20 мВ/под із закороченим входом: дрейф за хвилину <= 1 відлік (З11)", drift <= 1.0,
          "%.2f відліку" % drift)
    say("    Якщо дрейф тут малий, а на відкритому вході великий - причина З11 у «висячому» вході.")
    try:
        ask("Перекалібрувати нуль ЗАРАЗ із закороченими входами (calibrate_zero, ~1 хв)? "
            "Enter - так, s - ні.")
    except Skip:
        return
    before = d.cal_get()
    import json
    cal_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "журнали", "калібрування")
    os.makedirs(cal_dir, exist_ok=True)
    path = os.path.join(cal_dir, "калібрування-%s-до-закорочено.json" % time.strftime("%Y%m%d-%H%M%S"))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(before, f, ensure_ascii=False, indent=1)
    say("    копія таблиці: " + path)
    d.cal_zero_start()
    t0 = time.time()
    while time.time() - t0 < 240:
        time.sleep(1)
        st = d.cal_zero_status()
        if st["state"] != 1:
            break
    check("калібрування з закороченими входами завершилось", st["state"] in (2, 3),
          d.CAL_STATES[st["state"]] if st["state"] < len(d.CAL_STATES) else str(st["state"]))
    for r in range(9):
        say("      %6g мВ: CH1 %+5.1f -> %+5.1f   CH2 %+5.1f -> %+5.1f" % (
            L.VDIV_BASE_MV[r], st["before"][0][r], st["after"][0][r], st["before"][1][r], st["after"][1][r]))


def t_reference():
    ask("Прилад сам перейде в мультиметр DCV. Підключіть ДРОТИ МУЛЬТИМЕТРА приладу до батарейки 1,5 В "
        "(АА/ААА): червоний на «+», чорний на «-».")
    d.key("MOVE_LONG")
    time.sleep(1.0)
    d.set_dmm_mode(1)                                    # DCV
    vals = []
    t0 = time.time()
    while time.time() - t0 < 15 and len(vals) < 5:
        time.sleep(1.0)
        r = d.dmm()
        try:
            v = float(r["value"])
        except ValueError:
            continue
        if r["real"]:
            vals.append(v * (0.001 if r["unit"].lower().startswith("m") else 1.0))
    if len(vals) < 3:
        check("мультиметр: стабільний вимір батарейки", False, "показів: %s" % vals)
        return
    ref = sum(vals[-3:]) / 3
    say("    Еталон (мультиметр приладу): %.4f В (останні покази %s)" % (ref, vals))
    ask("Відключіть дроти мультиметра. Підключіть щуп CH1 (перемикач x1) до тієї ж батарейки: кінчик на «+», "
        "землю на «-».")
    go_scope()
    rows = ["щуп;В/под;виміряно В;похибка %"]
    worst = 0.0
    for probe in (1, 10):
        if probe == 10:
            ask("Перемкніть ПЕРЕМИКАЧ НА ЩУПІ CH1 у положення x10 (налаштування приладу скрипт змінить сам).")
        for base in L.VDIV_BASE_MV:
            vd = base * probe
            if vd * 4 < ref * 1000 * 1.1 or vd > ref * 1000 * 2.5:
                continue                                 # сигнал має бути від ~0,4 до ~4 поділок
            scope(tb="1MS", ch1=chan(1, vd, probe=probe), settle=1.2)
            fr = frames(4)
            m = sum(stats(f["channels"][0]["volts"])["mean"] for f in fr) / len(fr)
            err = (m - ref) / ref * 100
            worst = max(worst, abs(err))
            rows.append("x%d;%g;%.4f;%.2f" % (probe, vd / 1000.0, m, err))
            say("    щуп x%-2d %6g мВ/под: %.4f В, похибка %+.2f %%" % (probe, vd, m, err))
    with open(os.path.join(OUT, "масштаб.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    check("масштаб: похибка <= 3 % на всіх придатних діапазонах (x1 і x10)", worst <= 3.0, "найбільша %.2f %%" % worst)
    say("    Великі похибки лише на окремих діапазонах - кандидат на таблицю поправок масштабу (пункт 4 плану).")


def t_recipe_selftest():
    ask("Підключіть щуп CH1 (x1) до виходу генератора приладу, землю - до землі генератора.")
    r = next(x for x in P.load_library() if x["name"].startswith("Самоперевірка"))
    v, summary, tips, checks = P.build(r)
    go_scope()
    d.set_scope_cfg(v)
    g = r["generator"]
    d.set_gen(True, g["wave"], g["freq_hz"], g.get("duty", 50), g["amp_v"])
    time.sleep(1.5)
    fr = frames(3)
    meas = []
    for c in range(2):
        vol = fr[-1]["channels"][c]["volts"]
        if not vol:
            meas.append(None)
            continue
        st = stats(vol)
        meas.append({"vpp": st["vpp"], "mean": st["mean"], "freq": freq_of(fr[-1], c)})
    res = P.evaluate(checks, meas)
    for ok, text in res:
        say("    %s %s" % ("✔" if ok else "✘", text))
    check("рецепт «Самоперевірка»: усі перевірки ✔", all(ok for ok, _ in res))
    d.set_gen(False, g["wave"], g["freq_hz"], g.get("duty", 50), g["amp_v"])


TESTS = [(1, "Самоперевірка генератором, CH1", lambda: t_generator(0)),
         (2, "Самоперевірка генератором, CH2", lambda: t_generator(1)),
         (3, "Нуль із закороченим входом (Є5/З11)", t_zero_shorted),
         (4, "Еталон напруги: масштаб x1 і x10 (Б2/Б3/Б4)", t_reference),
         (5, "Рецепт «Самоперевірка генератором» (Ж3р)", t_recipe_selftest)]

try:
    for num, title, fn in TESTS:
        if only and num not in only:
            continue
        say()
        say("== %d. %s" % (num, title))
        try:
            fn()
        except Skip:
            say("    пропущено")
except (Quit, KeyboardInterrupt):
    say("\nЗавершено користувачем.")
finally:
    say()
    say("== Відновлення стану")
    try:
        g = gen_before
        d.set_gen(g["running"], g["wave"], g["freq_hz"], g["duty"], g["amp_v"])
        go_scope()
        if cfg_before:
            d.set_scope_cfg(cfg_before)
        if start_state["mode"] == 0:
            d.key("MOVE_LONG")
        elif start_state["mode"] == 2:
            d.key("F3_LONG")
        say("    налаштування повернуто")
    except Exception as e:                               # noqa: BLE001
        say("    не вдалося повністю повернути налаштування: %s" % e)
    d.close()
    bad = [n for n, ok in results if not ok]
    say()
    say("Підсумок: %d з %d перевірок пройдено.%s" % (len(results) - len(bad), len(results),
                                                      ("\nНевдалі: " + "; ".join(bad)) if bad else ""))
    say("Звіт: " + OUT)
