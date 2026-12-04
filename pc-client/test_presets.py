"""Тест рецептів вимірювань (presets.py) без приладу і без Qt."""
import os
import tempfile

import openscope_link as L
import presets as P

lib = P.load_library()
assert len(lib) >= 20, len(lib)
names = set()
for r in lib:
    assert r["name"] not in names, "дубль назви: " + r["name"]
    names.add(r["name"])
    for key in ("category", "description", "connect"):
        assert r.get(key), "%s: немає %s" % (r["name"], key)
    v, summary, tips, checks = P.build(r)
    assert len(v) == L.CFG_FIELDS and 0 <= v[0] < len(L.TIMEBASES) and 12 <= v[4] <= 243, r["name"]
    assert v[6 + (v[2] - 1) * 5] == 1, r["name"] + ": джерело тригера вимкнене"
    for ch in range(2):
        assert 0 <= v[8 + ch * 5] < len(L.VDIV_BASE_MV)
        lo, hi = P.POS_LIMITS[ch]
        assert lo <= v[10 + ch * 5] <= hi

# бак 5 В, 500 кГц, 50 мВ: 4 періоди = 8 мкс на 12 поділок -> 1 мкс/под; 50/3 мВ -> 20 мВ/под AC; рівень 2 В/под DC
buck = next(r for r in lib if r["name"] == "Бак 5 В")
v, summary, tips, checks = P.build(buck)
assert L.TIMEBASES[v[0]] == "1US" and v[8] == L.VDIV_BASE_MV.index(20) and v[9] == 0, summary
assert v[13] == L.VDIV_BASE_MV.index(2000) and v[14] == 1 and v[15] == round(5000 / 2000 * P.PX_PER_DIV), summary
assert checks[0]["max"] == 0.05 and checks[1]["near"] == 5.0
# параметри змінюють розрахунок: 48 В (понад 30 В) -> щуп x10
v, summary, tips, checks = P.build(buck, {"vout": 48, "fsw_khz": 100, "ripple_mv": 480})
assert v[7] == 1 and v[12] == 1 and "x10" in summary and any("x10" in t for t in tips), summary
assert L.TIMEBASES[v[0]] == "5US", summary                   # 40 мкс / 12 -> 5 мкс
# UART 115200: 11 біт = 95 мкс / 12 -> 10 мкс/под, NORMAL, спад, рівень 1,65 В
uart = next(r for r in lib if r["name"].startswith("UART"))
v, summary, tips, checks = P.build(uart)
assert L.TIMEBASES[v[0]] == "10US" and v[1] == 1 and v[3] == 1, summary
assert abs((v[4] - 128) * 1000 / L.COUNTS_PER_DIV - 1650) < 40, v[4]
# пуск двигуна: рівень тригера 10,5 В на 5 В/под
crank = next(r for r in lib if r["name"].startswith("Пуск двигуна"))
v, summary, tips, checks = P.build(crank)
assert abs((v[4] - 128) * 5000 / L.COUNTS_PER_DIV - 10500) < 200, v[4]

# перевірка результату
meas = [{"vpp": 0.038, "mean": 0.0, "freq": 500e3}, {"vpp": 0.01, "mean": 5.02, "freq": 0}]
res = P.evaluate(P.build(buck)[3], meas)
assert [ok for ok, _ in res] == [True, True], res
meas[0]["vpp"] = 0.07
assert P.evaluate(P.build(buck)[3], meas)[0][0] is False
assert P.evaluate(P.build(buck)[3], [None, None])[0][0] is None

# свої рецепти: збереження, читання, старий формат {"name","cfg"}
tmp = tempfile.mkdtemp()
P.PRESET_DIR = tmp
path = P.save_user("Мій тест", P.build(buck)[0], "опис")
old = os.path.join(tmp, "старий.json")
with open(old, "w", encoding="utf-8") as f:
    f.write('{"name": "Старий", "cfg": [13,0,1,0,128,0,1,0,5,1,0,1,0,5,1,0]}')
user = P.load_user()
assert {u["name"] for u in user} == {"Мій тест", "Старий"}, user
mine = next(u for u in user if u["name"] == "Мій тест")
assert P.build(mine)[0][:10] == P.build(buck)[0][:10], (P.build(mine)[0], P.build(buck)[0])
print("presets test OK: %d рецептів" % len(lib))
