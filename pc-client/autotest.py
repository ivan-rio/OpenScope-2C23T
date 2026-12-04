"""Автотест OpenScope 2C23T через USB (прошивка u14+): усе, що можна перевірити без щупів і без рук.

Запуск (програму openscope_gui.py перед цим закрити - вона тримає порт):
    python3 autotest.py [порт: COM5 або /dev/ttyACM0 - якщо не вказати, знайдеться сам]
Триває ~3-4 хв. Звіт, таблиця нуля каналів і знімки екрана - у журнали/автотест-<дата-час>/.
Наприкінці відновлюються режим, налаштування осцилографа, усереднення, мова, генератор і режим
мультиметра. Входи осцилографа мають бути вільні (нічого не підключено).
НЕ перевіряє: фізичні кнопки (натискання з ПК минають опитування кнопок), щупи й сигнали, зміну
режиму USB (обриває зв'язок), збереження після вимкнення, батарею без кабелю.
"""
import os
import sys
import time
import traceback

import openscope_link as L
import presets as P

PORT = sys.argv[1] if len(sys.argv) > 1 else L.auto_port()     # Windows: COMx, Linux: /dev/ttyACMx
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "журнали",
                   "автотест-" + time.strftime("%Y%m%d-%H%M%S"))
os.makedirs(OUT, exist_ok=True)
report = open(os.path.join(OUT, "звіт.txt"), "w", encoding="utf-8")
results = []
shots = []


def say(text=""):
    print(text)
    report.write(text + "\n")
    report.flush()


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    say("%s  %s%s" % ("ТАК " if ok else "НІ  ", name, ("  [" + detail + "]") if detail else ""))


d = L.Device(PORT)
say("Прилад: " + d.idn())


# --- допоміжні -------------------------------------------------------------------
def key(name, pause=0.35):
    d.key(name)
    time.sleep(pause)


def log_records():
    _, _, recs = d.log()
    return recs


def snapshot(name):
    """Знімок екрана приладу в PNG (простий кодер без Qt)."""
    import struct
    import zlib
    raw = d.screen()
    rows = []
    for y in range(L.SCREEN_H):
        row = bytearray(b"\x00")
        base = y * L.SCREEN_W * 2
        for x in range(L.SCREEN_W):
            v = raw[base + x * 2] | (raw[base + x * 2 + 1] << 8)
            row += bytes(((v >> 11) << 3, ((v >> 5) & 63) << 2, (v & 31) << 3))
        rows.append(bytes(row))

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", L.SCREEN_W, L.SCREEN_H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))
    path = os.path.join(OUT, name + ".png")
    with open(path, "wb") as f:
        f.write(png)
    shots.append(name)
    return path


# Прямі переходи довгими натисканнями (як на приладі): MOVE - мультиметр, F2 - осцилограф,
# F3 - генератор, F4 - налаштування.
def go_dmm():
    key("MOVE_LONG", 0.8)


def go_scope():
    key("F2_LONG", 1.0)


def go_gen():
    key("F3_LONG", 0.8)


def go_settings():
    key("F4_LONG", 0.8)


SETTING_ROW = {"мова": 5, "усереднення": 6}


def set_setting(field, target, values):
    """Відкрити НАЛАШТУВ., дійти до пункту і натискати OK, поки значення не стане target."""
    go_settings()
    for _ in range(SETTING_ROW[field]):
        key("RIGHT", 0.25)
    for _ in range(values):
        if d.settings()[field] == target:
            return True
        key("OK", 0.4)
    return d.settings()[field] == target


SCOPE_BASE = [14, 0, 1, 0, 128, 0, 1, 0, 3, 0, 0, 1, 0, 3, 0, 0]   # 2 мс/под, AUTO, CH1, фронт, 0 мВ, 200 мВ AC


def scope_cfg(**over):
    v = list(SCOPE_BASE)
    for k, val in over.items():
        v[{"tb": 0, "level": 4, "vdiv1": 8, "dc1": 9, "vdiv2": 13, "dc2": 14}[k]] = val
    d.set_scope_cfg(v)


# --- стан до тесту -----------------------------------------------------------------
start = d.state()
start_settings = d.settings()
gen_before = d.gen()
dmm_before = start["dmm_mode"]
cfg_before = None
log_records()


def section(title, fn):
    say()
    say("== " + title)
    try:
        fn()
    except Exception as e:                                  # noqa: BLE001
        check(title + ": виконання без помилок", False, "%s: %s" % (type(e).__name__, e))
        report.write(traceback.format_exc())


