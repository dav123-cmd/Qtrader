import sys

from PySide6.QtCore import QSettings, QThreadPool
from PySide6.QtWidgets import QApplication, QDialog

from qtx_desktop.config import APP_NAME, APP_ORG, DEFAULT_IDLE_MINUTES
from qtx_desktop.login import LoginDialog
from qtx_desktop.main_window import MainWindow
from qtx_desktop.theme import QSS


def idle_minutes():
    try:
        return int(QSettings(APP_ORG, APP_NAME).value("idle_minutes", DEFAULT_IDLE_MINUTES))
    except (TypeError, ValueError):
        return DEFAULT_IDLE_MINUTES


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("QUANTUMTRADER X")
    app.setStyleSheet(QSS)
    notice = ""
    while True:
        dialog = LoginDialog(notice)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            break
        window = MainWindow(dialog.client, dialog.username, idle_minutes())
        window.show()
        app.exec()
        if not window.relogin:
            break
        notice = window.lock_reason
    QThreadPool.globalInstance().waitForDone(3000)  # let the logout request finish
    return 0


if __name__ == "__main__":
    sys.exit(main())