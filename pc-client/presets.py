"""Рецепти вимірювань для осцилографа OpenScope 2C23T (без Qt - лише розрахунки).

Рецепт - це не просто 16 чисел налаштувань, а «як міряти»: категорія, назва, пояснення, що куди
підключити, налаштування приладу (або розрахунок за параметрами) і межі «у нормі / ні».
Бібліотека - presets/бібліотека.json (редагується), свої рецепти - presets/*.json.

Налаштування в рецепті задаються «людськими» одиницями:
  "scope": {"timebase": "1MS", "trigger": "AUTO", "source": 1, "edge": "rise", "level_mv": 0,
            "ch1": {"on": true, "probe": 1, "vdiv_mv": 200, "coupling": "AC", "level_div": 0},
            "ch2": {...}}
level_div - на скільки поділок над нулем очікується сигнал; канал зсувається так, щоб траса
опинилась посередині своєї половини екрана (для постійних рівнів на зразок 12 В).
Розумні рецепти мають "calc" і "params" - налаштування рахуються функцією з CALCS.
"""
import json
import math
import os

import openscope_link as L

PRESET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets")
LIBRARY = os.path.join(PRESET_DIR, "бібліотека.json")

DIVS_X = 12            # поділок по горизонталі
DIVS_Y = 8             # по вертикалі
SAMPLES_PER_DIV = 25   # відліків на поділку (прошивка)
FASTEST_SAMPLE_NS = 20 # 50 МВ/с
PX_PER_DIV = 190 / 8.0 # пікселів екрана приладу на поділку (сітка без інтерфейсу)
POS_LIMITS = [(-67, 122), (-123, 66)]   # межі положення CH1/CH2 у пікселях (див. scope_clamp_channel_pos)
SAFE_X1_VOLTS = 30.0   # вище - радимо щуп x10 (перевірте паспорт приладу й щупа)


# --------------------------------------------------------------------- одиниці
def timebase_seconds(name):
    """'500US' -> 0.0005 (секунд на поділку)."""
    units = {"NS": 1e-9, "US": 1e-6, "MS": 1e-3, "S": 1.0}
    for suffix in ("NS", "US", "MS", "S"):
        if name.endswith(suffix):
            return float(name[:-len(suffix)]) * units[suffix]
    raise ValueError(name)


TB_SECONDS = [timebase_seconds(n) for n in L.TIMEBASES]


def fmt_time_div(seconds):
    for lim, k, unit in ((1.0, 1.0, "с"), (1e-3, 1e3, "мс"), (1e-6, 1e6, "мкс"), (0.0, 1e9, "нс")):
        if seconds >= lim:
            return "%g %s/под" % (round(seconds * k, 3), unit)
    return "?"


def fmt_volt_div(mv):
    return ("%g В/под" % (mv / 1000.0)) if mv >= 1000 else ("%g мВ/под" % mv)


def pick_timebase(seconds_per_div):
    """Найменша розгортка, не менша за потрібну (щоб увесь потрібний відрізок вмістився)."""
    for i, s in enumerate(TB_SECONDS):
        if s >= seconds_per_div * 0.999:
            return i
    return len(TB_SECONDS) - 1


def pick_vdiv(mv_per_div, probe):
    """Найменша чутливість (В/под), не менша за потрібну, з урахуванням щупа x10."""
    k = 10 if probe == 10 else 1
    for i, base in enumerate(L.VDIV_BASE_MV):
        if base * k >= mv_per_div * 0.999:
            return i
    return len(L.VDIV_BASE_MV) - 1


def vdiv_index_for(mv, probe):
    """Точне значення В/под із рецепта (мВ на поділку з урахуванням щупа) -> індекс."""
    k = 10 if probe == 10 else 1
    best = min(range(len(L.VDIV_BASE_MV)), key=lambda i: abs(L.VDIV_BASE_MV[i] * k - mv))
    return best


