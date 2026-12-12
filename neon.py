"""La Lanterne visual system: OLED dark & Sepia themes, fonts, autochrome plate, waveform, switches, and Swan icon."""
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

THEMES = {
    "oled": {
        "ground": "#000000",
        "ground_radial": None,
        "plate_base": "#050403",
        "plate_washes": (
            (0.08, 0.12, 180, 120, QColor(160, 120, 170, 77)),
            (0.36, 0.88, 220, 130, QColor(120, 145, 165, 66)),
            (0.66, 0.10, 200, 140, QColor(190, 125, 125, 61)),
            (0.96, 0.78, 240, 150, QColor(135, 150, 100, 61)),
            (0.58, 0.62, 160, 100, QColor(200, 165, 90, 51)),
        ),
        "ink": "#E6D5B0",
        "ink2": "#B5A27E",
        "ink3": "#C9B78F",
        "odette": "#D79BC6",
        "odette2": "#D79BC6",
        "hover": "#EBC3DF",
        "viewer": "#9DB7E0",
        "line": "#4A3F2E",
        "rule": "rgba(230, 213, 176, 0.35)",
        "raise": "#0E0C09",
        "ok": "#9CCB8E",
        "warn": "#E3B062",
        "err": "#EC9488",
        "hover_tint": "rgba(230, 213, 176, 0.07)",
    },
    "sepia": {
        "ground": "#C6B189",
        "ground_radial": ("#CBB790", "#C6B189", "#BFA982"),
        "plate_base": "#D2BF99",
        "plate_washes": (
            (0.08, 0.12, 180, 120, QColor(160, 120, 170, 140)),
            (0.36, 0.88, 220, 130, QColor(120, 145, 165, 128)),
            (0.66, 0.10, 200, 140, QColor(190, 125, 125, 128)),
            (0.96, 0.78, 240, 150, QColor(135, 150, 100, 128)),
            (0.58, 0.62, 160, 100, QColor(200, 165, 90, 128)),
        ),
        "ink": "#2B1E14",
        "ink2": "#4A3828",
        "ink3": "#3A2C20",
        "odette": "#6A2458",
        "odette2": "#5A1C4A",
        "hover": "#4A1840",
        "viewer": "#2B446E",
        "line": "#8E7A58",
        "rule": "rgba(43, 30, 20, 0.35)",
        "raise": "#DCCBA6",
        "ok": "#24481F",
        "warn": "#5E3A06",
        "err": "#7E2418",
        "hover_tint": "rgba(43, 30, 20, 0.06)",
    },
}

DISPLAY_FONT = "Cormorant Garamond"
BODY_FONT = "EB Garamond"
MONO_FONT = "SF Mono"


