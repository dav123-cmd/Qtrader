from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget)
from PySide6.QtCore import QTimer

from .widgets import plain_label
from .api import SessionExpired
from .config import REFRESH_SECONDS
from .idle import IdleGuard
from .pages import ApiBrowserPage, ChatPage, ExecutionPage, ExplorerPage, OverviewPage
from .registry import EXPLORER_PAGES
from .shapes import pretty_json
from .theme import icon
from .workers import Runner


class MainWindow(QMainWindow):
    def __init__(self, client, username, idle_minutes=30):
        super().__init__()
        self.client, self.username = client, username
        self.relogin, self.lock_reason = False, ""
        self.setWindowTitle("QUANTUMTRADER X")
        self.resize(1280, 800)
        self.runner = Runner(self)

        args = (client, self.runner, self.handle_error)
        specs = [("Overview", "fa5s.tachometer-alt", OverviewPage(*args)),
                 ("Execution", "fa5s.link", ExecutionPage(*args)),
                 ("Chat", "fa5s.comments", ChatPage(*args))]
        specs += [(t, i, ExplorerPage(*args, t, path)) for t, i, path in EXPLORER_PAGES]
        specs.append(("API Browser", "fa5s.terminal", ApiBrowserPage(*args)))

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.stack = QStackedWidget()
        self.pages = []
        for title, icon_name, page in specs:
            self.nav.addItem(QListWidgetItem(icon(icon_name), title))
            self.stack.addWidget(page)
            self.pages.append(page)
        self.nav.currentRowChanged.connect(self._select)

        brand = QLabel("QUANTUMTRADER X")
        brand.setObjectName("h2")
        who = QLabel(f"Signed in: {username}")
        stop = QPushButton(icon("fa5s.power-off", "#ffffff"), "Emergency stop")
        stop.setObjectName("danger")
        stop.clicked.connect(self._emergency_stop)
        lock = QPushButton(icon("fa5s.lock"), "Lock")
        lock.clicked.connect(lambda: self.lock("Locked."))

        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(210)
        side_layout = QVBoxLayout(side)
        for w in (brand, self.nav, who, stop, lock):
            side_layout.addWidget(w)
        side_layout.setStretch(1, 1)

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(side)
        self.banner = plain_label("")
        self.banner.setStyleSheet("color: #ff8a8a; padding: 6px;")
        self.banner.hide()
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.banner)
        right_layout.addWidget(self.stack, 1)
        row.addWidget(right, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage(f"Connected to {client.base_url}")

        self._tick = QTimer(self)
        self._tick.timeout.connect(lambda: self.pages[self.stack.currentIndex()].on_tick())
        self._tick.start(REFRESH_SECONDS * 1000)

        self.idle = IdleGuard(idle_minutes, self)
        self.idle.timed_out.connect(lambda: self.lock("Locked after inactivity."))
        QApplication.instance().installEventFilter(self.idle)
        self.nav.setCurrentRow(0)

    def _select(self, row):
        if 0 <= row < len(self.pages):
            self.banner.hide()
            self.stack.setCurrentIndex(row)
            self.pages[row].on_activated()

    def handle_error(self, exc):
        if isinstance(exc, SessionExpired):
            self.lock("Your session expired. Sign in again.")
            return
        self.banner.setText("This page could not load: " + str(exc))
        self.banner.show()
        self.statusBar().showMessage(str(exc), 10000)

    def _emergency_stop(self):
        answer = QMessageBox.question(
            self, "Emergency stop",
            "Engage the kill switch? New trades are blocked until you resume from the web app.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.runner.run(lambda: self.client.post("/api/risk/emergency-stop/", {}),
                            self._stop_done, self.handle_error)

    def _stop_done(self, data):
        QMessageBox.information(self, "Emergency stop", "Server answer:\n" + pretty_json(data)[:600])

    def lock(self, reason):
        if self.relogin:
            return
        self.relogin, self.lock_reason = True, reason
        self.close()

    def closeEvent(self, event):
        QApplication.instance().removeEventFilter(self.idle)
        self.runner.run(self.client.logout)  # best effort; the server session also expires by itself
        event.accept()