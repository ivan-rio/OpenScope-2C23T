"""Єдиний «дизайн-код» програми OpenScope 2C23T (за макетами Stitch, Дизайн_Stitch/3_від_Stitch).

Тут усі кольори, шрифти, розміри і стилі QSS, а також спільні віджети (сегментний перемикач,
плитка вимірювання, заголовок панелі, бейдж). Вкладки програми не задають власних кольорів -
лише беруть їх звідси, тож вигляд змінюється в одному місці.

Шрифти: JetBrains Mono (числа) та Inter (текст), якщо вони встановлені або лежать у папці fonts/
поруч із програмою (*.ttf). Інакше - найближчі системні: Cascadia Mono / Consolas / DejaVu Sans Mono
і Segoe UI / DejaVu Sans.
"""
import glob
import os
import tempfile

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)

# --- кольори -----------------------------------------------------------------
CANVAS = "#02090b"        # осцилограма, графіки, дзеркало
WINDOW = "#0b161a"        # тло вікна, смуги
PANEL = "#112026"         # панелі
CONTROL = "#162830"       # кнопки, поля
WELL = "#061014"          # «колодязі» вимірювань, поля вводу
BORDER = "#1c2f37"
BORDER_STRONG = "#2d444e"
GRID = "#1c2f37"
GRID_MID = "#3d535c"
TEXT = "#c9d7dc"
TEXT_BRIGHT = "#e6eff2"
MUTED = "#8aa1aa"         # приглушений, але читабельний на панелях
FAINT = "#5d747d"         # лише для другорядних підписів на графіках

CH = ["#ffc52b", "#2fd0f0"]                     # CH1 жовтий, CH2 бірюзовий - лише для каналів
CH_DIM = ["#2d2611", "#0f2b33"]                 # тло вибраних кнопок каналів
GOOD = "#34d17a"
GOOD_DIM = "#0c261a"
BAD = "#ff4d4d"
BAD_DIM = "#2b1414"
ACCENT = "#ff6a4d"                              # дії, попередження
WARN = "#ffb347"

MODE = {                                        # кольори режимів як на приладі
    "scope": "#749aff",
    "recipes": "#ff7e5c",
    "dmm": "#2bca86",
    "gen": "#b276ff",
    "screen": "#8aa1aa",
    "log": "#8aa1aa",
}

# --- шрифти ------------------------------------------------------------------
MONO = "DejaVu Sans Mono"
SANS = "DejaVu Sans"
_MONO_CHOICES = ["JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Liberation Mono"]
_SANS_CHOICES = ["Inter", "Segoe UI", "DejaVu Sans", "Liberation Sans"]


def setup_fonts():
    """Завантажує шрифти з папки fonts/ (якщо є) і вибирає найкращі доступні. Викликати після QApplication."""
    global MONO, SANS
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    for path in glob.glob(os.path.join(here, "*.ttf")) + glob.glob(os.path.join(here, "*.otf")):
        QFontDatabase.addApplicationFont(path)
    have = set(QFontDatabase.families())
    MONO = next((f for f in _MONO_CHOICES if f in have), MONO)
    SANS = next((f for f in _SANS_CHOICES if f in have), SANS)
    from PyQt6.QtWidgets import QApplication
    QApplication.setFont(sans(12))


ASSETS = os.path.join(tempfile.gettempdir(), "openscope-theme")


def _assets():
    """Маленькі SVG-стрілки для списків і числових полів (QSS малює підконтроли лише картинками)."""
    os.makedirs(ASSETS, exist_ok=True)
    shapes = {"down": "M1,2 L9,2 L5,7 Z", "up": "M1,7 L9,7 L5,2 Z"}
    for name, d in shapes.items():
        for suffix, color in (("", MUTED), ("_off", FAINT)):
            path = os.path.join(ASSETS, name + suffix + ".svg")
            if not os.path.exists(path):
                with open(path, "w", encoding="utf-8") as f:
                    f.write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="9" viewBox="0 0 10 9">'
                            '<path d="%s" fill="%s"/></svg>' % (d, color))
    return ASSETS.replace("\\", "/")


def mono(size=11, bold=False):
    f = QFont(MONO)
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def sans(size=12, bold=False):
    f = QFont(SANS)
    f.setPixelSize(size)
    f.setBold(bold)
    return f