def t_ident():
    ver = d.version()
    check("версія прошивки читається (VER?)", ver.startswith("v2026"), ver)
    s = d.settings()
    check("налаштування читаються (SETTINGS?)", len(s) == 7, ", ".join("%s=%d" % kv for kv in s.items()))
    cal = d.cal_get()
    check("таблиця калібрування читається (CAL?)", len(cal["bias"][0]) == 9 and len(cal["bias"][1]) == 9,
          "ЦАП CH1 %s, CH2 %s" % (cal["bias"][0], cal["bias"][1]))


def t_clock():
    go_settings()
    d.timing()                                              # скинути статистику циклу
    time.sleep(3)
    t = d.timing()
    check("годинник: частота ядра ~192 МГц", abs(t["cpu_mhz"] - 192) < 2, "%.1f МГц" % t["cpu_mhz"])
    check("годинник: delay_ms(1) = 1000 мкс ±3 %", abs(t["delay1_us"] - 1000) <= 30, "%d мкс" % t["delay1_us"])
    check("цикл у НАЛАШТУВ. ~20 мс (не 15, як до u11)", 19 <= t["loop_avg_ms"] <= 28 and t["loop_max_ms"] < 60,
          "сер. %.1f мс, макс. %d мс" % (t["loop_avg_ms"], t["loop_max_ms"]))


def t_long_keys():
    for k, mode, ov, name in (("MOVE_LONG", 0, 0, "мультиметр"), ("F2_LONG", 1, 0, "осцилограф"),
                              ("F3_LONG", 2, 0, "генератор"), ("F4_LONG", None, 2, "НАЛАШТУВ.")):
        key(k, 0.8)
        st = d.state()
        ok = st["overlay"] == ov and (mode is None or st["mode"] == mode)
        check("довге %s -> %s" % (k.replace("_LONG", ""), name), ok, "mode=%d overlay=%d" % (st["mode"], st["overlay"]))


def t_settings_nav():
    go_settings()
    log_records()
    for k in ["DOWN", "DOWN", "DOWN", "UP", "RIGHT", "DOWN", "DOWN", "UP", "LEFT"]:
        key(k)
    steps = []
    for _, kind, data in log_records():
        if kind == 8:
            steps.append((L.NAV_KEYS[data >> 16], L.SETTINGS_ROWS[(data >> 8) & 0xFF], L.SETTINGS_ROWS[data & 0xFF]))
    expect = [("ВНИЗ", "ЗВУК", "СОН"), ("ВНИЗ", "СОН", "УСЕРЕДН."), ("ВНИЗ", "УСЕРЕДН.", "ЗВУК"),
              ("ВГОРУ", "ЗВУК", "УСЕРЕДН."), ("ВПРАВО", "УСЕРЕДН.", "ЗАВАНТАЖУВАЧ"),
              ("ВНИЗ", "ЗАВАНТАЖУВАЧ", "ЕКРАН"), ("ВНИЗ", "ЕКРАН", "USB"), ("ВГОРУ", "USB", "ЕКРАН"),
              ("ВЛІВО", "ЕКРАН", "ЗВУК")]
    check("НАЛАШТУВ.: 9 кроків з ПК збігаються з журналом", steps == expect, "; ".join("%s %s->%s" % s for s in steps))
    snapshot("налаштування")


def t_dmm():
    go_dmm()
    for m, name in enumerate(L.DMM_MODES):
        try:
            d.set_dmm_mode(m)
        except L.LinkError as e:
            check("мультиметр: режим %s" % name, m == 7, "прошивка до u16 не має прозвонки (%s)" % e)
            continue
        time.sleep(0.6)
        st = d.state()
        r = d.dmm()
        check("мультиметр: режим %s" % name, st["dmm_mode"] == m, "показ %s %s" % (r["value"], r["unit"]))
    d.set_dmm_mode(dmm_before if dmm_before <= 6 else 0)   # прозвонку (7) не відновлюємо - на u15 її немає


def t_gen_keys():
    go_gen()
    d.set_gen(False, 0, 1000, 50, 2.0)
    time.sleep(0.5)
    found = False
    for _ in range(12):                                     # знайти чип АМПЛ (RIGHT іде й по цифрах частоти)
        before = d.gen()
        key("UP")
        after = d.gen()
        if after["amp_v"] != before["amp_v"]:
            found = True
            break
        d.set_gen(False, 0, 1000, 50, 2.0)
        key("RIGHT")
    if not found:
        check("генератор: знайти чип АМПЛ", False)
        return
    step = round(after["amp_v"] - before["amp_v"], 2)
    check("генератор: UP з ПК збільшує амплітуду", step in (0.1, 1.0), "крок %.1f В" % step)
    key("DOWN")
    check("генератор: DOWN з ПК зменшує на той самий крок", round(after["amp_v"] - d.gen()["amp_v"], 2) == step)


