from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsDropShadowEffect

STYLE = """
QWidget {background:#000000;color:#f3edf4;font:14px 'Helvetica Neue';}
QMainWindow,QScrollArea,QTabWidget::pane {background:#000000;border:0;}
QLabel {background:transparent;}
QLabel#brand {font:italic 600 39px 'Baskerville';color:#ff67b8;}
QLabel#subtitle {color:#b2b5b4;}
QLabel#listen {color:#74ffa5;font:600 13px 'Menlo';padding:4px 0;}
QLabel#output {background:#030805;border:1px solid #214c32;border-left:3px solid #6dff9c;border-radius:8px;padding:15px;color:#ddffe8;font-size:18px;}
QTabBar::tab {background:#000;color:#aaa6ad;padding:10px 22px;border-bottom:1px solid #30252c;}
QTabBar::tab:selected {color:#ff6bb6;border-bottom:2px solid #ff439d;}
QTabBar::tab:hover {color:#83ffad;}
QPushButton {min-height:19px;padding:8px 13px;background:#090609;border:1px solid #523045;border-radius:7px;text-align:left;color:#f2d8e6;}
QPushButton:hover {background:#220819;border-color:#ff55ad;color:#fff;}
QPushButton:pressed {background:#3e122b;}
QPushButton#talk {background:#11050e;color:#ff82c3;border:1px solid #ff48a5;border-radius:10px;font-weight:650;font-size:18px;padding:14px;}
QPushButton#talk:pressed {color:#78ffa9;border-color:#78ffa9;background:#05150a;}
QLineEdit,QPlainTextEdit,QListWidget,QComboBox {background:#030403;color:#edf7ef;padding:8px;border:1px solid #333d36;border-radius:5px;selection-background-color:#67304e;}
QLineEdit:focus,QPlainTextEdit:focus,QComboBox:focus {border-color:#69fe9b;}
QListWidget::item {padding:6px;}
QCheckBox {padding:4px;color:#cbcecb;spacing:8px;}
QCheckBox::indicator {width:14px;height:14px;border:1px solid #5d7163;border-radius:4px;background:#030604;}
QCheckBox::indicator:checked {background:#72ff9e;border:3px solid #174126;}
QLabel#section {font-weight:600;font-size:17px;color:#f4eef2;padding-top:8px;}
QScrollBar:vertical {background:#000;width:8px;margin:0;}
QScrollBar::handle:vertical {background:#27342d;border-radius:3px;min-height:24px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:#000;}
QToolTip {color:white;background:#101010;}
"""

def bloom(widget, color, radius):
    glow = QGraphicsDropShadowEffect(widget)
    glow.setColor(QColor(color))
    glow.setOffset(0,0)
    glow.setBlurRadius(radius)
    widget.setGraphicsEffect(glow)
