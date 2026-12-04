"""OpenScope-2C23T PC client: oscilloscope with settings and measurement recipes, multimeter with a
graph, generator control, screen mirror and remote keys, event log. Firmware u10+ adds the whole
capture buffer, CSV / PulseView export and generator control.

Вигляд (кольори, шрифти, спільні віджети) - у theme.py, за макетами Stitch (Дизайн_Stitch/3_від_Stitch).

Run:  python openscope_gui.py            (needs: pip install PyQt6 pyserial)
"""
import html
import math
import os
import queue
import sys
import time

from PyQt6.QtCore import QEvent, QObject, QRectF, QSettings, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                             QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
                             QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider,
                             QSpinBox, QStackedWidget, QTabBar, QTabWidget, QToolButton, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

import openscope_link as link
import presets as recipes
import theme as T

COMPACT_WIDTH = 1200          # вужче за це - компактне компонування (ноутбук 900×560)
COMPACT_HEIGHT = 700


def vdiv_mv(idx, probe_x10):
    idx = max(0, min(idx, len(link.VDIV_BASE_MV) - 1))
    return link.VDIV_BASE_MV[idx] * (10 if probe_x10 else 1)


def mv_text(mv):
    return ("%g В" % (mv / 1000.0)) if mv >= 1000 else ("%d мВ" % mv)


def vdiv_label(idx, probe_x10):
    return mv_text(vdiv_mv(idx, probe_x10))


def tb_text(code):
    """'2US' -> '2 мкс'."""
    for suf, ua in (("NS", "нс"), ("US", "мкс"), ("MS", "мс"), ("S", "с")):
        if code.endswith(suf):
            return "%s %s" % (code[:-len(suf)], ua)
    return code


def volts_text(v, digits=4):
    num, unit = T.si(v, "В", digits)
    return num + " " + unit


def measure(volts, period_ns):
    """Vpp / max / min / mean / rms / frequency of one captured trace."""
    n = len(volts)
    if n < 2:
        return None
    vmax, vmin = max(volts), min(volts)
    mean = sum(volts) / n
    rms = math.sqrt(sum(v * v for v in volts) / n)
    mid = (vmax + vmin) / 2
    hyst = (vmax - vmin) * 0.1
    crossings, state = [], None
    for i, v in enumerate(volts):
        if state is None:
            state = v > mid
        elif not state and v > mid + hyst:
            state = True
            crossings.append(i)
        elif state and v < mid - hyst:
            state = False
    freq = 0.0
    if len(crossings) >= 2 and vmax - vmin > 0.02:
        freq = 1e9 / ((crossings[-1] - crossings[0]) * period_ns / (len(crossings) - 1))
    return {"vpp": vmax - vmin, "max": vmax, "min": vmin, "mean": mean, "rms": rms, "freq": freq}


# =============================================================================
class Worker(QThread):
    """Owns the serial port: polls the instrument and runs queued commands."""
    status = pyqtSignal(str)
    info = pyqtSignal(dict)
    dmm = pyqtSignal(dict)
    screen = pyqtSignal(bytes)
    scope = pyqtSignal(dict)
    cfg = pyqtSignal(dict)
    gen = pyqtSignal(dict)
    waves = pyqtSignal(list)
    timing = pyqtSignal(object)
    devlog = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, port):
        super().__init__()
        self.port = port
        self.jobs = queue.Queue()
        self.want_screen = False
        self.want_scope = True
        self.running = True
        self.total_errors = 0
        self.last_frame_ms = 0
        self.full = None          # None - ще не знаємо, True - є SCOPE:ALL? (u10+), False - стара прошивка
        self.has_gen = None
        self.want_log = True
        self.has_log = None       # журнал подій приладу (u12+)

    def submit(self, fn):
        self.jobs.put(fn)

    @staticmethod
    def log(text):
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "openscope_link.log"),
                      "a", encoding="utf-8") as f:
                f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
        except OSError:
            pass

    def log_diag(self, dev, when):
        try:
            self.log("лічильники приладу (%s): %s" % (when, dev.diag()))
        except link.LinkError:
            pass                                             # older firmware has no DIAG?

    def read_scope(self, dev):
        if self.full is not False:
            try:
                d = dev.scope_all()
                self.full = True
                return d
            except link.LinkError as e:
                if "UNKNOWN_COMMAND" not in str(e):
                    raise
                self.full = False                            # прошивка до u10: лише видимі 300 точок
        return dev.scope()

    def run(self):
        try:
            dev = link.Device(self.port)
            idn = dev.idn()
            self.status.emit("Підключено: " + idn)
            try:
                fw = dev.version()                           # u14+
            except link.LinkError:
                fw = ""
            self.info.emit({"idn": idn, "fw": fw})
            self.log_diag(dev, "початок сеансу")
            try:
                self.waves.emit(dev.gen_waves())
                self.has_gen = True
            except link.LinkError:
                self.has_gen = False                         # прошивка до u10
        except Exception as e:                           # noqa: BLE001
            self.failed.emit(str(e))
            return
        tick, errors = 0, 0
        try:
            while self.running:
                try:
                    while not self.jobs.empty():
                        try:
                            self.jobs.get_nowait()(dev)
                        except link.LinkError as e:
                            self.status.emit("Помилка пристрою: %s" % e)
                    self.dmm.emit(dev.dmm())
                    if tick % 6 == 0:
                        try:
                            self.cfg.emit(dev.scope_cfg())
                        except link.LinkError as e:
                            self.status.emit("Налаштування недоступні: %s" % e)
                    if self.want_scope:
                        self.scope.emit(self.read_scope(dev))
                    if self.has_gen and tick % 5 == 2:
                        self.gen.emit(dev.gen())
                    if self.want_log and self.has_log is not False:
                        try:
                            self.devlog.emit(dev.log())
                            self.has_log = True
                        except link.LinkError as e:
                            if "UNKNOWN_COMMAND" not in str(e):
                                raise
                            self.has_log = False         # прошивка до u12
                    if self.want_screen and tick % 3 == 0:
                        t0 = time.monotonic()
                        self.screen.emit(dev.screen())
                        self.last_frame_ms = int((time.monotonic() - t0) * 1000)
                    if errors:
                        self.status.emit("Зв'язок відновлено")
                    errors = 0
                except (link.LinkError, link.serial.SerialException, OSError) as e:
                    errors += 1
                    self.total_errors += 1
                    self.log("ПОМИЛКА під час '%s': %s (поспіль: %d)" % (dev.last_cmd, e, errors))
                    self.status.emit("Збій зв'язку (%s), відновлюю… [%d]" % (e, errors))
                    if errors >= 5:
                        raise
                    if errors == 1:
                        dev.resync()
                    else:
                        # still silent: close and reopen the port (a fresh DTR cycle resets
                        # both the Windows driver state and the instrument's USB buffers)
                        self.log("перевідкриваю порт")
                        try:
                            dev.close()
                        except Exception:                    # noqa: BLE001
                            pass
                        self.msleep(800)
                        try:
                            dev = link.Device(self.port)
                            dev.idn()
                            self.log("порт перевідкрито, зв'язок відновлено")
                            self.log_diag(dev, "після відновлення")
                        except (link.LinkError, link.serial.SerialException, OSError) as e2:
                            self.log("не вдалося перевідкрити: %s" % e2)
                tick += 1
                self.msleep(100)
        except Exception as e:                           # noqa: BLE001
            self.failed.emit(str(e))
        finally:
            try:
                dev.close()
            except Exception:                            # noqa: BLE001
                pass


# =============================================================================
class ScopeView(QWidget):
    """Oscilloscope display: 12×8 divisions like the instrument, info line on top."""
    TOP = 24

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 200)
        self.data = None
        self.cfg = None
        self.meas = [None, None]
        self.show_all = False     # True - малювати весь буфер (2048), False - лише те, що на екрані приладу
        self.connected = False

    def set_data(self, d):
        self.data = d
        self.meas = [None, None]
        if d and d["valid"]:
            for i, ch in enumerate(d["channels"]):
                if ch["enabled"] and ch["volts"]:
                    m = measure(ch["volts"], d["period_ns"])
                    if m and "dev_min" in ch:
                        # same numbers as the instrument: min/max over its whole capture buffer
                        k = ch["vdiv_mv"] / link.COUNTS_PER_DIV / 1000.0
                        if ch["dev_max"] - ch["dev_min"] < 8:
                            m["freq"] = 0.0          # розмах кілька відліків - це шум, не сигнал
                        m["vpp"] = max(ch["dev_max"] - ch["dev_min"], 0) * k
                        m["max"] = (ch["dev_max"] - 128) * k
                        m["min"] = (ch["dev_min"] - 128) * k
                    self.meas[i] = m
        self.update()

    def set_cfg(self, cfg):
        self.cfg = cfg
        self.update()

    def sample_rate(self):
        d = self.data
        if d and d.get("valid") and d.get("period_ns"):
            return 1e9 / d["period_ns"]
        return 0.0

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawRect(0, 0, self.width() - 1, self.height() - 1)
        W, H = self.width(), self.height()
        top, bottom, left, right = self.TOP + 4, 6, 22, 6
        gx, gy, gw, gh = left, top, W - left - right, H - top - bottom
        cfg = self.cfg["v"] if self.cfg else None
        running = self.cfg["running"] if self.cfg else True

        # info line: settings of both channels, timebase, sample rate, RUN/HOLD; trigger on the right
        p.fillRect(1, 1, W - 2, self.TOP, QColor(T.WINDOW))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawLine(1, self.TOP, W - 2, self.TOP)
        p.setFont(T.mono(12, True))
        fm = p.fontMetrics()
        x = 8
        base = 17

        def put(text, color, sep=True):
            nonlocal x
            p.setPen(QColor(color))
            p.drawText(x, base, text)
            x += fm.horizontalAdvance(text)
            if sep:
                p.setPen(QColor(T.GRID_MID))
                p.drawText(x + 4, base, "|")
                x += fm.horizontalAdvance("|") + 8

        if cfg:
            for i in range(2):
                b = 6 + i * 5
                txt = "CH%d %s %s %s" % (i + 1, vdiv_label(cfg[b + 2], cfg[b + 1]), "DC" if cfg[b + 3] else "AC",
                                         "10X" if cfg[b + 1] else "1X") if cfg[b] else "CH%d ВИМК" % (i + 1)
                put(txt, T.CH[i] if cfg[b] else T.FAINT)
            put("%s/под" % tb_text(link.TIMEBASES[min(cfg[0], len(link.TIMEBASES) - 1)]), T.TEXT)
            sr = self.sample_rate()
            if sr and W > 700:
                num, unit = T.si(sr, "Виб/с", 3)
                put("%s %s" % (num, unit), T.TEXT)
            put("● RUN" if running else "■ HOLD", T.GOOD if running else T.BAD, sep=False)
            src = cfg[2] - 1
            lvl = (cfg[4] - 128) * vdiv_mv(cfg[8 + src * 5], cfg[7 + src * 5]) / link.COUNTS_PER_DIV / 1000.0
            trig = "Тригер: CH%d %s %s" % (src + 1, "↘" if cfg[3] else "↗", volts_text(lvl, 3))
            tw = fm.horizontalAdvance(trig)
            if W - tw - 10 > x + 10:
                p.setPen(QColor(T.CH[src]))
                p.drawText(W - tw - 10, base, trig)
        else:
            put("OpenScope 2C23T · осцилограф", T.MUTED, sep=False)

        # grid: 12 x 8 divisions, centre lines with ticks
        p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
        for i in range(1, 12):
            xx = gx + gw * i / 12
            p.drawLine(int(xx), gy, int(xx), gy + gh)
        for j in range(1, 8):
            y = gy + gh * j / 8
            p.drawLine(gx, int(y), gx + gw, int(y))
        p.setPen(QPen(QColor(T.GRID), 1))
        p.drawRect(gx, gy, gw, gh)
        p.setPen(QPen(QColor(T.GRID_MID), 1))
        p.drawLine(int(gx + gw / 2), gy, int(gx + gw / 2), gy + gh)
        p.drawLine(gx, int(gy + gh / 2), gx + gw, int(gy + gh / 2))
        for i in range(60):
            xx = gx + gw * i / 60
            p.drawLine(int(xx), int(gy + gh / 2 - 2), int(xx), int(gy + gh / 2 + 2))
        for j in range(40):
            y = gy + gh * j / 40
            p.drawLine(int(gx + gw / 2 - 2), int(y), int(gx + gw / 2 + 2), int(y))

        d = self.data
        zero_y = gy + gh / 2

        def ch_zero(i):
            # like the instrument: CH1 sits 28 px above and CH2 28 px below the
            # screen centre (190 px grid), plus the per-channel Y position
            pos = cfg[10 + i * 5] if cfg else 0
            return zero_y + ((-28 if i == 0 else 28) + pos) * gh / 190.0

        if not self.connected or not d or not d["valid"]:
            p.setPen(QColor(T.MUTED))
            p.setFont(T.sans(14, True))
            r = QRectF(gx, gy + gh / 2 - 62, gw, 30)
            if not self.connected:
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Прилад не підключено")
                hint = "Підключи USB-кабель, вибери порт угорі й натисни «Підключитись»"
            else:
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Немає даних осцилографа")
                hint = "Прилад має бути в режимі осцилографа (Y-T, не ROLL), у стані RUN"
            p.setFont(T.sans(12))
            p.setPen(QColor(T.FAINT))
            p.drawText(QRectF(gx, gy + gh / 2 - 34, gw, 24), Qt.AlignmentFlag.AlignCenter, hint)
        else:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for i, ch in enumerate(d["channels"]):
                if not ch["enabled"] or not ch["volts"]:
                    continue
                vdiv = ch["vdiv_mv"] / 1000.0
                volts = ch["volts"]
                if d.get("full") and not self.show_all and d["view_count"]:
                    volts = volts[d["view_start"]:d["view_start"] + d["view_count"]]
                n = len(volts)
                if n < 2:
                    continue
                path = QPainterPath()
                for k, v in enumerate(volts):
                    y = min(max(ch_zero(i) - v / vdiv * (gh / 8), gy), gy + gh)
                    xx = gx + gw * k / (n - 1)
                    if k:
                        path.lineTo(xx, y)
                    else:
                        path.moveTo(xx, y)
                p.setPen(QPen(QColor(T.CH[i]), 1.6 if n <= 600 else 1.0))
                p.drawPath(path)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # channel zero markers: small boxes with the channel number at the left edge
        p.setFont(T.mono(10, True))
        for i, color in enumerate(T.CH):
            if cfg and not cfg[6 + i * 5]:
                continue
            zy = int(min(max(ch_zero(i), gy + 7), gy + gh - 7))
            p.fillRect(2, zy - 7, 14, 14, QColor(color))
            p.setPen(QColor(T.CANVAS))
            p.drawText(2, zy - 7, 14, 14, Qt.AlignmentFlag.AlignCenter, str(i + 1))

        # trigger level: dashed line + tag "T 6.00 В" at the right edge
        if cfg:
            src = cfg[2] - 1
            vdiv_v = vdiv_mv(cfg[8 + src * 5], cfg[7 + src * 5]) / 1000.0
            lvl_v = (cfg[4] - 128) * vdiv_v / link.COUNTS_PER_DIV
            ty = ch_zero(src) - lvl_v / vdiv_v * (gh / 8)
            if gy <= ty <= gy + gh:
                col = QColor(T.CH[src])
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(gx, int(ty), gx + gw, int(ty))
                tag = "T " + volts_text(lvl_v, 3)
                p.setFont(T.mono(10, True))
                tw = p.fontMetrics().horizontalAdvance(tag) + 8
                p.fillRect(gx + gw - tw, int(ty) - 8, tw, 16, col)
                p.setPen(QColor(T.CANVAS))
                p.drawText(gx + gw - tw, int(ty) - 8, tw, 16, Qt.AlignmentFlag.AlignCenter, tag)

        if d and d.get("full") and d.get("valid"):
            p.setPen(QColor(T.FAINT))
            p.setFont(T.mono(10))
            txt = "%d точок · %s" % (d["count"], "весь буфер" if self.show_all else "вікно %d" % d["view_count"])
            p.drawText(gx + 6, gy + gh - 6, txt)


