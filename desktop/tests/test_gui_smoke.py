import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except Exception:  # PySide6 missing or no usable platform plugin
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class GuiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_data_table_shows_rows_and_returns_selection(self):
        from qtx_desktop.widgets import DataTable
        table = DataTable()
        table.show_rows([{"a": 1, "b": "x"}, {"a": 2, "b": "y"}], ["a", "b"])
        self.assertEqual(table.rowCount(), 2)
        table.selectRow(1)
        self.assertEqual(table.selected_row()["b"], "y")

    def test_idle_guard_times_out(self):
        from qtx_desktop.idle import IdleGuard
        guard = IdleGuard(1)
        fired = []
        guard.timed_out.connect(lambda: fired.append(True))
        guard._last -= 120
        guard._check()
        self.assertEqual(fired, [True])

    def test_login_dialog_builds_with_notice(self):
        from qtx_desktop.login import LoginDialog
        dialog = LoginDialog("Locked.")
        self.assertEqual(dialog.message.text(), "Locked.")
        self.assertFalse(dialog.code.isVisible())

    def test_pages_are_fully_built(self):
        from types import SimpleNamespace

        from PySide6.QtWidgets import QFrame, QLineEdit, QPushButton

        from qtx_desktop.pages import ChatPage, ExecutionPage, OverviewPage
        from qtx_desktop.widgets import DataTable
        from qtx_desktop.workers import Runner

        client, runner, errors = SimpleNamespace(base_url="http://fake"), Runner(), []
        overview = OverviewPage(client, runner, errors.append)
        self.assertTrue(overview.findChildren(QPushButton))
        self.assertEqual(len([w for w in overview.findChildren(QFrame) if w.objectName() == "card"]), 3)
        self.assertEqual(len(ExecutionPage(client, runner, errors.append).findChildren(DataTable)), 2)
        self.assertTrue(ChatPage(client, runner, errors.append).findChildren(QLineEdit))