def load_lantern_fonts(root):
    """Load bundled Cormorant Garamond and EB Garamond TTF fonts into Qt."""
    global DISPLAY_FONT, BODY_FONT
    fonts_dir = Path(root) / "fonts"
    loaded_families = set()
    if fonts_dir.is_dir():
        for ttf in sorted(fonts_dir.glob("*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(ttf))
            if fid >= 0:
                loaded_families.update(QFontDatabase.applicationFontFamilies(fid))
    available = set(QFontDatabase.families()) | loaded_families
    if "Cormorant Garamond" in available:
        DISPLAY_FONT = "Cormorant Garamond"
    elif "Baskerville" in available:
        DISPLAY_FONT = "Baskerville"
    else:
        DISPLAY_FONT = "Georgia"
    if "EB Garamond" in available:
        BODY_FONT = "EB Garamond"
    elif "Baskerville" in available:
        BODY_FONT = "Baskerville"
    else:
        BODY_FONT = "Georgia"
    return DISPLAY_FONT, BODY_FONT


def palette_for(theme_name):
    return THEMES["sepia" if theme_name == "sepia" else "oled"]


def build_stylesheet(theme_name="oled"):
    p = palette_for(theme_name)
    disp = f"'{DISPLAY_FONT}', 'Baskerville', 'Georgia', serif"
    body = f"'{BODY_FONT}', 'Garamond', 'Georgia', serif"
    mono = "'SF Mono', 'Menlo', monospace"
    return f"""
QWidget {{
    background: transparent;
    color: {p['ink']};
    font-family: {body};
    font-size: 17px;
}}
QMainWindow {{
    background: {p['ground']};
}}
QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
    background: transparent;
    border: 0;
}}
QLabel {{
    background: transparent;
}}
QLabel#wordmark {{
    font-family: {disp};
    font-style: italic;
    font-weight: 600;
    font-size: 30px;
    color: {p['ink']};
}}
QLabel#pageTitle {{
    font-family: {disp};
    font-style: italic;
    font-weight: 600;
    font-size: 30px;
    color: {p['ink']};
}}
QLabel#sectionHeading {{
    font-family: {disp};
    font-style: italic;
    font-weight: 600;
    font-size: 24px;
    color: {p['ink']};
}}
QLabel#tonightHeading {{
    font-family: {disp};
    font-style: italic;
    font-weight: 500;
    font-size: 24px;
    color: {p['ink']};
}}
QLabel#microLabel {{
    font-family: {body};
    font-size: 12px;
    font-weight: 500;
    letter-spacing: 1.7px;
    color: {p['ink2']};
}}
QLabel#odetteTag {{
    font-family: {body};
    font-size: 12px;
    font-weight: 500;
    letter-spacing: 1.7px;
    color: {p['odette2']};
}}
QLabel#channelLabel {{
    font-family: {body};
    font-size: 13px;
    letter-spacing: 0.8px;
    color: {p['viewer']};
}}
QLabel#channelOffline {{
    font-family: {body};
    font-size: 13px;
    letter-spacing: 0.8px;
    color: {p['ink2']};
}}
QLabel#italicMuted {{
    font-family: {body};
    font-style: italic;
    font-size: 15px;
    color: {p['ink2']};
}}
QLabel#plateMeta {{
    font-family: {body};
    font-style: italic;
    font-size: 14px;
    color: {p['ink3']};
}}
QLabel#liveQuote {{
    font-family: {disp};
    font-style: italic;
    font-weight: 600;
    font-size: 30px;
    color: {p['ink']};
}}
QLabel#plateQuote {{
    font-family: {disp};
    font-style: italic;
    font-weight: 600;
    font-size: 26px;
    color: {p['ink']};
}}
QLabel#plateQuoteEmpty {{
    font-family: {disp};
    font-style: italic;
    font-weight: 600;
    font-size: 26px;
    color: {p['ink3']};
}}
QLabel#tonightItem {{
    font-family: {disp};
    font-style: italic;
    font-size: 22px;
    color: {p['ink']};
}}
QLabel#monoText {{
    font-family: {mono};
    font-size: 12px;
    color: {p['ink']};
}}
QLabel#monoMuted {{
    font-family: {mono};
    font-size: 12px;
    color: {p['ink2']};
}}
QLabel#monoOk {{
    font-family: {mono};
    font-size: 12px;
    color: {p['ok']};
}}
QLabel#warnBanner {{
    font-family: {body};
    font-size: 12px;
    letter-spacing: 1.5px;
    color: {p['warn']};
}}
QLabel#romanNum {{
    font-family: {disp};
    font-style: italic;
    font-size: 34px;
    color: {p['odette']};
}}
QLabel#noticeStrip {{
    font-family: {body};
    font-style: italic;
    font-size: 14px;
    color: {p['ink2']};
}}
QFrame#headerRule {{
    background: {p['rule']};
    max-height: 1px;
    min-height: 1px;
}}
QFrame#lineRule {{
    background: {p['line']};
    max-height: 1px;
    min-height: 1px;
}}
QFrame#moreMenu {{
    background: {p['raise']};
    border: 1px solid {p['ink']};
    border-radius: 4px;
}}
QFrame#confirmBox {{
    background: transparent;
    border: 1px solid {p['err']};
    border-radius: 4px;
}}
QPushButton {{
    border: 1px solid {p['ink']};
    border-radius: 19px;
    padding: 0 18px;
    min-height: 36px;
    background: transparent;
    color: {p['ink']};
    font-family: {body};
    font-size: 16px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: {p['hover_tint']};
}}
QPushButton:disabled {{
    color: {p['ink2']};
    border-color: {p['line']};
}}
QPushButton#pillPrimary {{
    background: {p['ink']};
    color: {p['raise']};
    border: 1px solid {p['ink']};
    border-radius: 19px;
    padding: 0 18px;
    min-height: 36px;
    font-size: 16px;
    font-weight: 500;
}}
QPushButton#pillPrimary:hover {{
    background: {p['ink3']};
    border-color: {p['ink3']};
}}
QPushButton#pillPrimary:disabled {{
    background: {p['line']};
    border-color: {p['line']};
    color: {p['raise']};
}}
QPushButton#pillPrimaryLarge {{
    background: {p['ink']};
    color: {p['raise']};
    border: 1px solid {p['ink']};
    border-radius: 22px;
    padding: 0 26px;
    min-height: 44px;
    font-size: 18px;
    font-weight: 500;
}}
QPushButton#pillPrimaryLarge:hover {{
    background: {p['ink3']};
    border-color: {p['ink3']};
}}
QPushButton#pillPrimaryLarge:disabled {{
    background: {p['line']};
    border-color: {p['line']};
    color: {p['raise']};
}}
QPushButton#pillDanger {{
    background: transparent;
    color: {p['err']};
    border: 1px solid {p['err']};
    border-radius: 19px;
    padding: 0 18px;
    min-height: 36px;
    font-size: 16px;
    font-weight: 500;
}}
QPushButton#pillDanger:hover {{
    background: {p['hover_tint']};
}}
QPushButton#pillSmall {{
    background: transparent;
    color: {p['ink']};
    border: 1px solid {p['ink']};
    border-radius: 16px;
    padding: 0 14px;
    min-height: 32px;
    max-height: 32px;
    font-size: 15px;
    font-weight: 500;
}}
QPushButton#pillSmall:hover {{
    background: {p['hover_tint']};
}}
QPushButton#pillSmallActive {{
    background: {p['ink']};
    color: {p['raise']};
    border: 1px solid {p['ink']};
    border-radius: 16px;
    padding: 0 14px;
    min-height: 32px;
    max-height: 32px;
    font-size: 15px;
    font-weight: 500;
}}
QPushButton#pillChip {{
    background: {p['raise']};
    color: {p['ink']};
    border: 1px solid {p['line']};
    border-radius: 16px;
    padding: 2px 14px;
    min-height: 30px;
    font-family: {disp};
    font-style: italic;
    font-size: 18px;
}}
QPushButton#pillChip:hover {{
    border-color: {p['ink']};
}}
QPushButton#rehearsalChip {{
    background: {p['raise']};
    color: {p['ink']};
    border: 1px solid {p['line']};
    border-radius: 16px;
    padding: 3px 14px;
    min-height: 30px;
    font-family: {body};
    font-style: italic;
    font-size: 15px;
}}
QPushButton#rehearsalChip:hover {{
    border-color: {p['ink']};
}}
QPushButton#volCircle {{
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    max-height: 32px;
    border-radius: 16px;
    border: 1px solid {p['ink']};
    background: transparent;
    color: {p['ink']};
    padding: 0;
    font-size: 17px;
}}
QPushButton#volCircle:hover {{
    background: {p['hover_tint']};
}}
QPushButton#backLink {{
    border: none;
    border-radius: 0;
    padding: 4px 0;
    min-height: 28px;
    background: transparent;
    color: {p['ink2']};
    font-family: {body};
    font-size: 12.5px;
    font-weight: 500;
    letter-spacing: 1.5px;
    text-align: left;
}}
QPushButton#backLink:hover {{
    color: {p['ink']};
    background: transparent;
}}
QPushButton#inlineLink {{
    border: none;
    border-radius: 0;
    padding: 2px 0;
    min-height: 24px;
    background: transparent;
    color: {p['odette']};
    font-family: {body};
    font-style: italic;
    font-size: 17px;
    text-align: left;
}}
QPushButton#inlineLink:hover {{
    color: {p['hover']};
    background: transparent;
}}
QPushButton#settingsTab {{
    border: none;
    border-bottom: 1px solid transparent;
    border-radius: 0;
    padding: 4px 0;
    min-height: 30px;
    background: transparent;
    color: {p['ink2']};
    font-family: {disp};
    font-style: italic;
    font-size: 21px;
}}
QPushButton#settingsTab:hover {{
    color: {p['ink']};
    background: transparent;
}}
QPushButton#settingsTabActive {{
    border: none;
    border-bottom: 1px solid {p['ink']};
    border-radius: 0;
    padding: 4px 0;
    min-height: 30px;
    background: transparent;
    color: {p['ink']};
    font-family: {disp};
    font-style: italic;
    font-size: 21px;
}}
QPushButton#menuItem {{
    border: none;
    border-radius: 3px;
    padding: 7px 12px;
    min-height: 24px;
    background: transparent;
    color: {p['ink']};
    font-family: {body};
    font-size: 17px;
    font-weight: 500;
    text-align: left;
}}
QPushButton#menuItem:hover {{
    background: {p['hover_tint']};
}}
QPushButton#menuItemMuted {{
    border: none;
    border-radius: 3px;
    padding: 7px 12px;
    min-height: 24px;
    background: transparent;
    color: {p['ink2']};
    font-family: {body};
    font-style: italic;
    font-size: 16px;
    text-align: left;
}}
QPushButton#menuItemMuted:hover {{
    color: {p['ink']};
    background: {p['hover_tint']};
}}
QLineEdit#composer {{
    border: none;
    border-bottom: 1px solid {p['ink']};
    border-radius: 0;
    background: transparent;
    color: {p['ink']};
    padding: 0 2px;
    min-height: 44px;
    font-family: {body};
    font-size: 19px;
    selection-background-color: {p['odette']};
    selection-color: {p['raise']};
}}
QLineEdit#underline {{
    border: none;
    border-bottom: 1px solid {p['ink']};
    border-radius: 0;
    background: transparent;
    color: {p['ink']};
    padding: 0 2px;
    min-height: 40px;
    font-family: {body};
    font-size: 18px;
    selection-background-color: {p['odette']};
    selection-color: {p['raise']};
}}
QComboBox#underline {{
    border: none;
    border-bottom: 1px solid {p['ink']};
    border-radius: 0;
    background: transparent;
    color: {p['ink']};
    padding: 0 2px;
    min-height: 40px;
    font-family: {body};
    font-size: 18px;
}}
QComboBox#underline::drop-down {{
    border: 0;
    width: 22px;
}}
QComboBox#underline QAbstractItemView {{
    background: {p['raise']};
    color: {p['ink']};
    border: 1px solid {p['line']};
    selection-background-color: {p['ink']};
    selection-color: {p['raise']};
    padding: 4px;
}}
QPlainTextEdit#lanternBox {{
    border: 1px solid {p['ink2']};
    border-radius: 4px;
    background: transparent;
    color: {p['ink']};
    padding: 8px 10px;
    font-family: {body};
    font-size: 17px;
    selection-background-color: {p['odette']};
    selection-color: {p['raise']};
}}
QPlainTextEdit#lanternBox:disabled {{
    border-color: {p['line']};
    color: {p['ink2']};
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['line']};
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p['ink2']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    height: 0;
    background: transparent;
}}
QToolTip {{
    background: {p['raise']};
    color: {p['ink']};
    border: 1px solid {p['line']};
    border-radius: 4px;
    padding: 5px 8px;
    font-family: {body};
    font-size: 14px;
}}
QMenu {{
    background: {p['raise']};
    color: {p['ink']};
    border: 1px solid {p['line']};
    border-radius: 4px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 14px;
    border-radius: 3px;
}}
QMenu::item:selected {{
    background: {p['hover_tint']};
}}
"""


STYLE = build_stylesheet("oled")


class LanternCanvas(QWidget):
    """Full-window La Lanterne background: pure OLED black or warm radial parchment sepia."""

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = QRectF(self.rect())
        p = palette_for(self._theme)
        radial = p["ground_radial"]
        if radial is None:
            painter.fillRect(rect, QColor(p["ground"]))
        else:
            cx, cy = rect.width() * 0.50, rect.height() * 0.40
            radius = max(rect.width(), rect.height()) * 0.85
            grad = QRadialGradient(QPointF(cx, cy), max(1.0, radius))
            grad.setColorAt(0.0, QColor(radial[0]))
            grad.setColorAt(0.70, QColor(radial[1]))
            grad.setColorAt(1.0, QColor(radial[2]))
            painter.fillRect(rect, grad)
        painter.end()


class AutochromePlate(QFrame):
    """Signature La Lanterne 5-wash luminous autochrome plate for Odette's live voice/replies."""

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p = palette_for(self._theme)

        path = QPainterPath()
        path.addRoundedRect(rect, 4.0, 4.0)
        painter.save()
        painter.setClipPath(path)

        # Base plate tone
        painter.fillRect(rect, QColor(p["plate_base"]))

        # Five elliptical autochrome watercolor washes
        w, h = max(1.0, rect.width()), max(1.0, rect.height())
        for fx, fy, rx, ry, color in p["plate_washes"]:
            painter.save()
            cx, cy = rect.left() + w * fx, rect.top() + h * fy
            scale_x = rx / max(1.0, float(ry))
            painter.translate(cx, cy)
            painter.scale(scale_x, 1.0)
            grad = QRadialGradient(QPointF(0.0, 0.0), float(ry))
            grad.setColorAt(0.0, color)
            transparent = QColor(color.red(), color.green(), color.blue(), 0)
            grad.setColorAt(0.72, transparent)
            grad.setColorAt(1.0, transparent)
            painter.fillRect(QRectF(-ry, -ry, ry * 2.0, ry * 2.0), grad)
            painter.restore()

        painter.restore()
        painter.setPen(QPen(QColor(p["line"]), 1.0))
        painter.drawPath(path)
        painter.end()


class WaveformWidget(QWidget):
    """18-bar animated La Lanterne phonetic waveform."""

    BAR_HEIGHTS = (8, 16, 24, 12, 30, 18, 10, 26, 32, 20, 12, 22, 28, 14, 8, 18, 26, 14)
    BAR_PHASES = (0.1, 0.5, 0.9, 0.3, 0.7, 1.1, 0.2, 0.6, 1.0, 0.4, 0.8, 0.15, 0.55, 0.95, 0.35, 0.75, 1.15, 0.25)

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._running = False
        self._muted = False
        self._phase = 0.0
        self.setFixedSize(18 * 4 + 17 * 4, 34)
        self._timer = QTimer(self)
        self._timer.setInterval(55)
        self._timer.timeout.connect(self._tick)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_state(self, running=False, muted=False):
        self._running = bool(running) and not bool(muted)
        self._muted = bool(muted)
        if self._running:
            if not self._timer.isActive():
                self._timer.start()
        else:
            if self._timer.isActive():
                self._timer.stop()
        self.update()

    def _tick(self):
        self._phase += 0.22
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._theme)
        color = QColor(p["ink2"] if (self._muted or not self._running) else p["odette2"])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        mid_y = self.height() / 2.0
        for i, max_h in enumerate(self.BAR_HEIGHTS):
            if self._running:
                wave = 0.5 + 0.5 * math.sin(self._phase + self.BAR_PHASES[i] * math.tau / 1.3)
                scale = 0.30 + 0.70 * wave
            else:
                scale = 0.42 if not self._muted else 0.30
            bh = max(3.0, max_h * scale)
            x = i * 8.0
            y = mid_y - bh / 2.0
            painter.drawRoundedRect(QRectF(x, y, 4.0, bh), 2.0, 2.0)
        painter.end()


class LanternSwitch(QAbstractButton):
    """Exact 42x24 La Lanterne pill toggle switch (compatible with QCheckBox API)."""

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setCheckable(True)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def sizeHint(self):
        return QSize(42, 24)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._theme)
        checked = self.isChecked()
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        bg = QColor(p["ink"]) if checked else QColor(0, 0, 0, 0)
        bd = QColor(p["ink"] if checked else p["ink2"])
        knob = QColor(p["raise"] if checked else p["ink2"])
        if not self.isEnabled():
            bd = QColor(p["line"])
            knob = QColor(p["line"])
            if checked:
                bg = QColor(p["line"])
                knob = QColor(p["raise"])
        painter.setPen(QPen(bd, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 12.0, 12.0)
        kx = 20.0 if checked else 3.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(knob)
        painter.drawEllipse(QRectF(kx, 3.0, 18.0, 18.0))
        painter.end()


class FleuronDivider(QWidget):
    """Centered 64x10 editorial diamond fleuron rule (──◇──)."""

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setFixedSize(64, 12)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._theme)
        pen = QPen(QColor(p["ink"]), 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(2, 6), QPointF(24, 6))
        painter.drawLine(QPointF(40, 6), QPointF(62, 6))
        diamond = QPainterPath()
        diamond.moveTo(28, 6)
        diamond.lineTo(32, 3)
        diamond.lineTo(36, 6)
        diamond.lineTo(32, 9)
        diamond.closeSubpath()
        painter.drawPath(diamond)
        painter.end()


