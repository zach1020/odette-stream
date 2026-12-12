"""Apple-inspired Liquid Glass styling, translucent backdrop, and vector Swan menu bar icon."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

STYLE = """
QWidget {
    background: transparent;
    color: #f4f7fb;
    font: 14px -apple-system, 'SF Pro Text', 'Helvetica Neue', sans-serif;
}
QMainWindow {
    background: #090d14;
}
QScrollArea, QScrollArea > QWidget > QWidget, QTabWidget::pane {
    background: transparent;
    border: 0;
}
QFrame#glassCard {
    background: rgba(255, 255, 255, 0.065);
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-top: 1px solid rgba(255, 255, 255, 0.28);
    border-radius: 18px;
}
QLabel {
    background: transparent;
}
QLabel#brand {
    font: italic 600 36px 'Baskerville', 'Georgia';
    color: #fff6fb;
    letter-spacing: 0.4px;
}
QLabel#subtitle {
    color: rgba(226, 234, 246, 0.72);
    font-size: 13px;
}
QLabel#listen {
    background: rgba(116, 255, 178, 0.12);
    border: 1px solid rgba(128, 255, 192, 0.34);
    border-radius: 13px;
    color: #9effc8;
    font: 600 12px 'SF Mono', 'Menlo', monospace;
    padding: 6px 12px;
}
QLabel#output {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 255, 255, 0.11),
        stop:0.55 rgba(170, 215, 255, 0.07),
        stop:1 rgba(255, 150, 210, 0.09));
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-top: 1px solid rgba(255, 255, 255, 0.36);
    border-radius: 16px;
    padding: 16px 18px;
    color: #f7fbff;
    font-size: 17px;
}
QTabBar {
    background: rgba(255, 255, 255, 0.055);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 14px;
}
QTabBar::tab {
    background: transparent;
    color: rgba(226, 234, 246, 0.72);
    padding: 8px 16px;
    margin: 3px;
    border-radius: 11px;
    font-weight: 500;
}
QTabBar::tab:selected {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.22),
        stop:1 rgba(255, 255, 255, 0.11));
    border: 1px solid rgba(255, 255, 255, 0.28);
    color: #ffffff;
    font-weight: 600;
}
QTabBar::tab:hover:!selected {
    background: rgba(255, 255, 255, 0.09);
    color: #ffffff;
}
QPushButton {
    min-height: 20px;
    padding: 8px 14px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.13),
        stop:1 rgba(255, 255, 255, 0.06));
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-top: 1px solid rgba(255, 255, 255, 0.30);
    border-radius: 12px;
    text-align: center;
    color: #f4f7fb;
    font-weight: 500;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.22),
        stop:1 rgba(255, 255, 255, 0.11));
    border: 1px solid rgba(255, 255, 255, 0.34);
    color: #ffffff;
}
QPushButton:pressed {
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.22);
}
QPushButton:disabled {
    color: rgba(255, 255, 255, 0.35);
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#talk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 118, 198, 0.26),
        stop:0.5 rgba(162, 196, 255, 0.20),
        stop:1 rgba(114, 255, 192, 0.20));
    color: #ffffff;
    border: 1px solid rgba(255, 255, 255, 0.34);
    border-top: 1px solid rgba(255, 255, 255, 0.52);
    border-radius: 16px;
    font-weight: 650;
    font-size: 16px;
    padding: 13px 18px;
}
QPushButton#talk:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 118, 198, 0.38),
        stop:0.5 rgba(162, 196, 255, 0.28),
        stop:1 rgba(114, 255, 192, 0.30));
}
QPushButton#talk:pressed {
    background: rgba(114, 255, 192, 0.32);
    border: 1px solid rgba(146, 255, 206, 0.72);
    color: #ffffff;
}
QLineEdit, QPlainTextEdit, QListWidget, QComboBox {
    background: rgba(14, 19, 28, 0.52);
    color: #f4f7fb;
    padding: 8px 11px;
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 12px;
    selection-background-color: rgba(255, 118, 198, 0.42);
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border: 1px solid rgba(154, 224, 255, 0.65);
    background: rgba(18, 25, 38, 0.68);
}
QComboBox::drop-down {
    border: 0;
    width: 24px;
}
QComboBox QAbstractItemView {
    background: #131924;
    color: #f4f7fb;
    border: 1px solid rgba(255, 255, 255, 0.20);
    border-radius: 10px;
    selection-background-color: rgba(255, 118, 198, 0.34);
    padding: 4px;
}
QListWidget::item {
    padding: 6px 8px;
    border-radius: 8px;
}
QListWidget::item:selected {
    background: rgba(255, 255, 255, 0.12);
}
QCheckBox {
    padding: 4px 2px;
    color: rgba(240, 245, 252, 0.90);
    spacing: 9px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid rgba(255, 255, 255, 0.30);
    border-radius: 5px;
    background: rgba(255, 255, 255, 0.07);
}
QCheckBox::indicator:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #8cffc8,
        stop:1 #7bc8ff);
    border: 1px solid rgba(255, 255, 255, 0.55);
}
QLabel#section {
    font-weight: 650;
    font-size: 15px;
    color: #ffffff;
    padding-top: 8px;
    letter-spacing: 0.2px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.20);
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.34);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QToolTip {
    color: #f8fbff;
    background: rgba(18, 24, 36, 0.95);
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-radius: 8px;
    padding: 5px 8px;
}
QMenu {
    background: rgba(20, 26, 38, 0.96);
    color: #f4f7fb;
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 10px;
    padding: 5px;
}
QMenu::item {
    padding: 6px 14px;
    border-radius: 7px;
}
QMenu::item:selected {
    background: rgba(255, 255, 255, 0.14);
}
"""


class LiquidGlassCanvas(QWidget):
    """Translucent layered Liquid Glass backdrop with soft refractive caustics."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())

        # Deep smoked-obsidian glass base
        base = QLinearGradient(0, 0, rect.width(), rect.height())
        base.setColorAt(0.0, QColor(14, 19, 30, 232))
        base.setColorAt(0.5, QColor(12, 16, 26, 238))
        base.setColorAt(1.0, QColor(18, 15, 28, 236))
        painter.fillRect(rect, base)

        # Soft refractive rose-pearl caustic (top-left)
        rose = QRadialGradient(QPointF(rect.width() * 0.16, rect.height() * 0.12), rect.width() * 0.58)
        rose.setColorAt(0.0, QColor(255, 118, 198, 56))
        rose.setColorAt(0.45, QColor(186, 130, 255, 22))
        rose.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, rose)

        # Soft refractive aqua-mint caustic (top-right / mid)
        mint = QRadialGradient(QPointF(rect.width() * 0.86, rect.height() * 0.24), rect.width() * 0.52)
        mint.setColorAt(0.0, QColor(112, 248, 198, 44))
        mint.setColorAt(0.5, QColor(116, 188, 255, 18))
        mint.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, mint)

        # Subtle bottom indigo sheen
        bottom = QRadialGradient(QPointF(rect.width() * 0.5, rect.height() * 0.96), rect.width() * 0.65)
        bottom.setColorAt(0.0, QColor(128, 184, 255, 32))
        bottom.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(rect, bottom)

        # Specular glass rim highlight along top edge
        rim = QLinearGradient(0, 0, rect.width(), 0)
        rim.setColorAt(0.0, QColor(255, 255, 255, 12))
        rim.setColorAt(0.5, QColor(255, 255, 255, 64))
        rim.setColorAt(1.0, QColor(255, 255, 255, 12))
        painter.setPen(QPen(QBrush(rim), 1.0))
        painter.drawLine(QPointF(0, 0.5), QPointF(rect.width(), 0.5))
        painter.end()