# --- стилі QSS ---------------------------------------------------------------
def stylesheet():
    t = dict(canvas=CANVAS, window=WINDOW, panel=PANEL, control=CONTROL, well=WELL, border=BORDER,
             strong=BORDER_STRONG, mid=GRID_MID, text=TEXT, bright=TEXT_BRIGHT, muted=MUTED, faint=FAINT,
             good=GOOD, good_dim=GOOD_DIM, bad=BAD, bad_dim=BAD_DIM, accent=ACCENT, warn=WARN,
             mono=MONO, sans=SANS, scope=MODE["scope"], img=_assets())
    return """
QWidget { background:%(window)s; color:%(text)s; }
QMainWindow { background:%(window)s; }
QToolTip { background:%(control)s; color:%(text)s; border:1px solid %(strong)s; padding:4px; }

/* панелі */
QFrame#Panel { background:%(panel)s; border:1px solid %(border)s; border-radius:3px; }
QFrame#Panel QLabel, QFrame#Panel QWidget#Plain { background:transparent; }
QFrame#Well { background:%(well)s; border:1px solid %(border)s; border-radius:2px; }
QFrame#Well QLabel { background:transparent; border:0; }
QFrame#Bar { background:%(window)s; border:0; border-bottom:1px solid %(border)s; }
QFrame#Bar QLabel { background:transparent; }
QFrame#StatusLine { background:transparent; border:0; }
QFrame#StatusLine QLabel { background:transparent; font-family:"%(mono)s"; font-size:11px; color:%(muted)s; }
QFrame#Callout { background:%(well)s; border:0; border-left:3px solid %(muted)s; border-radius:0; }
QFrame#Callout QLabel { background:transparent; }
QLabel#PanelTitle { font-family:"%(mono)s"; font-size:12px; font-weight:bold; color:%(bright)s;
                    letter-spacing:1px; background:transparent; }
QLabel#Muted { color:%(muted)s; background:transparent; }
QLabel#FieldLabel { color:%(muted)s; font-size:11px; background:transparent; }
QLabel#Value { font-family:"%(mono)s"; font-size:12px; font-weight:bold; background:transparent; }

/* вкладки */
QTabWidget::pane { border:0; background:%(window)s; }
QTabBar { background:%(window)s; }
QTabBar::tab { background:%(well)s; color:%(text)s; padding:10px 22px 10px 16px; border:1px solid %(border)s;
               border-bottom:0; margin-right:3px; font-size:15px; font-weight:bold;
               border-top-left-radius:4px; border-top-right-radius:4px; }
QTabBar::tab:selected { background:%(panel)s; color:%(bright)s; border-color:%(strong)s; }
QTabBar::tab:hover:!selected { background:%(control)s; color:%(bright)s; }
QTabWidget#SubTabs QTabBar::tab { padding:5px 10px; font-size:12px; font-weight:normal; border-radius:3px; }
QFrame#Footer { background:%(well)s; border:0; border-top:1px solid %(strong)s; }
QFrame#Footer QLabel { background:transparent; }

/* кнопки */
QPushButton { background:%(control)s; border:1px solid %(strong)s; border-radius:3px; color:%(text)s;
              padding:5px 10px; }
QPushButton:hover { background:%(border)s; border-color:%(mid)s; }
QPushButton:pressed { background:%(window)s; }
QPushButton:disabled { color:%(faint)s; border-color:%(border)s; background:%(window)s; }
QPushButton:checked { background:#1c2b45; border-color:%(scope)s; color:%(bright)s; }
QPushButton#Primary { background:#3a1d14; border-color:%(accent)s; color:#ffd2c6; font-weight:bold;
                      padding:6px 16px; }
QPushButton#Primary:hover { background:#4a2418; }
QPushButton#Danger { background:%(bad_dim)s; border-color:#7a2a2a; color:%(bad)s; }
QPushButton#Danger:hover { border-color:%(bad)s; }
QPushButton#Run { background:%(good_dim)s; border-color:%(good)s; color:%(good)s; font-family:"%(mono)s";
                  font-weight:bold; }
QPushButton#Run[stopped="true"] { background:%(bad_dim)s; border-color:%(bad)s; color:%(bad)s; }
QPushButton#Tool { padding:4px 8px; }
QPushButton#Connect[connected="true"] { background:%(bad_dim)s; border-color:#7a2a2a; color:%(bad)s; }

/* сегменти */
QPushButton#Seg { background:%(well)s; border:1px solid %(border)s; border-radius:0; padding:3px 6px;
                  color:%(muted)s; font-family:"%(mono)s"; font-size:11px; }
QPushButton#Seg:hover { color:%(text)s; border-color:%(strong)s; }
QPushButton#Seg:checked { background:%(control)s; color:%(bright)s; border-color:%(mid)s; font-weight:bold; }
QPushButton#Seg[first="true"] { border-top-left-radius:3px; border-bottom-left-radius:3px; }
QPushButton#Seg[last="true"] { border-top-right-radius:3px; border-bottom-right-radius:3px; }

/* поля */
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background:%(well)s; border:1px solid %(border)s; border-radius:3px; padding:2px 6px; min-height:20px;
    font-family:"%(mono)s"; font-size:12px; color:%(text)s; selection-background-color:#24406a; }
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { border-color:%(strong)s; }
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus { border-color:%(scope)s; }
QComboBox::drop-down { border:0; width:20px; }
QComboBox::down-arrow { image:url(%(img)s/down.svg); width:10px; height:9px; }
QComboBox::down-arrow:disabled { image:url(%(img)s/down_off.svg); }
QComboBox QAbstractItemView { background:%(panel)s; border:1px solid %(strong)s; color:%(text)s;
                              selection-background-color:%(control)s; selection-color:%(bright)s; outline:0; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    width:16px; border:0; background:transparent; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image:url(%(img)s/up.svg); width:10px; height:9px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image:url(%(img)s/down.svg); width:10px; height:9px; }
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled { image:url(%(img)s/up_off.svg); }
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled { image:url(%(img)s/down_off.svg); }
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { color:%(faint)s; background:%(window)s; }

/* повзунки */
QSlider::groove:horizontal { height:4px; background:%(border)s; border-radius:2px; }
QSlider::handle:horizontal { width:10px; height:14px; margin:-6px 0; background:%(mid)s;
                             border:1px solid %(muted)s; border-radius:2px; }
QSlider::handle:horizontal:hover { background:%(muted)s; }
QSlider::sub-page:horizontal { background:%(strong)s; border-radius:2px; }

/* прапорці */
QCheckBox { spacing:8px; background:transparent; min-height:20px; }
QCheckBox::indicator { width:14px; height:14px; border:2px solid #9fb3bb; background:%(well)s; border-radius:3px; }
QCheckBox::indicator:hover { border-color:%(bright)s; }
QCheckBox::indicator:checked { background:%(good)s; border-color:%(good)s; }
QCheckBox::indicator:disabled { border-color:%(strong)s; }

/* списки, текст */
QTreeWidget, QListWidget { background:%(panel)s; border:1px solid %(border)s; border-radius:3px; outline:0;
                           font-size:12px; }
QTreeWidget::item { padding:4px 2px; border:0; }
QTreeWidget::item:hover { background:%(control)s; }
QTreeWidget::item:selected { background:#1f2d22; color:%(bright)s; }
QPlainTextEdit, QTextEdit { background:%(canvas)s; border:1px solid %(border)s; border-radius:3px;
                            font-family:"%(mono)s"; font-size:11px; color:%(text)s; }
QScrollArea { border:0; background:transparent; }
QScrollArea > QWidget > QWidget { background:transparent; }
QScrollBar:vertical { background:%(window)s; width:10px; margin:0; }
QScrollBar::handle:vertical { background:%(strong)s; min-height:30px; border-radius:4px; }
QScrollBar:horizontal { background:%(window)s; height:10px; margin:0; }
QScrollBar::handle:horizontal { background:%(strong)s; min-width:30px; border-radius:4px; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:none; }
QMessageBox, QInputDialog, QFileDialog { background:%(panel)s; }
""" % t


