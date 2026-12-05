import time

from PySide6.QtCore import QEvent, QObject, QTimer, Signal

INPUT_EVENTS = {QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.MouseMove, QEvent.Type.Wheel}


class IdleGuard(QObject):
    """Emits timed_out after `minutes` without keyboard or mouse input. Polling does not count."""

    timed_out = Signal()

    def __init__(self, minutes, parent=None):
        super().__init__(parent)
        self._limit = max(1, minutes) * 60
        self._last = time.monotonic()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._check)
        self._timer.start(15000)

    def eventFilter(self, obj, event):
        if event.type() in INPUT_EVENTS:
            self._last = time.monotonic()
        return False

    def _check(self):
        if time.monotonic() - self._last > self._limit:
            self._timer.stop()
            self.timed_out.emit()