class DmmGraph(QWidget):
    """Readings of the multimeter over time."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(120)
        self.points = []
        self.color = T.MODE["dmm"]

    def set_points(self, pts):
        self.points = pts
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        W, H = self.width(), self.height()
        left, right, top, bottom = 72, 12, 10, 24
        gw, gh = W - left - right, H - top - bottom
        p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
        for j in range(5):
            y = top + gh * j / 4
            p.drawLine(left, int(y), left + gw, int(y))
        for i in range(11):
            xx = left + gw * i / 10
            p.drawLine(int(xx), top, int(xx), top + gh)
        p.setPen(QPen(QColor(T.GRID), 1))
        p.drawRect(left, top, gw, gh)
        if len(self.points) < 2:
            p.setPen(QColor(T.MUTED))
            p.setFont(T.sans(12))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Графік з'явиться після кількох вимірів")
            return
        t_end = self.points[-1][0]
        t_start = max(self.points[0][0], t_end - 300)        # останні 5 хвилин
        pts = [(t, v) for t, v, _ in self.points if t >= t_start]
        unit = self.points[-1][2]
        vmin = min(v for _, v in pts)
        vmax = max(v for _, v in pts)
        if vmax - vmin < 1e-9:
            vmin, vmax = vmin - 0.5, vmax + 0.5
        span_t = max(t_end - t_start, 1e-6)
        p.setPen(QColor(T.MUTED))
        p.setFont(T.mono(10))
        for j in range(5):
            val = vmax - (vmax - vmin) * j / 4
            p.drawText(4, int(top + gh * j / 4 + 4), "%.5g %s" % (val, unit))
        p.drawText(left, H - 7, "-%.0f с" % span_t)
        p.drawText(left + gw - 30, H - 7, "зараз")
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        for k, (t, v) in enumerate(pts):
            xx = left + gw * (t - t_start) / span_t
            y = top + gh * (vmax - v) / (vmax - vmin)
            if k:
                path.lineTo(xx, y)
            else:
                path.moveTo(xx, y)
        p.setPen(QPen(QColor(self.color), 1.6))
        p.drawPath(path)


# --- generator waveform shapes (for the tiles and the preview) ---------------
def wave_value(name, x, duty=0.5):
    """Normalised value (-1..1) of a generator waveform at phase x (0..1), drawn like the instrument."""
    s = math.sin(2 * math.pi * x)
    if name == "SINE":
        return s
    if name == "RECT":
        return 0.9 if x < duty else -0.9
    if name == "SAW":
        return 2 * x - 1
    if name == "HALF":
        return 2 * max(s, 0) - 1
    if name == "FULL":
        return 2 * abs(s) - 1
    if name == "P STEP":
        return min(math.floor(x * 5), 4) / 2 - 1
    if name == "R STEP":
        return 1 - min(math.floor(x * 5), 4) / 2
    if name == "EXP UP":
        return (math.exp(4 * x) - 1) / (math.exp(4) - 1) * 2 - 1
    if name == "EXP DN":
        return math.exp(-5 * x) * 2 - 1
    if name == "DC":
        return 0.6
    if name == "MULTI AUD":
        return (s + 0.5 * math.sin(6 * math.pi * x) + 0.3 * math.sin(10 * math.pi * x)) / 1.4
    if name == "SINK PLS":
        t = (x - 0.5) * 24
        return (1.0 if abs(t) < 1e-9 else math.sin(t) / t) * 1.7 - 0.7
    if name == "LORENTZ":
        return 2 / (1 + ((x - 0.5) * 14) ** 2) - 1
    if name == "TRIANGLE":
        d = min(max(duty, 0.01), 0.99)
        return (x / d * 2 - 1) if x < d else (1 - (x - d) / (1 - d) * 2)
    if name == "NOISE":
        h = math.sin(int(x * 97) * 12.9898) * 43758.5453
        return (h - math.floor(h)) * 1.8 - 0.9
    if name == "ARBITRARY":
        return 0.8 * math.sin(2 * math.pi * x) * (1 if x < 0.5 else 0.4) + 0.2 * math.sin(14 * math.pi * x)
    return 0.0


def draw_wave(p, rect, name, color, duty=0.5, periods=1, width=1.6):
    path = QPainterPath()
    n = max(int(rect.width()), 2)
    for k in range(n + 1):
        ph = (k / n * periods) % 1.0
        y = rect.center().y() - wave_value(name, ph, duty) * rect.height() / 2
        xx = rect.left() + rect.width() * k / n
        if k:
            path.lineTo(xx, y)
        else:
            path.moveTo(xx, y)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(color), width))
    p.drawPath(path)


def wave_icon(name, color, w=56, h=26):
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw_wave(p, QRectF(2, 3, w - 4, h - 6), name, color, width=1.4)
    p.end()
    return QIcon(pm)


class WavePreview(QWidget):
    """Large preview of the selected generator waveform (two periods)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(140)
        self.name, self.duty, self.on = "SINE", 0.5, False

    def set_wave(self, name, duty, on):
        self.name, self.duty, self.on = name, duty, on
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        W, H = self.width(), self.height()
        p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
        for i in range(1, 8):
            p.drawLine(int(W * i / 8), 0, int(W * i / 8), H)
        for j in range(1, 4):
            p.drawLine(0, int(H * j / 4), W, int(H * j / 4))
        p.setPen(QPen(QColor(T.GRID_MID), 1))
        p.drawLine(0, H // 2, W, H // 2)
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawRect(0, 0, W - 1, H - 1)
        color = T.MODE["gen"] if self.on else T.FAINT
        draw_wave(p, QRectF(10, 16, W - 20, H - 32), self.name, color, self.duty, periods=2, width=2.0)
        p.setFont(T.mono(11, True))
        p.setPen(QColor(color))
        p.drawText(10, 16, self.name)


class ModeTabBar(QTabBar):
    """Tab bar with a coloured strip on the selected tab, in the instrument's mode colour."""

    def __init__(self):
        super().__init__()
        self.colors = []
        self.setDrawBase(False)
        self.setExpanding(False)

    def paintEvent(self, e):
        super().paintEvent(e)
        i = self.currentIndex()
        if 0 <= i < len(self.colors):
            p = QPainter(self)
            r = self.tabRect(i)
            p.fillRect(r.left(), r.top(), r.width(), 2, QColor(self.colors[i]))


class StatusLine(QFrame):
    """One-line status bar: connection | firmware | frame time | errors | battery | message."""

    def __init__(self):
        super().__init__()
        self.setObjectName("StatusLine")
        self.setFixedHeight(24)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(0)
        self.conn = QLabel()
        self.fw = QLabel()
        self.frame = QLabel()
        self.errors = QLabel()
        self.battery = QLabel()
        self.msg = QLabel()
        self.msg.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.msg.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.parts = [self.conn, self.fw, self.frame, self.errors, self.battery]
        for w in self.parts:
            h.addWidget(w)
        h.addWidget(self.msg, 1)
        self.message = ""
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.showMessage(""))
        self.set_connected(False)

    def set_part(self, w, text, color=None):
        w.setText(("%s    " % text) if text else "")
        w.setStyleSheet("color:%s;" % color if color else "")

    def set_connected(self, on, port=""):
        if on:
            self.set_part(self.conn, "● Підключено %s" % port, T.GOOD)
        else:
            self.set_part(self.conn, "○ Не підключено", T.MUTED)
            for w in self.parts[1:]:
                self.set_part(w, "")

    def showMessage(self, text, timeout_ms=0):
        self.message = text
        fm = self.msg.fontMetrics()
        self.msg.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, max(self.msg.width(), 200)))
        self.msg.setToolTip(text)
        if timeout_ms:
            self.timer.start(timeout_ms)

    def currentMessage(self):
        return self.message

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.showMessage(self.message)