# --- спільні віджети ---------------------------------------------------------
def panel(title=None, accent=None, right=None):
    """Панель з заголовком у стилі приладу. Повертає (frame, layout вмісту)."""
    f = QFrame()
    f.setObjectName("Panel")
    v = QVBoxLayout(f)
    v.setContentsMargins(10, 8, 10, 10)
    v.setSpacing(6)
    if title is not None:
        head = QHBoxLayout()
        head.setSpacing(6)
        if accent:
            mark = QFrame()
            mark.setFixedSize(3, 14)
            mark.setStyleSheet("background:%s; border:0;" % accent)
            head.addWidget(mark)
        lbl = QLabel(title.upper())
        lbl.setObjectName("PanelTitle")
        if accent:
            lbl.setStyleSheet("color:%s;" % accent)
        head.addWidget(lbl)
        head.addStretch(1)
        if right is not None:
            for w in (right if isinstance(right, (list, tuple)) else [right]):
                head.addWidget(w)
        v.addLayout(head)
        f.title_label = lbl
    return f, v


def field_label(text):
    lbl = QLabel(text)
    lbl.setObjectName("FieldLabel")
    return lbl


def muted(text, wrap=False):
    lbl = QLabel(text)
    lbl.setObjectName("Muted")
    lbl.setWordWrap(wrap)
    return lbl


def open_folder(path):
    """Відкриває теку у файловому менеджері (для файлу - теку, де він лежить)."""
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    if folder:
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))


