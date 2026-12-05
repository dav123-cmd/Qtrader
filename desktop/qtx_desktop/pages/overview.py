from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class BasePage(QWidget):
    def __init__(self, client, runner, handle_error):
        super().__init__()
        self.client = client
        self.runner = runner
        self.handle_error = handle_error
        self.layout = QVBoxLayout(self)

    def on_activated(self):
        pass

    def on_tick(self):
        pass


class OverviewPage(BasePage):
    def __init__(self, client, runner, handle_error):
        super().__init__(client, runner, handle_error)
        title = QLabel("Overview")
        title.setObjectName("h2")
        self.layout.addWidget(title)
        self.layout.addStretch()
