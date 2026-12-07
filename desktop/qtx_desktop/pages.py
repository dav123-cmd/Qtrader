from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from .api import ApiError
from .shapes import reply_text, shape_connections, to_table
from .theme import icon
from .widgets import DataTable, ResultPanel, clear_layout, plain_label, status_label


class BasePage(QWidget):
    def __init__(self, client, runner, on_error, parent=None):
        super().__init__(parent)
        self.client, self.runner, self.on_error = client, runner, on_error

    def call(self, fn, ok):
        self.runner.run(fn, ok, self.on_error)

    def on_activated(self):
        pass

    def on_tick(self):
        pass


def _title_row(text, *widgets):
    row = QHBoxLayout()
    title = QLabel(text)
    title.setObjectName("h1")
    row.addWidget(title)
    row.addStretch()
    for w in widgets:
        row.addWidget(w)
    return row


def _button(text, icon_name, handler, danger=False):
    btn = QPushButton(icon(icon_name), text)
    if danger:
        btn.setObjectName("danger")
    btn.clicked.connect(handler)
    return btn


class ExplorerPage(BasePage):
    def __init__(self, client, runner, on_error, title, endpoint, parent=None):
        super().__init__(client, runner, on_error, parent)
        self.endpoint, self._loaded = endpoint, False
        self.info = QLabel(endpoint)
        self.panel = ResultPanel()
        layout = QVBoxLayout(self)
        layout.addLayout(_title_row(title, self.info, _button("Refresh", "fa5s.sync-alt", self.refresh)))
        layout.addWidget(self.panel)

    def on_activated(self):
        if not self._loaded:
            self.refresh()

    def refresh(self):
        self.info.setText(f"{self.endpoint}  (loading)")
        self.runner.run(lambda: self.client.get(self.endpoint), self._show, self._failed)

    def _failed(self, exc):
        self.info.setText(f"{self.endpoint}  FAILED: {exc}")
        self.on_error(exc)

    def _show(self, data):
        self._loaded = True
        self.info.setText(self.endpoint)
        self.panel.set_data(data)


class ApiBrowserPage(BasePage):
    def __init__(self, client, runner, on_error, parent=None):
        super().__init__(client, runner, on_error, parent)
        self.path = QLineEdit("/api/system/status/")
        self.path.returnPressed.connect(self.go)
        self.panel = ResultPanel()
        layout = QVBoxLayout(self)
        layout.addLayout(_title_row("API Browser"))
        row = QHBoxLayout()
        row.addWidget(self.path)
        row.addWidget(_button("Go", "fa5s.arrow-right", self.go))
        layout.addLayout(row)
        layout.addWidget(self.panel)

    def go(self):
        path = self.path.text().strip()
        if not path.startswith("/api/"):
            self.on_error(ApiError("Paths must start with /api/"))
            return
        self.call(lambda: self.client.get(path), self.panel.set_data)