def t_gen_waves(lang):
    go_gen()
    waves = d.gen_waves()
    bad = []
    for num, name in waves:
        d.set_gen(False, num, 1000, 50, 2.0)
        time.sleep(0.6)
        if d.gen()["wave"] != num:
            bad.append(name)
        snapshot("генератор-%s-%02d-%s" % (lang, num, name.replace(" ", "_")))
    check("генератор (%s): усі %d форм вибираються з ПК" % (lang, len(waves)), not bad, ", ".join(bad))


def t_language():
    cur = d.settings()["мова"]
    ok = set_setting("мова", 1 - cur, 3)
    check("мова перемикається в НАЛАШТУВ.", ok, "%d -> %d" % (cur, d.settings()["мова"]))
    if ok:
        t_gen_waves("en" if cur == 1 else "uk")
        set_setting("мова", cur, 3)
        check("мову повернуто", d.settings()["мова"] == cur)


def avg_states(seconds):
    log_records()
    time.sleep(seconds)
    return [data for _, kind, data in log_records() if kind == 10]


def t_average():
    global cfg_before
    go_scope()
    cfg_before = d.scope_cfg()["v"]
    vpp = []
    for idx, label in enumerate(d.AVG_VALUES):
        set_setting("усереднення", idx, 5)
        go_scope()
        scope_cfg(level=119)
        time.sleep(4)
        v = d.command(":MEAS:VPP? CHAN1")
        vpp.append("%s: %s" % (label, v))
    say("    Vpp CH1 на вільному вході, рівень 119 (А2): " + "; ".join(vpp))
    set_setting("усереднення", 2, 5)                        # 16
    go_scope()
    scope_cfg(level=119)
    time.sleep(1.5)
    states = avg_states(5)
    flips = sum(1 for a, b in zip(states, states[1:]) if a != b)
    check("усереднення 16, рівень 119: значок СЕР не блимає (З8)", flips <= 1,
          "змін стану за 5 с: %d, стани %s" % (flips, states))
    snapshot("осцилограф-сер16-рівень119")
    scope_cfg(level=128)
    time.sleep(1.5)
    states = avg_states(3)
    snap_state = states[-1] if states else None
    check("рівень 128 (тригера немає): стан «немає тригера» (червоний СЕР)",
          snap_state == 2 or (not states), "стани %s" % states)
    snapshot("осцилограф-сер16-рівень128")
    key("MENU")
    st = d.state()
    snapshot("меню-поверх-осцилографа-без-СЕР")
    check("МЕНЮ поверх осцилографа відкрито (значок СЕР не має бути - див. знімок, З9)", st["overlay"] == 1)
    go_scope()


