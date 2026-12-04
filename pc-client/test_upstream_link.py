"""Client against the upstream-based firmware (no hardware, runs on Windows too).

The fake port answers like src/remote.c and, like the real firmware, mixes in
$-telemetry lines that the client has to skip."""
import struct
import types

import openscope_link as L


class FakeUpstream:
    """Stands in for serial.Serial: queues replies to the commands written to it."""

    def __init__(self, port, baud, timeout=None, write_timeout=None):
        self.timeout = timeout
        self.dtr = False
        self.out = bytearray()
        self.stream = True
        self.sent = []
        self.stage1 = False                  # a build without SETTINGS?/DIAG?/LOG?/CAL

    # --- serial.Serial subset used by openscope_link ---
    def reset_input_buffer(self):
        self.out.clear()

    def close(self):
        pass

    def write(self, data):
        for line in data.decode().split("\n")[:-1]:
            self.sent.append(line)
            self.out += self.reply(line.strip().upper())
        return len(data)

    def readline(self):
        i = self.out.find(b"\n")
        if i < 0:
            data, self.out[:] = bytes(self.out), b""
            return data
        data = bytes(self.out[:i + 1])
        del self.out[:i + 1]
        return data

    def read(self, size):
        data = bytes(self.out[:size])
        del self.out[:size]
        return data

    # --- device ---
    def reply(self, cmd):
        noise = b"$DMM,DCV,1.234,V,OK\r\n$MODE,SCOPE\r\n" if self.stream else b""
        if cmd == "*IDN?":
            return noise + b"F2C23T,OpenScope-USB-3,HW4.0\n"
        if cmd == "STREAM 0":
            self.stream = False
            return b"OK\n"
        if cmd == "VER?":
            return noise + b"$VER,v2026.12.4,HW4.0\r\n"
        if cmd == "DMM?":
            return noise + b"DMM,1,4.985,V,1\n"
        if cmd == "SCOPE?":
            c1 = bytes(range(28, 228)) + bytes(100)
            c2 = bytes([128]) * 300
            return (b"$WAVE,1,8080\r\n" + b"BIN,SCOPE,600,1,0,300,400,9,1,1000,1,0,500,1,28,227,128,128\n"
                    + c1 + c2 + b"\n")
        if cmd == "GEN:WAVES?":
            return b"WAVES,0=SINE,1=RECT,2=SAW\n"
        if self.stage1 and cmd in ("DIAG?", "LOG?", "SETTINGS?", "CAL?"):
            return b"ERR,UNSUPPORTED\n"
        if cmd == "SETTINGS?":
            return noise + b"SETTINGS,1,4,0,2,1,0,0\n"
        if cmd == "DIAG?":
            return noise + b"DIAG,1,0,1,0,0,0,0,0,0,240000,1000,113,20,470\n"
        if cmd == "LOG?":
            recs = struct.pack("<IIII", 100, 1 << 24, 250, (7 << 24) | 0x0001)
            return noise + b"BIN,LOG,16,2,300,0,128\n" + recs + b"\n"
        if cmd == "CAL?":
            return noise + ("CAL," + ",".join(str(v) for v in range(2000, 2018)) + ","
                            + ",".join(str(v) for v in range(100, 118)) + "\n").encode()
        if cmd == "CAL:ZERO?":
            return ("CALZERO,2,8,0," + ",".join(["-123"] + ["0"] * 17) + ","
                    + ",".join(["4"] * 18) + "\n").encode()
        if cmd == "CAL:ZERO" or cmd.startswith("CAL:SET "):
            return b"OK\n"
        if cmd == ":MEAS:VPP? CHAN1":
            return b"3300E-3\n"
        if cmd.startswith(("MODE:", "KEY:", "GEN:")):
            return b""                       # $-protocol commands: no line reply
        return b""


def main():
    L.serial.Serial = FakeUpstream
    d = L.Device("FAKE")

    assert d.idn() == "F2C23T,OpenScope-USB-3,HW4.0"
    assert "STREAM 0" in d.ser.sent and not d.ser.stream, "client must mute the telemetry"

    d.ser.stream = True                      # telemetry back on, e.g. after a replug
    assert d.version() == "v2026.12.4"
    m = d.dmm()
    assert m["mode"] == 1 and m["value"] == "4.985" and m["real"]

    s = d.scope()
    assert s["valid"] and s["count"] == 300 and s["frame"] == 9
    assert s["channels"][0]["dev_min"] == 28 and len(s["channels"][0]["volts"]) == 300
    assert abs(s["channels"][0]["volts"][0] - (28 - 128) * 1000 / L.COUNTS_PER_DIV / 1000) < 1e-9

    assert d.gen_waves() == [(0, "SINE"), (1, "RECT"), (2, "SAW")]

    st = d.settings()
    assert st["звук"] == 1 and st["екран"] == 4 and st["usb"] == 1 and st["мова"] == 0
    t = d.timing()
    assert t["cpu_mhz"] == 240.0 and t["loop_avg_ms"] == 11.3 and t["loops"] == 470
    assert "скидань шини=1" in d.diag()
    now, dropped, recs = d.log()
    assert now == 300 and dropped == 0 and recs == [(100, 1, 0), (250, 7, 1)]
    cal = d.cal_get()
    assert cal["bias"][1][8] == 2017 and cal["rate"][0][0] == 100
    d.cal_set(cal)
    assert d.ser.sent[-1].startswith("CAL:SET 2000,2001,")
    d.cal_zero_start()
    z = d.cal_zero_status()
    assert z["state"] == 2 and z["range"] == 8 and z["before"][0][0] == -12.3 and z["after"][1][8] == 0.4
    assert d.command(":MEAS:VPP? CHAN1") == "3300E-3"

    # A stage-1 build answers UNSUPPORTED; the client degrades instead of failing.
    d.ser.stage1 = True
    assert d.timing() is None
    try:
        d.log()
        raise SystemExit("LOG? should fail")
    except L.LinkError as e:
        assert L.is_unsupported(e)
    d.ser.stage1 = False
    assert L.is_unsupported(L.LinkError("UNKNOWN_COMMAND"))   # fork firmware
    assert not L.is_unsupported(L.LinkError("NOT_IN_SCOPE"))

    # Port detection: DISK+COM (5720) and COM-only (5722; also the fork's COM mode).
    ports = [types.SimpleNamespace(device="COM7", vid=0x2E3C, pid=0x5720, description="", product="")]
    import serial.tools.list_ports as lp
    lp.comports = lambda: ports
    assert L.auto_port() == "COM7"
    ports[0].pid = 0x5722
    assert L.auto_port() == "COM7"
    ports[0].pid = 0x1234
    try:
        L.auto_port()
        raise SystemExit("unknown PID must not match")
    except L.LinkError:
        pass

    print("upstream link test OK")


if __name__ == "__main__":
    main()