# -------------------------------------------------------------- рецепт -> прилад
def to_cfg(scope):
    """Налаштування рецепта -> (16 чисел SCOPECFG, текст підсумку, попередження)."""
    warnings = []
    tb_name = scope.get("timebase", "1MS")
    tb = L.TIMEBASES.index(tb_name) if isinstance(tb_name, str) else int(tb_name)
    trig = L.TRIGGER_MODES.index(scope.get("trigger", "AUTO"))
    src = int(scope.get("source", 1))
    edge = 1 if scope.get("edge", "rise") == "fall" else 0
    v = [tb, trig, src, edge, 128, int(scope.get("hpos", 0))]
    chans = []
    for n in (1, 2):
        c = scope.get("ch%d" % n, {"on": False})
        probe = int(c.get("probe", 1))
        idx = vdiv_index_for(c.get("vdiv_mv", 1000), probe)
        vdiv_mv = L.VDIV_BASE_MV[idx] * (10 if probe == 10 else 1)
        dc = 0 if c.get("coupling", "DC") == "AC" else 1
        pos = int(round(c.get("level_div", 0) * PX_PER_DIV)) + int(c.get("pos", 0))
        lo, hi = POS_LIMITS[n - 1]
        if pos < lo or pos > hi:
            warnings.append("CH%d: сигнал не вміщається по вертикалі - зсув обрізано" % n)
            pos = max(lo, min(hi, pos))
        on = bool(c.get("on", False))
        v += [1 if on else 0, 1 if probe == 10 else 0, idx, dc, pos]
        chans.append({"on": on, "probe": probe, "vdiv_mv": vdiv_mv, "dc": dc})
    # рівень тригера в сирих відліках відносно нуля каналу-джерела
    s = chans[src - 1]
    level_raw = 128 + scope.get("level_mv", 0) / (s["vdiv_mv"] / L.COUNTS_PER_DIV)
    if not 12 <= level_raw <= 243:
        warnings.append("рівень тригера поза межами екрана - обрізано")
    v[4] = int(round(max(12, min(243, level_raw))))
    if not s["on"]:
        v[6 + (src - 1) * 5] = 1                         # джерело тригера має бути увімкнене
    parts = ["розгортка " + fmt_time_div(TB_SECONDS[tb]), "тригер %s по CH%d (%s, %+g мВ)" % (
        L.TRIGGER_MODES[trig], src, "спад" if edge else "фронт", round(scope.get("level_mv", 0)))]
    for n, c in enumerate(chans, 1):
        if c["on"]:
            parts.append("CH%d %s %s%s" % (n, fmt_volt_div(c["vdiv_mv"]), "DC" if c["dc"] else "AC",
                                           ", щуп x10" if c["probe"] == 10 else ""))
        else:
            parts.append("CH%d вимк." % n)
    sample_ns = TB_SECONDS[tb] / SAMPLES_PER_DIV * 1e9
    if sample_ns < FASTEST_SAMPLE_NS:
        warnings.append("розгортка швидша за 50 МВ/с - на екрані менше точок")
    return v, "; ".join(parts), warnings


def from_cfg(v):
    """16 чисел SCOPECFG -> налаштування у форматі рецепта (для «Зберегти як мій»)."""
    scope = {"timebase": L.TIMEBASES[v[0]], "trigger": L.TRIGGER_MODES[v[1]], "source": v[2],
             "edge": "fall" if v[3] else "rise", "hpos": v[5]}
    for n in (1, 2):
        b = 6 + (n - 1) * 5
        probe = 10 if v[b + 1] else 1
        scope["ch%d" % n] = {"on": bool(v[b]), "probe": probe,
                             "vdiv_mv": L.VDIV_BASE_MV[v[b + 2]] * (10 if probe == 10 else 1),
                             "coupling": "DC" if v[b + 3] else "AC", "pos": v[b + 4]}
    s = scope["ch%d" % v[2]]
    scope["level_mv"] = round((v[4] - 128) * s["vdiv_mv"] / L.COUNTS_PER_DIV)
    return scope


# --------------------------------------------------------------- розумні рецепти
def _probe_for(volts):
    return 10 if volts > SAFE_X1_VOLTS else 1


def calc_ripple(p):
    """Пульсації на виході DC-DC або шини: CH1 AC (пульсації), CH2 DC (рівень)."""
    vout = p["vout"]
    ripple_mv = p.get("ripple_mv") or max(10.0, vout * 1000 * p.get("ripple_pct", 1.0) / 100.0)
    fsw = p.get("fsw_khz", 0) * 1e3
    probe = _probe_for(vout)
    # пульсації (разом із голками) - на 2-4 поділки: В/под >= пульсації / 3
    v1 = L.VDIV_BASE_MV[pick_vdiv(ripple_mv / 3.0, probe)] * (10 if probe == 10 else 1)
    v2 = L.VDIV_BASE_MV[pick_vdiv(vout * 1000 / 3.0, probe)] * (10 if probe == 10 else 1)
    if fsw > 0:
        span = 4.0 / fsw                                 # 4 періоди перемикання на екран
    else:
        span = 0.04                                      # частота невідома - 2 періоди 50 Гц
    tb = L.TIMEBASES[pick_timebase(span / DIVS_X)]
    scope = {"timebase": tb, "trigger": "AUTO", "source": 1, "edge": "rise", "level_mv": 0,
             "ch1": {"on": True, "probe": probe, "vdiv_mv": v1, "coupling": "AC"},
             "ch2": {"on": True, "probe": probe, "vdiv_mv": v2, "coupling": "DC",
                     "level_div": vout * 1000 / v2}}
    checks = [{"ch": 1, "what": "vpp", "max": ripple_mv / 1000.0,
               "text": "пульсації (від піку до піку)"},
              {"ch": 2, "what": "mean", "near": vout, "tol_pct": p.get("tol_pct", 5),
               "text": "рівень напруги"}]
    notes = []
    if probe == 10:
        notes.append("Напруга понад %g В - щупи в положення x10 (і на щупі, і в налаштуваннях)." % SAFE_X1_VOLTS)
    if fsw > 0 and TB_SECONDS[L.TIMEBASES.index(tb)] / SAMPLES_PER_DIV > 0.2 / fsw:
        notes.append("Частота перемикання близька до межі приладу (50 МВ/с) - форма пульсацій приблизна.")
    return scope, checks, notes