class KeyFilter(QObject):
    """Клавіатура ПК як кнопки приладу - лише на вкладці «Екран і кнопки»."""
    KEYS = {Qt.Key.Key_Up: "UP", Qt.Key.Key_Down: "DOWN", Qt.Key.Key_Left: "LEFT", Qt.Key.Key_Right: "RIGHT",
            Qt.Key.Key_Return: "OK", Qt.Key.Key_Enter: "OK", Qt.Key.Key_M: "MENU", Qt.Key.Key_Escape: "MENU",
            Qt.Key.Key_A: "AUTO", Qt.Key.Key_S: "SAVE", Qt.Key.Key_1: "CH1", Qt.Key.Key_2: "CH2",
            Qt.Key.Key_F1: "MOVE", Qt.Key.Key_F2: "F2", Qt.Key.Key_F3: "F3", Qt.Key.Key_F4: "F4",
            Qt.Key.Key_Exclam: "CH1", Qt.Key.Key_At: "CH2"}

    def __init__(self, main):
        super().__init__(main)
        self.main = main

    def eventFilter(self, obj, e):
        if e.type() != QEvent.Type.KeyPress or self.main.tabs.currentWidget() is not self.main.screen_tab:
            return False
        if not self.main.isActiveWindow() or isinstance(QApplication.focusWidget(), (QLineEdit, QPlainTextEdit)):
            return False
        name = self.KEYS.get(Qt.Key(e.key()))
        if not name:
            return False
        if not e.isAutoRepeat():
            self.main.press(name, long=bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        return True


def clear_layout(lay):
    while lay.count():
        it = lay.takeAt(0)
        if it.widget():
            it.widget().deleteLater()
        elif it.layout():
            clear_layout(it.layout())


def hbox(*widgets, spacing=6, stretch_at=None):
    h = QHBoxLayout()
    h.setSpacing(spacing)
    h.setContentsMargins(0, 0, 0, 0)
    for i, w in enumerate(widgets):
        if w is None:
            h.addStretch(1)
        elif isinstance(w, QWidget):
            h.addWidget(w, 1 if i == stretch_at else 0)
        else:
            h.addLayout(w)
    return h


# =============================================================================
class Main(QMainWindow):
    TABS = [("Осцилограф", "scope"), ("Рецепти вимірювань", "recipes"), ("Мультиметр", "dmm"),
            ("Генератор", "gen"), ("Екран і кнопки", "screen"), ("Журнал", "log")]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("OpenScope 2C23T")
        self.worker = None
        self.last_edit = 0.0
        self.cfg_cache = None
        self.compact = None
        self.dev_info = {}
        self.setStyleSheet(T.stylesheet())
        root = QWidget()
        self.setCentralWidget(root)
        self.setMinimumSize(900, 560)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.tabs = QTabWidget()
        self.tab_bar = ModeTabBar()
        self.tabs.setTabBar(self.tab_bar)
        self.tabs.setIconSize(QPixmap(12, 12).size())
        self.tabs.setContentsMargins(0, 6, 0, 0)
        v.addSpacing(6)
        v.addWidget(self.tabs, 1)
        builders = [self.build_scope_tab, self.build_recipes_tab, self.build_dmm_tab, self.build_gen_tab,
                    self.build_screen_tab, self.build_log_tab]
        for (title, key), build in zip(self.TABS, builders):
            w = build()
            self.tabs.addTab(w, T.dot_icon(T.MODE[key]), title)
            self.tab_bar.colors.append(T.MODE[key])
        self.recipes_tab = self.tabs.widget(1)
        self.screen_tab = self.tabs.widget(4)
        self.tabs.currentChanged.connect(lambda _i: (self.tab_bar.update(), QTimer.singleShot(0, self.show_screen)))

        # «підвал»: підключення, стан зв'язку, батарея, повідомлення, тека останнього збереженого файлу
        foot = QFrame()
        foot.setObjectName("Footer")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(8, 4, 8, 4)
        fl.setSpacing(6)
        self.ports = QComboBox()
        self.ports.setMinimumWidth(200)
        self.ports.setToolTip("COM-порт приладу")
        refresh = QPushButton("⟳")
        refresh.setToolTip("Оновити список портів")
        refresh.clicked.connect(self.fill_ports)
        self.connect_btn = QPushButton("Підключитись")
        self.connect_btn.setObjectName("Connect")
        self.connect_btn.setMinimumWidth(110)
        self.connect_btn.clicked.connect(self.toggle)
        self.status_line = StatusLine()
        self.dev_lbl = QLabel()
        self.dev_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:11px;" % (T.MUTED, T.MONO))
        self.last_saved = ""
        self.saved_btn = T.folder_button(lambda: self.last_saved, "")
        self.saved_btn.setToolTip("Відкрити теку з останнім збереженим файлом")
        self.saved_btn.setEnabled(False)
        for x in (self.ports, refresh, self.connect_btn):
            fl.addWidget(x)
        fl.addSpacing(6)
        fl.addWidget(self.status_line, 1)
        fl.addWidget(self.saved_btn)
        fl.addWidget(self.dev_lbl)
        v.addWidget(foot)
        self.status_hold_until = 0.0
        self.settings = QSettings("OpenScope", "OpenScope-USB-PC")
        self.fill_ports()
        self.active_checks = []
        self.reload_recipes()
        self.set_conn_ui(False)
        QTimer.singleShot(0, self.auto_pick)

        self.send_timer = QTimer(self)
        self.send_timer.setSingleShot(True)
        self.send_timer.timeout.connect(self.send_cfg)
        self.key_filter = KeyFilter(self)
        QApplication.instance().installEventFilter(self.key_filter)

    def statusBar(self):                    # старі виклики showMessage() ідуть у новий рядок стану
        return self.status_line

    # ------------------------------------------------------------ scope tab
    def build_scope_tab(self):
        tab = QWidget()
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(6)

        # toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)
        self.run_btn = QPushButton("Старт / Стоп")
        self.run_btn.setObjectName("Run")
        self.run_btn.setToolTip("Те саме, що кнопка OK на приладі")
        self.run_btn.clicked.connect(lambda: self.press("OK"))
        auto = QPushButton("AUTO")
        auto.setToolTip("Автоналаштування приладу (кнопка AUTO)")
        auto.clicked.connect(lambda: self.press("AUTO"))
        self.read_btn = QPushButton("Зчитати з приладу")
        self.read_btn.clicked.connect(self.read_cfg)
        self.show_all = QPushButton("Весь буфер (2048)")
        self.show_all.setCheckable(True)
        self.show_all.setToolTip("Показати всі 2048 точок захоплення, а не лише вікно екрана приладу (u10+)")
        self.show_all.toggled.connect(self.on_show_all)
        self.buf_lbl = QLabel()
        self.buf_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:11px;" % (T.MUTED, T.MONO))
        for w in (self.run_btn, auto, self.read_btn, self.show_all):
            if w is self.read_btn:
                tb.addSpacing(8)
            tb.addWidget(w)
        tb.addStretch(1)
        tb.addWidget(self.buf_lbl)
        outer.addLayout(tb)

        body = QHBoxLayout()
        body.setSpacing(8)
        outer.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        self.scope_view = ScopeView()
        left.addWidget(self.scope_view, 1)

        # measurement tiles per channel
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(6)
        self.meas_tiles = []
        self.meas_heads = []
        for i in range(2):
            f, fl = T.panel("Канал %d" % (i + 1), T.CH[i])
            fl.setContentsMargins(8, 6, 8, 8)
            head = QLabel("")
            head.setObjectName("Muted")
            f.layout().itemAt(0).layout().insertWidget(2, head)
            state = QLabel("")
            f.layout().itemAt(0).layout().addWidget(state)
            grid = QHBoxLayout()
            grid.setSpacing(4)
            tiles = {}
            for key, name in (("vpp", "Розмах (Vpp)"), ("freq", "Частота"), ("mean", "Середнє"),
                              ("min", "Мін"), ("max", "Макс")):
                t = T.Tile(name, T.CH[i], big=18)
                tiles[key] = t
                grid.addWidget(t)
            fl.addLayout(grid)
            self.meas_tiles.append(tiles)
            self.meas_heads.append((head, state))
            tiles_row.addWidget(f)
        left.addLayout(tiles_row)
        body.addLayout(left, 1)

        # right panel: recipe, timebase / trigger, channels
        self.recipe_panel = self.build_recipe_panel()
        self.trig_panel = self.build_trigger_panel()
        self.ch_panels = self.build_channel_panels()

        self.export_panel = self.build_export_panel()
        self.side_stack = QStackedWidget()
        full = QWidget()
        self.side_full = QVBoxLayout(full)
        self.side_full.setContentsMargins(0, 0, 2, 0)
        self.side_full.setSpacing(6)
        self.side_full.addStretch(1)
        self.side_tabs = QTabWidget()
        self.side_tabs.setObjectName("SubTabs")
        pages = []
        for title in ("Тригер", "Канали", "Рецепт"):
            pw = QWidget()
            pl = QVBoxLayout(pw)
            pl.setContentsMargins(0, 6, 0, 0)
            pl.setSpacing(6)
            pl.addStretch(1)
            sc = QScrollArea()
            sc.setWidget(pw)
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.side_tabs.addTab(sc, title)
            pages.append(pl)
        self.side_set, self.side_ch, self.side_rec = pages
        full_sc = QScrollArea()                    # прокрутка лише якщо вікно зовсім низьке
        full_sc.setWidget(full)
        full_sc.setWidgetResizable(True)
        full_sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.side_stack.addWidget(full_sc)
        self.side_stack.addWidget(self.side_tabs)
        body.addWidget(self.side_stack)

        edits = [self.w_tb, self.w_tmode, self.w_tsrc, self.w_tedge]
        sliders = [self.w_tlevel, self.w_hpos]
        for en, probe, vd, dc, pos in self.ch_w:
            edits += [probe, vd, dc]
            sliders.append(pos)
            en.toggled.connect(self.user_edit)
        for c in edits:
            c.activated.connect(self.user_edit)
        for s in sliders:
            s.valueChanged.connect(self.user_edit)
        for ch in self.ch_w:
            ch[1].activated.connect(self.fill_vdiv_items)
        self.fill_vdiv_items()
        self.update_value_labels()
        return tab

    def build_export_panel(self):
        f, v = T.panel("Експорт захоплення", T.MODE["scope"])
        csv_btn = QPushButton("CSV")
        csv_btn.setToolTip("Зберегти точки обох каналів у CSV (Excel, LibreOffice, Python)")
        csv_btn.clicked.connect(lambda: self.export_capture("csv"))
        png_btn = QPushButton("PNG")
        png_btn.setToolTip("Зберегти картинку осцилограми")
        png_btn.clicked.connect(self.export_png)
        sr_btn = QPushButton("PulseView")
        sr_btn.setToolTip("Зберегти сесію для PulseView / sigrok (декодери UART, I2C, SPI...)")
        sr_btn.clicked.connect(lambda: self.export_capture("sr"))
        folder = T.folder_button(lambda: self.settings.value("last_dir", os.path.expanduser("~")), "")
        folder.setToolTip("Відкрити теку, куди зберігалось востаннє")
        v.addLayout(hbox(csv_btn, png_btn, sr_btn, folder))
        f.setToolTip("Зберігаються всі 2048 точок буфера (прошивка u10+)")
        return f

    def build_recipe_panel(self):
        pick = QPushButton("Обрати рецепт…")
        pick.clicked.connect(lambda: self.tabs.setCurrentWidget(self.recipes_tab))
        f, v = T.panel("Рецепт виміру", T.MODE["recipes"], pick)
        self.active_lbl = QLabel("Не вибрано - налаштування вручну.")
        self.active_lbl.setWordWrap(True)
        self.verdict_badge = T.Badge()
        self.verdict_badge.hide()
        row = hbox(self.active_lbl, self.verdict_badge, stretch_at=0)
        row.setAlignment(self.verdict_badge, Qt.AlignmentFlag.AlignTop)
        v.addLayout(row)
        self.verdict_lbl = QLabel("")
        self.verdict_lbl.setWordWrap(True)
        self.verdict_lbl.setStyleSheet("font-family:'%s'; font-size:11px;" % T.MONO)
        self.verdict_lbl.hide()
        v.addWidget(self.verdict_lbl)
        return f

    def build_trigger_panel(self):
        f, v = T.panel("Розгортка і тригер", T.MODE["scope"])
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(3)
        self.w_tb = QComboBox()
        self.w_tb.addItems(["%s/под" % tb_text(x) for x in link.TIMEBASES])
        self.w_tb.setMaxVisibleItems(26)
        self.w_tmode = T.Segmented(["АВТО", "НОРМ", "ОДН."])
        self.w_tmode.setToolTip("Режим тригера: AUTO / NORMAL / SINGLE")
        self.w_tsrc = T.Segmented(["CH1", "CH2"], colors=T.CH)
        self.w_tedge = T.Segmented(["↗ зрост.", "↘ спад"])
        g.addWidget(T.field_label("Час/под:"), 0, 0)
        g.addWidget(T.field_label("Режим тригера:"), 0, 1)
        g.addWidget(self.w_tb, 1, 0)
        g.addWidget(self.w_tmode, 1, 1)
        g.addWidget(T.field_label("Джерело:"), 2, 0)
        g.addWidget(T.field_label("Фронт:"), 2, 1)
        g.addWidget(self.w_tsrc, 3, 0)
        g.addWidget(self.w_tedge, 3, 1)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        v.addLayout(g)
        self.w_tlevel = QSlider(Qt.Orientation.Horizontal)
        self.w_tlevel.setRange(12, 243)
        self.w_tlevel_val = QLabel()
        self.w_tlevel_val.setObjectName("Value")
        self.w_hpos = QSlider(Qt.Orientation.Horizontal)
        self.w_hpos.setRange(-120, 120)
        self.w_hpos_val = QLabel()
        self.w_hpos_val.setObjectName("Value")
        self.w_hpos.setToolTip("Горизонтальний зсув у точках екрана приладу")
        for name, val, sl in (("Рівень тригера:", self.w_tlevel_val, self.w_tlevel),
                              ("Зсув X:", self.w_hpos_val, self.w_hpos)):
            v.addLayout(hbox(T.field_label(name), None, val))
            v.addWidget(sl)
        return f

    def build_channel_panels(self):
        self.ch_w = []
        self.pos_vals = []
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.ch_layout = h
        for i in range(2):
            en = QPushButton("УВІМК")
            en.setCheckable(True)
            en.setStyleSheet("QPushButton { padding:1px 6px; font-family:'%s'; font-size:10px; color:%s; }"
                             "QPushButton:checked { color:%s; border-color:%s; background:%s; font-weight:bold; }"
                             % (T.MONO, T.MUTED, T.CH[i], T.CH[i], T.CH_DIM[i]))
            en.toggled.connect(lambda on, b=en: b.setText("УВІМК" if on else "ВИМК"))
            en.setChecked(True)
            f, v = T.panel("Канал %d" % (i + 1), T.CH[i], en)
            v.setSpacing(3)
            probe = T.Segmented(["1X", "10X"], color=T.CH[i])
            dc = T.Segmented(["DC", "AC"], color=T.CH[i])
            vd = QComboBox()
            vd.setStyleSheet("QComboBox { color:%s; }" % T.CH[i])
            pos = QSlider(Qt.Orientation.Horizontal)
            pos.setRange(-200, 200)
            pv = QLabel()
            pv.setObjectName("Value")
            pv.setStyleSheet("color:%s;" % T.CH[i])
            v.addLayout(hbox(T.field_label("Щуп:"), None, probe))
            v.addLayout(hbox(T.field_label("Зв'язок:"), None, dc))
            v.addWidget(T.field_label("Чутливість:"))
            v.addWidget(vd)
            v.addLayout(hbox(T.field_label("Положення Y:"), None, pv))
            v.addWidget(pos)
            self.ch_w.append((en, probe, vd, dc, pos))
            self.pos_vals.append(pv)
            h.addWidget(f)
        return w

    def apply_compact(self, compact):
        if compact == self.compact:
            return
        self.compact = compact
        if compact:
            self.side_set.insertWidget(0, self.trig_panel)
            self.side_set.insertWidget(1, self.export_panel)
            self.side_ch.insertWidget(0, self.ch_panels)
            self.side_rec.insertWidget(0, self.recipe_panel)
            self.ch_layout.setDirection(QVBoxLayout.Direction.TopToBottom)
            self.side_stack.setCurrentIndex(1)
            self.side_stack.setFixedWidth(300)
        else:
            for i, w in enumerate((self.recipe_panel, self.trig_panel, self.ch_panels, self.export_panel)):
                self.side_full.insertWidget(i, w)
            self.ch_layout.setDirection(QVBoxLayout.Direction.LeftToRight)
            self.side_stack.setCurrentIndex(0)
            self.side_stack.setFixedWidth(340)
        for tiles in self.meas_tiles:
            tiles["min"].setVisible(not compact)
            tiles["max"].setVisible(not compact)
            for t in tiles.values():
                t.set_big(15 if compact else 18)
            tiles["vpp"].label.setText("Vpp" if compact else tiles["vpp"].full_label)
        for head, _state in self.meas_heads:
            head.setVisible(not compact)
        self.read_btn.setText("Зчитати" if compact else "Зчитати з приладу")
        self.show_all.setText("Весь буфер" if compact else "Весь буфер (2048)")
        self.buf_lbl.setVisible(not compact)
        for w in (self.status_line.frame, self.status_line.errors):
            w.setVisible(not compact)
        self.dmm_reading_size(compact)
        self.tabs.setTabText(1, "Рецепти" if compact else "Рецепти вимірювань")
        self.tabs.setTabText(4, "Екран" if compact else "Екран і кнопки")
        self.tab_bar.setStyleSheet("QTabBar::tab { padding:7px 12px 7px 10px; font-size:13px; }" if compact else "")
        for b in self.dmm_btns:
            b.setText(b.labels[1] if compact else b.labels[0])
            b.setMinimumHeight(34 if compact else 52)
        if compact:                                  # діагностика - під клавіатуру, щоб дзеркало не тіснити
            self.screen_right.insertWidget(3, self.diag_panel)
        else:
            self.screen_left.addWidget(self.diag_panel)
        cols = 6 if compact else 3
        short = ["Ядро", "delay", "Цикл", "Макс.", "Прох.", "USB"]
        for k, t in enumerate(self.diag_tiles.values()):
            self.diag_grid.addWidget(t, k // cols, k % cols)
            t.set_big(12 if compact else 15)
            t.label.setText(short[k] if compact else t.full_label)
            t.unit.setVisible(not compact)
        self.diag_lbl.setVisible(not compact)
        self.keypad_grid.setVerticalSpacing(6 if compact else 14)
        self.keypad_grid.setContentsMargins(16, 10 if compact else 18, 16, 10 if compact else 18)
        self.keys_legend.setVisible(not compact)
        self.g_preview_panel.setVisible(not compact)
        for w in (self.dmm_stats_note, self.rec_note):
            w.setVisible(not compact)

    def on_show_all(self, on):
        self.scope_view.show_all = on
        self.scope_view.update()

    def notify(self, text, seconds=6, saved=None):
        """Повідомлення в рядку стану на кілька секунд; saved - шлях збереженого файлу (кнопка «тека»)."""
        self.status_hold_until = time.monotonic() + seconds
        self.status_line.showMessage(text, seconds * 1000)
        if saved:
            self.last_saved = saved
            self.saved_btn.setEnabled(True)

    def save_path(self, title, name, filt):
        folder = self.settings.value("last_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getSaveFileName(self, title, os.path.join(folder, name), filt)
        if path:
            self.settings.setValue("last_dir", os.path.dirname(path))
        return path

    def export_capture(self, kind):
        d = self.scope_view.data
        if not d or not d.get("valid"):
            QMessageBox.information(self, "Експорт", "Немає захопленого кадру. Прилад має бути в режимі "
                                    "осцилографа (Y-T).")
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if kind == "csv":
            path = self.save_path("Зберегти CSV", "openscope-%s.csv" % stamp, "CSV (*.csv)")
        else:
            path = self.save_path("Зберегти для PulseView", "openscope-%s.sr" % stamp, "Сесія sigrok (*.sr)")
        if not path:
            return
        try:
            (link.save_csv if kind == "csv" else link.save_sigrok)(path, d)
        except OSError as e:
            QMessageBox.warning(self, "Помилка", str(e))
            return
        note = "" if d.get("full") else " (стара прошивка: лише видимі 300 точок)"
        self.notify("Збережено %d точок: %s%s" % (d["count"], path, note), saved=path)

    def export_png(self):
        path = self.save_path("Зберегти знімок осцилограми", "openscope-%s.png" % time.strftime("%Y%m%d-%H%M%S"),
                              "PNG (*.png)")
        if path:
            if self.scope_view.grab().save(path):
                self.notify("Збережено знімок: " + path, saved=path)
            else:
                QMessageBox.warning(self, "Помилка", "Не вдалося записати " + path)

    def fill_vdiv_items(self):
        for en, probe, vd, dc, pos in self.ch_w:
            cur = vd.currentIndex()
            x10 = probe.currentIndex() == 1
            vd.blockSignals(True)
            vd.clear()
            vd.addItems(["%s/под" % vdiv_label(i, x10) for i in range(len(link.VDIV_BASE_MV))])
            vd.setCurrentIndex(max(cur, 0))
            vd.blockSignals(False)

    def read_widgets(self):
        v = [self.w_tb.currentIndex(), self.w_tmode.currentIndex(), self.w_tsrc.currentIndex() + 1,
             self.w_tedge.currentIndex(), self.w_tlevel.value(), self.w_hpos.value()]
        for en, probe, vd, dc, pos in self.ch_w:
            v += [int(en.isChecked()), probe.currentIndex(), vd.currentIndex(),
                  1 if dc.currentIndex() == 0 else 0, pos.value()]
        return v

    def write_widgets(self, v):
        widgets = [self.w_tb, self.w_tmode, self.w_tsrc, self.w_tedge, self.w_tlevel, self.w_hpos]
        for en, probe, vd, dc, pos in self.ch_w:
            widgets += [en, probe, vd, dc, pos]
        for w in widgets:
            w.blockSignals(True)
        self.w_tb.setCurrentIndex(v[0])
        self.w_tmode.setCurrentIndex(v[1])
        self.w_tsrc.setCurrentIndex(v[2] - 1)
        self.w_tedge.setCurrentIndex(v[3])
        self.w_tlevel.setValue(v[4])
        self.w_hpos.setValue(v[5])
        for i, (en, probe, vd, dc, pos) in enumerate(self.ch_w):
            b = 6 + i * 5
            en.setChecked(bool(v[b]))
            en.setText("УВІМК" if v[b] else "ВИМК")
            probe.setCurrentIndex(v[b + 1])
            vd.setCurrentIndex(v[b + 2])
            dc.setCurrentIndex(0 if v[b + 3] else 1)
            pos.setValue(v[b + 4])
        for w in widgets:
            w.blockSignals(False)
        self.fill_vdiv_items()
        for i, (en, probe, vd, dc, pos) in enumerate(self.ch_w):
            vd.blockSignals(True)
            vd.setCurrentIndex(v[8 + i * 5])
            vd.blockSignals(False)
        self.update_value_labels()

    def update_value_labels(self):
        v = self.read_widgets()
        src = v[2] - 1
        lvl = (v[4] - 128) * vdiv_mv(v[8 + src * 5], v[7 + src * 5]) / link.COUNTS_PER_DIV / 1000.0
        self.w_tlevel_val.setText(volts_text(lvl, 3))
        self.w_tlevel_val.setStyleSheet("color:%s;" % T.CH[src])
        self.w_hpos_val.setText("%+d" % v[5])
        for i, pv in enumerate(self.pos_vals):
            pv.setText("%+.1f под" % (v[10 + i * 5] / recipes.PX_PER_DIV))

    update_level_label = update_value_labels

    def user_edit(self, *_):
        if self.active_checks:
            self.active_checks = []
            self.active_lbl.setText("Налаштування змінено вручну - рецепт не активний.")
            self.verdict_badge.hide()
            self.verdict_lbl.hide()
        self.last_edit = time.monotonic()
        self.update_value_labels()
        self.send_timer.start(250)             # send once the user stops fiddling

    def send_cfg(self):
        if self.worker:
            vals = self.read_widgets()
            self.worker.submit(lambda dev, x=vals: (dev.set_scope_cfg(x),))

    def read_cfg(self):
        if self.worker:
            self.last_edit = 0.0
            w = self.worker
            w.submit(lambda dev: w.cfg.emit(dev.scope_cfg()))

    def on_cfg(self, cfg):
        self.cfg_cache = cfg
        self.scope_view.set_cfg(cfg)
        running = cfg.get("running", True)
        self.run_btn.setProperty("stopped", not running)
        self.run_btn.setText("■ Стоп" if running else "▶ Старт")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        if time.monotonic() - self.last_edit > 2.0 and not self.send_timer.isActive():
            self.write_widgets(cfg["v"])

    def on_scope(self, d):
        self.scope_view.set_data(d)
        cfg = self.cfg_cache["v"] if self.cfg_cache else None
        for i in range(2):
            m = self.scope_view.meas[i]
            tiles = self.meas_tiles[i]
            head, state = self.meas_heads[i]
            on = bool(d and d.get("valid") and d["channels"][i]["enabled"])
            if cfg:
                b = 6 + i * 5
                head.setText("(%s/под, %s)" % (vdiv_label(cfg[b + 2], cfg[b + 1]), "DC" if cfg[b + 3] else "AC"))
            state.setText("● АКТИВНИЙ" if on else "○ ВИМК")
            state.setStyleSheet("color:%s; font-family:'%s'; font-size:10px; font-weight:bold;"
                                % (T.GOOD if on else T.FAINT, T.MONO))
            for key in ("vpp", "mean", "min", "max"):
                if m:
                    tiles[key].set(*T.si(m[key], "В", 4))
                else:
                    tiles[key].set("---")
            if m and m["freq"] > 0:
                tiles["freq"].set(*T.si(m["freq"], "Гц", 4))
            else:
                tiles["freq"].set("---")
        if d and d.get("valid"):
            sr = self.scope_view.sample_rate()
            num, unit = T.si(sr, "Виб/с", 3) if sr else ("-", "")
            self.buf_lbl.setText("Буфер: %d точок   АЦП: %s %s" % (d["count"], num, unit))
        self.update_verdict()

    # ----------------------------------------------------------- recipes tab
    CAT_COLORS = {"Загальні": T.MODE["scope"], "Живлення": T.CH[0], "DC-DC: бак / буст": T.MODE["recipes"],
                  "Цифрова логіка": T.CH[1], "Аудіо": T.MODE["gen"], "Автомобільна мережа 12 В": T.WARN,
                  "Повільні сигнали": T.MODE["dmm"], "Мої": T.TEXT}

    def build_recipes_tab(self):
        tab = QWidget()
        h = QHBoxLayout(tab)
        h.setContentsMargins(8, 8, 8, 8)
        h.setSpacing(8)
        lf, lv = T.panel("Каталог рецептів", T.MODE["recipes"])
        self.recipe_tree = QTreeWidget()
        self.recipe_tree.setHeaderHidden(True)
        self.recipe_tree.setIndentation(14)
        self.recipe_tree.currentItemChanged.connect(self.on_recipe_selected)
        lv.addWidget(self.recipe_tree, 1)
        lv.addWidget(T.muted("★ - власні рецепти, файли в теці presets/.", True))
        lv.addWidget(T.folder_button(recipes.PRESET_DIR, "Тека рецептів"))
        lf.setMinimumWidth(260)
        lf.setMaximumWidth(380)
        h.addWidget(lf, 1)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.setContentsMargins(0, 0, 4, 0)
        # заголовок і опис
        hf, hv = T.panel()
        self.r_cat = QLabel("")
        self.r_cat.setStyleSheet("font-family:'%s'; font-size:11px; font-weight:bold;" % T.MONO)
        self.r_title = QLabel("Оберіть рецепт ліворуч")
        self.r_title.setFont(T.sans(20, True))
        self.r_title.setStyleSheet("color:%s;" % T.TEXT_BRIGHT)
        self.r_title.setWordWrap(True)
        self.r_desc = QLabel("")
        self.r_desc.setWordWrap(True)
        for w in (self.r_cat, self.r_title, self.r_desc):
            hv.addWidget(w)
        right.addWidget(hf)
        # що куди підключити
        self.r_connect_box = QFrame()
        self.r_connect_box.setObjectName("Callout")
        self.r_connect_box.setStyleSheet("QFrame#Callout { border-left-color:%s; }" % T.CH[0])
        cv = QVBoxLayout(self.r_connect_box)
        cv.setContentsMargins(12, 8, 10, 8)
        ct = QLabel("ЩО КУДИ ПІДКЛЮЧИТИ")
        ct.setObjectName("PanelTitle")
        ct.setStyleSheet("color:%s;" % T.CH[0])
        self.r_connect = QLabel("")
        self.r_connect.setWordWrap(True)
        cv.addWidget(ct)
        cv.addWidget(self.r_connect)
        right.addWidget(self.r_connect_box)
        # параметри + налаштування приладу поруч
        mid = QHBoxLayout()
        mid.setSpacing(8)
        self.r_params_box, pv = T.panel("Параметри", T.MODE["recipes"])
        self.r_form = QFormLayout()
        self.r_form.setHorizontalSpacing(12)
        self.r_form.setVerticalSpacing(6)
        self.r_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        pv.addLayout(self.r_form)
        pv.addStretch(1)
        mid.addWidget(self.r_params_box, 1)
        sf, sv = T.panel("Налаштування приладу", T.MODE["scope"])
        self.r_summary = QGridLayout()
        self.r_summary.setSpacing(4)
        sv.addLayout(self.r_summary)
        sv.addStretch(1)
        mid.addWidget(sf, 1)
        right.addLayout(mid)
        # поради і перевірки
        self.r_tips_box, tv = T.panel("Поради", T.WARN)
        self.r_tips = QLabel("")
        self.r_tips.setWordWrap(True)
        self.r_tips.setStyleSheet("color:%s;" % T.WARN)
        tv.addWidget(self.r_tips)
        right.addWidget(self.r_tips_box)
        self.r_checks_box, kv = T.panel("Що перевіряється", T.GOOD)
        self.r_checks = QLabel("")
        self.r_checks.setWordWrap(True)
        self.r_checks.setStyleSheet("font-family:'%s'; font-size:11px;" % T.MONO)
        kv.addWidget(self.r_checks)
        right.addWidget(self.r_checks_box)
        right.addStretch(1)
        # кнопки
        self.r_apply = QPushButton("▶  Застосувати до приладу")
        self.r_apply.setObjectName("Primary")
        self.r_apply.clicked.connect(self.recipe_apply)
        save = QPushButton("Зберегти поточні як мій…")
        save.clicked.connect(self.recipe_save)
        self.r_delete = QPushButton("Видалити мій")
        self.r_delete.setObjectName("Danger")
        self.r_delete.clicked.connect(self.recipe_delete)
        right.addLayout(hbox(self.r_apply, save, None, self.r_delete))

        rw = QWidget()
        rw.setLayout(right)
        scroll = QScrollArea()
        scroll.setWidget(rw)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        h.addWidget(scroll, 3)
        self.r_param_widgets = {}
        self.r_current = None
        for w in (self.r_connect_box, self.r_params_box, self.r_tips_box, self.r_checks_box):
            w.hide()
        self.r_apply.setEnabled(False)
        self.r_delete.setEnabled(False)
        return tab

    def reload_recipes(self, select_name=None):
        try:
            lib = recipes.load_library()
        except (OSError, ValueError, KeyError) as e:
            lib = []
            QMessageBox.warning(self, "Рецепти", "Не вдалося прочитати бібліотеку рецептів: %s" % e)
        self.recipe_tree.clear()
        cats = {}
        select_item = None
        for r in lib + recipes.load_user():
            cat = r.get("category", "Інше")
            if cat not in cats:
                cats[cat] = QTreeWidgetItem([cat])
                cats[cat].setFlags(Qt.ItemFlag.ItemIsEnabled)
                cats[cat].setIcon(0, T.dot_icon(self.CAT_COLORS.get(cat, T.MUTED), 10))
                cats[cat].setFont(0, T.sans(12, True))
                self.recipe_tree.addTopLevelItem(cats[cat])
            it = QTreeWidgetItem([("★ " if "_file" in r else "") + r["name"]])
            it.setData(0, Qt.ItemDataRole.UserRole, r)
            cats[cat].addChild(it)
            if select_name and r["name"] == select_name:
                select_item = it
        for cat, it in cats.items():
            it.setText(0, "%s  (%d)" % (cat, it.childCount()))
        self.recipe_tree.expandAll()
        if select_item:
            self.recipe_tree.setCurrentItem(select_item)

    def on_recipe_selected(self, item, _prev=None):
        r = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        self.r_current = r
        while self.r_form.rowCount():
            self.r_form.removeRow(0)
        self.r_param_widgets = {}
        if not r:
            return
        cat = r.get("category", "")
        self.r_cat.setText(cat.upper())
        self.r_cat.setStyleSheet("font-family:'%s'; font-size:11px; font-weight:bold; color:%s;"
                                 % (T.MONO, self.CAT_COLORS.get(cat, T.MUTED)))
        self.r_title.setText(r["name"])
        self.r_desc.setText(r.get("description", ""))
        self.r_connect.setText(r.get("connect", "-"))
        self.r_connect_box.setVisible(bool(r.get("connect")))
        self.r_delete.setEnabled("_file" in r)
        params = r.get("params", [])
        self.r_params_box.setVisible(bool(params))
        for q in params:
            w = QDoubleSpinBox()
            w.setRange(q.get("min", 0), q.get("max", 1e9))
            whole = float(q.get("step", 1)).is_integer() and float(q["default"]).is_integer()
            w.setDecimals(0 if whole else 2)
            w.setSingleStep(q.get("step", 1))
            w.setValue(q["default"])
            w.setMinimumWidth(90)
            w.valueChanged.connect(self.update_recipe_preview)
            self.r_form.addRow(T.field_label(q["label"]), w)
            self.r_param_widgets[q["key"]] = w
        self.update_recipe_preview()

    def recipe_params(self):
        return {k: w.value() for k, w in self.r_param_widgets.items()}

    def update_recipe_preview(self, *_):
        r = self.r_current
        if not r:
            return
        clear_layout(self.r_summary)
        try:
            v, summary, tips, checks = recipes.build(r, self.recipe_params())
        except (KeyError, ValueError, ZeroDivisionError) as e:
            self.r_summary.addWidget(QLabel("Помилка в рецепті: %s" % e), 0, 0)
            self.r_apply.setEnabled(False)
            return
        self.r_apply.setEnabled(True)
        for k, part in enumerate(summary.split("; ")):
            chip = QLabel(part)
            chip.setWordWrap(True)
            color = T.CH[0] if part.startswith("CH1") else T.CH[1] if part.startswith("CH2") else T.TEXT
            chip.setStyleSheet("background:%s; border:1px solid %s; border-radius:2px; padding:3px 6px;"
                               "font-family:'%s'; font-size:11px; color:%s;" % (T.WELL, T.BORDER, T.MONO, color))
            self.r_summary.addWidget(chip, k, 0)
        gen = r.get("generator")
        if gen:
            tips = tips + ["Буде також увімкнено генератор приладу: форма %d, %g Гц, %g В." % (
                gen["wave"], gen["freq_hz"], gen["amp_v"])]
        self.r_tips.setText("\n".join("⚠  " + t for t in tips))
        self.r_tips_box.setVisible(bool(tips))
        self.r_checks.setText("\n".join("CH%d · %s" % (c["ch"], c["text"]) + self.check_limit(c) for c in checks))
        self.r_checks_box.setVisible(bool(checks))

    @staticmethod
    def check_limit(c):
        if "max" in c:
            return "  ≤ %s" % volts_text(c["max"], 3)
        if "near" in c:
            return "  %s ± %g %%" % (volts_text(c["near"], 3), c.get("tol_pct", 0))
        return ""

    def recipe_apply(self):
        r = self.r_current
        if not r:
            return
        if not self.worker:
            QMessageBox.information(self, "Рецепт", "Спершу підключіться до приладу.")
            return
        v, summary, tips, checks = recipes.build(r, self.recipe_params())
        gen = r.get("generator")

        def job(dev, v=v, gen=gen):
            st = dev.state()
            if st["mode"] != 1 or st["overlay"] != 0:
                dev.key("F2_LONG")                       # прилад - в осцилограф
                time.sleep(1.0)
            dev.set_scope_cfg(v)
            if gen:
                dev.set_gen(gen.get("on", True), gen["wave"], gen["freq_hz"], gen.get("duty", 50), gen["amp_v"])
        self.worker.submit(job)
        self.write_widgets(v)
        self.last_edit = time.monotonic()
        self.active_checks = checks
        self.active_lbl.setText("<b>%s</b>" % html.escape(r["name"]))
        self.active_lbl.setToolTip(summary)
        self.verdict_badge.setVisible(bool(checks))
        self.verdict_badge.set_state(None, "ЧЕКАЮ ДАНИХ")
        self.verdict_lbl.setVisible(False)
        self.tabs.setCurrentIndex(0)
        if self.compact:
            self.side_tabs.setCurrentIndex(2)
        self.notify("Застосовано рецепт: " + r["name"])

    def update_verdict(self):
        if not self.active_checks:
            return
        lines, states = [], []
        for ok, text in recipes.evaluate(self.active_checks, self.scope_view.meas):
            states.append(ok)
            mark, color = ("…", T.MUTED) if ok is None else (("в нормі", T.GOOD) if ok else ("поза нормою", T.BAD))
            lines.append('<tr><td>• %s</td><td align="right" style="color:%s; padding-left:8px;"><b>%s</b></td></tr>'
                         % (html.escape(text), color, mark))
        self.verdict_lbl.setText('<table width="100%%">%s</table>' % "".join(lines))
        self.verdict_lbl.setVisible(True)
        if any(s is False for s in states):
            self.verdict_badge.set_state(False, "ПОЗА НОРМОЮ")
        elif states and all(s for s in states):
            self.verdict_badge.set_state(True, "У НОРМІ")
        else:
            self.verdict_badge.set_state(None, "ЧЕКАЮ ДАНИХ")

    def recipe_save(self):
        name, ok = QInputDialog.getText(self, "Зберегти свій рецепт",
                                        "Назва (налаштування беруться з вкладки «Осцилограф»):")
        if not ok or not name.strip():
            return
        desc, _ = QInputDialog.getText(self, "Опис", "Короткий опис, що міряємо (необов'язково):")
        try:
            recipes.save_user(name, self.read_widgets(), desc)
        except OSError as e:
            QMessageBox.warning(self, "Помилка", str(e))
            return
        self.reload_recipes(select_name=name.strip())

    def recipe_delete(self):
        r = self.r_current
        if not r or "_file" not in r:
            return
        if QMessageBox.question(self, "Видалити", "Видалити свій рецепт «%s»?" % r["name"]) != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            os.remove(r["_file"])
        except OSError as e:
            QMessageBox.warning(self, "Помилка", str(e))
        self.reload_recipes()

    # ------------------------------------------------------------ DMM tab
    DMM_LABELS = [("АВТО", "автовибір"), ("DC V", "постійна"), ("AC V", "змінна"), ("Ω", "опір"),
                  ("ДІОД", "падіння"), ("ЄМНІСТЬ", "конденсатор"), ("LIVE", "фаза"),
                  ("ПРОЗВОНКА", "писк ≤ 50 Ом")]

    def build_dmm_tab(self):
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        green = T.MODE["dmm"]

        # режими - великі кнопки на всю ширину
        mf, mv = T.panel("Режим мультиметра", green)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.dmm_btns = []
        for i, (name, sub) in enumerate(self.DMM_LABELS):
            b = QPushButton("%s\n%s" % (name, sub))
            b.setCheckable(True)
            b.setMinimumHeight(52)
            b.labels = ("%s\n%s" % (name, sub), name)
            b.setToolTip("Режим приладу %s" % link.DMM_MODES[i])
            b.setStyleSheet("QPushButton { font-size:15px; font-weight:bold; background:%s; border:1px solid %s;"
                            " border-radius:4px; color:%s; }"
                            "QPushButton:hover { border-color:%s; color:%s; }"
                            "QPushButton:checked { background:#0f3324; border:2px solid %s; color:%s; }"
                            % (T.WELL, T.BORDER_STRONG, T.TEXT, green, T.TEXT_BRIGHT, green, green))
            b.clicked.connect(lambda _=False, n=i: self.on_mode(n))
            row.addWidget(b)
            self.dmm_btns.append(b)
        mv.addLayout(row)
        lay.addWidget(mf)

        top = QHBoxLayout()
        top.setSpacing(8)
        # показ і статистика
        rf, rv = T.panel("Показ", green)
        rf.setStyleSheet("QFrame#Panel { background:%s; }" % T.CANVAS)
        self.dmm_mode_lbl = QLabel("-")
        self.dmm_mode_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:13px; font-weight:bold;"
                                        % (green, T.MONO))
        self.dmm_rel = QCheckBox("Відносний (нуль = поточне)")
        self.dmm_rel.toggled.connect(self.on_dmm_rel)
        rv.addLayout(hbox(self.dmm_mode_lbl, None, self.dmm_rel))
        self.reading = QLabel("---")
        self.reading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reading.setStyleSheet("color:%s;" % green)
        rv.addWidget(self.reading, 1)
        self.dmm_note = QLabel("")
        self.dmm_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dmm_note.setObjectName("Muted")
        rv.addWidget(self.dmm_note)
        sg = QHBoxLayout()
        sg.setSpacing(6)
        self.dmm_tiles = {}
        for key, name in (("min", "Мін"), ("max", "Макс"), ("avg", "Середнє"), ("n", "Вимірів")):
            t = T.Tile(name, T.TEXT if key == "n" else green, big=16)
            self.dmm_tiles[key] = t
            sg.addWidget(t)
        rv.addLayout(sg)
        self.dmm_stats_note = T.muted("Статистика - за вимірами на графіку (з моменту зміни режиму або «Очистити»).",
                                      True)
        rv.addWidget(self.dmm_stats_note)
        top.addWidget(rf, 3)

        # запис у файл
        cf, cv = T.panel("Запис вимірів у файл", T.BAD)
        self.rec_state = QLabel()
        self.rec_state.setFont(T.mono(15, True))
        self.rec_info = QLabel()
        self.rec_info.setStyleSheet("font-family:'%s'; font-size:12px;" % T.MONO)
        self.rec_start = QPushButton("●  Почати запис")
        self.rec_start.setMinimumHeight(38)
        self.rec_start.setStyleSheet("QPushButton { font-size:14px; font-weight:bold; color:%s; border-color:%s;"
                                     " background:%s; } QPushButton:disabled { color:%s; border-color:%s; }"
                                     % (T.BAD, T.BAD, T.BAD_DIM, T.FAINT, T.BORDER))
        self.rec_start.clicked.connect(self.dmm_rec_start)
        self.rec_stop = QPushButton("■  Зупинити")
        self.rec_stop.setMinimumHeight(38)
        self.rec_stop.setStyleSheet("QPushButton { font-size:14px; font-weight:bold; }")
        self.rec_stop.clicked.connect(self.dmm_rec_stop)
        self.rec_save = QPushButton("Зберегти запис у CSV…")
        self.rec_save.clicked.connect(self.dmm_save)
        self.rec_clear = QPushButton("Очистити запис")
        self.rec_clear.clicked.connect(self.dmm_rec_clear)
        cv.addWidget(self.rec_state)
        cv.addWidget(self.rec_info)
        cv.addLayout(hbox(self.rec_start, self.rec_stop))
        cv.addLayout(hbox(self.rec_save, self.rec_clear))
        self.rec_note = T.muted("Пишеться кожен вимір приладу (~10 за секунду): дата й час, секунди від початку, "
                                "значення, одиниця, режим. Запис іде, навіть якщо графік на паузі чи ти на іншій "
                                "вкладці. Файл CSV відкривається в Excel / LibreOffice.", True)
        cv.addWidget(self.rec_note)
        cv.addStretch(1)
        top.addWidget(cf, 2)
        lay.addLayout(top, 3)

        # графік (як був)
        self.dmm_pause = QCheckBox("Пауза графіка")
        clear = QPushButton("Очистити графік")
        clear.clicked.connect(self.dmm_clear)
        gf, gv = T.panel("Графік (останні 5 хв)", green, [self.dmm_pause, clear])
        self.dmm_graph = DmmGraph()
        gv.addWidget(self.dmm_graph, 1)
        lay.addWidget(gf, 2)
        self.dmm_hist = []           # (секунди від початку, значення, одиниця) - для графіка
        self.dmm_t0 = None
        self.dmm_rel_zero = None
        self.dmm_last_mode = None
        self.dmm_rec = []            # запис у файл: (час, секунди, значення-текст, одиниця, режим)
        self.dmm_rec_t0 = None
        self.dmm_recording = False
        self.dmm_reading_size(False)
        self.dmm_rec_update()
        return tab

    def dmm_reading_size(self, compact):
        self.reading.setFont(T.mono(34 if compact else 60, True))

    def dmm_rec_start(self):
        if not self.dmm_rec:
            self.dmm_rec_t0 = time.monotonic()
        self.dmm_recording = True
        self.dmm_rec_update()

    def dmm_rec_stop(self):
        self.dmm_recording = False
        self.dmm_rec_update()

    def dmm_rec_clear(self):
        if self.dmm_rec and QMessageBox.question(self, "Запис", "Очистити %d записаних вимірів?" % len(self.dmm_rec)) \
                != QMessageBox.StandardButton.Yes:
            return
        self.dmm_rec = []
        self.dmm_rec_t0 = time.monotonic() if self.dmm_recording else None
        self.dmm_rec_update()

    def dmm_rec_update(self):
        n = len(self.dmm_rec)
        if self.dmm_recording:
            self.rec_state.setText("● ЙДЕ ЗАПИС")
            self.rec_state.setStyleSheet("color:%s;" % T.BAD)
        else:
            self.rec_state.setText("■ ЗАПИС ЗУПИНЕНО" if n else "Запис не ведеться")
            self.rec_state.setStyleSheet("color:%s;" % (T.TEXT if n else T.MUTED))
        dur = (self.dmm_rec[-1][1] if n else 0.0)
        self.rec_info.setText("Записано: %d вимірів, %02d:%02d:%02d" % (n, dur // 3600, dur % 3600 // 60, dur % 60))
        self.rec_start.setEnabled(not self.dmm_recording)
        self.rec_start.setText("●  Продовжити запис" if n and not self.dmm_recording else "●  Почати запис")
        self.rec_stop.setEnabled(self.dmm_recording)
        self.rec_save.setEnabled(bool(n))
        self.rec_clear.setEnabled(bool(n))

    # ------------------------------------------------------- generator tab
    def build_gen_tab(self):
        tab = QWidget()
        lay = QHBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        purple = T.MODE["gen"]
        # вузька колонка форм: 2 стовпці
        wf, wv = T.panel("Форма сигналу", purple)
        self.g_tiles_grid = QGridLayout()
        self.g_tiles_grid.setSpacing(4)
        wv.addLayout(self.g_tiles_grid)
        wv.addStretch(1)
        self.g_tiles = []
        self.g_wave = QComboBox()                   # прихований: зберігає номер форми з прошивки
        self.g_wave.hide()
        wv.addWidget(self.g_wave)
        self.g_waves_note = T.muted("Список форм прийде з приладу після підключення (прошивка u10+).", True)
        wv.addWidget(self.g_waves_note)
        wf.setFixedWidth(330)
        lay.addWidget(wf)

        right = QVBoxLayout()
        right.setSpacing(8)
        pf, pv = T.panel("Передперегляд", purple)
        self.g_preview = WavePreview()
        self.g_preview.setMinimumHeight(120)
        pv.addWidget(self.g_preview)
        pf.setMaximumHeight(230)
        self.g_preview_panel = pf
        right.addWidget(pf, 2)

        self.g_wave_lbl = QLabel("SINE")
        self.g_wave_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:15px; font-weight:bold;" % (purple, T.MONO))
        box, rv = T.panel("Налаштування генератора", purple, self.g_wave_lbl)
        rv.setSpacing(10)
        big = "font-family:'%s'; font-size:22px; font-weight:bold; min-height:40px; padding:2px 8px;" % T.MONO
        self.g_freq = QDoubleSpinBox()
        self.g_freq.setRange(1, 2000000)
        self.g_freq.setDecimals(0)
        self.g_freq.setSuffix(" Гц")
        self.g_freq.setValue(1000)
        self.g_freq.setGroupSeparatorShown(True)
        self.g_duty = QSpinBox()
        self.g_duty.setRange(1, 100)
        self.g_duty.setSuffix(" %")
        self.g_amp = QDoubleSpinBox()
        self.g_amp.setRange(0.1, 3.3)
        self.g_amp.setSingleStep(0.1)
        self.g_amp.setDecimals(1)
        self.g_amp.setSuffix(" В")
        quick = {"freq": [("100 Гц", 100), ("1 кГц", 1000), ("10 кГц", 10000), ("100 кГц", 100000), ("1 МГц", 1000000)],
                 "amp": [("0.5 В", 0.5), ("1 В", 1.0), ("2 В", 2.0), ("3.3 В", 3.3)],
                 "duty": [("10 %", 10), ("25 %", 25), ("50 %", 50), ("75 %", 75)]}
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(4)
        self.g_duty_quick = []
        for r, (key, name, w, hint) in enumerate((("freq", "Частота", self.g_freq, "1 Гц … 2 МГц"),
                                                  ("amp", "Амплітуда", self.g_amp, "0.1 … 3.3 В"),
                                                  ("duty", "Шпаруватість", self.g_duty, "лише RECT, TRIANGLE, SINK PLS"))):
            w.setStyleSheet("QAbstractSpinBox { %s } QAbstractSpinBox::up-button, QAbstractSpinBox::down-button "
                            "{ width:22px; }" % big)
            lbl = QLabel(name)
            lbl.setStyleSheet("font-size:15px; font-weight:bold; color:%s;" % T.TEXT_BRIGHT)
            form.addWidget(lbl, r * 2, 0)
            form.addWidget(w, r * 2, 1)
            form.addWidget(T.muted(hint), r * 2, 2)
            qrow = QHBoxLayout()
            qrow.setSpacing(4)
            for text, val in quick[key]:
                b = QPushButton(text)
                b.setStyleSheet("QPushButton { padding:2px 8px; font-family:'%s'; font-size:11px; }" % T.MONO)
                b.clicked.connect(lambda _=False, w=w, v=val: w.setValue(v))
                qrow.addWidget(b)
                if key == "duty":
                    self.g_duty_quick.append(b)
            qrow.addStretch(1)
            form.addLayout(qrow, r * 2 + 1, 1, 1, 2)
            form.setRowMinimumHeight(r * 2 + 1, 30)
        form.setColumnStretch(1, 1)
        rv.addLayout(form)
        rv.addStretch(1)
        self.g_out = QPushButton("ВИХІД: ВИМК")
        self.g_out.setCheckable(True)
        self.g_out.setMinimumHeight(60)
        self.g_out.setStyleSheet(
            "QPushButton { font-family:'%s'; font-size:20px; font-weight:bold; color:%s; background:%s;"
            " border:1px solid %s; }"
            "QPushButton:checked { color:#f1e6ff; background:#2e1a4a; border:2px solid %s; }"
            % (T.MONO, T.MUTED, T.WELL, T.BORDER_STRONG, purple))
        self.g_out.toggled.connect(lambda on: (self.g_out.setText("ВИХІД: УВІМК" if on else "ВИХІД: ВИМК"),
                                               self.gen_edit()))
        rv.addWidget(self.g_out)
        self.g_note = T.muted("Зміни надсилаються на прилад одразу. У режимі мультиметра генератор вимкнено "
                              "самим приладом.", True)
        rv.addWidget(self.g_note)
        right.addWidget(box, 5)
        lay.addLayout(right, 1)
        self.g_wave.activated.connect(self.gen_edit)
        for w in (self.g_freq, self.g_amp, self.g_duty):
            w.valueChanged.connect(self.gen_edit)
        self.gen_last_edit = 0.0
        self.gen_timer = QTimer(self)
        self.gen_timer.setSingleShot(True)
        self.gen_timer.timeout.connect(self.gen_send)
        box.setEnabled(False)
        self.gen_box = box
        self.update_gen_preview()
        return tab

    def on_waves(self, waves):
        self.g_wave.clear()
        clear_layout(self.g_tiles_grid)
        self.g_tiles = []
        cols = 2
        for k, (num, name) in enumerate(waves):
            self.g_wave.addItem(name, num)
            b = QToolButton()
            b.setText(" " + name)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setIcon(wave_icon(name, T.MODE["gen"], 48, 22))
            b.setIconSize(QPixmap(48, 22).size())
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setMinimumHeight(36)
            b.setStyleSheet("QToolButton { background:%s; border:1px solid %s; border-radius:3px; color:%s;"
                            " font-family:'%s'; font-size:11px; padding:2px 4px; text-align:left; }"
                            "QToolButton:hover { border-color:%s; color:%s; }"
                            "QToolButton:checked { background:#21153a; border:1px solid %s; color:#f1e6ff;"
                            " font-weight:bold; }"
                            % (T.WELL, T.BORDER, T.TEXT, T.MONO, T.BORDER_STRONG, T.TEXT_BRIGHT, T.MODE["gen"]))
            b.clicked.connect(lambda _=False, i=k: self.pick_wave(i))
            self.g_tiles_grid.addWidget(b, k // cols, k % cols)
            self.g_tiles.append(b)
        self.g_waves_note.setVisible(not waves)
        self.gen_box.setEnabled(True)
        self.sync_wave_tiles()

    def pick_wave(self, i):
        self.g_wave.setCurrentIndex(i)
        self.gen_edit()

    def sync_wave_tiles(self):
        i = self.g_wave.currentIndex()
        if 0 <= i < len(self.g_tiles):
            self.g_tiles[i].setChecked(True)
        self.update_gen_preview()

    def update_gen_preview(self):
        name = self.g_wave.currentText() or "SINE"
        self.g_wave_lbl.setText(name)
        self.g_preview.set_wave(name, self.g_duty.value() / 100.0, self.g_out.isChecked())

    def on_gen(self, st):
        if time.monotonic() - self.gen_last_edit < 2.0 or self.gen_timer.isActive():
            return
        widgets = (self.g_wave, self.g_freq, self.g_duty, self.g_amp, self.g_out)
        for w in widgets:
            w.blockSignals(True)
        i = self.g_wave.findData(st["wave"])
        if i >= 0:
            self.g_wave.setCurrentIndex(i)
        self.g_freq.setValue(st["freq_hz"])
        self.g_duty.setValue(st["duty"])
        self.g_amp.setValue(st["amp_v"])
        self.g_out.setChecked(st["running"])
        self.g_out.setText("ВИХІД: УВІМК" if st["running"] else "ВИХІД: ВИМК")
        for w in widgets:
            w.blockSignals(False)
        self.update_duty_enabled()
        self.sync_wave_tiles()

    DUTY_WAVES = ("RECT", "TRIANGLE", "SINK PLS")     # як на приладі: лише в цих формах є шпаруватість

    def update_duty_enabled(self):
        on = self.g_wave.currentText() in self.DUTY_WAVES
        self.g_duty.setEnabled(on)
        for b in self.g_duty_quick:
            b.setEnabled(on)

    def gen_edit(self, *_):
        self.update_duty_enabled()
        self.update_gen_preview()
        self.gen_last_edit = time.monotonic()
        self.gen_timer.start(250)

    def gen_send(self):
        if not self.worker or self.g_wave.currentData() is None:
            return
        args = (self.g_out.isChecked(), self.g_wave.currentData(), self.g_freq.value(),
                self.g_duty.value(), self.g_amp.value())
        self.worker.submit(lambda dev, a=args: dev.set_gen(*a))

    # ------------------------------------------------------------- log tab
    LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "журнали")
    LOG_TAGS = {1: ("СТАРТ", T.GOOD), 2: ("КНОПКИ", T.FAINT), 3: ("КНОПКИ", T.MUTED), 4: ("КНОПКА", T.MODE["scope"]),
                5: ("З ПК", T.MODE["scope"]), 6: ("ЦИКЛ", T.BAD), 7: ("РЕЖИМ", T.CH[1]), 8: ("МЕНЮ", T.MODE["recipes"]),
                9: ("USB", T.MUTED), 10: ("УСЕРЕДН.", T.CH[0]), 11: ("ГЕНЕР.", T.MODE["gen"]),
                12: ("БАТАРЕЯ", T.MODE["dmm"]), 13: ("КАЛІБР.", T.WARN), 14: ("ПРОЗВОН.", T.MODE["dmm"])}

    def build_log_tab(self):
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        self.log_on = QCheckBox("Записувати журнал приладу (u12+)")
        self.log_on.setChecked(True)
        self.log_on.toggled.connect(self.set_log_flag)
        self.log_keys_raw = QCheckBox("Показувати сирі стани кнопок")
        self.log_keys_raw.setChecked(True)
        clear = QPushButton("Очистити вікно")
        f, v = T.panel("Журнал подій приладу", T.MODE["log"], [self.log_on, self.log_keys_raw, clear])
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        clear.clicked.connect(self.log_view.clear)
        v.addWidget(self.log_view, 1)
        pathf = QFrame()
        pathf.setObjectName("Well")
        pl = QHBoxLayout(pathf)
        pl.setContentsMargins(10, 6, 6, 6)
        self.log_path_lbl = QLabel("Файл журналу створюється при підключенні.")
        self.log_path_lbl.setStyleSheet("font-size:13px;")
        self.log_path_lbl.setWordWrap(True)
        self.log_path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pl.addWidget(self.log_path_lbl, 1)
        pl.addWidget(T.folder_button(lambda: (os.makedirs(self.LOG_DIR, exist_ok=True), self.LOG_DIR)[1],
                                     "Тека журналів"))
        v.addWidget(pathf)
        lay.addWidget(f)
        self.log_file = None
        return tab

    def set_log_flag(self, on):
        if self.worker:
            self.worker.want_log = on

    def open_log_file(self):
        try:
            os.makedirs(self.LOG_DIR, exist_ok=True)
            path = os.path.join(self.LOG_DIR, "прилад-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
            self.log_file = open(path, "a", encoding="utf-8")
            self.log_path_lbl.setText("Пишеться у файл: " + path)
        except OSError as e:
            self.log_file = None
            self.log_path_lbl.setText("Не вдалося створити файл журналу: %s" % e)

    def log_line(self, text, show=True, tag=("ПК", T.TEXT)):
        stamp = "%s.%03d" % (time.strftime("%H:%M:%S"), int(time.time() * 1000) % 1000)
        if show:
            label = html.escape(tag[0].ljust(8)).replace(" ", "&nbsp;")
            self.log_view.appendHtml('<span style="color:%s">%s</span>&nbsp;&nbsp;<span style="color:%s"><b>%s</b>'
                                     '</span>&nbsp;&nbsp;%s' % (T.FAINT, stamp, tag[1], label, html.escape(text)))
        if self.log_file:
            self.log_file.write("%s %s  [%s] %s\n" % (time.strftime("%Y-%m-%d"), stamp, tag[0], text))
            self.log_file.flush()

    def on_devlog(self, payload):
        now_ms, dropped, recs = payload
        if dropped:
            self.log_line("загублено %d записів - буфер приладу переповнився між читаннями" % dropped,
                          tag=("УВАГА", T.BAD))
        for ms, kind, data in recs:
            show = kind != 2 or self.log_keys_raw.isChecked()
            tag = self.LOG_TAGS.get(kind, ("ПОДІЯ", T.MUTED))
            text = link.describe_log(kind, data)
            self.log_line("прилад %9.3f с  %s" % (ms / 1000.0, text), show, tag)
            if kind == 12:
                charging = bool(data >> 23)
                pct, mv = (data >> 16) & 0x7F, data & 0xFFFF
                self.status_line.set_part(self.status_line.battery, "Батарея: заряджається, %d мВ" % mv
                                          if charging else "Батарея %d %%" % pct,
                                          T.WARN if charging else None)
            elif kind == 4:
                self.set_last_key("%s (на приладі)" % link.key_names(data))

    # -------------------------------------------------- screen / keys tab
    # кнопки приладу: (підпис на корпусі, значок, ім'я для команди KEY, клавіша ПК)
    PAD_TOP = [("MOVE", "⇆", "MOVE", "F1"), ("SELECT", "⇔", "F2", "F2"), ("TRIGGER", "⚙", "F3", "F3"),
               ("PRM", "☰", "F4", "F4")]

    def build_screen_tab(self):
        tab = QWidget()
        h = QHBoxLayout(tab)
        h.setContentsMargins(8, 8, 8, 8)
        h.setSpacing(8)

        # ліва половина: дзеркало і діагностика
        left = QVBoxLayout()
        left.setSpacing(8)
        self.screen_on = QCheckBox("Живе дзеркало")
        self.screen_on.setToolTip("Приблизно 2 кадри/с; поки увімкнено, прилад трохи повільніший")
        self.screen_on.toggled.connect(self.set_screen_flag)
        self.frame_lbl = QLabel("")
        self.frame_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:11px;" % (T.MUTED, T.MONO))
        png = QPushButton("PNG")
        png.setToolTip("Зберегти знімок екрана приладу (×2, без згладжування)")
        png.clicked.connect(self.save_screen_png)
        mf, mv = T.panel("Дзеркало екрана приладу", T.MODE["scope"], [self.frame_lbl, self.screen_on, png])
        self.screen_lbl = QLabel("Дзеркало вимкнено - увімкни «Живе дзеркало»")
        self.screen_lbl.setMinimumSize(320, 240)
        self.screen_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.screen_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.screen_lbl.setStyleSheet("background:%s; color:%s; border:1px solid %s;" % (T.CANVAS, T.MUTED, T.BORDER))
        mv.addWidget(self.screen_lbl, 1)
        self.scale_lbl = T.muted("LCD 320×240")
        mv.addWidget(self.scale_lbl)
        left.addWidget(mf, 1)

        diag_btn = QPushButton("▷ Виміряти цикл")
        diag_btn.clicked.connect(self.ask_timing)
        df, dv = T.panel("Діагностика (u10+)", T.MODE["recipes"], diag_btn)
        dg = QGridLayout()
        dg.setSpacing(5)
        self.diag_grid = dg
        self.diag_tiles = {}
        for k, (key_, name) in enumerate((("cpu", "Частота ядра"), ("delay", "delay_ms(1)"), ("avg", "Цикл, сер."),
                                          ("max", "Цикл, макс."), ("loops", "Проходів"), ("usb", "Помилки USB"))):
            t = T.Tile(name, T.TEXT, big=15)
            self.diag_tiles[key_] = t
            dg.addWidget(t, k // 3, k % 3)
        dv.addLayout(dg)
        self.diag_lbl = T.muted("Для чистого виміру вимкни дзеркало на кілька секунд. Розрахунок циклу - 20 мс, "
                                "delay_ms(1) має бути 1000 мкс.", True)
        dv.addWidget(self.diag_lbl)
        left.addWidget(df)
        self.diag_panel, self.screen_left = df, left
        h.addLayout(left, 1)

        # права половина: клавіатура як на приладі
        kf, kv = T.panel("Кнопки приладу", T.MODE["recipes"])
        body = QFrame()
        body.setStyleSheet("QFrame#Body { background:#24272b; border:1px solid #3a3f45; border-radius:18px; }")
        body.setObjectName("Body")
        g = QGridLayout(body)
        self.keypad_grid = g
        g.setContentsMargins(16, 18, 16, 18)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(14)
        key_css = ("QPushButton { background:#33373c; border:1px solid #4a5057; border-radius:9px; color:#f2f4f5;"
                   " font-family:'%s'; font-size:13px; font-weight:bold; padding:2px; }"
                   "QPushButton:hover { background:#3d4248; border-color:#6a727b; }"
                   "QPushButton:pressed { background:#4b5158; }" % T.SANS)

        def key(label, name, hint, w=84, hgt=46, extra=""):
            b = QPushButton(label)
            b.setFixedSize(w, hgt)
            b.setStyleSheet(key_css + extra)
            b.setToolTip("%s - клавіша ПК: %s (на цій вкладці)" % (label.replace("\n", " "), hint))
            b.clicked.connect(lambda _=False, n=name: self.press(n))
            return b

        for c, (label, icon, name, hint) in enumerate(self.PAD_TOP):
            g.addWidget(key("%s\n%s" % (icon, label), name, hint, hgt=54), 0, c, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("CH1", "CH1", "1"), 1, 0, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("AUTO", "AUTO", "A"), 2, 0, Qt.AlignmentFlag.AlignCenter)
        power = QPushButton("⏻")
        power.setFixedSize(54, 54)
        power.setEnabled(False)
        power.setToolTip("Живлення - з ПК не натискається (після вимкнення зв'язок по USB зникне)")
        power.setStyleSheet("QPushButton { background:#2a2d31; border:3px solid #e0393e; border-radius:26px;"
                            " color:#e0393e; font-size:22px; }")
        g.addWidget(power, 3, 0, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("CH2", "CH2", "2"), 1, 3, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("SAVE", "SAVE", "S"), 2, 3, Qt.AlignmentFlag.AlignCenter)
        menu = QPushButton("MENU")
        menu.setFixedSize(56, 56)
        menu.setToolTip("MENU - клавіша ПК: M або Esc (на цій вкладці)")
        menu.setStyleSheet("QPushButton { background:#2a2d31; border:3px solid #f08a24; border-radius:26px;"
                           " color:#f08a24; font-size:12px; font-weight:bold; padding:0; }"
                           "QPushButton:hover { background:#3a2c1e; } QPushButton:pressed { background:#4a3420; }")
        menu.clicked.connect(lambda: self.press("MENU"))
        g.addWidget(menu, 3, 3, Qt.AlignmentFlag.AlignCenter)

        # хрестик у синій рамці, OK у центрі
        pad = QFrame()
        pad.setObjectName("Pad")
        pad.setStyleSheet("QFrame#Pad { background:#1d2024; border:4px solid #3fa0e6; border-radius:26px; }")
        pg = QGridLayout(pad)
        pg.setContentsMargins(8, 8, 8, 8)
        pg.setSpacing(4)
        arrow = ("QPushButton { background:#2c3035; border:1px solid #454b52; border-radius:8px; color:#ffffff;"
                 " font-size:20px; }")
        pg.addWidget(key("▲", "UP", "↑", 112, 40, arrow), 0, 0, 1, 3, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("◀", "LEFT", "←", 38, 72, arrow), 1, 0, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("‖▶", "OK", "Enter", 72, 72,
                         "QPushButton { background:#1f8be0; border:1px solid #6cbcf5; border-radius:10px;"
                         " color:#ffffff; font-size:24px; } QPushButton:hover { background:#2f9cf0; }"),
                     1, 1, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("▶", "RIGHT", "→", 38, 72, arrow), 1, 2, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("▼", "DOWN", "↓", 112, 40, arrow), 2, 0, 1, 3, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(pad, 1, 1, 3, 2, Qt.AlignmentFlag.AlignCenter)
        kv.addStretch(1)
        kv.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
        kv.addStretch(1)
        self.last_key_lbl = QLabel("Останнє: -")
        self.last_key_lbl.setStyleSheet("background:%s; border:1px solid %s; padding:4px 8px; font-family:'%s';"
                                        "font-size:12px;" % (T.WELL, T.BORDER, T.MONO))
        kv.addWidget(self.last_key_lbl)
        self.keys_legend = T.muted("Клавіші ПК (коли відкрита ця вкладка): стрілки, Enter = OK (старт/стоп), M або "
                                   "Esc = MENU, A = AUTO, S = SAVE, 1 / 2 = CH1 / CH2, F1…F4 = MOVE, SELECT, "
                                   "TRIGGER, PRM.\nДовге натискання: Shift + клік або Shift + клавіша.", True)
        kv.addWidget(self.keys_legend)
        self.screen_right = kv
        h.addWidget(kf, 1)
        return tab

    def set_last_key(self, text):
        self.last_key_lbl.setText("Останнє: %s   %s" % (text, time.strftime("%H:%M:%S")))

    def save_screen_png(self):
        img = getattr(self, "last_screen", None)
        if img is None:
            QMessageBox.information(self, "Знімок", "Ще немає кадру - увімкни «Живе дзеркало».")
            return
        path = self.save_path("Зберегти екран приладу", "прилад-%s.png" % time.strftime("%Y%m%d-%H%M%S"),
                              "PNG (*.png)")
        if path and img.scaled(640, 480, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.FastTransformation).save(path):
            self.notify("Збережено знімок екрана: " + path, saved=path)

    def ask_timing(self):
        if self.worker:
            w = self.worker

            def job(dev):
                t = dev.timing()
                if t is not None:
                    p = dev.command("DIAG?").split(",")
                    t["usb_errors"] = int(p[9]) if len(p) > 9 else 0
                w.timing.emit(t)
            w.submit(job)

    def on_timing(self, t):
        if not t:
            self.diag_lbl.setText("Прошивка не повідомляє час циклу (потрібна u10+).")
            return
        if not t["cpu_mhz"]:
            self.diag_lbl.setText("Немає кадрів USB SOF - виміряти не вдалося.")
            return
        d = self.diag_tiles
        d["cpu"].set("%.1f" % t["cpu_mhz"], "МГц")
        d["delay"].set("%d" % t["delay1_us"], "мкс")
        d["avg"].set("%.1f" % t["loop_avg_ms"], "мс")
        d["max"].set("%d" % t["loop_max_ms"], "мс")
        d["loops"].set("%d" % t["loops"])
        d["usb"].set("%d" % t.get("usb_errors", 0))
        ok = abs(t["delay1_us"] - 1000) <= 20 and t["loop_avg_ms"] <= 25
        d["delay"].value.setStyleSheet("color:%s;" % (T.GOOD if abs(t["delay1_us"] - 1000) <= 20 else T.BAD))
        self.diag_lbl.setText("Виміряно о %s. %s" % (time.strftime("%H:%M:%S"),
                                                    "Усе в нормі." if ok else "Є відхилення від розрахунку."))
        Worker.log("цикл приладу: %s" % t)

    # ---------------------------------------------------------------- ports
    def fill_ports(self):
        self.ports.clear()
        for dev, desc in link.find_ports():
            self.ports.addItem("%s: %s" % (dev, desc), dev)

    def auto_pick(self):
        for i in range(self.ports.count()):
            if "OpenScope" in self.ports.itemText(i):
                self.ports.setCurrentIndex(i)

    def set_conn_ui(self, on):
        self.connect_btn.setText("Відключитись" if on else "Підключитись")
        self.connect_btn.setProperty("connected", on)
        self.connect_btn.style().unpolish(self.connect_btn)
        self.connect_btn.style().polish(self.connect_btn)
        self.scope_view.connected = on
        self.scope_view.update()
        if not on:
            self.dev_lbl.setText("")

    def on_info(self, info):
        self.dev_info = info
        parts = info["idn"].split(",")
        fw = info.get("fw") or ""
        self.dev_lbl.setText("FNIRSI 2C23T · %s%s" % (parts[2] if len(parts) > 2 else "", ("  ·  " + fw) if fw else ""))
        self.status_line.set_part(self.status_line.fw, ("FW " + fw.rsplit("-", 1)[-1]) if fw else "")

    def toggle(self):
        if self.worker:
            self.disconnect_dev()
            return
        port = self.ports.currentData()
        if not port:
            self.status_line.showMessage("Порт не вибрано")
            return
        self.worker = Worker(port)
        self.worker.want_screen = self.screen_on.isChecked()
        self.worker.status.connect(self.status_line.showMessage)
        self.worker.info.connect(self.on_info)
        self.worker.dmm.connect(self.on_dmm)
        self.worker.screen.connect(self.on_screen)
        self.worker.scope.connect(self.on_scope)
        self.worker.cfg.connect(self.on_cfg)
        self.worker.gen.connect(self.on_gen)
        self.worker.waves.connect(self.on_waves)
        self.worker.timing.connect(self.on_timing)
        self.worker.devlog.connect(self.on_devlog)
        self.worker.want_log = self.log_on.isChecked()
        self.worker.failed.connect(self.on_failed)
        if self.log_file is None:
            self.open_log_file()
        self.log_line("--- підключення до %s" % port)
        self.worker.start()
        self.set_conn_ui(True)
        name = self.ports.currentText().split(":")[0]
        self.status_line.set_connected(True, name)

    def disconnect_dev(self):
        if self.worker:
            self.worker.running = False
            self.worker.wait(3000)
            self.worker = None
            self.log_line("--- відключено")
        self.set_conn_ui(False)
        self.status_line.set_connected(False)
        self.status_line.showMessage("Не підключено")

    def on_failed(self, msg):
        self.disconnect_dev()
        self.status_line.showMessage("Зв'язок втрачено: " + msg)

    # ---------------------------------------------------------------- slots
    def set_screen_flag(self, on):
        if self.worker:
            self.worker.want_screen = on

    def on_dmm(self, d):
        names = link.DMM_MODE_NAMES
        name = names[d["mode"]] if d["mode"] < len(names) else str(d["mode"])
        if d["mode"] != self.dmm_last_mode:
            if self.dmm_last_mode is not None:
                self.dmm_rel_zero = None
                self.dmm_clear()                     # інший режим - графік і статистику починаємо заново
            self.dmm_last_mode = d["mode"]
        self.dmm_mode_lbl.setText(name)
        self.reading.setText("%s %s" % (d["value"], d["unit"]))
        self.dmm_note.setText("" if d["real"] else "(ще немає виміру)")
        for i, b in enumerate(self.dmm_btns):
            b.setChecked(i == d["mode"])
        if self.dmm_recording and d["real"]:
            now = time.monotonic()
            self.dmm_rec.append((time.strftime("%Y-%m-%d %H:%M:%S"), now - self.dmm_rec_t0, d["value"], d["unit"], name))
            if len(self.dmm_rec) % 10 == 1:
                self.dmm_rec_update()
        try:
            value = float(d["value"])
        except ValueError:
            return                                   # OL, OPEN, ---- тощо
        if not d["real"] or self.dmm_pause.isChecked():
            return
        now = time.monotonic()
        if self.dmm_hist and self.dmm_hist[-1][2] != d["unit"]:
            self.dmm_clear()                         # інша одиниця - починаємо графік заново
        if self.dmm_t0 is None:
            self.dmm_t0 = now
        if self.dmm_rel.isChecked():
            if self.dmm_rel_zero is None:
                self.dmm_rel_zero = value
            value -= self.dmm_rel_zero
            decimals = len(d["value"].split(".")[1]) if "." in d["value"] else 0
            self.reading.setText("Δ %+.*f %s" % (decimals, value, d["unit"]))
        self.dmm_hist.append((now - self.dmm_t0, value, d["unit"]))
        if len(self.dmm_hist) > 20000:
            del self.dmm_hist[:1000]
        vals = [v for _, v, _ in self.dmm_hist]
        u = d["unit"]
        self.dmm_tiles["min"].set("%.5g" % min(vals), u)
        self.dmm_tiles["max"].set("%.5g" % max(vals), u)
        self.dmm_tiles["avg"].set("%.5g" % (sum(vals) / len(vals)), u)
        self.dmm_tiles["n"].set("%d" % len(vals))
        self.dmm_graph.set_points(self.dmm_hist)

    def on_dmm_rel(self, on):
        self.dmm_rel_zero = None
        self.dmm_clear()

    def dmm_clear(self):
        self.dmm_hist = []
        self.dmm_t0 = None
        for t in self.dmm_tiles.values():
            t.set("---")
        self.dmm_graph.set_points([])

    def dmm_save(self):
        if not self.dmm_rec:
            QMessageBox.information(self, "Мультиметр", "Запис порожній - натисни «Почати запис».")
            return
        path = self.save_path("Зберегти запис мультиметра", "мультиметр-%s.csv" % time.strftime("%Y%m%d-%H%M%S"),
                              "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write("datetime,time_s,value,unit,mode\n")
                for when, t, v, u, m in self.dmm_rec:
                    f.write("%s,%.3f,%s,%s,%s\n" % (when, t, v, u, m))
        except OSError as e:
            QMessageBox.warning(self, "Помилка", str(e))
            return
        self.notify("Збережено %d вимірів: %s" % (len(self.dmm_rec), path), saved=path)

    def on_screen(self, data):
        img = QImage(data, link.SCREEN_W, link.SCREEN_H, link.SCREEN_W * 2,
                     QImage.Format.Format_RGB16).copy()
        self.last_screen = img
        self.show_screen()
        if self.worker:
            ms = self.worker.last_frame_ms
            self.frame_lbl.setText("кадр %d мс" % ms)
            self.status_line.set_part(self.status_line.frame, "Кадр %d мс" % ms)
            self.status_line.set_part(self.status_line.errors, "Збоїв %d" % self.worker.total_errors,
                                      T.BAD if self.worker.total_errors else None)

    def show_screen(self):
        img = getattr(self, "last_screen", None)
        if img is None:
            return
        size = self.screen_lbl.size()
        k = min(size.width() / link.SCREEN_W, size.height() / link.SCREEN_H)
        if k >= 1:
            k = int(k)                              # ціле збільшення - чіткі пікселі, як на приладі
        w, h = max(int(link.SCREEN_W * k), 1), max(int(link.SCREEN_H * k), 1)
        self.screen_lbl.setPixmap(QPixmap.fromImage(img).scaled(
            w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
        self.scale_lbl.setText("LCD 320×240 · збільшення ×%s · без згладжування" % (("%d" % k) if k >= 1 else "%.2f" % k))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.apply_compact(self.width() < COMPACT_WIDTH or self.height() < COMPACT_HEIGHT)
        QTimer.singleShot(0, self.show_screen)          # після того, як розкладка змінить розмір дзеркала

    def on_mode(self, idx):
        if self.worker:
            self.worker.submit(lambda dev, m=idx: dev.set_dmm_mode(m))

    LONG_KEYS = ("MOVE", "F2", "F3", "F4", "AUTO", "SAVE", "CH1")

    def press(self, name, long=None):
        if long is None:
            long = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        if long and name in self.LONG_KEYS:
            name += "_LONG"
        self.set_last_key("%s (з ПК)" % name)
        if not self.worker:
            return
        self.worker.submit(lambda dev, n=name: dev.key(n))

    def closeEvent(self, e):
        QApplication.instance().removeEventFilter(self.key_filter)
        self.disconnect_dev()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    T.setup_fonts()
    w = Main()
    w.resize(1366, 768)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
