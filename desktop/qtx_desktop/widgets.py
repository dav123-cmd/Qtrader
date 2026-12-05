from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QLabel, QPlainTextEdit, QTableWidget,
                               QTableWidgetItem, QTabWidget)

from .shapes import cell_text, pretty_json, to_table
from .theme import BAD, GOOD, MUTED, WARN

LEVEL_COLORS = {"ok": GOOD, "warn": WARN, "fail": BAD, "info": MUTED}
LEVEL_WORDS = {"ok": "OK", "warn": "WARN", "fail": "FAIL", "info": "INFO"}


def plain_label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)  # server text is never interpreted as HTML
    label.setWordWrap(True)
    return label


def status_label(level, text):
    label = plain_label(f"{LEVEL_WORDS.get(level, 'INFO')}  {text}")
    label.setStyleSheet(f"color: {LEVEL_COLORS.get(level, MUTED)};")
    return label


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()


class DataTable(QTableWidget):
    def __init__(self):
        super().__init__()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self._rows = []

    def show_rows(self, rows, columns):
        self.setSortingEnabled(False)
        self.clear()
        self.setColumnCount(len(columns))
        self.setHorizontalHeaderLabels(columns)
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, column in enumerate(columns):
                item = QTableWidgetItem(cell_text(row.get(column)))
                item.setData(Qt.ItemDataRole.UserRole, r)
                self.setItem(r, c, item)
        self.resizeColumnsToContents()
        self._rows = rows
        self.setSortingEnabled(True)

    def selected_row(self):
        row = self.currentRow()
        if row < 0 or self.item(row, 0) is None:
            return None
        index = self.item(row, 0).data(Qt.ItemDataRole.UserRole)
        return self._rows[index] if index is not None and 0 <= index < len(self._rows) else None


class ResultPanel(QTabWidget):
    def __init__(self):
        super().__init__()
        self.table = DataTable()
        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.addTab(self.table, "Table")
        self.addTab(self.raw, "Raw JSON")

    def set_data(self, data):
        rows, columns = to_table(data)
        self.table.show_rows(rows, columns)
        self.raw.setPlainText(pretty_json(data))