def calc_switch_node(p):
    """Вузол SW перетворювача: DC, повна амплітуда Vin, кілька періодів."""
    vin, fsw = p["vin"], p["fsw_khz"] * 1e3
    probe = _probe_for(vin)
    vd = L.VDIV_BASE_MV[pick_vdiv(vin * 1000 / 5.0, probe)] * (10 if probe == 10 else 1)
    tb = L.TIMEBASES[pick_timebase(3.0 / fsw / DIVS_X)]
    scope = {"timebase": tb, "trigger": "AUTO", "source": 1, "edge": "rise", "level_mv": vin * 500,
             "ch1": {"on": True, "probe": probe, "vdiv_mv": vd, "coupling": "DC", "level_div": vin * 500 / vd},
             "ch2": {"on": False}}
    checks = [{"ch": 1, "what": "freq", "near": fsw, "tol_pct": 20, "text": "частота перемикання"}]
    return scope, checks, ["Короткий провід землі щупа (пружинка) - інакше дзвін на фронтах буде від щупа."]


def calc_logic(p):
    """Цифровий сигнал: DC, рівень логіки, розгортка під частоту / швидкість."""
    vcc = p["vcc"]
    probe = _probe_for(vcc)
    vd = L.VDIV_BASE_MV[pick_vdiv(vcc * 1000 / 4.0, probe)] * (10 if probe == 10 else 1)
    kind = p.get("kind", "pwm")
    two = kind in ("i2c", "spi")
    if kind == "uart":
        bit = 1.0 / p["baud"]
        span, trig, edge = 11 * bit, "NORMAL", "fall"   # стартовий біт - спад
        checks = [{"ch": 1, "what": "vpp", "near": vcc, "tol_pct": 20, "text": "розмах логіки"}]
    elif kind in ("i2c", "spi"):
        clk = p["clk_khz"] * 1e3
        span, trig, edge = 10.0 / clk, "NORMAL", "fall"
        checks = [{"ch": 2 if kind == "i2c" else 1, "what": "vpp", "near": vcc, "tol_pct": 20,
                   "text": "розмах тактового сигналу"}]
    else:
        f = p["freq_khz"] * 1e3
        span, trig, edge = 3.0 / f, "AUTO", "rise"
        checks = [{"ch": 1, "what": "freq", "near": f, "tol_pct": 5, "text": "частота"},
                  {"ch": 1, "what": "vpp", "near": vcc, "tol_pct": 20, "text": "розмах"}]
    tb = L.TIMEBASES[pick_timebase(span / DIVS_X)]
    lvl = vcc * 500
    ch = {"on": True, "probe": probe, "vdiv_mv": vd, "coupling": "DC", "level_div": vcc * 500 / vd}
    scope = {"timebase": tb, "trigger": trig, "source": 1, "edge": edge, "level_mv": lvl,
             "ch1": dict(ch), "ch2": dict(ch) if two else {"on": False}}
    notes = []
    if kind == "uart":
        notes.append("На екрані ~1 байт; увесь буфер (2048 точок) вміщує ~%d байтів - «Показати весь буфер» "
                     "або експорт у PulseView для декодування." % max(1, int(2048 / SAMPLES_PER_DIV * TB_SECONDS[
                         L.TIMEBASES.index(tb)] / (10 * bit))))
    if TB_SECONDS[L.TIMEBASES.index(tb)] / SAMPLES_PER_DIV > span / 40:
        notes.append("Швидкість близька до межі приладу - на біт припадає мало точок.")
    return scope, checks, notes