class DotButton(QPushButton):
    """Clickable header/status dot + tracked uppercase label (e.g., ● LISTENING)."""

    def __init__(self, label="LISTENING", color_key="ok", theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._color_key = color_key
        self._text = label
        self.setFlat(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QPushButton { border: none; background: transparent; padding: 4px 0; }")
        self.setMinimumHeight(26)
        self._sync_width()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def setText(self, text):
        self._text = str(text)
        self._sync_width()
        self.update()

    def text(self):
        return self._text

    def set_color_key(self, key):
        self._color_key = key
        self.update()

    def _sync_width(self):
        self.setMinimumWidth(max(115, len(self._text) * 9 + 24))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._theme)
        color = QColor(p.get(self._color_key, p["ink2"]))
        cy = self.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QRectF(0.0, cy - 3.5, 7.0, 7.0))
        font = QFont(BODY_FONT, 12)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QRectF(15.0, 0.0, self.width() - 15.0, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text.upper())
        painter.end()


class MoreButton(QPushButton):
    """Circular 36x36 header button with three horizontal dots."""

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setFixedSize(36, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("More")

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._theme)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor(p["line"]), 1.0))
        painter.setBrush(QColor(p["hover_tint"]) if self.underMouse() else Qt.BrushStyle.NoBrush)
        painter.drawEllipse(rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p["ink"]))
        cy = self.height() / 2.0
        for dx in (-6.0, 0.0, 6.0):
            painter.drawEllipse(QRectF(self.width() / 2.0 + dx - 1.5, cy - 1.5, 3.0, 3.0))
        painter.end()


