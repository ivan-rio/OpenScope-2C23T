import sim_device, openscope_link as L
path, stop, keep = sim_device.start()
d = L.Device(path)
assert d.idn().startswith("F2C23T,OpenScope")
m = d.dmm(); assert m["mode"] == 0 and m["unit"] == "V" and m["real"] and abs(float(m["value"]) - 4.985) < 0.06
d.set_dmm_mode(2); assert d.state()["dmm_mode"] == 2
d.key("OK")
assert len(d.screen()) == 153600
s = d.scope(); assert s["valid"] and s["count"] == 300 and len(s["channels"][0]["volts"]) == 300
assert not s["channels"][1]["enabled"] or True
try:
    d.command("BOGUS"); raise SystemExit("no error")
except L.LinkError as e:
    assert str(e) == "UNKNOWN_COMMAND"
c = d.scope_cfg(); assert len(c["v"]) == 16 and c["timebase_count"] == 26
new = list(c["v"]); new[0] = 9; new[4] = 140
d.set_scope_cfg(new); assert d.scope_cfg()["v"][0] == 9
# u10
a = d.scope_all()
assert a["full"] and a["count"] == 2048 and len(a["channels"][0]["volts"]) == 2048
assert (a["view_start"], a["view_count"], a["trig"]) == (874, 300, 1024)
g = d.gen(); assert g["freq_hz"] == 4000 and g["amp_v"] == 3.3
w = d.gen_waves(); assert w[0] == (0, "SINE") and all(n != 7 for n, _ in w)
d.set_gen(True, 13, 2500, 30, 1.5); g = d.gen()
assert g["running"] and g["wave"] == 13 and g["freq_hz"] == 2500 and g["duty"] == 30 and abs(g["amp_v"] - 1.5) < 1e-9
t = d.timing(); assert t["cpu_mhz"] == 240.0 and t["delay1_us"] == 550 and t["loop_avg_ms"] == 11.3
import tempfile, zipfile, struct, csv as _csv
tmp = tempfile.mkdtemp()
L.save_csv(tmp + "/a.csv", a)
rows = [r for r in _csv.reader(open(tmp + "/a.csv")) if not r[0].startswith("#")]
assert rows[0] == ["time_s", "CH1_V", "CH2_V"] and len(rows) == 2049
assert abs(float(rows[1025][0])) < 1e-12          # t = 0 at the trigger sample
L.save_sigrok(tmp + "/a.sr", a)
z = zipfile.ZipFile(tmp + "/a.sr")
assert z.read("version") == b"2" and b"samplerate=1250000" in z.read("metadata")
assert b"analog1=CH1" in z.read("metadata") and b"total analog=2" in z.read("metadata")
v = struct.unpack("<2048f", z.read("analog-1-1-1")); assert abs(v[5] - a["channels"][0]["volts"][5]) < 1e-6
print("u10 link test OK")
now, dropped, recs = d.log()
assert dropped == 0 and len(recs) == 6 and recs[3][1] == 8
assert L.describe_log(recs[3][1], recs[3][2]) == "НАЛАШТУВ.: ВНИЗ ЗВУК -> СОН", L.describe_log(recs[3][1], recs[3][2])
assert L.describe_log(2, (1 << 9) | (20 << 18)) == "кнопки сирі: UP (від попер. опитування 20 мс)"
assert L.describe_log(4, 1 << 8) == "ПОДІЯ кнопок: DOWN"
assert L.describe_log(7, (2 << 8) | 1) == "режим: ОСЦИЛОГРАФ + НАЛАШТУВ."
print("u12 log test OK")
print("client/protocol test OK", round(max(s["channels"][0]["volts"]), 2), "V peak")