def calc_rc(p):
    """Заряд/розряд RC: 5 сталих часу на екран, одиночний запуск."""
    tau = p["tau_ms"] / 1e3
    v = p["volts"]
    probe = _probe_for(v)
    vd = L.VDIV_BASE_MV[pick_vdiv(v * 1000 / 5.0, probe)] * (10 if probe == 10 else 1)
    tb = L.TIMEBASES[pick_timebase(5 * tau / DIVS_X)]
    scope = {"timebase": tb, "trigger": "SINGLE", "source": 1, "edge": "rise", "level_mv": v * 100,
             "ch1": {"on": True, "probe": probe, "vdiv_mv": vd, "coupling": "DC", "level_div": v * 500 / vd},
             "ch2": {"on": False}}
    return scope, [], ["Натисніть «Старт / Стоп» перед подачею напруги - запис почнеться на фронті."]


CALCS = {"ripple": calc_ripple, "switch_node": calc_switch_node, "logic": calc_logic, "rc": calc_rc}


def build(recipe, params=None):
    """Рецепт (+ параметри) -> (16 чисел, підсумок, попередження й поради, перевірки)."""
    p = {q["key"]: q["default"] for q in recipe.get("params", [])}
    p.update(recipe.get("fixed", {}))
    p.update(params or {})
    notes = []
    if recipe.get("calc"):
        scope, checks, notes = CALCS[recipe["calc"]](p)
    else:
        scope, checks = recipe["scope"], recipe.get("checks", [])
    v, summary, warnings = to_cfg(scope)
    return v, summary, warnings + notes, checks


# ------------------------------------------------------------- перевірка результату
def evaluate(checks, meas):
    """meas: [вимірювання CH1, CH2] із ScopeView (vpp/mean/freq у В і Гц) -> [(ok|None, текст)]."""
    out = []
    for c in checks:
        m = meas[c["ch"] - 1] if c["ch"] - 1 < len(meas) else None
        if not m:
            out.append((None, "CH%d: %s - немає даних" % (c["ch"], c["text"])))
            continue
        key = {"vpp": "vpp", "mean": "mean", "freq": "freq"}[c["what"]]
        val = m.get(key, 0.0)
        shown = fmt_value(val, c["what"])
        if "max" in c:
            ok = val <= c["max"]
            out.append((ok, "CH%d %s: %s (межа %s) - %s" % (c["ch"], c["text"], shown, fmt_value(c["max"], c["what"]),
                                                         "у нормі" if ok else "БІЛЬШЕ за межу")))
        elif "near" in c:
            tol = abs(c["near"]) * c.get("tol_pct", 5) / 100.0
            ok = abs(val - c["near"]) <= tol
            out.append((ok, "CH%d %s: %s (очікується %s ±%g %%) - %s" % (
                c["ch"], c["text"], shown, fmt_value(c["near"], c["what"]), c.get("tol_pct", 5),
                "так" if ok else "НЕ збігається")))
    return out


def fmt_value(v, what):
    if what == "freq":
        if v <= 0:
            return "---"
        for lim, k, unit in ((1e6, 1e-6, "МГц"), (1e3, 1e-3, "кГц"), (0, 1, "Гц")):
            if v >= lim:
                return "%.4g %s" % (v * k, unit)
    a = abs(v)
    return ("%.3g В" % v) if a >= 1 else ("%.3g мВ" % (v * 1000))


# ------------------------------------------------------------------- завантаження
def load_library():
    with open(LIBRARY, encoding="utf-8") as f:
        lib = json.load(f)
    return lib["recipes"]


def load_user():
    """Свої рецепти: presets/*.json, крім бібліотеки. Старі файли {"name","cfg":[16 чисел]} теж."""
    out = []
    try:
        names = sorted(os.listdir(PRESET_DIR))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json") or os.path.join(PRESET_DIR, fn) == LIBRARY:
            continue
        try:
            with open(os.path.join(PRESET_DIR, fn), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if "scope" not in d and len(d.get("cfg", [])) == L.CFG_FIELDS:
            d["scope"] = from_cfg(d["cfg"])
        if "scope" in d:
            d.setdefault("category", "Мої")
            d.setdefault("description", "Власний пресет.")
            d["_file"] = os.path.join(PRESET_DIR, fn)
            out.append(d)
    return out


def save_user(name, cfg16, description=""):
    safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in name.strip())
    path = os.path.join(PRESET_DIR, safe + ".json")
    os.makedirs(PRESET_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"name": name.strip(), "category": "Мої", "description": description or "Власний пресет.",
                   "scope": from_cfg(cfg16)}, f, ensure_ascii=False, indent=1)
    return path
