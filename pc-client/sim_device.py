"""Simulated OpenScope device on a pseudo-terminal, for testing the client."""
import os, pty, threading, struct, math
MUTE = threading.Event()   # while set the simulated device stays silent

def start():
    master, slave = pty.openpty()
    stop = threading.Event()
    state = {"dmm_mode": 0, "cfg": [4, 0, 1, 0, 128, 0, 1, 0, 3, 1, 0, 1, 0, 3, 1, 0],
             "gen": [0, 0, 4000, 50, 33], "n": 0}
    waves = ["SINE", "RECT", "SAW", "HALF", "FULL", "P STEP", "R STEP", "EXP UP", "EXP DN", "DC",
             "MULTI AUD", "SINK PLS", "LORENTZ", "TRIANGLE", "NOISE", "ARBITRARY"]

    def run():
        buf = b""
        while not stop.is_set():
            try:
                chunk = os.read(master, 256)
            except OSError:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.decode().strip().upper()
                if MUTE.is_set():
                    continue
                if cmd == "*IDN?":
                    out = b"F2C23T,OpenScope-USB-2,HW4.0\n"
                elif cmd == "STATE?":
                    out = b"STATE,1,0,%d,0\n" % state["dmm_mode"]
                elif cmd == "DMM?":
                    state["n"] += 1
                    out = b"DMM,%d,%.3f,V,1\n" % (state["dmm_mode"], 4.985 + 0.05 * math.sin(state["n"] / 5))
                elif cmd.startswith("DMM:MODE "):
                    state["dmm_mode"] = int(cmd[9:]); out = b"OK\n"
                elif cmd.startswith("KEY "):
                    out = b"OK\n"
                elif cmd == "SCREEN?":
                    px = b"".join(struct.pack("<H", (i * 13) & 0xFFFF) for i in range(320 * 240))
                    out = b"BIN,SCREEN,153600,320,240,RGB565LE\n" + px + b"\n"
                elif cmd == "DIAG?":
                    out = b"DIAG,3,1,2,0,0,0,0,0,0,240000,550,113,205,470\n"
                elif cmd == "SCOPECFG?":
                    out = ("SCOPECFG," + ",".join(map(str, state["cfg"])) + ",1,26,9\n").encode()
                elif cmd.startswith("SCOPECFG "):
                    state["cfg"] = [int(x) for x in cmd[9:].split(",")]
                    out = b"OK\n"
                elif cmd == "SCOPE?":
                    c1 = bytes(int(128 + 100 * math.sin(i / 20)) for i in range(300))
                    c2 = bytes(128 for _ in range(300))
                    out = b"BIN,SCOPE,600,1,0,300,800,7,1,1000,1,0,500,1\n" + c1 + c2 + b"\n"
                elif cmd == "SCOPE:ALL?":
                    c1 = bytes(int(128 + 100 * math.sin(i / 20)) for i in range(2048))
                    c2 = bytes(int(128 + 40 * (1 if (i // 37) % 2 else -1)) for i in range(2048))
                    out = (b"BIN,SCOPEALL,4096,1,0,2048,800,7,1,1000,1,1,500,1,28,228,88,168,874,300,1024\n"
                           + c1 + c2 + b"\n")
                elif cmd == "LOG?":
                    state["n"] += 1
                    t = 1000 * state["n"]
                    recs = [(t, 2, (1 << 9) | (20 << 18)), (t + 30, 3, 1 << 9), (t + 30, 4, 1 << 9),
                            (t + 31, 8, (4 << 16) | (0 << 8) | 3), (t + 150, 6, 214), (t + 200, 3, 0)]
                    body = b"".join(struct.pack("<II", ms, (k << 24) | d) for ms, k, d in recs)
                    out = (b"BIN,LOG,%d,%d,%d,0,128\n" % (len(body), len(recs), t + 250)) + body + b"\n"
                elif cmd == "GEN?":
                    out = ("GEN," + ",".join(map(str, state["gen"])) + ",16\n").encode()
                elif cmd == "GEN:WAVES?":
                    out = ("WAVES," + ",".join("%d=%s" % (i, n) for i, n in enumerate(waves) if i != 7) + "\n").encode()
                elif cmd.startswith("GEN "):
                    state["gen"] = [int(x) for x in cmd[4:].split(",")]
                    out = b"OK\n"
                else:
                    out = b"ERR,UNKNOWN_COMMAND\n"
                os.write(master, out)

    threading.Thread(target=run, daemon=True).start()
    return os.ttyname(slave), stop, slave