def t_zero_map():
    set_setting("усереднення", 0, 5)
    go_scope()
    rows = ["В/под;зв'язок;CH1 відліків;CH1 мВ;CH2 відліків;CH2 мВ"]
    worst = 0.0          # 200 мВ...10 В/под - сувора перевірка
    worst20 = 0.0        # 20...100 мВ/под - на відкритому вході нуль «гуляє» (З11), лише довідково
    for dc in (1, 0):
        for idx, base in enumerate(L.VDIV_BASE_MV):
            scope_cfg(vdiv1=idx, vdiv2=idx, dc1=dc, dc2=dc)
            time.sleep(1.5 if not dc else 1.0)
            a = d.scope_all()
            vals = []
            for ch in range(2):
                raw = [round(v / (base / L.COUNTS_PER_DIV / 1000.0)) for v in a["channels"][ch]["volts"]]
                mean = sum(raw) / len(raw)
                if idx <= 2:
                    worst20 = max(worst20, abs(mean))
                else:
                    worst = max(worst, abs(mean))
                vals += ["%.1f" % mean, "%.0f" % (mean * base / L.COUNTS_PER_DIV)]
            rows.append("%g;%s;%s" % (base / 1000.0, "DC" if dc else "AC", ";".join(vals)))
    with open(os.path.join(OUT, "нуль-каналів.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    for r in rows:
        say("    " + r)
    check("карта нуля (А6) знята: 2 канали x DC/AC x 9 В/под", len(rows) == 19, "таблиця нуль-каналів.csv")
    check("нуль 200 мВ...10 В у межах ±1,5 відліку (після calibrate_zero.py)", worst <= 1.5,
          "найбільший зсув %.1f відліку" % worst)
    # Довідково: на ВІДКРИТОМУ вході 20 мВ/под нуль повзе (вхід «висить», З11) - не перевірка приладу.
    say("    довідково: нуль 20...100 мВ/под на відкритому вході - до %.1f відліку (З11)" % worst20)


def t_buffer_scpi():
    go_scope()
    scope_cfg()
    time.sleep(1.0)
    a = d.scope_all()
    check("SCOPE:ALL?: 2048 точок, вікно в межах буфера", a["valid"] and a["count"] == 2048
          and 0 <= a["view_start"] and a["view_start"] + a["view_count"] <= 2048,
          "вікно %d+%d, тригер %d" % (a["view_start"], a["view_count"], a["trig"]))
    check("SCPI *OPC?", d.command("*OPC?") == "1")
    for m in ("VPP", "VAVG", "VRMS", "FREQ"):
        v = d.command(":MEAS:%s? CHAN1" % m)
        check("SCPI :MEAS:%s?" % m, v != "" and ("E" in v), v)
    pre = d.command(":WAV:PRE?").split(",")
    check("SCPI :WAV:PRE? - 10 полів, 2048 точок", len(pre) == 10 and pre[2] == "2048", ",".join(pre))
    d._send(":SOUR:FREQ 5E6")
    check("SCPI: помилка поза межами потрапляє в чергу", d.command(":SYST:ERR?").startswith("-222"))
    check("SCPI: черга помилок очищується", d.command(":SYST:ERR?").startswith("0,"))


def t_recipes():
    """Кожен рецепт бібліотеки (з параметрами за замовчуванням) застосовується і читається назад."""
    go_scope()
    bad = []
    lib = P.load_library()
    for r in lib:
        v = P.build(r)[0]
        d.set_scope_cfg(v)
        time.sleep(0.3)
        back = d.scope_cfg()["v"]
        if back != v:
            bad.append("%s: %s" % (r["name"], [(i, a, b) for i, (a, b) in enumerate(zip(v, back)) if a != b]))
    check("рецепти: усі %d застосовуються без змін" % len(lib), not bad, "; ".join(bad))


def t_log_flood():
    go_scope()
    log_records()
    time.sleep(5)
    n = sum(1 for _, kind, _ in log_records() if kind == 6)
    check("журнал в осцилографі не засмічується «довгим проходом» (Ж1)", n <= 6, "%d записів за 5 с" % n)


section("Ідентифікація", t_ident)
section("Годинник і цикл (Г1)", t_clock)
section("Довгі натискання (Г3, з ПК)", t_long_keys)
section("Меню налаштувань (Д3)", t_settings_nav)
section("Мультиметр: режими з ПК", t_dmm)
section("Генератор: UP/DOWN з ПК", t_gen_keys)
section("Генератор: усі форми, поточна мова (А4/А5)", lambda: t_gen_waves("uk" if d.settings()["мова"] == 1 else "en"))
section("Мова і форми генератора іншою мовою (А5)", t_language)
section("Усереднення, значок СЕР (А2/В3/З8/З9)", t_average)
section("Карта нуля каналів (А6)", t_zero_map)
section("Повний буфер і SCPI", t_buffer_scpi)
section("Рецепти вимірювань", t_recipes)
section("Журнал: довгі проходи (Ж1)", t_log_flood)

# --- відновлення ---------------------------------------------------------------------
say()
say("== Відновлення стану")
try:
    set_setting("усереднення", start_settings["усереднення"], 5)
    if d.settings()["мова"] != start_settings["мова"]:
        set_setting("мова", start_settings["мова"], 3)
    if cfg_before:
        go_scope()
        d.set_scope_cfg(cfg_before)
    g = gen_before
    d.set_gen(g["running"], g["wave"], g["freq_hz"], g["duty"], g["amp_v"])
    go_dmm()
    d.set_dmm_mode(dmm_before if dmm_before <= 6 else 0)   # прозвонку (7) не відновлюємо - на u15 її немає
    if start["overlay"] == 2:
        go_settings()
    else:
        [go_dmm, go_scope, go_gen][min(start["mode"], 2)]()
    now = d.settings()
    check("налаштування повернуто як було", now == start_settings,
          "було %s, стало %s" % (start_settings, now))
except Exception as e:                                       # noqa: BLE001
    check("відновлення стану", False, "%s: %s" % (type(e).__name__, e))
d.close()

bad = [n for n, ok in results if not ok]
say()
say("Підсумок: %d з %d перевірок пройдено.%s" % (len(results) - len(bad), len(results),
                                                  ("\nНевдалі: " + "; ".join(bad)) if bad else ""))
say("Знімків: %d. Звіт, таблиця нуля і знімки: %s" % (len(shots), OUT))
