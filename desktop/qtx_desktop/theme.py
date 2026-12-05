BG, PANEL, TEXT, MUTED = "#0b1220", "#111a2e", "#e6edf7", "#9fb0c8"
ACCENT, GOOD, WARN, BAD = "#2f6fed", "#3fb27f", "#d9a441", "#e06c6c"

QSS = """
QWidget { background: @BG; color: @TEXT; font-size: 13px; }
QLabel#h1 { font-size: 20px; font-weight: 600; }
QLabel#h2 { font-size: 14px; font-weight: 600; color: @MUTED; }
QFrame#card { background: @PANEL; border: 1px solid #25324d; border-radius: 10px; }
QFrame#card QLabel { background: transparent; }
QWidget#sidebar { background: @PANEL; }
QListWidget#nav { background: @PANEL; border: none; outline: none; }
QListWidget#nav::item { padding: 10px 14px; }
QListWidget#nav::item:selected { background: @ACCENT; color: white; }
QPushButton { background: #1b2742; border: 1px solid #2c3b5e; border-radius: 6px; padding: 7px 12px; }
QPushButton:hover { border-color: @ACCENT; }
QPushButton#danger { background: #5a1f24; border-color: @BAD; }
QLineEdit, QPlainTextEdit { background: #0e1729; border: 1px solid #2c3b5e; border-radius: 6px; padding: 6px; }
QTableWidget { background: #0e1729; alternate-background-color: #111c33; gridline-color: #1d2a46; }
QHeaderView::section { background: #16223b; color: @MUTED; border: none; padding: 6px; }
QTabWidget::pane { border: 1px solid #25324d; }
QTabBar::tab { background: #16223b; padding: 7px 14px; }
QTabBar::tab:selected { background: @ACCENT; }
QStatusBar { background: @PANEL; color: @MUTED; }
"""
for _name, _value in (("@BG", BG), ("@PANEL", PANEL), ("@TEXT", TEXT), ("@MUTED", MUTED),
                      ("@ACCENT", ACCENT), ("@BAD", BAD)):
    QSS = QSS.replace(_name, _value)


def icon(name, color=MUTED):
    """Font Awesome icon through qtawesome. A missing name or package gives a blank icon, never a crash."""
    try:
        import qtawesome as qta
        return qta.icon(name, color=color)
    except Exception:
        from PySide6.QtGui import QIcon
        return QIcon()