def create_swan_icon():
    """Render a crisp high-DPI macOS template Swan silhouette for the menu bar."""
    size = 44  # 22pt @ 2x Retina
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Graceful gliding swan silhouette facing right
    swan = QPainterPath()
    # Start at beak tip
    swan.moveTo(35.5, 12.2)
    # Upper beak & forehead curving over head
    swan.cubicTo(33.2, 10.6, 30.8, 7.6, 27.2, 7.8)
    # Back of head into graceful S-curve neck
    swan.cubicTo(22.5, 8.0, 21.8, 13.8, 24.4, 18.0)
    # Lower back of neck into lifted wing arch
    swan.cubicTo(26.2, 20.8, 23.0, 22.8, 18.8, 20.6)
    # Sweeping arched wing feathers toward tail
    swan.cubicTo(14.5, 18.2, 9.2, 18.6, 6.2, 22.8)
    # Tail tip
    swan.cubicTo(9.4, 23.2, 10.6, 25.0, 7.8, 28.4)
    # Waterline underbelly from tail to chest
    swan.cubicTo(12.2, 31.8, 22.5, 32.4, 29.8, 29.6)
    # Rounded chest rising to front of neck
    swan.cubicTo(34.0, 28.0, 34.8, 22.6, 30.2, 18.4)
    # Inner throat curve up toward head
    swan.cubicTo(27.2, 15.6, 26.8, 12.2, 29.0, 11.8)
    # Lower beak closing back to tip
    swan.cubicTo(31.2, 11.5, 33.4, 13.2, 35.5, 12.2)
    swan.closeSubpath()

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 255))
    painter.drawPath(swan)

    # Subtle water ripple beneath the swan
    ripple = QPen(QColor(0, 0, 0, 255), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(ripple)
    painter.drawLine(QPointF(10.0, 35.8), QPointF(33.5, 35.8))
    painter.end()

    pix.setDevicePixelRatio(2.0)
    icon = QIcon(pix)
    icon.setIsMask(True)
    return icon


def bloom(widget, color, radius):
    glow = QGraphicsDropShadowEffect(widget)
    glow.setColor(QColor(color))
    glow.setOffset(0, 0)
    glow.setBlurRadius(radius)
    widget.setGraphicsEffect(glow)