def folder_button(get_path, text="Відкрити теку"):
    """Кнопка з іконкою теки. get_path - рядок або функція, що повертає шлях (або порожній рядок)."""
    from PyQt6.QtWidgets import QApplication, QStyle
    b = QPushButton(text)
    b.setIcon(QApplication.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
    b.setToolTip("Відкрити теку у файловому менеджері")
    b.clicked.connect(lambda: open_folder(get_path() if callable(get_path) else get_path))
    return b


def dot_icon(color, size=10):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


class Segmented(QWidget):
    """Сегментний перемикач (як 1X | 10X). Інтерфейс як у QComboBox: currentIndex / setCurrentIndex /
    сигнал activated(int) - тож решта коду не відрізняє його від списку."""
    activated = pyqtSignal(int)

    def __init__(self, items, color=None, colors=None):
        super().__init__()
        self.setObjectName("Plain")
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = []
        for i, text in enumerate(items):
            b = QPushButton(text)
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setProperty("first", i == 0)
            b.setProperty("last", i == len(items) - 1)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            c = (colors[i] if colors else color)
            if c:
                dim = CH_DIM[CH.index(c)] if c in CH else CONTROL
                b.setStyleSheet("QPushButton#Seg:checked { color:%s; border-color:%s; background:%s; }"
                                % (c, c, dim))
            self.group.addButton(b, i)
            h.addWidget(b)
            self.buttons.append(b)
        self.buttons[0].setChecked(True)
        self.group.idClicked.connect(self._clicked)

    def _clicked(self, i):
        if not self.signalsBlocked():
            self.activated.emit(i)

    def currentIndex(self):
        return self.group.checkedId()

    def setCurrentIndex(self, i):
        if 0 <= i < len(self.buttons):
            self.buttons[i].setChecked(True)

    def currentText(self):
        i = self.currentIndex()
        return self.buttons[i].text() if i >= 0 else ""


class Tile(QFrame):
    """Плитка вимірювання: підпис, велике число, одиниця (як на приладі)."""

    def __init__(self, label, color=TEXT, big=22, note=None):
        super().__init__()
        self.setObjectName("Well")
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 4, 8, 5)
        v.setSpacing(0)
        head = QHBoxLayout()
        self.full_label = label
        self.label = QLabel(label)
        self.label.setStyleSheet("color:%s; font-size:11px;" % MUTED)
        head.addWidget(self.label)
        head.addStretch(1)
        if note:
            n = QLabel(note)
            n.setStyleSheet("color:%s; font-size:10px; font-family:'%s';" % (FAINT, MONO))
            n.setToolTip("Пораховано програмою з буфера, а не приладом")
            head.addWidget(n)
        v.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.value = QLabel("---")
        self.value.setFont(mono(big, True))
        self.value.setStyleSheet("color:%s;" % color)
        self.unit = QLabel("")
        self.unit.setFont(mono(max(10, big // 2)))
        self.unit.setStyleSheet("color:%s;" % MUTED)
        row.addWidget(self.value)
        row.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch(1)
        v.addLayout(row)

    def set(self, value, unit=""):
        self.value.setText(value)
        self.unit.setText(unit)

    def set_big(self, big):
        self.value.setFont(mono(big, True))
        self.unit.setFont(mono(max(10, big // 2)))


class Badge(QLabel):
    """Бейдж стану: ok=True зелений ✔, False червоний ✘, None сірий."""

    def __init__(self, text=""):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_state(None, text)

    def set_state(self, ok, text):
        fg, bg = (MUTED, WELL) if ok is None else ((GOOD, GOOD_DIM) if ok else (BAD, BAD_DIM))
        mark = "" if ok is None else ("✔ " if ok else "✘ ")
        self.setText(mark + text)
        self.setStyleSheet("color:%s; background:%s; border:1px solid %s; border-radius:2px; padding:2px 8px;"
                           "font-family:'%s'; font-size:11px; font-weight:bold;" % (fg, bg, fg, MONO))


def si(value, unit, digits=4):
    """Число з префіксом: 0.038 В -> ('38.0', 'мВ'). Одиниці українською."""
    a = abs(value)
    if a == 0:
        return "0", unit
    for lim, k, pre in ((1e6, 1e-6, "М"), (1e3, 1e-3, "к"), (1, 1, ""), (1e-3, 1e3, "м"), (1e-6, 1e6, "мк")):
        if a >= lim or lim == 1e-6:
            txt = "%.*g" % (digits, value * k)
            if "e" in txt:
                txt = "%.0f" % (value * k)
            return txt, pre + unit
    return "%g" % value, unit
