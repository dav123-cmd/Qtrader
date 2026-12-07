import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget

from qtx_desktop.api import ApiError
from qtx_desktop.main_window import MainWindow
from qtx_desktop.theme import QSS
from qtx_desktop.workers import Runner


class FakeClient:
    base_url = "http://fake"

    def get(self, path):
        raise ApiError("fake client: there is no server (layout test only)")

    def post(self, path, body=None):
        return {}

    def logout(self):
        pass


app = QApplication(sys.argv)
app.setStyleSheet(QSS)
window = MainWindow(FakeClient(), "tester", 30)
window.show()

fired = []
probe = Runner(window)
probe.run(lambda: 42, lambda r: fired.append(("ok", r)), lambda e: fired.append(("err", str(e))))


def dump(widget, depth=0):
    if depth > 4:
        return
    for child in widget.children():
        if isinstance(child, QWidget):
            text = child.text() if hasattr(child, "text") and callable(child.text) else ""
            state = "visible" if child.isVisible() else "HIDDEN"
            print("  " * depth + type(child).__name__, repr(child.objectName()), state, child.geometry().getRect(), repr(str(text)[:40]))
            dump(child, depth + 1)


def report():
    print("background call result:", fired)
    print("--- widgets inside the current page ---")
    dump(window.stack.currentWidget())
    window.grab().save("window_styled.png")
    app.setStyleSheet("")
    QTimer.singleShot(300, plain)


def plain():
    window.grab().save("window_plain.png")
    print("saved window_styled.png and window_plain.png")
    app.quit()


QTimer.singleShot(1500, report)
sys.exit(app.exec())