import logging

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

log = logging.getLogger(__name__)


class _Signals(QObject):
    done = Signal(object, object, object)    # task, callback, result
    failed = Signal(object, object, object)  # task, callback, exception


class _Task(QRunnable):
    def __init__(self, fn, ok, err):
        super().__init__()
        self.setAutoDelete(False)
        self.fn, self.ok, self.err = fn, ok, err
        self.signals = _Signals()

    def run(self):
        try:
            result = self.fn()
        except Exception as exc:  # reported on the UI thread
            self.signals.failed.emit(self, self.err, exc)
        else:
            self.signals.done.emit(self, self.ok, result)


class Runner(QObject):
    """Runs API calls off the UI thread and delivers results back on it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QThreadPool.globalInstance()
        self._live = set()

    def run(self, fn, ok=None, err=None):
        task = _Task(fn, ok, err)
        self._live.add(task)
        task.signals.done.connect(self._on_done)
        task.signals.failed.connect(self._on_failed)
        self._pool.start(task)

    @Slot(object, object, object)
    def _on_done(self, task, callback, result):
        self._live.discard(task)
        if callback:
            try:
                callback(result)
            except Exception:
                log.exception("Result handler failed")

    @Slot(object, object, object)
    def _on_failed(self, task, callback, exc):
        self._live.discard(task)
        try:
            (callback or log.error)(exc)
        except Exception:
            log.exception("Error handler failed")