from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QDialog, QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .api import ApiClient, ApiError
from .config import APP_NAME, APP_ORG, DEFAULT_URL


class LoginDialog(QDialog):
    def __init__(self, notice=""):
        super().__init__()
        self.setWindowTitle("QUANTUMTRADER X - Sign in")
        self.setMinimumWidth(420)
        self.client, self.username, self._stage = None, "", "password"
        self._settings = QSettings(APP_ORG, APP_NAME)

        self.url = QLineEdit(str(self._settings.value("server_url", DEFAULT_URL)))
        self.user = QLineEdit(str(self._settings.value("username", "")))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.code = QLineEdit()
        self.code.setPlaceholderText("6-digit code or a recovery code")
        self.code_label = QLabel("Code")
        self.code.setVisible(False)
        self.code_label.setVisible(False)

        self.message = QLabel(notice)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.go = QPushButton("Sign in")
        self.go.setDefault(True)
        self.go.clicked.connect(self._submit)

        form = QFormLayout()
        form.addRow("Server", self.url)
        form.addRow("Username", self.user)
        form.addRow("Password", self.password)
        form.addRow(self.code_label, self.code)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.message)
        layout.addWidget(self.go)

    def _submit(self):
        self.message.setText("")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if self._stage == "password":
                self._password_step()
            else:
                self._code_step()
        except (ValueError, ApiError) as exc:
            self.message.setText(str(exc))
            if getattr(exc, "code", None) == "pending_expired":
                self._reset_to_password()
        finally:
            QApplication.restoreOverrideCursor()

    def _password_step(self):
        client = ApiClient(self.url.text())
        result = client.login(self.user.text().strip(), self.password.text())
        self.password.clear()  # the password is never kept
        status = result.get("status")
        if status == "2fa_required":
            self.client = client
            self._stage = "code"
            self.code.setVisible(True)
            self.code_label.setVisible(True)
            self.code.setFocus()
            self.go.setText("Verify")
            self.message.setText("Enter the code from your authenticator app.")
        elif status == "ok" and result.get("two_factor_setup_required"):
            client.logout()
            self.message.setText("Set up two-factor authentication in the web app first, then sign in here.")
        elif status == "ok":
            self._finish(client)
        else:
            self.message.setText("Unexpected answer from the server.")

    def _code_step(self):
        result = self.client.verify(self.code.text())
        self.code.clear()
        if result.get("status") == "ok":
            self._finish(self.client)
        else:
            self.message.setText("Unexpected answer from the server.")

    def _reset_to_password(self):
        self._stage, self.client = "password", None
        self.code.setVisible(False)
        self.code_label.setVisible(False)
        self.go.setText("Sign in")

    def _finish(self, client):
        self.client = client
        self.username = self.user.text().strip()
        self._settings.setValue("server_url", client.base_url)
        self._settings.setValue("username", self.username)
        self.accept()