class OverviewPage(BasePage):
    def __init__(self, client, runner, on_error, parent=None):
        super().__init__(client, runner, on_error, parent)
        layout = QVBoxLayout(self)
        layout.addLayout(_title_row("Overview", _button("Refresh", "fa5s.sync-alt", self.refresh)))
        cards = QHBoxLayout()
        self.system_body = self._card(cards, "System status")
        self.security_body = self._card(cards, "Security")
        self.execution_body = self._card(cards, "Paper broker")
        layout.addLayout(cards)
        layout.addStretch()

    @staticmethod
    def _card(parent_layout, title):
        frame = QFrame()
        frame.setObjectName("card")
        box = QVBoxLayout(frame)
        head = QLabel(title)
        head.setObjectName("h2")
        box.addWidget(head)
        body = QVBoxLayout()
        box.addLayout(body)
        box.addStretch()
        parent_layout.addWidget(frame)
        return body

    def on_activated(self):
        self.refresh()

    def on_tick(self):
        self.refresh()

    def refresh(self):
        self.call(lambda: self.client.get("/api/system/status/"), self._show_system)
        self.call(lambda: self.client.get("/api/security/overview/"), self._show_security)
        self.call(lambda: self.client.get("/api/execution/connections/"), self._show_execution)

    def _fill(self, body, lines):
        clear_layout(body)
        for level, text in lines:
            body.addWidget(status_label(level, text))

    def _show_system(self, data):
        lines = [(data.get("overall", "info"), f"Overall: {data.get('overall', 'unknown')}")]
        lines += [(c.get("level", "info"), f"{c.get('label')}: {c.get('detail')}") for c in data.get("checks", [])]
        self._fill(self.system_body, lines)

    def _show_security(self, data):
        tf = data.get("two_factor", {})
        lines = [
            ("ok" if tf.get("enabled") else "warn",
             "Two-factor authentication: " + ("enabled" if tf.get("enabled") else "not enabled")),
            ("info", f"Recovery codes left: {tf.get('recovery_remaining', 0)}"),
            ("info", f"Active sessions: {data.get('sessions', 0)}"),
            ("info", f"Vault entries: {len(data.get('secrets', []))}"),
        ]
        problems = [c for c in data.get("checks", []) if not c.get("ok")][:4]
        lines += [("warn", f"{c.get('label')}: {c.get('detail')}") for c in problems]
        self._fill(self.security_body, lines)

    def _show_execution(self, data):
        flags = data.get("flags", {})
        lines = [("warn" if flags.get("orders_enabled") else "ok",
                  "Paper orders switch: " + ("ON" if flags.get("orders_enabled") else "off"))]
        for conn in shape_connections(data):
            bad = conn["drift"] or conn["error"]
            lines.append(("warn" if bad else "ok",
                          f"{conn['label']}: {conn['mode']}, equity {conn['equity']}"
                          + (f", {conn['drift']} unexpected position(s)" if conn["drift"] else "")))
        if len(lines) == 1:
            lines.append(("info", "No broker connections yet."))
        self._fill(self.execution_body, lines)


class ExecutionPage(BasePage):
    COLUMNS = ["id", "label", "mode", "status", "equity", "buying_power", "last_synced", "drift", "error"]

    def __init__(self, client, runner, on_error, parent=None):
        super().__init__(client, runner, on_error, parent)
        self.connections, self.orders = DataTable(), DataTable()
        layout = QVBoxLayout(self)
        layout.addLayout(_title_row(
            "Execution (paper broker)",
            _button("Sync selected", "fa5s.sync-alt", self.sync_selected),
            _button("Refresh", "fa5s.redo", self.refresh)))
        layout.addWidget(plain_label("Read-only view. Orders are sent from the web app, where the safety gates "
                                     "and the authenticator check live."))
        layout.addWidget(QLabel("Connections"))
        layout.addWidget(self.connections, 1)
        layout.addWidget(QLabel("Order log"))
        layout.addWidget(self.orders, 2)

    def on_activated(self):
        self.refresh()

    def refresh(self):
        self.call(lambda: self.client.get("/api/execution/connections/"),
                  lambda d: self.connections.show_rows(shape_connections(d), self.COLUMNS))
        self.call(lambda: self.client.get("/api/execution/orders/"), self._show_orders)

    def _show_orders(self, data):
        rows, columns = to_table(data)
        self.orders.show_rows(rows, columns)

    def sync_selected(self):
        row = self.connections.selected_row()
        if not row:
            return
        self.call(lambda: self.client.post(f"/api/execution/connections/{row['id']}/sync/"),
                  lambda _: self.refresh())


class ChatPage(BasePage):
    def __init__(self, client, runner, on_error, parent=None):
        super().__init__(client, runner, on_error, parent)
        self.conversation_id = None
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask about a market, a decision, your risk, or your journal...")
        self.input.returnPressed.connect(self.send)
        layout = QVBoxLayout(self)
        layout.addLayout(_title_row("Chat"))
        layout.addWidget(self.log, 1)
        row = QHBoxLayout()
        row.addWidget(self.input)
        row.addWidget(_button("Send", "fa5s.paper-plane", self.send))
        layout.addLayout(row)

    def send(self):
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self.input.setEnabled(False)
        self.log.appendPlainText("You: " + text)
        payload = {"message": text}
        if self.conversation_id:
            payload["conversation_id"] = self.conversation_id
        self.runner.run(lambda: self.client.post("/api/chat/message/", payload), self._reply, self._failed)

    def _reply(self, data):
        self.input.setEnabled(True)
        self.input.setFocus()
        if isinstance(data, dict):
            self.conversation_id = data.get("conversation_id", self.conversation_id)
        self.log.appendPlainText("QTX: " + reply_text(data) + "\n")

    def _failed(self, exc):
        self.input.setEnabled(True)
        self.on_error(exc)