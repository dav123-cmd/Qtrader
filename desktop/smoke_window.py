import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from qtx_desktop.api import ApiError
from qtx_desktop.main_window import MainWindow
from qtx_desktop.theme import QSS


class FakeClient:
    base_url = "http://fake"

    def get(self, path):
        raise ApiError("fake client: there is no server (this is only a layout test)")

    def post(self, path, body=None):
        return {}

    def logout(self):
        pass


app = QApplication(sys.argv)
app.setStyleSheet(QSS)
window = MainWindow(FakeClient(), "tester", 30)
window.show()


def report():
    print("window size:", window.size().width(), "x", window.size().height())
    print("screen size:", app.primaryScreen().availableSize().width(), "x", app.primaryScreen().availableSize().height())
    print("stack visible:", window.stack.isVisible(), "| geometry:", window.stack.geometry())
    print("stack index:", window.stack.currentIndex(), "of", window.stack.count())
    page = window.stack.currentWidget()
    print("current page:", type(page).__name__, "| visible:", page.isVisible(), "| size:", page.size())
    print("banner text:", window.banner.text() if hasattr(window, "banner") else "(no banner in this version)")
    window.grab().save("window.png")
    print("saved window.png")
    app.quit()


QTimer.singleShot(1500, report)
sys.exit(app.exec())