class MicHoldButton(QPushButton):
    """Circular 46x46 push-to-talk microphone button."""

    def __init__(self, theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._holding = False
        self.setFixedSize(46, 46)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Hold to talk (⌃ ⌥ Space)")

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_holding(self, holding):
        self._holding = bool(holding)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._theme)
        bg = QColor(p["odette2"] if (self._holding or self.isDown()) else p["ink"])
        fg = QColor(p["raise"])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawEllipse(QRectF(0.0, 0.0, self.width(), self.height()))

        # Draw crisp 20x20 centered microphone icon
        ox = (self.width() - 20.0) / 2.0
        oy = (self.height() - 20.0) / 2.0
        pen = QPen(fg, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(ox + 7.0, oy + 2.0, 6.0, 10.0), 3.0, 3.0)
        arc_rect = QRectF(ox + 4.0, oy + 3.5, 12.0, 12.0)
        painter.drawArc(arc_rect, 180 * 16, 180 * 16)
        painter.drawLine(QPointF(ox + 10.0, oy + 15.5), QPointF(ox + 10.0, oy + 18.0))
        painter.end()


class MenuEntryButton(QFrame):
    """Two-line editorial More-menu row (Title + italic subtitle)."""

    clicked = Signal()

    def __init__(self, title, subtitle="", theme="oled", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        from PySide6.QtWidgets import QVBoxLayout
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 8, 12, 8)
        col.setSpacing(2)
        self._title = QLabel(title)
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        col.addWidget(self._title)
        self._sub = None
        if subtitle:
            self._sub = QLabel(subtitle)
            self._sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            col.addWidget(self._sub)
        self.set_theme(theme)

    def set_theme(self, theme):
        self._theme = theme
        p = palette_for(theme)
        bg = p["hover_tint"] if self._hovered else "transparent"
        self.setStyleSheet(f"QFrame {{ background: {bg}; border: none; border-radius: 3px; }}")
        self._title.setStyleSheet(
            f"font-family: '{BODY_FONT}', 'Georgia', serif; font-size: 17px; font-weight: 500; color: {p['ink']}; background: transparent;"
        )
        if self._sub is not None:
            self._sub.setStyleSheet(
                f"font-family: '{BODY_FONT}', 'Georgia', serif; font-size: 14.5px; font-style: italic; color: {p['ink2']}; background: transparent;"
            )

    def enterEvent(self, event):
        self._hovered = True
        self.set_theme(self._theme)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.set_theme(self._theme)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ProductionRowButton(QFrame):
    """Full-width La Lanterne Production action row (title + italic sub on left, italic cue on right)."""

    clicked = Signal()

    def __init__(self, label, subtitle, cue="", theme="oled", parent=None):
        super().__init__(parent)
        self.setObjectName("prodRow")
        self._theme = theme
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 12, 4, 12)
        lay.setSpacing(16)
        from PySide6.QtWidgets import QVBoxLayout
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(3)
        self._title = QLabel(label)
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        left.addWidget(self._title)
        self._sub = QLabel(subtitle)
        self._sub.setWordWrap(True)
        self._sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        left.addWidget(self._sub)
        lay.addLayout(left, 1)
        self._cue = QLabel(cue)
        self._cue.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._cue.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self._cue, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_theme(theme)

    def set_theme(self, theme):
        self._theme = theme
        p = palette_for(theme)
        bg = p["hover_tint"] if self._hovered else "transparent"
        self.setStyleSheet(
            f"QFrame#prodRow {{ border: none; border-bottom: 1px solid {p['line']}; border-radius: 0; background: {bg}; }}"
        )
        self._title.setStyleSheet(
            f"border: none; font-family: '{BODY_FONT}', 'Georgia', serif; font-size: 20px; font-weight: 500; color: {p['ink']}; background: transparent;"
        )
        self._sub.setStyleSheet(
            f"border: none; font-family: '{BODY_FONT}', 'Georgia', serif; font-size: 15.5px; font-style: italic; color: {p['ink2']}; background: transparent;"
        )
        self._cue.setStyleSheet(
            f"border: none; font-family: '{DISPLAY_FONT}', 'Baskerville', 'Georgia', serif; "
            f"font-style: italic; font-size: 19px; color: {p['odette']}; background: transparent;"
        )

    def enterEvent(self, event):
        self._hovered = True
        self.set_theme(self._theme)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.set_theme(self._theme)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def create_swan_icon():
    """Render a crisp high-DPI macOS template Swan silhouette for the menu bar."""
    size = 44  # 22pt @ 2x Retina
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    swan = QPainterPath()
    swan.moveTo(35.5, 12.2)
    swan.cubicTo(33.2, 10.6, 30.8, 7.6, 27.2, 7.8)
    swan.cubicTo(22.5, 8.0, 21.8, 13.8, 24.4, 18.0)
    swan.cubicTo(26.2, 20.8, 23.0, 22.8, 18.8, 20.6)
    swan.cubicTo(14.5, 18.2, 9.2, 18.6, 6.2, 22.8)
    swan.cubicTo(9.4, 23.2, 10.6, 25.0, 7.8, 28.4)
    swan.cubicTo(12.2, 31.8, 22.5, 32.4, 29.8, 29.6)
    swan.cubicTo(34.0, 28.0, 34.8, 22.6, 30.2, 18.4)
    swan.cubicTo(27.2, 15.6, 26.8, 12.2, 29.0, 11.8)
    swan.cubicTo(31.2, 11.5, 33.4, 13.2, 35.5, 12.2)
    swan.closeSubpath()

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 255))
    painter.drawPath(swan)

    ripple = QPen(QColor(0, 0, 0, 255), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(ripple)
    painter.drawLine(QPointF(10.0, 35.8), QPointF(33.5, 35.8))
    painter.end()

    pix.setDevicePixelRatio(2.0)
    icon = QIcon(pix)
    icon.setIsMask(True)
    return icon
